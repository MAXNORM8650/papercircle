"""
Paper Mind Graph - Export System
=================================
Export mind graphs to various formats (JSON, Markdown, Mermaid, HTML).
"""

from typing import List, Dict, Any, Optional, Set
from pathlib import Path
import html as html_lib
import json
import textwrap

from .schema import (
    MindGraph, GraphNode, GraphEdge, NodeType, EdgeType
)


def _shorten(text: str, width: int) -> str:
    """Cut a label at a word, so that it stays readable."""
    return textwrap.shorten(text, width, placeholder="...")


def _by_importance(nodes: List[GraphNode]) -> List[GraphNode]:
    """Main claims in order, then the paper's own points, then prior work."""
    return sorted(nodes, key=lambda n: (
        n.properties.get("main_claim") or 1000, n.properties.get("origin") == "prior_work"
    ))


# ============================================================================
# JSON Export
# ============================================================================

class JSONExporter:
    """Export mind graph to JSON format."""
    
    def export(self, graph: MindGraph, indent: int = 2) -> str:
        """Export full graph to JSON."""
        return graph.to_json(indent=indent)
    
    def export_nodes_only(self, graph: MindGraph) -> str:
        """Export only nodes to JSON."""
        nodes = [n.to_dict() for n in graph.nodes.values()]
        return json.dumps({"nodes": nodes}, indent=2)
    
    def export_subgraph(
        self,
        graph: MindGraph,
        node_types: List[NodeType] = None
    ) -> str:
        """Export subgraph with specific node types."""
        if node_types is None:
            node_types = [NodeType.CONCEPT, NodeType.METHOD]
        
        nodes = [
            n.to_dict() for n in graph.nodes.values()
            if n.type in node_types
        ]
        
        node_ids = {n.id for n in graph.nodes.values() if n.type in node_types}
        edges = [
            e.to_dict() for e in graph.edges.values()
            if e.source_id in node_ids and e.target_id in node_ids
        ]
        
        return json.dumps({"nodes": nodes, "edges": edges}, indent=2)


# ============================================================================
# Markdown Export
# ============================================================================

