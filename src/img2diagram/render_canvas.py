"""Render editable Obsidian Canvas JSON."""

from __future__ import annotations

import hashlib
import html
import json
import math
from typing import Any

from .layout import plan_positions
from .schema import canvas_color, child_map, int_field, safe_hex_color, validate_graph


def _id(prefix: str, value: str) -> str:
    digest = hashlib.sha1(f"{prefix}:{value}".encode()).hexdigest()[:12]
    return f"{prefix}-{digest}"


def _html_text(value: Any) -> str:
    """Escape text that the renderer places inside its own HTML markup.

    Matrix cards join entries with ``<br/>``/line breaks, so an embedded newline
    would break the list; collapse it to a space.
    """
    text = html.escape(str(value), quote=True)
    return text.replace("\r", " ").replace("\n", " ")


def _markdown_text(value: Any, *, single_line: bool = False) -> str:
    """Escape label text that is emitted as Markdown in a Canvas card.

    Canvas text is rendered as Markdown and inline HTML is allowed there, so a
    label copied from an untrusted screenshot must not become live markup.
    ``single_line`` is used for list items, where a newline would split the item.
    """
    text = html.escape(str(value), quote=False).replace("\r\n", "\n").replace("\r", "\n")
    if single_line:
        return text.replace("\n", " ")
    return text


def _branch_text(node: dict[str, Any], children: dict[str, list[dict[str, Any]]]) -> str:
    lines = [f"# {_markdown_text(node['label'])}"]

    def walk(parent_id: str, depth: int) -> None:
        for child in children[parent_id]:
            lines.append("  " * depth + f"- {_markdown_text(child['label'], single_line=True)}")
            if child.get("description"):
                note = _markdown_text(child["description"], single_line=True)
                lines.append("  " * (depth + 1) + f"  - 备注：{note}")
            walk(child["id"], depth + 1)

    walk(node["id"], 0)
    if node.get("description"):
        lines.extend(["", _markdown_text(node["description"])])
    return "\n".join(lines)


def _mindmap_positions(branches: list[dict[str, Any]]) -> dict[str, tuple[int, int, int, int, str, str]]:
    """Readable radial layout with fixed compass sectors and branch colors."""
    # x, y, width, height, attachment side from the root
    presets = [
        (240, 80, 560, 360, "top", "6"),       # upper-left
        (1650, 100, 620, 420, "top", "5"),     # upper-right
        (80, 620, 600, 420, "left", "3"),      # left-upper
        (1840, 650, 520, 310, "right", "5"),   # right-upper
        (60, 1120, 610, 340, "left", "4"),    # left-lower
        (1860, 1090, 520, 280, "right", "3"), # right-lower
        (330, 1570, 620, 350, "bottom", "4"), # bottom-left
        (1680, 1500, 700, 220, "bottom", "2"),# bottom-right
        (1040, 1770, 520, 220, "bottom", "1"),# bottom-center
    ]
    result: dict[str, tuple[int, int, int, int, str, str]] = {}
    for index, node in enumerate(branches):
        if index < len(presets):
            x, y, w, h, side, color = presets[index]
        else:
            angle = 2 * math.pi * index / max(1, len(branches))
            x = int(1180 + 1050 * math.cos(angle))
            y = int(950 + 850 * math.sin(angle))
            w, h, side, color = 520, 300, "right", "5"
        result[node["id"]] = (x, y, w, h, side, color)
    return result


def _connection_sides(
    source: tuple[int, int, int, int],
    target: tuple[int, int, int, int],
    fallback: tuple[str, str],
) -> tuple[str, str]:
    """Pick attachment sides from the final geometry, not from topology order."""
    sx, sy, sw, sh = source
    tx, ty, tw, th = target
    dx = (tx + tw / 2) - (sx + sw / 2)
    dy = (ty + th / 2) - (sy + sh / 2)
    if abs(dx) >= abs(dy) and abs(dx) >= 1:
        return ("right", "left") if dx >= 0 else ("left", "right")
    if abs(dy) >= 1:
        return ("bottom", "top") if dy >= 0 else ("top", "bottom")
    # Coincident centres: fall back to the reading direction of the layout.
    return fallback


