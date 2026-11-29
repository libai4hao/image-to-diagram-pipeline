"""Render structured graphs to Mermaid mindmap, flowchart, or matrix syntax."""

from __future__ import annotations

import hashlib
import html
import re
from typing import Any

from .schema import child_map, safe_hex_color, validate_graph

_MM_CONTROL = re.compile(r"[\r\n]+")
_MM_STRUCTURAL = re.compile(r"[()\[\]{}|`]")
_MM_SHAPE_CHARS = str.maketrans({"(": "（", ")": "）", "[": "［", "]": "］", "{": "｛", "}": "｝"})


def _escape(text: Any) -> str:
    """Escape label text so it cannot break out of a Mermaid label."""
    value = _MM_CONTROL.sub("\n", str(text))
    value = html.escape(value, quote=True)
    return value.replace("\n", "<br/>")


def _mindmap_root_label(text: Any) -> str:
    """The root sits inside ``root((...))``, so its own parens must be neutralised."""
    return _escape(text).translate(_MM_SHAPE_CHARS)


def _mindmap_label(text: Any) -> str:
    """Quote mindmap text that would otherwise be read as a shape delimiter."""
    raw = str(text)
    escaped = _escape(raw)
    if _MM_STRUCTURAL.search(raw):
        return f'"{escaped}"'
    return escaped


def _mermaid_ids(graph: dict[str, Any]) -> dict[str, str]:
    """Map original node ids to collision-free, keyword-safe Mermaid ids.

    Every id is prefixed with ``n_``. Mermaid reserves ``end`` (and treats
    ``graph``, ``subgraph``, ``style``, ``class``, ``click`` specially), and
    bare numeric-prefixed identifiers are invalid; a uniform prefix removes
    both classes of failure instead of special-casing each keyword.

    ``node-1`` and ``node_1`` still both sanitise to ``node_1`` after the
    prefix, so a short hash of the original id is appended on collision.
    """
    mapping: dict[str, str] = {}
    used: set[str] = set()
    for node in graph["nodes"]:
        base = re.sub(r"[^A-Za-z0-9_]", "_", node["id"]).strip("_") or "node"
        base = f"n_{base}"
        candidate = base
        if candidate in used:
            digest = hashlib.sha1(node["id"].encode()).hexdigest()[:6]
            candidate = f"{base}_{digest}"
            suffix = 1
            while candidate in used:
                candidate = f"{base}_{digest}_{suffix}"
                suffix += 1
        used.add(candidate)
        mapping[node["id"]] = candidate
    return mapping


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
                card_label = "<b>" + _escape(quadrant["label"]) + "</b>"
                if item_lines:
                    card_label += "<br/>" + "<br/>".join(_escape(text) for text in item_lines)
                lines.append(f'    {positions[position]}["{card_label}"]')
            lines.append("  end")
        for quadrant in graph["quadrants"]:
            qid = positions[quadrant["position"]]
            fill = safe_hex_color(quadrant.get("fill"), "#F7F7F7")
            stroke = safe_hex_color(quadrant.get("color"), "#777777")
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
        root_label = _mindmap_root_label(next(n["label"] for n in graph["nodes"] if n["id"] == root))
        lines = ["```mermaid", "mindmap", f"  root(({root_label}))"]

        def walk(parent_id: str, depth: int) -> None:
            for node in children[parent_id]:
                lines.append("  " * (depth + 1) + _mindmap_label(node["label"]))
                walk(node["id"], depth + 1)

        walk(root, 1)
        lines.append("```")
        return f"# {title}\n\n" + "\n".join(lines) + "\n"

    direction = graph.get("direction", "LR")
    if direction not in {"LR", "RL", "TB", "BT"}:
        direction = "LR"
    node_ids = _mermaid_ids(graph)
    lines = ["```mermaid", f"flowchart {direction}"]
    for node in graph["nodes"]:
        node_id = node_ids[node["id"]]
        shape = node.get("shape", "rect")
        label = _escape(node["label"])
        if shape == "round":
            lines.append(f'  {node_id}(("{label}"))')
        elif shape == "pill":
            lines.append(f'  {node_id}(["{label}"])')
        elif shape == "diamond":
            lines.append(f'  {node_id}{{"{label}"}}')
        else:
            lines.append(f'  {node_id}["{label}"]')
    for edge in graph.get("edges", []):
        source = node_ids[edge["from"]]
        target = node_ids[edge["to"]]
        label = edge.get("label")
        directed = edge.get("directed", True)
        if label:
            # `-->|"text"|` is always an arrow, so undirected labelled edges
            # need the plain link form `---|"text"|`; warnings promise no arrow.
            arrow = "-->" if directed else "---"
            lines.append(f'  {source} {arrow}|"{_escape(label)}"| {target}')
        elif directed:
            lines.append(f"  {source} --> {target}")
        else:
            lines.append(f"  {source} --- {target}")
    lines.append("```")
    return f"# {title}\n\n" + "\n".join(lines) + "\n"
