"""
Paper Mind Graph - Graph Construction
=====================================
Turns a parsed paper into a graph of its argument: the question, the claims
that answer it, their causes, and the results, methods and data behind them.

1. Read    - the model reads the whole paper piece by piece and lists what each
             piece says, with a quote for every item.
2. Check   - code looks up every quote in the paper. Items without one are
             dropped, and so are numbers that are not in the quote.
3. Combine - repeated items are merged; the model names the question and the
             main claims.
4. Link    - the model connects the items; code connects them to the figures,
             tables and equations their sentences refer to.
5. Look    - a model that can see describes each figure. These notes are
             approximate, so they stay apart from the checked quotes and numbers.

What was dropped, and every piece that could not be read, is recorded in
graph.build_report.
"""

import base64
import json
import os
import random
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import fitz  # PyMuPDF
import litellm

from .evidence import Match, SourceIndex, alnum, contains_number
from .schema import (
    MindGraph, GraphNode, NodeType, EdgeType, create_node, create_edge
)


# ============================================================================
# Configuration
# ============================================================================

DEFAULT_CONFIG = {
    "api_base": "http://10.127.30.115:11434",
    "model_id": "ollama_chat/qwen3-coder:30b",
    "api_key": None,
    "num_ctx": 8192,
    "reasoning_effort": None,  # "low" keeps thinking models quick
    "extract_concepts": True,
    "extract_methods": True,
    "extract_experiments": True,
    "link_figures": True,
    "read_figures": True,
    "cache_dir": "./paper_cache",  # where the figures' pictures are
}

WINDOW_CHARS = 9000     # one reading step; fits an 8k context with its answer
MIN_WINDOW_CHARS = 1500  # windows that fail are halved down to this size
MAX_OUTPUT_TOKENS = 16000  # includes the thinking of models that think
LINK_BATCH = 30         # items linked in one call
MAX_MAIN_CLAIMS = 10
MAX_PAIRS = 25          # possible duplicates the model is asked about
WORKERS = 4             # requests in flight
TIMEOUT = 600           # seconds per request, with its wait in the server's queue

ITEM_TYPES = {
    "concept": NodeType.CONCEPT,
    "method": NodeType.METHOD,
    "experiment": NodeType.EXPERIMENT,
    "dataset": NodeType.DATASET,
    "claim": NodeType.CLAIM,
    "result": NodeType.RESULT,
    "limitation": NodeType.LIMITATION,
    "future_work": NodeType.FUTURE_WORK,
}

# What a link may connect; anything else the model proposes is discarded
_IDEAS = {NodeType.CLAIM, NodeType.RESULT, NodeType.CONCEPT}
_WORK = {NodeType.METHOD, NodeType.EXPERIMENT, NodeType.DATASET}
LINK_RULES: Dict[str, Tuple[EdgeType, set, set]] = {
    "supports": (EdgeType.SUPPORTS, {NodeType.RESULT, NodeType.CLAIM, NodeType.EXPERIMENT},
                 _IDEAS | {NodeType.METHOD, NodeType.LIMITATION}),
    "contradicts": (EdgeType.CONTRADICTS, {NodeType.RESULT, NodeType.CLAIM}, _IDEAS),
    "causes": (EdgeType.CAUSES, _IDEAS, _IDEAS | {NodeType.LIMITATION}),
    "limits": (EdgeType.LIMITS, {NodeType.LIMITATION, NodeType.CLAIM, NodeType.RESULT},
               _IDEAS | _WORK),
    "depends_on": (EdgeType.DEPENDS_ON, _IDEAS | _WORK, _IDEAS | _WORK),
    "uses_method": (EdgeType.USES_METHOD, {NodeType.EXPERIMENT, NodeType.RESULT, NodeType.CLAIM,
                                           NodeType.METHOD}, {NodeType.METHOD}),
    "evaluates_on": (EdgeType.EVALUATES_ON, {NodeType.EXPERIMENT, NodeType.METHOD, NodeType.RESULT},
                     {NodeType.DATASET}),
    "compares_to": (EdgeType.COMPARES_TO, _WORK | _IDEAS, _WORK | _IDEAS),
    "extends": (EdgeType.EXTENDS, _IDEAS | {NodeType.METHOD, NodeType.FUTURE_WORK},
                _IDEAS | {NodeType.METHOD, NodeType.LIMITATION}),
    "part_of": (EdgeType.PART_OF, _IDEAS | _WORK, _WORK | {NodeType.CONCEPT}),
}

