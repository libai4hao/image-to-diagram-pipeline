"""Render structured graphs to Mermaid mindmap or flowchart syntax."""

from __future__ import annotations

import re
from typing import Any

from .schema import child_map, validate_graph


def _mermaid_id(raw: str) -> str:
    value = re.sub(r"[^A-Za-z0-9_]", "_", raw)
    if not value or value[0].isdigit():
        value = "n_" + value
    return value


def _quote(label: str) -> str:
    return label.replace('"', '\\"').replace("\n", "<br/>")


def render_mermaid(graph: dict[str, Any]) -> str:
    validate_graph(graph)
    title = graph.get("title", "Diagram")
    if graph["kind"] == "mindmap":
        children = child_map(graph)
        root = graph["root"]
        root_label = _quote(next(n["label"] for n in graph["nodes"] if n["id"] == root))
        lines = ["```mermaid", "mindmap", f"  root(({root_label}))"]

        def walk(parent_id: str, depth: int) -> None:
            for node in children[parent_id]:
                label = _quote(node["label"])
                lines.append("  " * (depth + 1) + label)
                walk(node["id"], depth + 1)

        walk(root, 1)
        lines.append("```")
        return f"# {title}\n\n" + "\n".join(lines) + "\n"

    direction = graph.get("direction", "LR")
    if direction not in {"LR", "RL", "TB", "BT"}:
        direction = "LR"
    lines = ["```mermaid", f"flowchart {direction}"]
    for node in graph["nodes"]:
        node_id = _mermaid_id(node["id"])
        shape = node.get("shape", "rect")
        label = _quote(node["label"])
        if shape == "round":
            lines.append(f'  {node_id}(("{label}"))')
        elif shape == "pill":
            lines.append(f'  {node_id}(["{label}"])')
        elif shape == "diamond":
            lines.append(f'  {node_id}{{"{label}"}}')
        else:
            lines.append(f'  {node_id}["{label}"]')
    for edge in graph.get("edges", []):
        source = _mermaid_id(edge["from"])
        target = _mermaid_id(edge["to"])
        label = edge.get("label")
        if label:
            lines.append(f'  {source} -->|"{_quote(label)}"| {target}')
        elif edge.get("directed", True):
            lines.append(f"  {source} --> {target}")
        else:
            lines.append(f"  {source} --- {target}")
    lines.append("```")
    return f"# {title}\n\n" + "\n".join(lines) + "\n"