class MarkdownExporter:
    """Export mind graph to Markdown outline."""
    
    def export(self, graph: MindGraph) -> str:
        """Export full graph to Markdown."""
        md = f"# {graph.metadata.title}\n\n"
        
        # Authors and metadata
        if graph.metadata.authors:
            md += f"**Authors:** {', '.join(graph.metadata.authors)}\n\n"
        if graph.metadata.arxiv_id:
            md += f"**arXiv:** [{graph.metadata.arxiv_id}](https://arxiv.org/abs/{graph.metadata.arxiv_id})\n\n"
        
        # Abstract
        if graph.metadata.abstract:
            md += "## Abstract\n\n"
            md += f"{graph.metadata.abstract}\n\n"
        
        # The argument: question, answer and evidence
        questions = graph.get_nodes_by_type(NodeType.QUESTION)
        if questions:
            md += f"## Research Question\n\n{questions[0].description}\n\n"
        
        points = _by_importance([n for n in graph.nodes.values()
                                 if n.type in (NodeType.CLAIM, NodeType.RESULT)])
        main = [n for n in points if n.properties.get("main_claim")]
        if main:
            md += "## Main Claims\n\n"
            for number, claim in enumerate(main, 1):
                md += f"### {number}. {claim.title}\n\n{claim.description}\n\n"
                md += self._evidence(claim)
                md += self._argument(graph, claim)
        others = [n for n in points if not n.properties.get("main_claim")]
        if others:
            md += "## Other Claims and Results\n\n"
            for node in others:
                prior = " *(prior work)*" if node.properties.get("origin") == "prior_work" else ""
                pages = ", ".join(str(p) for p in node.origin_pages)
                md += f"- **{node.title}**{prior} (p.{pages}): {node.description}\n"
            md += "\n"
        
        # Table of Contents (Sections)
        md += "## Contents\n\n"
        for section in graph.sections:
            indent = "  " * (section.level - 1)
            md += f"{indent}- {section.title}\n"
        md += "\n"
        
        # Key Concepts
        concepts = graph.get_nodes_by_type(NodeType.CONCEPT)
        if concepts:
            md += "## Key Concepts\n\n"
            for concept in concepts:
                md += f"### {concept.title}\n\n"
                md += f"{concept.description}\n\n"
                if concept.origin_pages:
                    md += f"*Pages: {', '.join(str(p) for p in concept.origin_pages)}*\n\n"
        
        # Methods
        methods = graph.get_nodes_by_type(NodeType.METHOD)
        if methods:
            md += "## Methods\n\n"
            for method in methods:
                md += f"### {method.title}\n\n"
                md += f"{method.description}\n\n"
                if method.properties.get("key_steps"):
                    md += "**Steps:**\n"
                    for step in method.properties["key_steps"]:
                        md += f"1. {step}\n"
                    md += "\n"
        
        # Experiments
        experiments = graph.get_nodes_by_type(NodeType.EXPERIMENT)
        if experiments:
            md += "## Experiments\n\n"
            for exp in experiments:
                md += f"### {exp.title}\n\n"
                md += f"{exp.description}\n\n"
                if exp.properties.get("key_results"):
                    md += "**Results:**\n"
                    for result in exp.properties["key_results"]:
                        md += f"- {result}\n"
                    md += "\n"
        
        for heading, kind in (("Datasets", NodeType.DATASET),
                              ("Limitations", NodeType.LIMITATION),
                              ("Future Work", NodeType.FUTURE_WORK)):
            nodes = graph.get_nodes_by_type(kind)
            if nodes:
                md += f"## {heading}\n\n"
                md += "".join(f"- **{n.title}**: {n.description}\n" for n in nodes) + "\n"
        
        # Figures
        if graph.figures:
            md += "## Figures\n\n"
            for fig in graph.figures:
                md += f"- **{fig.label}** (p.{fig.page}): {fig.caption[:100]}...\n"
                node = graph.nodes.get(fig.id)
                note = node.properties.get("figure_note") if node else None
                if note:
                    md += f"  - *{note['source'].capitalize()}:* {note['shows']}\n"
            md += "\n"
        
        # Tables
        if graph.tables:
            md += "## Tables\n\n"
            for table in graph.tables:
                md += f"- **{table.label}** (p.{table.page}): {table.caption[:100]}...\n"
            md += "\n"
        
        return md
    
    @staticmethod
    def _evidence(node: GraphNode) -> str:
        """The paper's own sentences behind a node."""
        quotes = [f"> {' '.join(e['quote'].split())} (p.{e['page']})"
                  for e in node.properties.get("evidence", [])]
        return "\n>\n".join(quotes) + "\n\n" if quotes else ""
    
    @staticmethod
    def _argument(graph: MindGraph, node: GraphNode) -> str:
        """What supports, causes or limits a claim."""
        phrases = {
            EdgeType.SUPPORTS: "Supported by", EdgeType.CAUSES: "Caused by",
            EdgeType.CONTRADICTS: "Contradicted by", EdgeType.LIMITS: "Limited by",
        }
        lines = [f"- {phrases[e.type]}: {graph.nodes[e.source_id].title}"
                 for e in graph.get_edges_to(node.id)
                 if e.type in phrases and e.source_id in graph.nodes]
        return "\n".join(sorted(lines)) + "\n\n" if lines else ""
    
    def export_outline(self, graph: MindGraph) -> str:
        """Export a simple outline."""
        md = f"# {graph.metadata.title}\n\n"
        
        # Sections with concepts
        for section in graph.sections:
            if section.level == 1:
                md += f"\n## {section.title}\n\n"
            else:
                indent = "  " * (section.level - 1)
                md += f"{indent}- **{section.title}**\n"
            
            # Find concepts in this section
            for edge in graph.get_edges_from(section.id):
                if edge.type in (EdgeType.DEFINES, EdgeType.STATES):
                    target = graph.get_node(edge.target_id)
                    if target:
                        md += f"    - {target.title}: {target.description[:80]}...\n"
        
        return md


# ============================================================================
# Mermaid Export
# ============================================================================