def render_canvas(graph: dict[str, Any]) -> dict[str, Any]:
    validate_graph(graph)
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []

    if graph["kind"] == "matrix":
        positions = {
            "top-left": (60, 70),
            "top-right": (620, 70),
            "bottom-left": (60, 550),
            "bottom-right": (620, 550),
        }
        for quadrant in graph["quadrants"]:
            x, y = positions[quadrant["position"]]
            color = canvas_color(quadrant.get("canvas_color"))
            items = []
            for item in quadrant["items"]:
                label = item if isinstance(item, str) else item["label"]
                items.append(f"- {_html_text(label)}")
            header_color = safe_hex_color(quadrant.get("color"), "#333333")
            text = (
                f'<span style="color:{header_color}"><strong>{_html_text(quadrant["label"])}</strong></span>'
                + "\n\n"
                + "\n".join(items)
            )
            node = {
                "id": _id("node", quadrant["id"]),
                "type": "text",
                "text": text,
                "x": x,
                "y": y,
                "width": int_field(quadrant, "width", 500),
                "height": int_field(quadrant, "height", 420),
            }
            if color:
                node["color"] = color
            nodes.append(node)
    elif graph["kind"] == "mindmap":
        children = child_map(graph)
        root_id = graph["root"]
        root_node = next(n for n in graph["nodes"] if n["id"] == root_id)
        root_canvas_id = _id("node", root_id)
        root_color = canvas_color(root_node.get("color")) or "4"
        nodes.append({
            "id": root_canvas_id,
            "type": "text",
            "text": f"# {_markdown_text(root_node['label'])}",
            "x": int_field(root_node, "x", 1050),
            "y": int_field(root_node, "y", 860),
            "width": int_field(root_node, "width", 430),
            "height": int_field(root_node, "height", 150),
            "color": root_color,
        })
        branches = children[root_id]
        positions = _mindmap_positions(branches)
        for branch in branches:
            x, y, width, height, side, color = positions[branch["id"]]
            x = int_field(branch, "x", x)
            y = int_field(branch, "y", y)
            width = int_field(branch, "width", width)
            height = int_field(branch, "height", height)
            branch_color = canvas_color(branch.get("color")) or color
            node_canvas_id = _id("node", branch["id"])
            nodes.append({
                "id": node_canvas_id,
                "type": "text",
                "text": _branch_text(branch, children),
                "x": x,
                "y": y,
                "width": width,
                "height": height,
                "color": branch_color,
            })
            root_side = {"top": "top", "bottom": "bottom", "left": "left", "right": "right"}[side]
            opposite = {"top": "bottom", "bottom": "top", "left": "right", "right": "left"}[side]
            edges.append({
                "id": _id("edge", f"{root_id}:{branch['id']}"),
                "fromNode": root_canvas_id,
                "fromSide": root_side,
                "toNode": node_canvas_id,
                "toSide": opposite,
                "toEnd": "arrow",
                "color": branch_color,
            })
    else:
        # Explicit coordinates win. Otherwise lay out acyclic graphs by topology
        # and cyclic graphs on a plain grid, since topological ranking cannot
        # express a loop. Edge sides always follow the final geometry.
        node_canvas_ids = {n["id"]: _id("node", n["id"]) for n in graph["nodes"]}
        plan = plan_positions(graph)
        geometry: dict[str, tuple[int, int, int, int]] = {}
        for node in graph["nodes"]:
            x, y = plan.positions[node["id"]]
            width = int_field(node, "width", 300)
            height = int_field(node, "height", 120)
            geometry[node["id"]] = (x, y, width, height)
            text = f"# {_markdown_text(node['label'])}"
            if node.get("description"):
                text += f"\n\n{_markdown_text(node['description'])}"
            color = canvas_color(node.get("color"))
            item = {
                "id": node_canvas_ids[node["id"]],
                "type": "text",
                "text": text,
                "x": x,
                "y": y,
                "width": width,
                "height": height,
            }
            if color:
                item["color"] = color
            nodes.append(item)
        for index, edge in enumerate(graph.get("edges", [])):
            fallback = plan.fallback_sides(edge["from"], edge["to"])
            from_side, to_side = _connection_sides(
                geometry[edge["from"]], geometry[edge["to"]], fallback
            )
            item = {
                "id": _id("edge", f"{edge['from']}:{edge['to']}:{index}"),
                "fromNode": node_canvas_ids[edge["from"]],
                "fromSide": from_side,
                "toNode": node_canvas_ids[edge["to"]],
                "toSide": to_side,
                # JSON Canvas defaults toEnd to "arrow"; undirected edges must
                # opt out explicitly or they gain an arrowhead.
                "toEnd": "arrow" if edge.get("directed", True) else "none",
            }
            if edge.get("label"):
                item["label"] = edge["label"]
            if edge.get("color"):
                item["color"] = edge["color"]
            edges.append(item)

    return {"nodes": nodes, "edges": edges}


def dumps_canvas(graph: dict[str, Any]) -> str:
    return json.dumps(render_canvas(graph), ensure_ascii=False, indent=2) + "\n"
