"""
Paper Mind Graph - Ingestion & Parsing Layer
=============================================
Handles PDF parsing, structure extraction, and chunking.
"""

import os
import re
import hashlib
from collections import Counter
from difflib import SequenceMatcher
import requests
from typing import List, Dict, Any, Optional, Tuple
from dataclasses import dataclass, field, replace

from .schema import (
    PaperMetadata, Section, Figure, Table, Equation, Chunk,
    SourceLocation, MindGraph, generate_id
)
from .evidence import alnum


# ============================================================================
# PDF Download
# ============================================================================

def download_pdf(url: str, cache_dir: str = "./paper_cache") -> str:
    """
    Download a PDF from URL (handles arXiv, direct links).
    
    Args:
        url: URL to the PDF
        cache_dir: Directory to cache downloads
        
    Returns:
        Local path to the PDF
    """
    os.makedirs(cache_dir, exist_ok=True)
    
    # Generate filename from URL hash
    url_hash = hashlib.md5(url.encode()).hexdigest()[:12]
    save_path = os.path.join(cache_dir, f"paper_{url_hash}.pdf")
    
    # Check cache
    if os.path.exists(save_path):
        return save_path
    
    # Handle arXiv URLs
    if "arxiv.org" in url:
        if "/abs/" in url:
            url = url.replace("/abs/", "/pdf/")
        if not url.endswith(".pdf"):
            url += ".pdf"
    
    # Download
    headers = {"User-Agent": "Mozilla/5.0 (compatible; PaperMindGraph/1.0)"}
    response = requests.get(url, headers=headers, stream=True, timeout=60)
    response.raise_for_status()
    
    # Write to a temporary name first, so a broken download is never cached
    part_path = f"{save_path}.{os.getpid()}.part"
    with open(part_path, 'wb') as f:
        for chunk in response.iter_content(chunk_size=8192):
            f.write(chunk)
    with open(part_path, 'rb') as f:
        is_pdf = b"%PDF" in f.read(1024)
    if not is_pdf:
        os.remove(part_path)
        raise ValueError(f"{url} did not return a PDF")
    os.replace(part_path, save_path)
    
    return save_path


# ============================================================================
# PDF Parsing
# ============================================================================

CAPTION = re.compile(
    r"^(Fig(?:ure|\.)?|Table)\s*((?:[A-Z]{1,2}\.?)?\d+|[IVXL]+)\s*([.:|—–]|$)?", re.IGNORECASE
)
NUMBERED = re.compile(
    r"^(?:(?:Appendix|Section)\s+)?((?:\d{1,2}|[A-Z]|[IVX]+)(?:\.\d{1,2})*)[.:)]?\s+(?=\S)"
)
KNOWN_HEADING = re.compile(
    r"^(abstract|introduction|background|related works?|methods?|materials and methods|"
    r"results?( and discussion)?|experiments?|discussion|conclusions?|limitations|"
    r"references|bibliography|acknowledge?ments?|appendix|appendices|"
    r"supplementary (materials?|information)|data availability)\s*[.:]?$",
    re.IGNORECASE,
)
STOP_ABSTRACT = re.compile(r"^(key ?words|index terms|ccs concepts)\b", re.IGNORECASE)
MATH_FONT = re.compile(r"CM(MI|SY|EX|R|BX)|MSBM|Math|Symbol|MI\d|txsy|rtxmi", re.IGNORECASE)
BOLD_FONT = re.compile(r"bold|medi|cmbx|black|heavy|demi|-bd|\.b$|-b$", re.IGNORECASE)


@dataclass
class Row:
    """One visual line of text."""
    page: int
    block: int
    bbox: tuple
    text: str
    size: float
    font: str
    bold: bool
    math: bool
    first_bold: bool
    tabular: bool = False  # has gaps like those between table cells

    @property
    def style(self) -> Tuple[float, str]:
        return (self.size, self.font)


@dataclass
class Piece:
    """Consecutive rows that belong together: a paragraph, heading, caption…"""
    kind: str  # "text", "heading", "caption", "graphic", "table"
    rows: List[Row] = field(default_factory=list)
    level: int = 1

    @property
    def page(self) -> int:
        return self.rows[0].page

    @property
    def bbox(self) -> tuple:
        boxes = [r.bbox for r in self.rows]
        return (min(b[0] for b in boxes), min(b[1] for b in boxes),
                max(b[2] for b in boxes), max(b[3] for b in boxes))

    @property
    def text(self) -> str:
        text = ""
        for row in self.rows:
            if text.endswith("-") and row.text[:1].islower():
                text = text[:-1] + row.text
            else:
                text += (" " if text else "") + row.text
        return re.sub(r"\s+", " ", text).strip()

    def is_prose(self) -> bool:
        if sum(r.tabular for r in self.rows) * 2 >= len(self.rows):
            return False
        words = [w for w in self.text.split() if re.fullmatch(r"\W*[^\W\d_]{2,}\W*", w)]
        return len(words) >= 10 and len(words) / len(self.rows) >= 4


FIGURE_DPI = 200  # sharp enough to read tick labels
LABEL_GAP = 10    # points between a picture and its axis labels