class MermaidExporter:
    """Export mind graph to Mermaid diagram format."""
    
    def export_mindmap(self, graph: MindGraph) -> str:
        """Export as Mermaid mindmap."""
        mermaid = "mindmap\n"

        # Escape and validate root title
        root_title = self._escape(_shorten(graph.metadata.title, 60)) or "Paper"
        mermaid += f"  root(({root_title}))\n"

        # Main claims, each with what backs it
        main = [n for n in _by_importance(list(graph.nodes.values()))
                if n.properties.get("main_claim")]
        if main:
            backing = (EdgeType.SUPPORTS, EdgeType.CAUSES, EdgeType.LIMITS, EdgeType.CONTRADICTS)
            for claim in main:
                mermaid += f"    {self._escape(_shorten(claim.title, 80))}\n"
                sources = [graph.get_node(e.source_id) for e in graph.get_edges_to(claim.id)
                           if e.type in backing]
                for node in [n for n in sources if n and n not in main][:5]:
                    mermaid += f"      {self._escape(_shorten(node.title, 70))}\n"
            for heading, kind in (("Methods", NodeType.METHOD), ("Concepts", NodeType.CONCEPT)):
                nodes = _by_importance(graph.get_nodes_by_type(kind))[:8]
                if nodes:
                    mermaid += f"    {heading}\n"
                    for node in nodes:
                        mermaid += f"      {self._escape(_shorten(node.title, 60))}\n"
            return mermaid

        # Add top-level sections
        for section in graph.sections:
            if section.level == 1:
                section_name = self._escape(section.title[:30])
                if not section_name:
                    continue
                mermaid += f"    {section_name}\n"

                # Add concepts under section (limit to avoid huge diagrams)
                concept_count = 0
                for edge in graph.get_edges_from(section.id):
                    if edge.type == EdgeType.DEFINES and concept_count < 10:
                        target = graph.get_node(edge.target_id)
                        if target and target.type == NodeType.CONCEPT:
                            concept_name = self._escape(target.title[:25])
                            if concept_name:
                                mermaid += f"      {concept_name}\n"
                                concept_count += 1

        return mermaid
    
    def export_flowchart(
        self,
        graph: MindGraph,
        node_types: List[NodeType] = None,
        direction: str = "TB",
        max_nodes: int = 50
    ) -> str:
        """Export as Mermaid flowchart."""
        if node_types is None:
            node_types = [NodeType.QUESTION, NodeType.CLAIM, NodeType.RESULT,
                          NodeType.LIMITATION, NodeType.CONCEPT, NodeType.METHOD,
                          NodeType.EXPERIMENT, NodeType.DATASET]

        mermaid = f"flowchart {direction}\n"

        # Filter nodes and limit count
        nodes = [n for n in graph.nodes.values() if n.type in node_types]
        if len(nodes) > max_nodes:
            # Keep the main claims, then whatever is connected the most
            links = {n.id: 0 for n in nodes}
            for edge in graph.edges.values():
                if edge.source_id in links and edge.target_id in links:
                    links[edge.source_id] += 1
                    links[edge.target_id] += 1
            nodes.sort(key=lambda n: (n.type != NodeType.QUESTION,
                                      not n.properties.get("main_claim"), -links[n.id]))
            nodes = nodes[:max_nodes]
        node_ids = {n.id for n in nodes}

        # Add nodes with styling
        for node in nodes:
            label = self._escape(_shorten(node.title, 60))
            if not label:
                label = "Node"
            node_id = self._sanitize_id(node.id)

            if node.type == NodeType.METHOD:
                mermaid += f'    {node_id}[/"{label}"/]\n'  # Parallelogram
            elif node.type == NodeType.EXPERIMENT:
                mermaid += f'    {node_id}{{"{label}"}}\n'  # Diamond
            elif node.type == NodeType.CONCEPT:
                mermaid += f'    {node_id}("{label}")\n'  # Rounded
            else:
                mermaid += f'    {node_id}["{label}"]\n'  # Rectangle

        # Add edges
        edge_count = 0
        for edge in graph.edges.values():
            if edge.source_id in node_ids and edge.target_id in node_ids and edge_count < 100:
                source = self._sanitize_id(edge.source_id)
                target = self._sanitize_id(edge.target_id)

                label = self._escape(edge.type.value.replace("_", " ")[:15])
                mermaid += f'    {source} -->|"{label}"| {target}\n'
                edge_count += 1

        # Add styling
        mermaid += "\n    classDef concept fill:#e1f5fe\n"
        mermaid += "    classDef method fill:#fff3e0\n"
        mermaid += "    classDef experiment fill:#e8f5e9\n"

        for kind, colour in (("claim", "#f3e5f5"), ("result", "#e0f2f1"),
                             ("question", "#fff9c4"), ("limitation", "#ffebee")):
            members = [self._sanitize_id(n.id) for n in nodes if n.type.value == kind]
            if members:
                mermaid += f"    classDef {kind} fill:{colour}\n"
                mermaid += f"    class {','.join(members)} {kind}\n"

        # Apply classes
        concepts = [self._sanitize_id(n.id) for n in nodes if n.type == NodeType.CONCEPT]
        methods = [self._sanitize_id(n.id) for n in nodes if n.type == NodeType.METHOD]
        experiments = [self._sanitize_id(n.id) for n in nodes if n.type == NodeType.EXPERIMENT]

        if concepts:
            mermaid += f"    class {','.join(concepts)} concept\n"
        if methods:
            mermaid += f"    class {','.join(methods)} method\n"
        if experiments:
            mermaid += f"    class {','.join(experiments)} experiment\n"

        return mermaid
    
    def export_graph(self, graph: MindGraph, include_figures: bool = False) -> str:
        """Export as Mermaid graph (more comprehensive)."""
        mermaid = "graph LR\n"
        
        # Paper node
        paper_id = self._sanitize_id(graph.paper_id)
        paper_title = self._escape(graph.metadata.title[:25])
        mermaid += f"    {paper_id}[[\"{paper_title}\"]]\n"
        
        # Add sections
        for section in graph.sections:
            if section.level == 1:
                sec_id = self._sanitize_id(section.id)
                sec_title = self._escape(section.title[:20])
                mermaid += f"    {sec_id}(\"{sec_title}\")\n"
                mermaid += f"    {paper_id} --> {sec_id}\n"
        
        # Add concepts
        for node in graph.get_nodes_by_type(NodeType.CONCEPT):
            node_id = self._sanitize_id(node.id)
            node_title = self._escape(node.title[:15])
            mermaid += f"    {node_id}((\"{node_title}\"))\n"
        
        # Add edges between concepts
        for edge in graph.edges.values():
            source = graph.get_node(edge.source_id)
            target = graph.get_node(edge.target_id)
            
            if source and target:
                if source.type == NodeType.CONCEPT or target.type == NodeType.CONCEPT:
                    src_id = self._sanitize_id(edge.source_id)
                    tgt_id = self._sanitize_id(edge.target_id)
                    mermaid += f"    {src_id} -.-> {tgt_id}\n"
        
        if include_figures:
            for fig in graph.figures:
                fig_id = self._sanitize_id(fig.id)
                mermaid += f"    {fig_id}[\"{fig.label}\"]\n"
        
        return mermaid
    
    def _escape(self, text: str) -> str:
        """Escape text for Mermaid labels.

        Mermaid uses (), [], {}, <> for node shapes, so ALL of these
        must be stripped or replaced in label text to avoid parse errors.
        """
        if not text:
            return ""
        import re
        # Remove quotes and replace newlines
        escaped = text.replace('"', "'").replace("\n", " ")
        # Remove ALL bracket/paren characters that Mermaid uses for node shapes
        escaped = escaped.replace("(", "").replace(")", "")
        escaped = escaped.replace("[", "").replace("]", "")
        escaped = escaped.replace("{", "").replace("}", "")
        # Look-alikes for < and >, which matter in numbers
        escaped = escaped.replace("<", "\uff1c").replace(">", "\uff1e")
        # Remove other Mermaid-breaking characters
        escaped = escaped.replace("|", "-").replace("#", "").replace("&", "and")
        escaped = escaped.replace("`", "'").replace("\\", "/")
        escaped = escaped.replace(";", ",")
        # Replace multiple spaces with single space
        escaped = re.sub(r'\s+', ' ', escaped)
        # Plain dashes and no control characters; symbols such as ± and σ stay
        escaped = re.sub(r'[\u2010-\u2015\u2212]', '-', escaped)
        escaped = "".join(c for c in escaped if c.isprintable())
        # Trim whitespace
        escaped = escaped.strip()
        # Ensure we don't have empty result
        return escaped if escaped else "Node"
    
    def _sanitize_id(self, id: str) -> str:
        """Sanitize ID for Mermaid (no special chars)."""
        return id.replace("-", "_").replace(".", "_").replace(" ", "_")