# Parts of a paper that carry none of its argument
SKIPPED_SECTIONS = re.compile(
    r"^\W*(\w{1,3}[.:]?\s+)?(references|bibliography|acknowledge?ments?\b.*|contents|"
    r"author contributions|competing interests|funding|"
    r"(neurips )?(paper |reproducibility )?checklist)\W*$", re.IGNORECASE
)


class GraphBuildError(RuntimeError):
    """The graph could not be built; the message says why."""


class ModelOutputError(ValueError):
    """The model answered, but not with usable JSON."""


# ============================================================================
# Prompts
# ============================================================================

READ_PROMPT = """You are reading one part of a research paper. List what this part says that matters for the paper's argument.

Item types:
- claim: something the authors argue or conclude, above all WHY or HOW something happens
- result: something they measured or computed, with its numbers
- method: a technique, model or procedure they propose or use
- experiment: a test, simulation or comparison they ran
- dataset: a named data set, survey, simulation suite or benchmark
- concept: an idea or quantity a reader must know to follow the argument
- limitation: a weakness, assumption or open doubt the authors admit
- future_work: something they say should be done next

For every item give:
- "type": one of the types above
- "name": what it is, in 3 to 12 words. For a claim or result, a short sentence saying what is true ("Torques on the pair are small"), not a topic ("Torque analysis")
- "statement": one or two full sentences that make sense without the paper. Keep directions, conditions and numbers with units
- "quote": the sentence, or the part of it, that says this, COPIED EXACTLY from the text below, 8 to 50 words. Items whose quote is not in the text are thrown away. For a table, copy one row
- "numbers": the important numbers in the quote, as [{{"value": "0.31", "meaning": "..."}}]; [] if there are none
- "origin": "this_paper" if it is the authors' own work or finding, "prior_work" if they report someone else's

Rules: only what the text says, nothing from your own knowledge. Give each cause and each finding its own item. Skip general remarks, thanks and the outline of the paper. At most 12 items, the most important first; fewer is fine.

Paper: {title}
Text:
<<<
{text}
>>>

Answer with JSON only: {{"items": [...]}}"""

COMBINE_PROMPT = """Below are statements taken from one research paper, each with an id. They come from different parts of the paper, so some say the same thing twice.

Paper: {title}
Abstract: {abstract}

Statements:
{items}

Return JSON with:
- "question": the one research question this paper sets out to answer, as a question a colleague could work on without having seen the paper. Do not reveal the answer or name what the authors found
- "main_claims": ids of the statements that together form the paper's own answer to that question, most important first, at most {limit}. Include the reasons and mechanisms, not only the final conclusion. Leave out background and other people's findings, and do not list two that say the same

Answer with JSON only."""

DUPLICATES_PROMPT = """Below are pairs of statements from one research paper. Which pairs state the same finding twice?

{pairs}

Not duplicates: different numbers, conditions or objects; one statement giving a reason for the other; the same topic but another conclusion.

Answer with JSON only, listing the numbers of the pairs that are duplicates: {{"duplicates": [1, 4]}}, [] if there are none."""

LINK_PROMPT = """Below are items taken from one research paper. Connect them the way the paper's argument does.

Paper: {title}
Question: {question}

MAIN CLAIMS
{main}

OTHER ITEMS
{items}

Relations, always read as "from RELATION to":
- supports: from is evidence or a reason to believe to
- causes: from physically or logically brings about to (a mechanism, not evidence)
- contradicts: from speaks against to
- limits: a limitation weakens or restricts to
- depends_on: from needs to in order to hold or work
- uses_method: an experiment, result or method uses a method
- evaluates_on: an experiment, method or result uses a dataset
- compares_to: from is compared with to
- extends: from builds on to
- part_of: from is a component of to

Rules: use only links the statements themselves justify, not mere shared topics. Link each item to the statement it bears on most directly; that is a main claim only when nothing stands between them. A check of one measurement supports that measurement, not the paper's conclusion. A measurement that disagrees with a claim contradicts it, even if the paper explains the disagreement away; whatever explains it away contradicts that measurement. Links between two main claims are welcome, especially causes. Get the direction right. At most {limit} links.

Answer with JSON only: {{"links": [{{"from": "id", "relation": "supports", "to": "id", "why": "short reason"}}]}}"""


NUMBER_PROMPT = "Which number does the picture show? Answer as JSON: {\"number\": \"...\"}"

