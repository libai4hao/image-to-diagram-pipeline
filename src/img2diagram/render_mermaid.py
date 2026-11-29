"""Render structured graphs to Mermaid mindmap, flowchart, or matrix syntax."""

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
    if graph["kind"] == "matrix":
        positions = {
            "top-left": "TL",
            "top-right": "TR",
            "bottom-left": "BL",
            "bottom-right": "BR",
        }
        quadrants = {item["position"]: item for item in graph["quadrants"]}
        lines = ["```mermaid", "flowchart TB"]
        rows = (
            ("top_row", ("top-left", "top-right")),
            ("bottom_row", ("bottom-left", "bottom-right")),
        )
        for row_id, row_positions in rows:
            lines.extend([f'  subgraph {row_id}[" "]', "    direction LR"])
            for position in row_positions:
                quadrant = quadrants[position]
                item_lines = []
                for index, item in enumerate(quadrant["items"], 1):
                    label = item if isinstance(item, str) else item["label"]
                    item_lines.append(f"{index}. {label}")
                card_label = "<b>" + _quote(quadrant["label"]) + "</b>"
                if item_lines:
                    card_label += "<br/>" + "<br/>".join(_quote(text) for text in item_lines)
                lines.append(f'    {positions[position]}["{card_label}"]')
            lines.append("  end")
        for quadrant in graph["quadrants"]:
            qid = positions[quadrant["position"]]
            fill = quadrant.get("fill", "#F7F7F7")
            stroke = quadrant.get("color", "#777777")
            lines.append(f"  style {qid} fill:{fill},stroke:{stroke},color:#202020")
        lines.extend([
            "  style top_row fill:transparent,stroke:transparent",
            "  style bottom_row fill:transparent,stroke:transparent",
            "```",
        ])
        return f"# {title}\n\n" + "\n".join(lines) + "\n"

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