class PDFParser:
    """
    Parse PDFs to extract structure, text, figures, tables, equations.

    Works from the layout (PyMuPDF): the PDF outline and heading fonts give the
    sections, captions are told apart from mentions such as "Figure 2 shows",
    and text inside figures and tables stays out of the running text.
    """
    
    def __init__(self, pdf_path: str):
        self.pdf_path = pdf_path
        self.doc = None
        self._pieces: Optional[List[Piece]] = None
        
    def __enter__(self):
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz
        self._fitz = fitz
        self.doc = fitz.open(self.pdf_path)
        if not self.doc.is_pdf:
            self.doc.close()
            raise ValueError(f"{self.pdf_path} is not a PDF")
        return self
    
    def __exit__(self, *args):
        if self.doc:
            self.doc.close()
    
    # ------------------------------------------------------------------ layout
    
    def _read_rows(self) -> List[Row]:
        """Read every horizontal line, joining fragments on the same baseline."""
        flags = self._fitz.TEXTFLAGS_TEXT & ~self._fitz.TEXT_PRESERVE_LIGATURES
        rows: List[Row] = []
        self._page_heights = []
        for number, page in enumerate(self.doc, 1):
            self._page_heights.append(page.rect.height)
            for b, block in enumerate(page.get_text("dict", flags=flags)["blocks"]):
                current = fragment = None
                for line in block.get("lines", []):
                    spans = [s for s in line["spans"] if s["text"].strip()]
                    if not spans or line["dir"][0] < 0.95:  # skip rotated text
                        continue
                    text = self._line_text(line["spans"])
                    main = max(spans, key=lambda s: len(s["text"]))
                    letters = [s for s in spans if re.search(r"[^\W\d_]", s["text"])]
                    size = main["size"]
                    if text.isupper() and letters:  # small capitals: use the big letters
                        size = max(s["size"] for s in letters)
                    row = Row(
                        page=number, block=b, bbox=tuple(line["bbox"]), text=text,
                        size=round(size, 1), font=main["font"],
                        bold=self._is_bold(main),
                        math=any(MATH_FONT.search(s["font"]) for s in spans),
                        first_bold=self._is_bold(spans[0]),
                    )
                    if current and self._same_line(fragment, row):
                        gap = row.bbox[0] - fragment.bbox[2]
                        label = re.fullmatch(r"[\dA-Z.]{1,8}", current.text)  # "3.1  Title"
                        current.tabular = current.tabular or (gap > 8 and not label)
                        if len(row.text) > len(current.text):
                            current.size, current.font, current.bold = row.size, row.font, row.bold
                        current.text += " " + row.text
                        current.math = current.math or row.math
                        a, c = current.bbox, row.bbox
                        current.bbox = (min(a[0], c[0]), min(a[1], c[1]),
                                        max(a[2], c[2]), max(a[3], c[3]))
                    else:
                        rows.append(row)
                        current = row
                    fragment = replace(row)
        return self._drop_running_heads(rows)
    
    def _powers_of_ten(self, page) -> List[Tuple[tuple, str]]:
        """Position and digits of every exponent of 10 on the page."""
        return [
            (after["bbox"], after["text"].strip())
            for block in page.get_text("dict")["blocks"] for line in block.get("lines", [])
            for before, after in zip(line["spans"], line["spans"][1:])
            if self._line_text([before, after]).count("^") > (before["text"] + after["text"]).count("^")
        ]

    @staticmethod
    def _line_text(spans: List[Dict]) -> str:
        """The line's text, with powers of ten written 10^19 rather than 1019."""
        text, raised = "", False
        for span in spans:
            superscript = bool(span["flags"] & 1)
            if superscript and not raised and re.search(r"(?<![\d.])10\s*$", text) \
                    and re.match(r"\s*[-−–]?\s*\d|\s*[-−–]\s*$", span["text"]):
                text = text.rstrip() + "^"
            text += span["text"]
            raised = superscript
        return text.strip()

    @staticmethod
    def _is_bold(span: Dict) -> bool:
        return bool(span["flags"] & 16) or bool(BOLD_FONT.search(span["font"]))
    
    @staticmethod
    def _same_line(a: Row, b: Row) -> bool:
        middle = (b.bbox[1] + b.bbox[3]) / 2
        return a.bbox[1] <= middle <= a.bbox[3] and -3 <= b.bbox[0] - a.bbox[2] < 40
    
    def _drop_running_heads(self, rows: List[Row]) -> List[Row]:
        """Remove page numbers and the lines repeated at page tops and bottoms."""
        def margin(row: Row) -> bool:
            height = self._page_heights[row.page - 1]
            return row.bbox[3] < height * 0.09 or row.bbox[1] > height * 0.92
        
        def key(row: Row) -> str:
            return re.sub(r"\d+", "", row.text).strip().lower()
        
        pages: Dict[str, set] = {}
        for row in rows:
            if margin(row):
                pages.setdefault(key(row), set()).add(row.page)
        return [
            r for r in rows
            if not (margin(r) and (not key(r) or len(pages[key(r)]) >= 3))
        ]
    
    def _layout(self) -> List[Piece]:
        """Split the paper into headings, captions, paragraphs and graphics."""
        if self._pieces is not None:
            return self._pieces
        self._rows = self._read_rows()
        if not self._rows:
            raise ValueError(
                f"No text found in {self.pdf_path}: it is probably a scan and needs OCR first"
            )
        sizes = Counter()
        for row in self._rows:
            sizes[row.style] += len(row.text)
        # Monospaced prompts and code can outweigh the prose in an appendix
        prose = {s: n for s, n in sizes.items() if not re.search(r"mono|courier|tt\d", s[1], re.I)}
        self._body = max(prose or sizes, key=lambda s: sizes[s])
        
        headings = self._outline_headings() or self._styled_headings()
        self._add_back_matter(headings)
        
        pieces: List[Piece] = []
        i = 0
        while i < len(self._rows):
            row = self._rows[i]
            if i in headings:
                level, count = headings[i]
                pieces.append(Piece("heading", self._rows[i:i + count], level))
                i += count
                continue
            previous = self._rows[i - 1] if i else None
            new_block = not previous or (previous.page, previous.block) != (row.page, row.block)
            if self._starts_caption(row, new_block):
                pieces.append(Piece("caption", [row]))
            elif new_block or pieces[-1].kind == "heading":
                pieces.append(Piece("text", [row]))
            else:
                pieces[-1].rows.append(row)
            i += 1
        
        self._pieces = pieces
        self._captions = self._claim_captions(pieces)
        return pieces
    
    # ---------------------------------------------------------------- headings
    
    def _outline_headings(self) -> Dict[int, Tuple[int, int]]:
        """Headings from the PDF's own outline: {row index: (level, row count)}."""
        outline = [(lv, t.strip(), p) for lv, t, p in self.doc.get_toc() if t.strip() and p > 0]
        if len(outline) < 3:
            return {}
        found: Dict[int, Tuple[int, int]] = {}
        start = 0
        for level, title, page in outline:
            wanted = {alnum(title), alnum(NUMBERED.sub("", title))} - {""}
            candidates = []
            for i in range(start, len(self._rows)):
                row = self._rows[i]
                if row.page < page:
                    continue
                if row.page > page + 1:
                    break
                if row.style == self._body and not NUMBERED.match(row.text):
                    continue
                count = self._matches_title(i, wanted)
                if count:
                    candidates.append((bool(NUMBERED.match(row.text)), row.size, -i, count))
            if candidates:  # the title may also appear inside a diagram
                _, _, position, count = max(candidates)
                found[-position] = (level, count)
                start = -position + count
        # An outline we cannot find on the pages is no use
        return found if len(found) >= max(3, len(outline) // 2) else {}
    
    def _matches_title(self, i: int, wanted: set) -> int:
        """How many rows from i spell out the title (0 = they do not)."""
        text = ""
        for count, row in enumerate(self._rows[i:i + 4], 1):
            text = f"{text} {row.text}".strip()
            for candidate in {alnum(text), alnum(NUMBERED.sub("", text))} - {""}:
                for title in wanted:
                    if candidate == title:
                        return count
                    if abs(len(candidate) - len(title)) <= 3 and len(title) > 10 and \
                            SequenceMatcher(None, candidate, title).ratio() > 0.9:
                        return count
            if not any(t.startswith(alnum(NUMBERED.sub("", text))[:12]) or
                       t.startswith(alnum(text)[:12]) for t in wanted):
                return 0
        return 0
    
    def _styled_headings(self) -> Dict[int, Tuple[int, int]]:
        """Headings from fonts and numbering, for PDFs without an outline."""
        def stands_out(row: Row) -> bool:
            slanted = re.search(r"ital|obli|slant", row.font, re.IGNORECASE)
            return row.style != self._body and (
                row.bold or row.size > self._body[0] + 0.5 or bool(slanted and NUMBERED.match(row.text))
            ) and not row.tabular and row.size >= self._body[0] - (0.6 if slanted else 0.3)
        
        known_styles = {
            r.style for r in self._rows
            if stands_out(r) and KNOWN_HEADING.match(NUMBERED.sub("", r.text))
        }
        found: Dict[int, Tuple[int, int]] = {}
        top = 0
        largest = max((r.size for r in self._rows if r.page == 1), default=0)
        for i, row in enumerate(self._rows):
            if row.page == 1 and row.size == largest and not found:
                continue  # the paper's title
            if not stands_out(row) or len(row.text) > 110 or not re.search(r"[^\W\d_]{3}", row.text):
                continue
            match = NUMBERED.match(row.text)
            level = 0
            if match:
                parts = match.group(1).split(".")
                if parts[0].isdigit():
                    # Real section numbers run in order; axis labels do not
                    if len(parts) == 1 and int(parts[0]) == top + 1:
                        top, level = top + 1, 1
                    elif len(parts) > 1 and int(parts[0]) == top:
                        level = len(parts)
                elif row.style in known_styles:
                    level = len(parts)
            elif row.style in known_styles or KNOWN_HEADING.match(row.text):
                level = 1
            if level:
                count = 1
                while i + count < len(self._rows) and count < 3:
                    after = self._rows[i + count]
                    above = self._rows[i + count - 1]
                    if after.style != row.style or after.page != row.page or \
                            NUMBERED.match(after.text) or KNOWN_HEADING.match(after.text) or \
                            not 0 <= after.bbox[1] - above.bbox[1] < 2 * row.size:
                        break
                    count += 1
                found[i] = (level, count)
        # Rows already taken by a heading above them are not headings themselves
        names = {i: alnum(self._rows[i].text) for i in found}
        numbered = sum(bool(NUMBERED.match(self._rows[i].text)) for i in found) >= 3
        headings: Dict[int, Tuple[int, int]] = {}
        free = 0
        for i in sorted(found):
            text = self._rows[i].text
            if numbered and not NUMBERED.match(text) and not KNOWN_HEADING.match(text):
                continue  # bold text in tables and paragraphs
            entry = re.sub(r"[\s.]*\d{1,3}$", "", text)
            if entry != text and any(j > i and names[j] == alnum(entry) for j in found):
                continue  # a line of the table of contents
            if i >= free:
                headings[i] = found[i]
                free = i + found[i][1]
        return headings
    
    def _add_back_matter(self, headings: Dict[int, Tuple[int, int]]):
        """Outlines usually leave out the abstract, references and thanks."""
        for i, row in enumerate(self._rows):
            if i not in headings and row.style != self._body and \
                    (row.bold or row.size > self._body[0]) and re.match(
                        r"^(abstract|references|bibliography|acknowledge?ments?)\s*\.?$",
                        row.text, re.IGNORECASE):
                headings[i] = (1, 1)
    
    # ----------------------------------------------------- captions, graphics
    
    @staticmethod
    def _starts_caption(row: Row, new_block: bool) -> bool:
        match = CAPTION.match(row.text)
        if not match:
            return False
        # "Figure 2 shows…" is a mention; "Figure 2: …" opening a block is a caption
        return row.first_bold or (new_block and match.group(3) is not None)
    
    def _claim_captions(self, pieces: List[Piece]) -> Dict[Tuple[str, str], Piece]:
        """One caption per figure/table; mark the text that belongs to each."""
        captions: Dict[Tuple[str, str], Piece] = {}
        for piece in pieces:
            if piece.kind != "caption":
                continue
            match = CAPTION.match(piece.rows[0].text)
            kind = "table" if match.group(1).lower().startswith("t") else "figure"
            key = (kind, match.group(2).upper())
            if key in captions:
                piece.kind = "text"
            else:
                captions[key] = piece
        
        self._regions: Dict[Tuple[str, str], List[Piece]] = {}
        # Figures first, so that no table takes the axis labels of a figure
        for key, caption in sorted(captions.items(), key=lambda item: item[0][0]):
            if key[0] == "figure":
                region = self._neighbours(caption, pieces, above=True)
            else:
                region = []
                for kinds in (("text",), ("text", "graphic")):
                    sides = [
                        self._neighbours(caption, pieces, above, kinds) for above in (False, True)
                    ]
                    # A table sits right against its caption, on one side of it
                    region = min(
                        (side for side in sides if side),
                        key=lambda side: self._gap(caption, side[0]), default=[]
                    )
                    if region:
                        if "graphic" in kinds:  # a figure had claimed the table's rows
                            region = self._up_to_gap(region)
                        break
            for piece in region:
                piece.kind = "graphic" if key[0] == "figure" else "table"
            self._regions[key] = region
        return captions
    
    @staticmethod
    def _gap(a: Piece, b: Piece) -> float:
        return max(a.bbox[1] - b.bbox[3], b.bbox[1] - a.bbox[3], 0)
    
    def _up_to_gap(self, region: List[Piece], widest: float = 15) -> List[Piece]:
        """The pieces before the first wide vertical gap, where the next figure starts."""
        for i in range(1, len(region)):
            if min(self._gap(before, region[i]) for before in region[:i]) > widest:
                return region[:i]
        return region
    
    def _neighbours(self, caption: Piece, pieces: List[Piece], above: bool,
                    kinds: tuple = ("text",)) -> List[Piece]:
        """Non-prose text next to a caption, up to the next paragraph."""
        x0, y0, x1, y1 = caption.bbox
        beside = []
        for piece in pieces:
            if piece.page != caption.page or piece is caption:
                continue
            a0, b0, a1, b1 = piece.bbox
            if min(x1, a1) - max(x0, a0) <= 0 and not (x0 - 60 < (a0 + a1) / 2 < x1 + 60):
                continue
            middle = (b0 + b1) / 2
            if (middle < y0) if above else (middle > y1):
                beside.append(piece)
        beside.sort(key=lambda p: -p.bbox[3] if above else p.bbox[1])
        region: List[Piece] = []
        for piece in beside:
            if piece.kind not in kinds or piece.is_prose() or self._equation_number(piece.rows[-1]):
                break
            region.append(piece)
        return region
    
    # -------------------------------------------------------------- extraction
    
    def extract_metadata(self) -> PaperMetadata:
        """Extract paper metadata."""
        pieces = self._layout()
        metadata = PaperMetadata(num_pages=len(self.doc))
        first_pages = "\n".join(self.doc[i].get_text() for i in range(min(2, len(self.doc))))
        
        # The PDF's own title, if the paper really shows it; else the largest text
        pdf_meta = self.doc.metadata or {}
        title = (pdf_meta.get("title") or "").strip()
        if len(title) > 8 and alnum(title) in alnum(first_pages):
            metadata.title = title
        else:
            upper = [r for r in self._rows if r.page == 1 and
                     r.bbox[1] < self._page_heights[0] / 2 and len(r.text) > 3]
            if upper:
                largest = max(r.size for r in upper)
                start = next(i for i, r in enumerate(upper) if r.size == largest)
                lines = []
                for row in upper[start:start + 5]:
                    if abs(row.size - largest) > 0.6:
                        break
                    lines.append(row.text)
                metadata.title = re.sub(r"\s+", " ", " ".join(lines))
        if pdf_meta.get("author"):
            metadata.authors = [
                a.strip() for a in re.split(r"[;,]", pdf_meta["author"]) if a.strip()
            ]
        
        self._abstract = self._find_abstract(pieces)
        metadata.abstract = " ".join(p.text for p in self._abstract)
        metadata.abstract = re.sub(r"^abstract\s*[.:—–-]*\s*", "", metadata.abstract, flags=re.I)
        
        arxiv = re.search(r"arXiv:(\d{4}\.\d{4,5})", first_pages)
        if arxiv:
            metadata.arxiv_id = arxiv.group(1)
        return metadata
    
    def _find_abstract(self, pieces: List[Piece]) -> List[Piece]:
        """The pieces of the abstract, without footnotes and affiliations."""
        start = next((
            i for i, p in enumerate(pieces)
            if p.page <= 2 and re.match(r"^abstract\b", p.text, re.IGNORECASE)
        ), None)
        if start is None:
            # Some layouts print the abstract without the word: the short prose
            # on page 1 that comes before the first heading
            first = next((i for i, p in enumerate(pieces) if p.kind == "heading"), 0)
            body = [p for p in pieces[:first] if p.kind == "text" and p.is_prose()]
            size = sum(len(p.text) for p in body)
            return body if 400 < size < 3000 and body[-1].page == 1 else []
        body = []
        for piece in pieces[start + (pieces[start].kind == "heading"):]:
            if piece.kind == "heading" or STOP_ABSTRACT.match(piece.text) or \
                    piece.page > pieces[start].page + 1:
                break
            if piece.kind == "text":
                body.append(piece)
        if not body:
            return []
        size = max(body, key=lambda p: len(p.text)).rows[0].size
        return [p for p in body if abs(p.rows[0].size - size) < 0.4 and
                (p.is_prose() or len(p.text) > 60)]
    
    def extract_sections(self) -> List[Section]:
        """Extract sections and their hierarchy."""
        pieces = self._layout()
        if not hasattr(self, "_abstract"):
            self._abstract = self._find_abstract(pieces)
        abstract = {id(p) for p in self._abstract}
        
        sections: List[Section] = []
        used = set()
        opening: List[Piece] = []
        groups: List[Tuple[Piece, List[Piece]]] = []
        for piece in pieces:
            if piece.kind == "heading":
                groups.append((piece, []))
            elif piece.kind == "text" and id(piece) not in abstract:
                (groups[-1][1] if groups else opening).append(piece)
        
        # Some journals print the introduction without a heading
        opening = [p for p in opening if p.is_prose()]
        if sum(len(p.text) for p in opening) > 1500:
            sections.append(self._section("sec_opening", "Opening text", 1, None, opening))
        
        parents: List[Section] = []
        for heading, body in groups:
            title = heading.text
            if re.match(r"^abstract\W*$", title, re.IGNORECASE):
                continue
            number = NUMBERED.match(title)
            label = number.group(1).replace(".", "_") if number else \
                re.sub(r"\W+", "_", title.lower()).strip("_")[:40]
            section_id, n = f"sec_{label}", 2
            while section_id in used:
                section_id, n = f"sec_{label}_{n}", n + 1
            used.add(section_id)
            
            section = self._section(section_id, title, heading.level, heading, body)
            while parents and parents[-1].level >= section.level:
                parents.pop()
            if parents:
                section.parent_id = parents[-1].id
                parents[-1].children_ids.append(section_id)
            parents.append(section)
            sections.append(section)
        return sections
    
    @staticmethod
    def _section(section_id: str, title: str, level: int,
                 heading: Optional[Piece], body: List[Piece]) -> Section:
        """Join paragraphs, remembering which page each part came from."""
        text, locations = "", []
        for piece in body:
            part = piece.text
            if not part:
                continue
            if text:
                # A paragraph cut by a page or column break goes on
                continues = part[:1].islower() and not re.search(r"[.!?:]$", text)
                if continues and text.endswith("-"):
                    text = text[:-1]
                else:
                    text += " " if continues else "\n\n"
            start = len(text)
            text += part
            locations.append(SourceLocation(
                page=piece.page, bbox=piece.bbox, char_start=start, char_end=len(text)
            ))
        pages = [loc.page for loc in locations]
        if heading:
            pages.append(heading.page)
        return Section(
            id=section_id, title=title, level=level, text=text,
            page_span=(min(pages), max(pages)), source_locations=locations
        )
    
    def _mentions(self, kind: str, number: str) -> str:
        """The sentences of the paper that talk about this figure or table."""
        name = r"Fig(?:ure|s|\.)*" if kind == "figure" else r"Tables?"
        pattern = re.compile(rf"\b{name}\s*~?{re.escape(number)}(?![\d.]*\d)", re.IGNORECASE)
        found = []
        for piece in self._pieces:
            if piece.kind == "text":
                for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z(])", piece.text):
                    if pattern.search(sentence):
                        found.append(sentence)
        return " ".join(found)[:1500]
    
    def _caption_text(self, piece: Piece) -> str:
        return CAPTION.sub("", piece.text, count=1).strip(" .:|")
    
    def extract_figures(self, image_dir: Optional[str] = None) -> List[Figure]:
        """Extract figures and their captions; save their pictures in image_dir."""
        self._layout()
        areas = self._figure_areas()
        figures = []
        for (kind, number), piece in self._captions.items():
            if kind != "figure":
                continue
            area = areas.get((kind, number))
            figure = Figure(
                id=f"fig_{number.replace('.', '_')}",
                label=f"Figure {number}",
                caption=self._caption_text(piece),
                page=piece.page,
                bbox=tuple(area) if area else piece.bbox,
                nearby_text=self._mentions(kind, number)
            )
            if area and image_dir:
                os.makedirs(image_dir, exist_ok=True)
                figure.image_path = os.path.join(image_dir, f"{figure.id}.png")
                self.doc[piece.page - 1].get_pixmap(clip=area, dpi=FIGURE_DPI).save(figure.image_path)
            figures.append(figure)
        return figures
    
    def _figure_areas(self) -> Dict[Tuple[str, str], Any]:
        """Where each figure's picture is on its page. Figures without one are left out."""
        found = {}
        by_page: Dict[int, Dict[Tuple[str, str], Piece]] = {}
        for key, caption in self._captions.items():
            if key[0] == "figure":
                by_page.setdefault(caption.page, {})[key] = caption
        for number, captions in by_page.items():
            page = self.doc[number - 1]
            graphics = self._graphics(page)
            images = [self._fitz.Rect(i["bbox"]) & page.rect for i in page.get_image_info()]
            pieces = [p for p in self._pieces if p.page == number]
            areas: Dict[Tuple[str, str], Any] = {}
            for above in (True, False):  # the picture is normally above its caption
                missing = {k: c for k, c in captions.items() if k not in areas}
                spaces = {k: self._free_space(page, c, pieces, graphics, above)
                          for k, c in missing.items()}
                claimed: Dict[Tuple[str, str], List[Any]] = {}
                for box in graphics:
                    def distance(key):
                        x0, y0, x1, y1 = missing[key].bbox
                        aside = max(x0 - box.x1, box.x0 - x1, 0)
                        return aside > 0, max(y0 - box.y1, box.y0 - y1, 0)
                    # Shapes can run on invisibly past the frame of their plot, so only
                    # the part of a box inside the free space counts
                    taken = list(areas.values())
                    for key in sorted(spaces, key=distance):
                        part = box & spaces[key]
                        if part.is_empty:
                            continue
                        if box in images and part.get_area() > 0.9 * box.get_area():
                            part = box  # an image has exact edges; text only brushes it
                        elif min(part.width, part.height) <= 8:
                            continue  # the edge of something else, like a table's last rule
                        if any(part.intersects(t) for t in taken):
                            continue
                        claimed.setdefault(key, []).append(part)
                        taken.append(part)
                for key, boxes in claimed.items():
                    area = self._fitz.Rect(boxes[0])
                    for box in boxes[1:]:
                        area |= box
                    if area.width < 30 or area.height < 20:  # a rule, not a picture
                        continue
                    areas[key] = self._with_labels(page, area, spaces[key], pieces)
            found.update(areas)
        return found
    
    def _graphics(self, page) -> List[Any]:
        """Boxes of the images and drawings on a page."""
        images = [self._fitz.Rect(i["bbox"]) for i in page.get_image_info()]
        boxes = images + list(page.cluster_drawings(x_tolerance=6, y_tolerance=6))
        boxes = [b & page.rect for b in boxes]
        return [b for b in boxes if not b.is_empty and max(b.width, b.height) > 8
                and b.get_area() < 0.85 * page.rect.get_area()]
    
    def _free_space(self, page, caption: Piece, pieces: List[Piece], graphics: List[Any],
                    above: bool):
        """The part of the page next to a caption that no other text takes up."""
        x0, y0, x1, y1 = caption.bbox
        space = self._fitz.Rect(page.rect)
        others = []
        for piece in pieces:
            box = self._fitz.Rect(piece.bbox)
            inside = any(g.get_area() > 2 * box.get_area() and
                         (g & box).get_area() > 0.9 * box.get_area() for g in graphics)
            if piece is caption or piece.kind == "graphic" or self._is_sub_caption(piece) or \
                    (piece.kind == "text" and not piece.is_prose()):
                continue
            if piece.kind in ("caption", "table") or not inside:
                others.append(box)
        if above:
            space.y1 = y0
            space.y0 = max([b.y1 for b in others if b.y1 <= y0 + 2 and min(x1, b.x1) > max(x0, b.x0)],
                           default=page.rect.y0)
        else:
            space.y0 = y1
            space.y1 = min([b.y0 for b in others if b.y0 >= y1 - 2 and min(x1, b.x1) > max(x0, b.x0)],
                           default=page.rect.y1)
        for box in others:  # text in the next column, or a figure side by side
            if min(y1, box.y1) - max(y0, box.y0) > 5:
                if box.x1 <= x0 + 2:
                    space.x0 = max(space.x0, (box.x1 + x0) / 2)
                elif box.x0 >= x1 - 2:
                    space.x1 = min(space.x1, (box.x0 + x1) / 2)
            if min(space.y1, box.y1) - max(space.y0, box.y0) > 5:
                if box.x1 <= x0 + 2:
                    space.x0 = max(space.x0, box.x1)
                elif box.x0 >= x1 - 2:
                    space.x1 = min(space.x1, box.x0)
        return space
    
    @staticmethod
    def _is_sub_caption(piece: Piece) -> bool:
        return piece.kind == "text" and bool(re.match(r"\(?[a-h]\)\s", piece.text))
    
    def _with_labels(self, page, area, space, pieces: List[Piece]):
        """Grow a picture by the axis labels and panel titles around it."""
        labels = [self._fitz.Rect(p.bbox) for p in pieces
                  if p.kind == "graphic" or self._is_sub_caption(p)]
        labels += [self._fitz.Rect(line["bbox"])
                   for block in page.get_text("dict")["blocks"] for line in block.get("lines", [])
                   if line["dir"][0] < 0.95]  # rotated text
        grown = True
        while grown:
            grown = False
            for label in labels:
                near = area + (-LABEL_GAP, -LABEL_GAP, LABEL_GAP, LABEL_GAP)
                if label not in area and near.intersects(label) and (label & space) == label:
                    area |= label
                    grown = True
        return ((area + (-4, -4, 4, 4)) & space) | area
    
    def extract_tables(self) -> List[Table]:
        """Extract tables with their captions and cells."""
        self._layout()
        return [
            Table(
                id=f"table_{number.replace('.', '_')}",
                label=f"Table {number}",
                caption=self._caption_text(piece),
                page=piece.page,
                content=self._table_rows(self._regions[(kind, number)]),
                bbox=piece.bbox,
                nearby_text=self._mentions(kind, number)
            )
            for (kind, number), piece in self._captions.items() if kind == "table"
        ]
    
    def _table_rows(self, region: List[Piece]) -> str:
        """Rebuild table rows from word positions; cells are split by ' | '."""
        if not region:
            return ""
        boxes = [p.bbox for p in region]
        clip = self._fitz.Rect(
            min(b[0] for b in boxes) - 1, min(b[1] for b in boxes) - 1,
            max(b[2] for b in boxes) + 1, max(b[3] for b in boxes) + 1
        )
        words = sorted(
            self.doc[region[0].page - 1].get_text("words", clip=clip),
            key=lambda w: (w[1] + w[3]) / 2
        )
        lines: List[List[tuple]] = []
        powers = self._powers_of_ten(self.doc[region[0].page - 1])
        for word in words:
            for box, exponent in powers:
                if box[0] >= word[0] - 1 and box[2] <= word[2] + 1 and \
                        word[1] - 2 <= (box[1] + box[3]) / 2 <= word[3]:
                    word = (*word[:4], word[4].replace("10" + exponent, "10^" + exponent, 1),
                            *word[5:])
            middle = (word[1] + word[3]) / 2
            if lines and abs(middle - (lines[-1][0][1] + lines[-1][0][3]) / 2) < 4:
                lines[-1].append(word)
            else:
                lines.append([word])
        output = []
        for line in lines:
            line.sort(key=lambda w: w[0])
            text = line[0][4]
            for left, right in zip(line, line[1:]):
                text += (" | " if right[0] - left[2] > 5 else " ") + right[4]
            output.append(text)
        return "\n".join(output)
    
    @staticmethod
    def _equation_number(row: Row) -> Optional[str]:
        match = re.search(r"(?:^|\s)\(((?:[A-Z]\.?)?\d{1,3}(?:\.\d{1,2})?)\)$", row.text)
        if not match:
            return None
        alone = match.start() == 0
        words = re.findall(r"[^\W\d_]{4,}", row.text)
        return match.group(1) if alone or (row.math and len(words) <= 3) else None
    
    def extract_equations(self) -> List[Equation]:
        """Extract numbered equations with the text that introduces them."""
        equations: Dict[str, Equation] = {}
        last = 0
        previous = ""
        for piece in self._layout():
            if piece.kind not in ("text", "caption"):
                continue
            for i, row in enumerate(piece.rows):
                number = self._equation_number(row)
                if not number or number in equations:
                    continue
                # Equation numbers run in order; citation years and lists do not
                if number.isdigit():
                    if int(number) != last + 1:
                        continue
                    last += 1
                context = " ".join(
                    [previous[-300:]] + [r.text for r in piece.rows[max(0, i - 6):i + 1]]
                    + [r.text for r in piece.rows[i + 1:i + 4]]
                )
                equations[number] = Equation(
                    id=f"eq_{number.replace('.', '_')}",
                    latex="",  # PDFs do not carry the LaTeX source
                    equation_number=number,
                    page=row.page,
                    context=re.sub(r"\s+", " ", context).strip()
                )
            previous = piece.text
        return list(equations.values())
    
    def extract_all(self) -> Dict[str, Any]:
        """Extract all structure from the PDF."""
        return {
            "metadata": self.extract_metadata(),
            "sections": self.extract_sections(),
            "figures": self.extract_figures(),
            "tables": self.extract_tables(),
            "equations": self.extract_equations()
        }