FIGURE_PROMPT = """This is a figure from a research paper. Describe only what you can see in it.

Answer as JSON:
- "shows": one to three sentences on what the figure shows and its main pattern
- "axes": each axis with its unit and range, copied as printed; [] if it is not a plot
- "readings": up to 12 values that carry the main pattern, each with "what" (panel, series and
  position) and "value" (approximate, with its unit); [] if it is not a plot
- "unreadable": what is too small, hidden or ambiguous to read; "" if nothing is

Do not guess what symbols mean, and do not explain why the pattern appears."""


# The shape of each answer. The limits matter: without them a model that starts
# to repeat itself fills its whole output
def _array(items: Dict, limit: int) -> Dict:
    return {"type": "array", "items": items, "maxItems": limit}


def _object(**properties: Dict) -> Dict:
    return {"type": "object", "properties": properties, "required": list(properties),
            "additionalProperties": False}


_TEXT = {"type": "string"}

READ_SCHEMA = _object(items=_array(_object(
    type={"type": "string", "enum": list(ITEM_TYPES)},
    name=_TEXT, statement=_TEXT, quote=_TEXT,
    numbers=_array(_object(value=_TEXT, meaning=_TEXT), 6),
    origin={"type": "string", "enum": ["this_paper", "prior_work"]},
), 12))
COMBINE_SCHEMA = _object(question=_TEXT, main_claims=_array(_TEXT, MAX_MAIN_CLAIMS))
DUPLICATES_SCHEMA = _object(duplicates=_array({"type": "integer"}, MAX_PAIRS))
NUMBER_SCHEMA = _object(number=_TEXT)
FIGURE_SCHEMA = _object(shows=_TEXT, axes=_array(_TEXT, 12),
                        readings=_array(_object(what=_TEXT, value=_TEXT), 12), unreadable=_TEXT)


def link_schema(limit: int) -> Dict:
    return _object(links=_array(_object(**{
        "from": _TEXT, "relation": {"type": "string", "enum": list(LINK_RULES)},
        "to": _TEXT, "why": _TEXT,
    }), limit))


# ============================================================================
# Model access
# ============================================================================

