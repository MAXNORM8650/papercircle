# 🧠 Paper Mind Graph

[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![smolagents](https://img.shields.io/badge/powered%20by-smolagents-green.svg)](https://github.com/huggingface/smolagents)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

**Transform research papers into interactive, traceable knowledge graphs.**

Build mind maps from PDFs with automatic extraction of concepts, methods, experiments, figures, and tables. Every node links back to the original text. Ask questions, verify coverage, and export to multiple formats.

## ✨ Features

| Feature | Description |
|---------|-------------|
| 📥 **Smart Ingestion** | PDF parsing with structure extraction (sections, figures, tables, equations) |
| 🧩 **Semantic Chunking** | Structure-aware chunking by paragraphs and sections |
| 🗺️ **Mind Graph** | Typed nodes (Concept, Method, Experiment) with typed edges |
| 🔗 **Full Traceability** | Every node links to original PDF page and text |
| ✅ **Coverage Checks** | Verify all figures/tables/sections are represented |
| 👤 **Human Editing** | Add/edit/verify nodes and edges |
| 🤖 **Q&A System** | Graph-aware RAG for answering questions |
| 📤 **Multi-Format Export** | JSON, Markdown, Mermaid, interactive HTML |

## 🚀 Quick Start

```bash
# Install
pip install -r requirements.txt

# Create mind graph from paper
python -m paper_mind_graph https://arxiv.org/abs/2312.00752 -o ./output
```

### Python API

```python
from paper_mind_graph import PaperMindGraph

# Load paper (URL or local path)
pmg = PaperMindGraph("https://arxiv.org/abs/2312.00752")

# Ask questions
answer = pmg.ask("What is the main contribution of this paper?")
print(answer)

# Find where something is discussed
location = pmg.locate("attention mechanism")
print(f"Found on pages: {location['locations'][0]['pages']}")

# Get the argument: the question and the claims that answer it, with quotes
print(pmg.get_question())
for claim in pmg.get_claims(main_only=True):
    print(claim["title"], claim["evidence"])

# Get extracted concepts
concepts = pmg.get_concepts()
for c in concepts[:5]:
    print(f"- {c['title']}: {c['description'][:50]}...")

# Check coverage
report = pmg.check_coverage()
print(f"Coverage: {report.get_coverage_score()}%")

# Export
pmg.export("markdown", "paper_notes.md")
pmg.export("mermaid-flowchart", "concepts.mermaid")
pmg.export("html", "interactive_graph.html")
```

## 🏗️ How it works

1. **Parse** (`ingestion.py`) - reads the PDF's layout: title, abstract, sections with their
   levels and pages, one caption per figure and table, table cells, numbered equations.
   Each figure's picture, plots drawn as vectors included, is cut out of its page and saved as
   `<cache_dir>/figures/<paper_id>/<figure id>.png`. `image_path` is relative to `cache_dir` and
   is `None` when no picture was found. If the cache
   folder is cleared, the paper has to be analyzed again to get them back.
2. **Read** (`graph_builder.py`) - the model reads the whole paper piece by piece and lists what
   each piece says, with a quote for every item.
3. **Check** (`evidence.py`) - code looks up every quote in the paper. Items without one are
   dropped, and so are numbers that are not in the quote. The graph stores the paper's own
   wording and its page.
4. **Combine** - repeated points are merged, and the model names the research question and the
   main claims that answer it.
5. **Link** - the model connects claims, causes, evidence and limits. Code connects them to the
   figures, tables and equations their sentences refer to.
6. **Look** - if the model can see images, it describes each figure from its picture alone. The
   note is kept in the figure's `figure_note` property, marked as approximate. It is never used
   as a quote or a checked number. A quick test first makes the model read a random number from
   an image; if it cannot, the figures are skipped and `build_report` says so. This is one
   request per figure; `read_figures=False` turns it off.

`graph.build_report` records what was read, dropped, and could not be read. If most of the paper
cannot be read, building fails with a `GraphBuildError` that says why.

## 📊 Graph Schema

### Node Types

| Type | Description | Example |
|------|-------------|---------|
| `paper` | Root node | "Attention Is All You Need" |
| `question` | What the paper sets out to answer | "Can attention replace recurrence?" |
| `claim` | Something the authors argue or conclude | "Scaling keeps softmax gradients usable" |
| `result` | Something they measured, with numbers | "The model reaches 28.4 BLEU" |
| `limitation` | A weakness or assumption they admit | "Averaging lowers resolution" |
| `future_work` | What they say should come next | "Apply it to images" |
| `concept` | Idea needed to follow the argument | "Self-attention" |
| `method` | Technique, model or procedure | "Multi-Head Attention" |
| `experiment` | A test or comparison they ran | "English-to-German translation" |
| `dataset` | Dataset or benchmark | "WMT 2014" |
| `section`, `figure`, `table`, `equation` | Parts of the paper | "3.1 Attention" |

Nodes taken from the text carry these `properties`:

| Property | Meaning |
|----------|---------|
| `quote`, `evidence` | The paper's own sentences, each with page and section |
| `numbers` | Values found in the quotes, with their meaning |
| `origin` | `this_paper` or `prior_work` |
| `main_claim` | 1, 2, 3... for the claims that answer the question |

### Edge Types

| Type | Meaning | Example |
|------|---------|---------|
| `has_section` | Paper → Section | Paper → Introduction |
| `defines` | Section → Concept | Section 3 → "Attention" |
| `states` | Section → Claim or result | Section 5 → "28.4 BLEU" |
| `answers` | Main claim → Question | Claim 1 → Question |
| `supports` | Evidence → Claim | Result → Claim |
| `causes` | Cause → Effect (a mechanism) | Large values → Small gradients |
| `contradicts` | Finding → Claim it speaks against | Result → Claim |
| `limits` | Limitation → Claim | Assumption → Claim |
| `proposes` | Paper → Method | Paper → "Transformer" |
| `uses_method` | Experiment → Method | MT Eval → Transformer |
| `illustrated_by` | Concept → Figure | Architecture → Figure 1 |
| `summarized_by` | Results → Table | BLEU → Table 2 |
| `depends_on` | Concept → Concept | Multi-Head → Self-Attention |
| `evaluates_on` | Experiment → Dataset | Training → WMT 2014 |

## 📖 Detailed Usage

### Configuration

```python
from paper_mind_graph import PaperMindGraph, Config

config = Config(
    # LLM settings (using local Ollama)
    api_base="http://localhost:11434",
    model_id="ollama_chat/qwen3-coder:30b",
    num_ctx=8192,
    # reasoning_effort="low",  # for models that think before they answer
    
    # Processing
    cache_dir="./cache",
    max_chunk_size=1500,
    
    # What to extract
    extract_concepts=True,
    extract_methods=True,
    extract_experiments=True,
    link_figures=True,
    read_figures=True,  # needs a model that sees images
    # Q&A
    top_k_retrieval=5
)

pmg = PaperMindGraph("paper.pdf", config=config)
```

### Interactive Q&A Session

```python
# Start interactive session
session = pmg.start_session()

# Ask multiple questions
print(session.ask("What datasets are used?"))
print(session.ask("How does this compare to BERT?"))
print(session.locate("Table 3"))

# Get conversation history
history = session.get_history()
```

### Coverage Verification

```python
# Get detailed coverage report
report = pmg.check_coverage()

# Print as markdown
print(report.to_markdown())

# Check specific issues
print(f"Coverage Score: {report.get_coverage_score()}%")
print(f"Unlinked Figures: {[f.label for f in report.figures if f.status == 'unlinked']}")
print(f"Critical Issues: {report.critical_issues}")
```

### Human Verification & Editing

```python
# Mark a node as verified
pmg.verify_node("concept_abc123")

# Edit a node
pmg.edit_node("concept_abc123", 
              title="Self-Attention Mechanism",
              description="Updated description...")

# Add a new link
pmg.add_link("concept_abc123", "fig_1", "illustrated_by", 
             reason="Figure shows attention weights")

# Remove a link
pmg.remove_link("edge_xyz789")

# Get unverified nodes
unverified = pmg.get_unverified()
```

### Export Formats

```python
# JSON (full graph data)
pmg.export("json", "graph.json")

# Markdown (structured notes)
pmg.export("markdown", "notes.md")
pmg.export("markdown-outline", "outline.md")

# Mermaid (for diagrams)
pmg.export("mermaid-mindmap", "mindmap.mermaid")
pmg.export("mermaid-flowchart", "flowchart.mermaid")

# Interactive HTML (D3.js visualization)
pmg.export("html", "interactive.html")

# Export all formats at once
pmg.export_all("./exports/")
```

### Save & Load

```python
# Save graph for later
pmg.save("paper_graph.json")

# Load saved graph
pmg2 = PaperMindGraph.load("paper_graph.json")
```

## 🔧 Module Reference

### `schema.py` - Data Models
- `MindGraph` - Main graph container
- `GraphNode`, `GraphEdge` - Graph elements
- `NodeType`, `EdgeType` - Type enums
- `Section`, `Figure`, `Table`, `Equation` - Paper structure

### `ingestion.py` - PDF Processing
- `PDFParser` - Extract text and structure from PDFs
- `SemanticChunker` - Create meaningful chunks
- `IngestionPipeline` - Complete ingestion workflow

### `graph_builder.py` - LLM Extraction
- `GraphBuilder` - Read, check, combine and link
- `GraphBuildError` - Raised when the paper cannot be read

### `evidence.py` - Quote Checking
- `SourceIndex` - Finds a quote in the paper, with its page and section

### `verification.py` - Coverage & Verification
- `CoverageChecker` - Check graph completeness
- `VerificationManager` - Human verification workflow
- `CoverageReport` - Detailed coverage metrics

### `qa_system.py` - Q&A
- `EmbeddingStore` - Vector storage for retrieval
- `GraphRetriever` - Graph-aware retrieval
- `PaperQA` - Question answering
- `QASession` - Interactive session

### `export.py` - Export Formats
- `JSONExporter`, `MarkdownExporter`
- `MermaidExporter`, `HTMLExporter`
- `GraphExporter` - Unified exporter

### `api.py` - Main API
- `PaperMindGraph` - High-level interface
- `Config` - Configuration options

## 📦 Requirements

```
smolagents>=1.0.0
litellm>=1.0.0
pymupdf>=1.23.0
requests>=2.28.0
numpy>=1.24.0
sentence-transformers>=2.2.0  # optional, for better embeddings
```

## 🔬 Example Output

### Mermaid Mind Map
```mermaid
mindmap
  root((Paper Title))
    First main claim
      Result that supports it
      Limitation
    Second main claim
      Its cause
    Methods
      Proposed method
    Concepts
      Key concept
```

### Coverage Report
```
# Coverage Report

**Overall Coverage Score: 85%**

| Category | Coverage |
|----------|----------|
| Figures | 4/5 |
| Tables | 3/3 |
| Sections | 8/10 |

## ⚠️ Warnings

- 4 of 118 extracted items were left out because the paper does not contain their quote
```

## 🤝 Contributing

Contributions welcome! Key areas:
- Better PDF parsing for complex layouts
- Additional LLM backends
- Visualization improvements
- Citation network analysis
- Batch processing

## 📝 License

MIT License

---

Made for researchers who want to understand papers deeply 📚