# ============================================================================
# Chunking
# ============================================================================

class SemanticChunker:
    """
    Create semantic chunks from paper structure.
    Chunks by paragraph, and by sentence where a paragraph is too long.
    """
    
    def __init__(self, max_chunk_size: int = 1500):
        self.max_chunk_size = max_chunk_size
    
    def chunk_paper(
        self,
        metadata: PaperMetadata,
        sections: List[Section],
        figures: List[Figure],
        tables: List[Table],
        equations: List[Equation]
    ) -> List[Chunk]:
        """Create semantic chunks from paper structure."""
        chunks = []
        
        if metadata.abstract:
            chunks.append(Chunk(
                id=generate_id("chunk"),
                text=metadata.abstract,
                source_type="abstract",
                section_id=None,
                page_span=(1, 1)
            ))
        
        for section in sections:
            chunks.extend(self._chunk_section(section))
        
        for fig in figures:
            text = f"{fig.label}: {fig.caption}"
            if fig.nearby_text:
                text += f"\n\nIn the text: {fig.nearby_text[:800]}"
            chunks.append(self._single(text, "figure", fig.page))
        
        for table in tables:
            text = f"{table.label}: {table.caption}"
            if table.content:
                text += f"\n\n{table.content[:3000]}"
            chunks.append(self._single(text, "table", table.page))
        
        for eq in equations:
            chunks.append(self._single(
                f"Equation {eq.equation_number}:\n{eq.context}", "equation", eq.page
            ))
        
        return chunks
    
    @staticmethod
    def _single(text: str, source_type: str, page: int) -> Chunk:
        return Chunk(
            id=generate_id("chunk"), text=text, source_type=source_type,
            section_id=None, page_span=(page, page)
        )
    
    def _chunk_section(self, section: Section) -> List[Chunk]:
        """Chunk a section, giving every chunk the pages it really spans."""
        chunks = []
        for start, end in self._ranges(section.text):
            locations = [
                SourceLocation(
                    page=loc.page,
                    char_start=max(loc.char_start, start) - start,
                    char_end=min(loc.char_end, end) - start
                )
                for loc in section.source_locations
                if loc.char_start < end and loc.char_end > start
            ]
            pages = [loc.page for loc in locations] or list(section.page_span)
            chunks.append(Chunk(
                id=generate_id("chunk"),
                text=section.text[start:end],
                source_type="body",
                section_id=section.id,
                page_span=(min(pages), max(pages)),
                source_locations=locations
            ))
        return chunks
    
    def _ranges(self, text: str) -> List[Tuple[int, int]]:
        """Cut text at paragraph ends, else sentence ends, else spaces."""
        ranges = []
        start = 0
        while start < len(text):
            end = min(start + self.max_chunk_size, len(text))
            if end < len(text):
                window = text[start:end]
                half = len(window) // 2
                cuts = [window.rfind("\n\n")]
                cuts += [m.end() for m in re.finditer(r"[.!?](?=\s)", window)][-1:]
                cuts += [window.rfind(" ")]
                end = start + next((c for c in cuts if c > half), len(window))
            if text[start:end].strip():
                ranges.append((start, end))
            start = end
            while start < len(text) and text[start].isspace():
                start += 1
        return ranges