class ModelClient:
    """Asks the configured model for JSON."""

    def __init__(self, config: Dict):
        self.settings = {
            "model": config["model_id"],
            "api_base": config["api_base"],
            "api_key": config.get("api_key"),
            "drop_params": True,  # some providers lack JSON mode or temperature
            "timeout": TIMEOUT,
            "num_retries": 2,
            "max_tokens": MAX_OUTPUT_TOKENS,
        }
        if "ollama" in config["model_id"].lower():
            context = config.get("num_ctx") or 8192
            self.settings["num_ctx"] = context
            # Prompt and answer share the context
            self.settings["max_tokens"] = min(MAX_OUTPUT_TOKENS, context // 2)
        if config.get("reasoning_effort"):
            self.settings["reasoning_effort"] = config["reasoning_effort"]
            self.settings["allowed_openai_params"] = ["reasoning_effort"]

    def ask(self, prompt: str, schema: Dict, image: Optional[bytes] = None) -> Dict[str, Any]:
        """
        One question, with a PNG image if given; one JSON object.

        Raises:
            ModelOutputError: the answer was cut off or is not a JSON object
            Exception: whatever the provider raises (unreachable, bad key…)
        """
        content: Any = prompt
        if image:
            url = "data:image/png;base64," + base64.b64encode(image).decode()
            content = [{"type": "image_url", "image_url": {"url": url}},
                       {"type": "text", "text": prompt}]
        response = litellm.completion(
            messages=[{"role": "user", "content": content}],
            temperature=0,
            response_format={
                "type": "json_schema", "json_schema": {"name": "answer", "schema": schema}
            },
            **self.settings,
        )
        choice = response.choices[0]
        if choice.finish_reason == "length":
            raise ModelOutputError("the answer was cut off at the length limit")
        return parse_json_object(choice.message.content or "")


def sees_images(model: ModelClient) -> bool:
    """
    Whether the model really sees pictures: it has to read a random number.
    Some servers drop images without an error, and the model then makes things up.
    """
    number = str(random.randint(10000, 99999))
    with fitz.open() as doc:
        page = doc.new_page(width=240, height=90)
        page.insert_text((40, 60), number, fontsize=48)
        image = page.get_pixmap(dpi=144).tobytes("png")
    answer = model.ask(NUMBER_PROMPT, NUMBER_SCHEMA, image)
    return re.sub(r"\D", "", str(answer.get("number", ""))) == number


def clean_note(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A figure note in its fixed form, or None if the model described nothing."""
    shows = str(raw.get("shows") or "").strip()
    if not shows:
        return None
    return {
        "shows": shows,
        "axes": [str(a).strip() for a in raw.get("axes") or [] if str(a).strip()],
        "readings": [
            {"what": str(r["what"]).strip(), "value": str(r["value"]).strip()}
            for r in raw.get("readings") or []
            if isinstance(r, dict) and r.get("what") and r.get("value") not in (None, "")
        ],
        "unreadable": str(raw.get("unreadable") or "").strip(),
    }


def parse_json_object(text: str) -> Dict[str, Any]:
    """Read the JSON object in a model's answer, with or without a code fence."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ModelOutputError(f"no JSON in the answer: {text[:80]!r}")
    body = text[start:end + 1]
    try:
        data = json.loads(body, strict=False)
    except json.JSONDecodeError:
        # Quotes from papers bring in LaTeX backslashes, which JSON forbids
        try:
            data = json.loads(re.sub(r'\\(?!["\\/bfnrtu])', r"\\\\", body), strict=False)
        except json.JSONDecodeError as error:
            raise ModelOutputError(f"invalid JSON: {error}") from error
    if not isinstance(data, dict):
        raise ModelOutputError("the answer is not a JSON object")
    return data


# ============================================================================
# Items
# ============================================================================

@dataclass
class Item:
    """Something the paper says, backed by its own words."""
    type: NodeType
    name: str
    statement: str
    origin: str
    matches: List[Match]
    numbers: List[Dict[str, str]] = field(default_factory=list)
    id: str = ""
    node: Optional[GraphNode] = None

    def line(self) -> str:
        """One line for a prompt."""
        text = self.statement if len(self.statement) <= 260 else self.statement[:257] + "..."
        origin = ", prior work" if self.origin == "prior_work" else ""
        return f"{self.id} ({self.type.value}{origin}) {self.name}: {text}"


def check_item(raw: Any, index: SourceIndex) -> Tuple[Optional[Item], str]:
    """Accept an item only if the paper says it. Returns (item, reason if not)."""
    if not isinstance(raw, dict):
        return None, "not an object"
    kind = ITEM_TYPES.get(str(raw.get("type", "")).strip().lower().replace(" ", "_"))
    name = str(raw.get("name") or "").strip()
    statement = str(raw.get("statement") or "").strip()
    if kind is None or not name or not statement:
        return None, "unknown type or empty text"
    match = index.find(str(raw.get("quote") or ""))
    if match is None:
        return None, "quote not found in the paper"
    numbers = [
        {"value": str(n["value"]), "meaning": str(n.get("meaning", ""))}
        for n in raw.get("numbers") or []
        if isinstance(n, dict) and n.get("value") is not None
        and contains_number(match.text, str(n["value"]))
    ]
    origin = "prior_work" if raw.get("origin") == "prior_work" else "this_paper"
    return Item(kind, name, statement, origin, [match], numbers), ""


def similar_pairs(items: List[Item]) -> List[Tuple[Item, Item]]:
    """Pairs of statements that share many words, the most alike first."""
    common = set("the and for with that from this which than was were are not its between".split())

    def words(item: Item) -> set:
        found = re.findall(r"[^\W\d_]{3,}|\d+(?:\.\d+)?", f"{item.name} {item.statement}".lower())
        return {w[:6] for w in found if w not in common}  # 6 letters: "torque" = "torques"

    listed = [(item, words(item)) for item in items]
    scored = []
    for i, (first, a) in enumerate(listed):
        for second, b in listed[i + 1:]:
            shared = len(a & b) / max(1, min(len(a), len(b)))
            if shared >= 0.45:
                scored.append((shared, first, second))
    scored.sort(key=lambda pair: -pair[0])
    return [(first, second) for _, first, second in scored[:MAX_PAIRS]]


def merge(items: List[Item]) -> Item:
    """Fold repeated items into the first, keeping all their evidence."""
    kept = items[0]
    for other in items[1:]:
        seen = {alnum(m.text) for m in kept.matches}
        kept.matches += [m for m in other.matches if alnum(m.text) not in seen]
        values = {n["value"] for n in kept.numbers}
        kept.numbers += [n for n in other.numbers if n["value"] not in values]
        if other.origin == "this_paper":
            kept.origin = "this_paper"
    return kept


# ============================================================================
# Main Graph Builder
# ============================================================================

class GraphBuilder:
    """Builds the mind graph from a parsed paper."""

    def __init__(self, config: Dict = None):
        self.config = {**DEFAULT_CONFIG, **(config or {})}
        self.model = ModelClient(self.config)

    def build_graph(self, graph: MindGraph, verbose: bool = True) -> MindGraph:
        """
        Build the complete mind graph from paper structure.

        Args:
            graph: MindGraph with parsed structure (from ingestion)
            verbose: Print progress

        Returns:
            Updated MindGraph with the paper's argument

        Raises:
            GraphBuildError: most of the paper could not be read, or none of
                what the model returned is in the paper
        """
        say = print if verbose else (lambda *args: None)
        self.report: Dict[str, Any] = {
            "model": self.config["model_id"],
            "windows": 0, "windows_failed": 0,
            "items_proposed": 0, "items_kept": 0, "dropped": [],
            "links_proposed": 0, "links_kept": 0, "errors": [],
        }
        graph.build_report = self.report

        say("\n📖 Reading the paper...")
        items = self._read(graph, say)

        say("\n🧩 Combining repeated points...")
        items, question, main = self._combine(graph, items)
        unwanted = {
            kind for kind, flag in ((NodeType.CONCEPT, "extract_concepts"),
                                    (NodeType.METHOD, "extract_methods"),
                                    (NodeType.EXPERIMENT, "extract_experiments"))
            if not self.config[flag]
        }
        items = [i for i in items if i.type not in unwanted]

        self._add_nodes(graph, items, question, main)

        say("\n🔗 Linking the argument...")
        self._link_items(graph, items, question, main)
        if self.config["link_figures"]:
            self._link_visuals(graph, items)
        if self.config["read_figures"]:
            self._read_figures(graph, say)

        say("\n✅ Graph construction complete!")
        say(f"   Nodes: {len(graph.nodes)}")
        say(f"   Edges: {len(graph.edges)}")
        say(f"   Kept {self.report['items_kept']} of {self.report['items_proposed']} items; "
            f"the rest had no matching quote or were malformed")
        for error in self.report["errors"]:
            say(f"   ⚠️ {error}")
        return graph

    # ------------------------------------------------------------------- read

    @staticmethod
    def _windows(graph: MindGraph) -> List[str]:
        """The paper's text in pieces, each starting with its section title."""
        titles = {s.id: s.title for s in graph.sections}
        parts: List[str] = []
        if graph.metadata.abstract:
            parts.append(f"## Abstract\n{graph.metadata.abstract}")
        for chunk in graph.chunks:
            if chunk.source_type == "body":
                title = titles.get(chunk.section_id, "")
                if not SKIPPED_SECTIONS.match(title):
                    parts.append(f"## {title}\n{chunk.text}")
        captions = [f"## {c.source_type.title()}\n{c.text}" for c in graph.chunks
                    if c.source_type in ("figure", "table")]

        windows: List[str] = []
        for group in (parts, captions):
            current, heading = "", None
            for part in group:
                title, _, body = part.partition("\n")
                if current and len(current) + len(part) > WINDOW_CHARS:
                    windows.append(current)
                    current, heading = "", None
                current += ("\n\n" if current else "") + (body if title == heading else part)
                heading = title
            if current:
                windows.append(current)
        return windows

    def _read(self, graph: MindGraph, say) -> List[Item]:
        """Read every piece of the paper and keep what the paper really says."""
        sources = [c for c in graph.chunks
                   if c.source_type in ("body", "abstract", "figure", "table")]
        self.index = SourceIndex(sources)
        windows = self._windows(graph)
        if not windows:
            raise GraphBuildError("The paper has no readable text")
        self.report["windows"] = len(windows)

        items: List[Item] = []
        with ThreadPoolExecutor(WORKERS) as pool:
            answers = pool.map(
                lambda text: self._read_window(graph.metadata.title, text), windows
            )
            for number, (raw_items, error) in enumerate(answers, 1):
                if error:
                    self.report["windows_failed"] += 1
                    self.report["errors"].append(f"Part {number} of {len(windows)} not fully read: {error}")
                say(f"   Part {number}/{len(windows)}: {len(raw_items)} items")
                for raw in raw_items:
                    self.report["items_proposed"] += 1
                    item, reason = check_item(raw, self.index)
                    if item:
                        items.append(item)
                    else:
                        name = raw.get("name") if isinstance(raw, dict) else raw
                        self.report["dropped"].append({"name": str(name)[:120], "reason": reason})

        failed = self.report["windows_failed"]
        if failed * 2 > len(windows):
            raise GraphBuildError(
                f"{failed} of {len(windows)} parts of the paper could not be read. "
                f"First error: {self.report['errors'][0]}"
            )
        if not items:
            raise GraphBuildError(
                f"None of the {self.report['items_proposed']} items from "
                f"{self.config['model_id']} is backed by a quote from the paper"
            )
        return items

    def _read_window(self, title: str, text: str) -> Tuple[List[Any], str]:
        """Read one piece; a piece with an unusable answer is split and re-read."""
        try:
            answer = self.model.ask(READ_PROMPT.format(title=title, text=text), READ_SCHEMA)
            items = answer.get("items")
            if not isinstance(items, list):
                raise ModelOutputError("the answer has no list of items")
            return items, ""
        except ModelOutputError as error:
            if len(text) < 2 * MIN_WINDOW_CHARS:
                return [], str(error)
            middle = text.rfind("\n\n", 0, len(text) // 2 + 500)
            if middle < MIN_WINDOW_CHARS // 2:
                middle = len(text) // 2
            first, error_1 = self._read_window(title, text[:middle])
            second, error_2 = self._read_window(title, text[middle:])
            return first + second, error_1 or error_2
        except Exception as error:  # provider errors are reported, not hidden
            return [], f"{type(error).__name__}: {str(error)[:300]}"

    # ---------------------------------------------------------------- combine

    def _combine(self, graph: MindGraph, items: List[Item]) -> Tuple[List[Item], str, List[Item]]:
        """Merge repeats; name the research question and the main claims."""
        groups: Dict[Tuple[NodeType, str], List[Item]] = {}
        for item in items:
            groups.setdefault((item.type, alnum(item.name)), []).append(item)
        items = [merge(group) for group in groups.values()]
        for number, item in enumerate(items, 1):
            item.id = f"{item.type.value[0]}{number}"

        statements = [i for i in items if i.type in (NodeType.CLAIM, NodeType.RESULT)]
        repeated = self._merge_duplicates(statements)
        items = [i for i in items if i.id not in repeated]
        statements = [i for i in statements if i.id not in repeated]

        # Keep the list inside a small context: own claims first, then results
        statements.sort(key=lambda i: (i.origin == "prior_work", i.type != NodeType.CLAIM))
        listed, size = [], 0
        for item in statements:
            size += len(item.line()) + 1
            if size > 2 * WINDOW_CHARS and listed:
                break
            listed.append(item)
        if not listed:
            self.report["errors"].append("The paper yielded no claims or results")
            return items, "", []

        answer = self._choose_main(graph, listed)
        by_id = {i.id: i for i in listed}
        main = [by_id[name] for name in dict.fromkeys(_strings(answer.get("main_claims")))
                if name in by_id]
        question = str(answer.get("question") or "").strip()
        if not question or not main:
            self.report["errors"].append("The model named no question or no main claims")
        return items, question, main[:MAX_MAIN_CLAIMS]

    def _merge_duplicates(self, statements: List[Item]) -> set:
        """Merge statements that say the same. Returns the ids that were folded into others."""
        pairs = similar_pairs(statements)
        if not pairs:
            return set()
        listing = "\n\n".join(
            f"{n}. A: {a.name}: {a.statement}\n   B: {b.name}: {b.statement}"
            for n, (a, b) in enumerate(pairs, 1)
        )
        try:
            chosen = self.model.ask(DUPLICATES_PROMPT.format(pairs=listing), DUPLICATES_SCHEMA)
        except Exception as error:  # the graph is right without this, only longer
            self.report["errors"].append(
                f"Repeated points were not merged: {type(error).__name__}: {str(error)[:300]}"
            )
            return set()
        folded: Dict[str, Item] = {}
        numbers = chosen.get("duplicates")
        for number in numbers if isinstance(numbers, list) else []:
            if not isinstance(number, int) or not 1 <= number <= len(pairs):
                continue
            first, second = (folded.get(i.id, i) for i in pairs[number - 1])
            if first is not second:
                merge([first, second])
                folded[second.id] = first
                folded.update({k: first for k, v in folded.items() if v is second})
        return set(folded)

    def _choose_main(self, graph: MindGraph, statements: List[Item]) -> Dict[str, Any]:
        """Ask for the question and main claims; on a bad answer, offer fewer statements."""
        try:
            return self.model.ask(COMBINE_PROMPT.format(
                title=graph.metadata.title, abstract=graph.metadata.abstract[:1500],
                items="\n".join(i.line() for i in statements), limit=MAX_MAIN_CLAIMS
            ), COMBINE_SCHEMA)
        except Exception as error:
            if isinstance(error, ModelOutputError) and len(statements) > 20:
                return self._choose_main(graph, statements[:len(statements) // 2])
            raise GraphBuildError(
                f"Could not work out the paper's main claims: {type(error).__name__}: {error}"
            ) from error

    # ------------------------------------------------------------------ nodes

    def _add_nodes(self, graph: MindGraph, items: List[Item], question: str, main: List[Item]):
        """Create the nodes, tied to their sections and to the question."""
        self.report["items_kept"] = len(items)
        question_node = None
        if question:
            question_node = create_node(NodeType.QUESTION, "Research question", question)
            graph.add_node(question_node)
            graph.add_edge(create_edge(
                EdgeType.PART_OF, question_node.id, graph.paper_id,
                reason="The question this paper sets out to answer"
            ))

        for item in items:
            first = item.matches[0]
            node = create_node(
                item.type, item.name, item.statement,
                source_chunks=list(dict.fromkeys(c for m in item.matches for c in m.chunk_ids)),
                origin_pages=sorted({m.page for m in item.matches}),
                confidence=first.similarity,
            )
            node.properties.update(
                quote=first.text,
                evidence=[{"quote": m.text, "page": m.page, "section_id": m.section_id}
                          for m in item.matches],
                numbers=item.numbers,
                origin=item.origin,
            )
            if item in main:
                node.properties["main_claim"] = main.index(item) + 1
            if item.type == NodeType.CONCEPT:
                node.properties["importance"] = \
                    "background" if item.origin == "prior_work" else "core"
            if item.type == NodeType.METHOD:
                node.properties["category"] = \
                    "baseline" if item.origin == "prior_work" else "proposed"
            item.node = node
            graph.add_node(node)

            states = item.type in (NodeType.CLAIM, NodeType.RESULT, NodeType.LIMITATION,
                                   NodeType.FUTURE_WORK)
            for section_id in dict.fromkeys(m.section_id for m in item.matches):
                if section_id in graph.nodes:
                    graph.add_edge(create_edge(
                        EdgeType.STATES if states else EdgeType.DEFINES, section_id, node.id,
                        reason=f"Quoted from {graph.nodes[section_id].title}",
                        source_chunks=first.chunk_ids
                    ))
            if question_node and item in main:
                graph.add_edge(create_edge(
                    EdgeType.ANSWERS, node.id, question_node.id,
                    reason="Part of the paper's answer"
                ))
            if item.type == NodeType.METHOD and item.origin == "this_paper":
                graph.add_edge(create_edge(
                    EdgeType.PROPOSES, graph.paper_id, node.id, reason="Used or proposed by the paper"
                ))

    # ------------------------------------------------------------------ links

    def _link_items(self, graph: MindGraph, items: List[Item], question: str, main: List[Item]):
        """Ask the model how the items support, cause and limit each other."""
        others = [i for i in items if i not in main]
        # Items of nearby text belong together, so batches follow the paper
        others.sort(key=lambda i: i.matches[0].start)
        batches = [others[i:i + LINK_BATCH] for i in range(0, len(others), LINK_BATCH)] or [[]]
        by_id = {i.id: i for i in items}

        def ask(batch: List[Item]) -> Tuple[List[Any], str]:
            if len(batch) + len(main) < 2:
                return [], ""
            limit = len(batch) + 2 * len(main)
            try:
                links = self.model.ask(LINK_PROMPT.format(
                    title=graph.metadata.title, question=question or "not stated",
                    main="\n".join(i.line() for i in main) or "none",
                    items="\n".join(i.line() for i in batch) or "none",
                    limit=limit
                ), link_schema(limit)).get("links")
                return (links, "") if isinstance(links, list) else ([], "no list of links")
            except Exception as error:
                if isinstance(error, ModelOutputError) and len(batch) > 5:
                    half = len(batch) // 2
                    first, second = ask(batch[:half]), ask(batch[half:])
                    return first[0] + second[0], first[1] or second[1]
                return [], f"{type(error).__name__}: {str(error)[:300]}"

        with ThreadPoolExecutor(WORKERS) as pool:
            answers = list(pool.map(ask, batches))

        seen = set()
        for links, error in answers:
            if error:
                self.report["errors"].append(f"Some items could not be linked: {error}")
            for link in links:
                self.report["links_proposed"] += 1
                if not isinstance(link, dict):
                    continue
                source, target = by_id.get(str(link.get("from"))), by_id.get(str(link.get("to")))
                rule = LINK_RULES.get(str(link.get("relation", "")).strip().lower())
                if not source or not target or source is target or not rule:
                    continue
                edge_type, sources, targets = rule
                if edge_type in (EdgeType.USES_METHOD, EdgeType.EVALUATES_ON) and \
                        source.type in targets and target.type not in targets:
                    source, target = target, source  # the types settle the direction
                key = (source.id, target.id)
                if source.type not in sources or target.type not in targets or \
                        key in seen or key[::-1] in seen:  # one link per pair
                    continue
                seen.add(key)
                self.report["links_kept"] += 1
                graph.add_edge(create_edge(
                    edge_type, source.node.id, target.node.id,
                    reason=str(link.get("why") or "")[:300],
                    source_chunks=source.matches[0].chunk_ids
                ))

        # The web page lists an experiment's results on the experiment itself
        for item in items:
            if item.type == NodeType.EXPERIMENT:
                neighbours = dict.fromkeys(
                    edge.target_id if edge.source_id == item.node.id else edge.source_id
                    for edge in graph.edges.values()
                    if item.node.id in (edge.source_id, edge.target_id)
                )
                results = [graph.nodes[n] for n in neighbours
                           if graph.nodes[n].type == NodeType.RESULT]
                item.node.properties["key_results"] = [r.description for r in results]

    def _read_figures(self, graph: MindGraph, say):
        """Add a note on what each figure shows, marked as read from the picture."""
        figures = [f for f in graph.figures if f.image_path]
        self.report["figures_read"] = 0
        if not figures:
            return
        say("\n🖼️ Looking at the figures...")
        try:
            able = sees_images(self.model)
        except Exception as error:
            self.report["errors"].append(f"Figures not read, the image test failed: {error}")
            return
        if not able:
            self.report["errors"].append(
                f"Figures not read: {self.config['model_id']} does not see images"
            )
            return

        def look(figure):
            try:
                path = os.path.join(self.config["cache_dir"], figure.image_path)
                with open(path, "rb") as file:
                    image = file.read()
                note = clean_note(self.model.ask(FIGURE_PROMPT, FIGURE_SCHEMA, image))
                return note, "" if note else "the model described nothing"
            except Exception as error:
                return None, str(error)

        with ThreadPoolExecutor(WORKERS) as pool:
            for figure, (note, error) in zip(figures, pool.map(look, figures)):
                if note is None:
                    self.report["errors"].append(f"{figure.label} not read: {error}")
                    continue
                note["source"] = "read from the figure, approximate"
                note["model"] = self.config["model_id"]
                graph.nodes[figure.id].properties["figure_note"] = note
                self.report["figures_read"] += 1
        say(f"   Read {self.report['figures_read']} of {len(figures)} figures")

    def _link_visuals(self, graph: MindGraph, items: List[Item]):
        """Connect items to the figures, tables and equations their text names."""
        kinds = (
            ("figure", EdgeType.ILLUSTRATED_BY, r"\bFig(?:ure|s|\.)*",
             {f.label.split()[-1]: f.id for f in graph.figures}),
            ("table", EdgeType.SUMMARIZED_BY, r"\bTables?",
             {t.label.split()[-1]: t.id for t in graph.tables}),
            ("equation", EdgeType.DERIVED_BY, r"\bEq(?:uation|s|n|\.)*",
             {e.equation_number: e.id for e in graph.equations}),
        )
        chunks = {c.id: c for c in graph.chunks}
        for item in items:
            linked = set()
            for match in item.matches:
                # The quoted sentence, and the end of the one that leads into it
                text = self.index.around(match, before=120, after=160)
                chunk = chunks[match.chunk_ids[0]]
                for kind, edge_type, name, targets in kinds:
                    numbers = []
                    if chunk.source_type == kind:  # quoted from the caption or cells
                        numbers.append(chunk.text.split(":", 1)[0].split()[-1])
                    for found in re.finditer(
                        rf"{name}\s*~?\(?((?:[A-Z]\.?)?\d+(?:\.\d+)?)"
                        rf"(?:[a-z]?\)?\s*(?:,|and|&|–|-)\s*\(?((?:[A-Z]\.?)?\d+)\)?)?", text
                    ):
                        numbers += [n for n in found.groups() if n]
                    for number in numbers:
                        target = targets.get(number)
                        if target and target not in linked:
                            linked.add(target)
                            graph.add_edge(create_edge(
                                edge_type, item.node.id, target,
                                reason=f"The passage refers to {kind} {number}",
                                source_chunks=match.chunk_ids
                            ))


def _strings(value: Any) -> List[str]:
    return [str(v) for v in value] if isinstance(value, list) else []


# ============================================================================
# Convenience Functions
# ============================================================================

def build_mind_graph(graph: MindGraph, config: Dict = None) -> MindGraph:
    """Build mind graph from paper structure."""
    builder = GraphBuilder(config)
    return builder.build_graph(graph)