# ============================================================================
# HTML Export
# ============================================================================

class HTMLExporter:
    """Export mind graph to interactive HTML."""
    
    def export(self, graph: MindGraph) -> str:
        """Export to interactive HTML with D3.js visualization."""
        
        # Prepare data for D3
        nodes_data = []
        for node in graph.nodes.values():
            nodes_data.append({
                "id": node.id,
                "label": _shorten(node.title, 60),
                "type": node.type.value,
                "description": node.description,
                "quote": node.properties.get("quote", ""),
                "pages": node.origin_pages
            })
        
        edges_data = []
        for edge in graph.edges.values():
            edges_data.append({
                "source": edge.source_id,
                "target": edge.target_id,
                "type": edge.type.value
            })
        
        title = html_lib.escape(graph.metadata.title)
        # "</script>" inside a string would end the script
        nodes_json, edges_json = (
            json.dumps(data).replace("</", "<\\/") for data in (nodes_data, edges_data)
        )
        
        html = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>{title}</title>
    <script src="https://d3js.org/d3.v7.min.js"></script>
    <style>
        body {{ font-family: Arial, sans-serif; margin: 0; padding: 20px; }}
        #graph {{ width: 100%; height: 600px; border: 1px solid #ccc; }}
        .node {{ cursor: pointer; }}
        .node circle {{ stroke: #fff; stroke-width: 2px; }}
        .node text {{ font-size: 10px; }}
        .link {{ stroke: #999; stroke-opacity: 0.6; }}
        #info {{ white-space: pre-wrap; padding: 10px; background: #f5f5f5; margin-top: 10px; }}
        .node-concept circle {{ fill: #4CAF50; }}
        .node-method circle {{ fill: #2196F3; }}
        .node-experiment circle {{ fill: #FF9800; }}
        .node-section circle {{ fill: #9C27B0; }}
        .node-figure circle {{ fill: #E91E63; }}
        .node-table circle {{ fill: #00BCD4; }}
        .node-question circle {{ fill: #FBC02D; }}
        .node-claim circle {{ fill: #673AB7; }}
        .node-result circle {{ fill: #009688; }}
        .node-limitation circle {{ fill: #795548; }}
        .node-dataset circle {{ fill: #607D8B; }}
        .node-paper circle {{ fill: #F44336; }}
    </style>
</head>
<body>
    <h1>{title}</h1>
    <div id="graph"></div>
    <div id="info">Click a node to see details</div>
    
    <script>
        const nodes = {nodes_json};
        const links = {edges_json};
        
        const width = document.getElementById('graph').clientWidth;
        const height = 600;
        
        const svg = d3.select('#graph')
            .append('svg')
            .attr('width', width)
            .attr('height', height);
        
        const simulation = d3.forceSimulation(nodes)
            .force('link', d3.forceLink(links).id(d => d.id).distance(100))
            .force('charge', d3.forceManyBody().strength(-200))
            .force('center', d3.forceCenter(width / 2, height / 2));
        
        const link = svg.append('g')
            .selectAll('line')
            .data(links)
            .join('line')
            .attr('class', 'link');
        
        const node = svg.append('g')
            .selectAll('g')
            .data(nodes)
            .join('g')
            .attr('class', d => 'node node-' + d.type)
            .call(d3.drag()
                .on('start', dragstarted)
                .on('drag', dragged)
                .on('end', dragended));
        
        node.append('circle')
            .attr('r', d => d.type === 'paper' ? 15 : 8);
        
        node.append('text')
            .attr('dx', 12)
            .attr('dy', 4)
            .text(d => d.label);
        
        node.on('click', (event, d) => {{
            document.getElementById('info').textContent =
                d.label + ' (' + d.type + ')\\n' + d.description +
                (d.quote ? '\\n\\n“' + d.quote + '” (p.' + d.pages.join(', ') + ')' : '');
        }});
        
        simulation.on('tick', () => {{
            link
                .attr('x1', d => d.source.x)
                .attr('y1', d => d.source.y)
                .attr('x2', d => d.target.x)
                .attr('y2', d => d.target.y);
            
            node.attr('transform', d => 'translate(' + d.x + ',' + d.y + ')');
        }});
        
        function dragstarted(event) {{
            if (!event.active) simulation.alphaTarget(0.3).restart();
            event.subject.fx = event.subject.x;
            event.subject.fy = event.subject.y;
        }}
        
        function dragged(event) {{
            event.subject.fx = event.x;
            event.subject.fy = event.y;
        }}
        
        function dragended(event) {{
            if (!event.active) simulation.alphaTarget(0);
            event.subject.fx = null;
            event.subject.fy = null;
        }}
    </script>
</body>
</html>"""
        
        return html


# ============================================================================
# Unified Exporter
# ============================================================================

class GraphExporter:
    """
    Unified exporter supporting multiple formats.
    """
    
    def __init__(self, graph: MindGraph):
        self.graph = graph
        self.json_exporter = JSONExporter()
        self.md_exporter = MarkdownExporter()
        self.mermaid_exporter = MermaidExporter()
        self.html_exporter = HTMLExporter()
    
    def export(
        self,
        format: str,
        output_path: str = None,
        **kwargs
    ) -> str:
        """
        Export graph to specified format.
        
        Args:
            format: "json", "markdown", "mermaid", "mermaid-mindmap", "mermaid-flowchart", "html"
            output_path: Optional path to save output
            **kwargs: Format-specific options
            
        Returns:
            Exported content as string
        """
        if format == "json":
            content = self.json_exporter.export(self.graph, **kwargs)
        elif format == "markdown":
            content = self.md_exporter.export(self.graph)
        elif format == "markdown-outline":
            content = self.md_exporter.export_outline(self.graph)
        elif format == "mermaid":
            content = self.mermaid_exporter.export_graph(self.graph, **kwargs)
        elif format == "mermaid-mindmap":
            content = self.mermaid_exporter.export_mindmap(self.graph)
        elif format == "mermaid-flowchart":
            content = self.mermaid_exporter.export_flowchart(self.graph, **kwargs)
        elif format == "html":
            content = self.html_exporter.export(self.graph)
        else:
            raise ValueError(f"Unknown format: {format}")
        
        if output_path:
            Path(output_path).write_text(content, encoding="utf-8")
        
        return content
    
    def export_all(self, output_dir: str):
        """Export to all formats."""
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)
        
        paper_id = self.graph.paper_id.replace("/", "_")
        
        # JSON
        (output_path / f"{paper_id}.json").write_text(
            self.export("json"), encoding="utf-8"
        )
        
        # Markdown
        (output_path / f"{paper_id}.md").write_text(
            self.export("markdown"), encoding="utf-8"
        )
        
        # Mermaid
        (output_path / f"{paper_id}_mindmap.mermaid").write_text(
            self.export("mermaid-mindmap"), encoding="utf-8"
        )
        (output_path / f"{paper_id}_flowchart.mermaid").write_text(
            self.export("mermaid-flowchart"), encoding="utf-8"
        )
        
        # HTML
        (output_path / f"{paper_id}.html").write_text(
            self.export("html"), encoding="utf-8"
        )
        
        print(f"Exported to {output_dir}/")


# ============================================================================
# Convenience Functions
# ============================================================================

def export_to_json(graph: MindGraph) -> str:
    """Export graph to JSON."""
    return JSONExporter().export(graph)


def export_to_markdown(graph: MindGraph) -> str:
    """Export graph to Markdown."""
    return MarkdownExporter().export(graph)


def export_to_mermaid(graph: MindGraph, style: str = "flowchart") -> str:
    """Export graph to Mermaid."""
    exporter = MermaidExporter()
    if style == "mindmap":
        return exporter.export_mindmap(graph)
    elif style == "flowchart":
        return exporter.export_flowchart(graph)
    else:
        return exporter.export_graph(graph)


def export_to_html(graph: MindGraph) -> str:
    """Export graph to interactive HTML."""
    return HTMLExporter().export(graph)