# ============================================================================
# Main Ingestion Pipeline
# ============================================================================

class IngestionPipeline:
    """
    Complete pipeline for ingesting a paper and creating initial structure.
    """
    
    def __init__(self, cache_dir: str = "./paper_cache", max_chunk_size: int = 1500):
        self.cache_dir = cache_dir
        self.chunker = SemanticChunker(max_chunk_size)
    
    def ingest(self, paper_source: str) -> MindGraph:
        """
        Ingest a paper from URL or file path.
        
        Args:
            paper_source: URL or local path to PDF
            
        Returns:
            MindGraph with parsed structure and chunks
        """
        # Download if URL
        if paper_source.startswith("http"):
            pdf_path = download_pdf(paper_source, self.cache_dir)
        else:
            pdf_path = paper_source
        
        # Parse PDF
        with PDFParser(pdf_path) as parser:
            metadata = parser.extract_metadata()
            paper_id = generate_id("paper")
            if metadata.arxiv_id:
                paper_id = f"paper_{metadata.arxiv_id.replace('.', '_')}"
            sections = parser.extract_sections()
            figures = parser.extract_figures(os.path.join(self.cache_dir, "figures", paper_id))
            for figure in figures:  # saved graphs should not depend on where the cache is
                if figure.image_path:
                    figure.image_path = os.path.relpath(figure.image_path, self.cache_dir)
            tables = parser.extract_tables()
            equations = parser.extract_equations()
        
        # Create chunks
        chunks = self.chunker.chunk_paper(
            metadata, sections, figures, tables, equations
        )
        
        # Create mind graph
        graph = MindGraph(
            paper_id=paper_id,
            metadata=metadata,
            sections=sections,
            figures=figures,
            tables=tables,
            equations=equations,
            chunks=chunks
        )
        
        # Add basic structural nodes
        self._add_structural_nodes(graph)
        
        return graph
    
    def _add_structural_nodes(self, graph: MindGraph):
        """Add nodes for paper structure (sections, figures, tables)."""
        from .schema import GraphNode, NodeType, GraphEdge, EdgeType
        
        # Paper root node
        paper_node = GraphNode(
            id=graph.paper_id,
            type=NodeType.PAPER,
            title=graph.metadata.title,
            description=graph.metadata.abstract,
            origin_pages=[1]
        )
        graph.add_node(paper_node)
        
        # Section nodes
        for section in graph.sections:
            section_node = GraphNode(
                id=section.id,
                type=NodeType.SECTION,
                title=section.title,
                description=section.text[:500] if section.text else "",
                origin_pages=list(range(section.page_span[0], section.page_span[1] + 1))
            )
            graph.add_node(section_node)
            
            # Edge from paper or parent section
            if section.parent_id:
                edge = GraphEdge(
                    id=generate_id("edge"),
                    type=EdgeType.HAS_SUBSECTION,
                    source_id=section.parent_id,
                    target_id=section.id
                )
            else:
                edge = GraphEdge(
                    id=generate_id("edge"),
                    type=EdgeType.HAS_SECTION,
                    source_id=graph.paper_id,
                    target_id=section.id
                )
            graph.add_edge(edge)
        
        # Figure nodes
        for fig in graph.figures:
            fig_node = GraphNode(
                id=fig.id,
                type=NodeType.FIGURE,
                title=fig.label,
                description=fig.caption,
                label=fig.label,
                caption=fig.caption,
                image_path=fig.image_path,
                origin_pages=[fig.page]
            )
            graph.add_node(fig_node)
        
        # Table nodes
        for table in graph.tables:
            table_node = GraphNode(
                id=table.id,
                type=NodeType.TABLE,
                title=table.label,
                description=table.caption,
                label=table.label,
                caption=table.caption,
                origin_pages=[table.page]
            )
            graph.add_node(table_node)
        
        # Equation nodes
        for eq in graph.equations:
            eq_node = GraphNode(
                id=eq.id,
                type=NodeType.EQUATION,
                title=f"Equation {eq.equation_number}",
                description=eq.context[:400],
                latex=eq.latex,
                equation_number=eq.equation_number,
                origin_pages=[eq.page]
            )
            graph.add_node(eq_node)


# ============================================================================
# Convenience Functions
# ============================================================================

def ingest_paper(paper_source: str) -> MindGraph:
    """Quick function to ingest a paper."""
    pipeline = IngestionPipeline()
    return pipeline.ingest(paper_source)


def parse_pdf(pdf_path: str) -> Dict[str, Any]:
    """Quick function to parse a PDF."""
    with PDFParser(pdf_path) as parser:
        return parser.extract_all()
