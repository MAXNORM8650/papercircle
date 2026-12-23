"""
Checks of everything around the language model: parsing, quote checking,
reading its answers, saving. No model is needed.

Run from backend/agents:  python -m pytest paper_mind_graph/test_mind_graph.py
"""

import fitz
import pytest

from paper_mind_graph.evidence import SourceIndex, contains_number
from paper_mind_graph.graph_builder import GraphBuilder, ModelOutputError, check_item, parse_json_object
from paper_mind_graph.ingestion import IngestionPipeline, PDFParser
from paper_mind_graph.schema import EdgeType, MindGraph, NodeType, create_edge, create_node

BODY = (
    "The orbit of the pair is nearly radial because the torques from the surrounding "
    "matter are small. We measure a transverse velocity of 17.5 km/s, far below the "
    "radial velocity of 110 km/s. Figure 1 shows how the separation changes with time. "
)


@pytest.fixture(scope="module")
def graph(tmp_path_factory):
    """A two-page paper with a title, abstract, sections, a figure and a table."""
    path = tmp_path_factory.mktemp("paper") / "paper.pdf"
    doc = fitz.open()
    page = doc.new_page()

    def write(page, y, text, size=10, font="helv", height=90):
        page.insert_textbox(fitz.Rect(72, y, 520, y + height), text, fontsize=size, fontname=font)

    write(page, 60, "Why the Orbit Is Radial", 20, "hebo")
    write(page, 110, "Abstract", 12, "hebo")
    write(page, 130, BODY)
    write(page, 210, "1 Introduction", 12, "hebo")
    write(page, 230, BODY * 2)
    write(page, 330, "1.1 Earlier Work", 11, "hebo")
    write(page, 350, BODY * 2)
    page.draw_rect(fitz.Rect(150, 470, 400, 600))
    write(page, 610, "Figure 1: Separation of the pair against time.", 9)
    page = doc.new_page()
    write(page, 60, "2 Results", 12, "hebo")
    write(page, 80, BODY * 2)
    write(page, 200, "Table 1: Velocities of the pair.", 9)
    for y, row in ((225, ("Model", "Speed")), (240, ("ours", "17.5")), (255, ("old", "57.0"))):
        for x, cell in zip((72, 250), row):
            page.insert_text((x, y), cell, fontsize=9)
    doc.save(path)
    graph = IngestionPipeline(str(path.parent)).ingest(str(path))
    graph.cache_dir = path.parent
    return graph


def test_parser_finds_the_structure(graph):
    assert graph.metadata.title == "Why the Orbit Is Radial"
    assert graph.metadata.abstract.startswith("The orbit of the pair")
    assert [(s.title, s.level) for s in graph.sections] == [
        ("1 Introduction", 1), ("1.1 Earlier Work", 2), ("2 Results", 1)
    ]
    assert [(f.label, f.page) for f in graph.figures] == [("Figure 1", 1)]
    assert [t.label for t in graph.tables] == ["Table 1"]
    assert "ours | 17.5" in graph.tables[0].content


def test_figure_picture_is_cut_out(graph):
    figure = graph.figures[0]
    assert graph.nodes[figure.id].image_path == figure.image_path
    x0, y0, x1, y1 = figure.bbox  # the drawn box, not the text above or the caption
    assert abs(x0 - 150) < 6 and abs(y0 - 470) < 6 and abs(x1 - 400) < 6 and abs(y1 - 600) < 6
    picture = fitz.Pixmap(str(graph.cache_dir / figure.image_path))
    assert picture.width > 600 and picture.height > 300


class ScriptedModel:
    """Answers the image test and the figure question with fixed text."""

    def __init__(self, sees):
        self.sees = sees

    def ask(self, prompt, schema, image=None):
        assert image.startswith(b"\x89PNG")
        if "number" in schema["properties"]:
            return {"number": str(self.code) if self.sees else "12"}
        return {"shows": "A box.", "axes": [], "readings": [{"what": "x"}], "unreadable": ""}


@pytest.mark.parametrize("sees", [True, False])
def test_figure_notes_need_a_model_that_sees(graph, monkeypatch, sees):
    builder = GraphBuilder({"cache_dir": str(graph.cache_dir)})
    builder.model, builder.report = ScriptedModel(sees), {"errors": []}
    builder.model.code = 54321
    monkeypatch.setattr("paper_mind_graph.graph_builder.random.randint", lambda a, b: 54321)
    node = graph.nodes[graph.figures[0].id]
    node.properties.pop("figure_note", None)
    builder._read_figures(graph, lambda *args: None)
    note = node.properties.pop("figure_note", None)
    if sees:
        assert note["shows"] == "A box." and note["readings"] == []
        assert "approximate" in note["source"] and not builder.report["errors"]
    else:
        assert note is None and "does not see images" in builder.report["errors"][0]


def test_quote_must_be_in_the_paper(graph):
    index = SourceIndex([c for c in graph.chunks if c.section_id == graph.sections[2].id])
    found = index.find("the torques from the surround- ing matter are  small")
    assert found.page == 2 and found.similarity == 1.0
    assert found.text.startswith("the torques from the surrounding matter are small")
    assert index.find("the torques from the surrounding matter are very large indeed") is None


def test_item_without_evidence_is_dropped(graph):
    index = SourceIndex(graph.chunks)
    raw = {
        "type": "result", "name": "The transverse velocity is small", "statement": "It is 17.5.",
        "quote": "We measure a transverse velocity of 17.5 km/s",
        "numbers": [{"value": "17.5", "meaning": "speed"}, {"value": "7.5", "meaning": "wrong"}],
    }
    item, _ = check_item(raw, index)
    assert [n["value"] for n in item.numbers] == ["17.5"]
    item, reason = check_item({**raw, "quote": "We measure a transverse velocity of 99 m/s"}, index)
    assert item is None and "quote" in reason


@pytest.mark.parametrize("text,value,expected", [
    ("1,234 stars", "1234", True), ("v = −22 ± 10", "-22 ± 10", True),
    ("28.41 BLEU", "28.4", False), ("no numbers", "none", False),
])
def test_numbers(text, value, expected):
    assert contains_number(text, value) is expected


def test_model_answers():
    assert parse_json_object('```json\n{"items": []}\n```') == {"items": []}
    assert parse_json_object(r'{"quote": "$\sigma$"}') == {"quote": r"$\sigma$"}
    with pytest.raises(ModelOutputError):
        parse_json_object('{"items": [{"type": "cla')


def test_graph_survives_saving(graph):
    claim = create_node(NodeType.CLAIM, "Torques are small", "They are.")
    graph.add_node(claim)
    graph.add_edge(create_edge(EdgeType.STATES, graph.sections[0].id, claim.id))
    copy = MindGraph.from_dict(graph.to_dict())
    assert copy.to_dict() == graph.to_dict()
    assert all(e.source_id in copy.nodes and e.target_id in copy.nodes
               for e in copy.edges.values())


@pytest.mark.parametrize("before,raised,expected", [
    ("2.3 · 10", "19", "2.3 · 10^19"), ("a rate of 10", "−4", "a rate of 10^−4"),
    ("to train.", "1", "to train.1"), ("in 2010", "3", "in 20103"),  # footnote marks
])
def test_powers_of_ten(before, raised, expected):
    assert PDFParser._line_text([{"text": before, "flags": 0},
                                 {"text": raised, "flags": 1}]) == expected
