"""Render editable Obsidian Canvas JSON from a shared DiagramLayout."""

from __future__ import annotations

import hashlib
import html
import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from .layout import DiagramLayout, LayoutOptions, branch_color, layout
from .layout.measure import TextMeasurer
from .model import Graph, Node
from .schema import safe_hex_color


def _id(prefix: str, value: str) -> str:
    digest = hashlib.sha1(f"{prefix}:{value}".encode()).hexdigest()[:12]
    return f"{prefix}-{digest}"


_MARKDOWN_SPECIAL = re.compile(r"([\\\[\]()!])")


def _html_text(value: Any) -> str:
    """Escape untrusted text used in markup or Markdown list items."""
    return _markdown_text(value, single_line=True)


def _markdown_text(value: Any, *, single_line: bool = False) -> str:
    """Escape label text emitted as Markdown in a Canvas card.

    Canvas text renders as Markdown and inline HTML is allowed there, so a
    label copied from an untrusted screenshot must not become live markup.
    ``single_line`` is used for list items, where a newline would split the item.
    """
    text = html.escape(str(value), quote=False).replace("\r\n", "\n").replace("\r", "\n")
    text = _MARKDOWN_SPECIAL.sub(r"\\\1", text)
    if single_line:
        return text.replace("\n", " ")
    return text


def _branch_text(
    node: Node | dict[str, Any],
    children: Mapping[str, Sequence[Node]],
    *,
    stop_ids: frozenset[str] | set[str] = frozenset(),
) -> str:
    lines = [f"# {_markdown_text(node['label'])}"]

    stack: list[tuple[Node, int]] = [
        (child, 0) for child in reversed(children[node["id"]]) if child["id"] not in stop_ids
    ]
    while stack:
        child, depth = stack.pop()
        lines.append("  " * depth + f"- {_markdown_text(child['label'], single_line=True)}")
        if child.get("description"):
            note = _markdown_text(child["description"], single_line=True)
            lines.append("  " * (depth + 1) + f"  - 备注：{note}")
        for grandchild in reversed(children[child["id"]]):
            if grandchild["id"] not in stop_ids:
                stack.append((grandchild, depth + 1))

    if node.get("description"):
        lines.extend(["", _markdown_text(node["description"])])
    return "\n".join(lines)


def _folded_lines(
    node: Node | dict[str, Any],
    children: Mapping[str, Sequence[Node]],
    *,
    stop_ids: frozenset[str] | set[str] = frozenset(),
) -> list[str]:
    """Descendant list (and own description) folded into a hybrid parent card.

    ``stop_ids`` are nodes that have independent cards of their own; their
    subtrees are skipped so every node is shown in exactly one card.
    """
    text = _branch_text(node, children, stop_ids=stop_ids)
    return text.split("\n", 1)[1].split("\n") if "\n" in text else []


def render_canvas(
    graph: Graph | Mapping[str, Any],
    plan: DiagramLayout | None = None,
    *,
    options: LayoutOptions | None = None,
    measurer: TextMeasurer | None = None,
) -> dict[str, Any]:
    # A Graph is already validated; the raw-dict entry point validates here so
    # the pipeline never pays for a second pass.
    graph = Graph.coerce(graph)
    plan = plan if plan is not None else layout(graph, options, measurer)
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []

    if graph.kind == "matrix":
        for quadrant in graph.quadrants:
            box = plan.boxes[quadrant.id]
            color = quadrant.palette_color
            items = []
            for item in quadrant.items:
                label = item if isinstance(item, str) else item["label"]
                items.append(f"- {_html_text(label)}")
                if isinstance(item, dict) and item.get("description"):
                    # Canvas keeps descriptions that Mermaid can only inline.
                    items.append(f"  - {_html_text(item['description'])}")
            header_color = safe_hex_color(quadrant.color, "#333333")
            text = (
                f'<span style="color:{header_color}"><strong>{_html_text(quadrant.label)}</strong></span>'
                + "\n\n"
                + "\n".join(items)
            )
            node = {
                "id": _id("node", quadrant.id),
                "type": "text",
                "text": text,
                "x": box.x,
                "y": box.y,
                "width": box.w,
                "height": box.h,
            }
            if color:
                node["color"] = color
            nodes.append(node)
    elif graph.kind == "mindmap":
        children = graph.children()
        root_id = graph.root
        root_node = graph.by_id[root_id]
        root_box = plan.boxes[root_id]
        root_canvas_id = _id("node", root_id)
        root_color = root_node.canvas_color or "4"
        nodes.append(
            {
                "id": root_canvas_id,
                "type": "text",
                "text": f"# {_markdown_text(root_node.label)}",
                "x": root_box.x,
                "y": root_box.y,
                "width": root_box.w,
                "height": root_box.h,
                "color": root_color,
            }
        )
        branches = children[root_id]
        if plan.strategy == "tree":
            nodes_by_id = graph.by_id
            branch_of: dict[str, int] = {}
            for index, branch in enumerate(branches):
                stack = [branch.id]
                while stack:
                    current = stack.pop()
                    branch_of[current] = index
                    stack.extend(child.id for child in children[current])
            for node_id, box in plan.boxes.items():
                if node_id == root_id:
                    continue
                node = nodes_by_id[node_id]
                color = node.canvas_color or branch_color(branch_of.get(node_id, 0))
                lines = [f"# {_markdown_text(node.label)}"]
                if plan.density == "hybrid":
                    lines.extend(_folded_lines(node, children, stop_ids=frozenset(plan.boxes)))
                elif node.description:
                    lines.extend(["", _markdown_text(node.description)])
                nodes.append(
                    {
                        "id": _id("node", node_id),
                        "type": "text",
                        "text": "\n".join(lines),
                        "x": box.x,
                        "y": box.y,
                        "width": box.w,
                        "height": box.h,
                        "color": color,
                    }
                )
            for edge_plan in plan.edges:
                color = nodes_by_id[edge_plan.to_id].canvas_color or branch_color(branch_of.get(edge_plan.to_id, 0))
                edges.append(
                    {
                        "id": _id("edge", f"{edge_plan.from_id}:{edge_plan.to_id}:{edge_plan.index}"),
                        "fromNode": _id("node", edge_plan.from_id),
                        "fromSide": edge_plan.from_side,
                        "toNode": _id("node", edge_plan.to_id),
                        "toSide": edge_plan.to_side,
                        "toEnd": "arrow",
                        "color": color,
                    }
                )
        else:
            for index, branch in enumerate(branches):
                box = plan.boxes[branch.id]
                edge_plan = plan.edges[index]
                color = branch.canvas_color or branch_color(index)
                node_canvas_id = _id("node", branch.id)
                nodes.append(
                    {
                        "id": node_canvas_id,
                        "type": "text",
                        "text": _branch_text(branch, children),
                        "x": box.x,
                        "y": box.y,
                        "width": box.w,
                        "height": box.h,
                        "color": color,
                    }
                )
                edges.append(
                    {
                        "id": _id("edge", f"{root_id}:{branch.id}"),
                        "fromNode": root_canvas_id,
                        "fromSide": edge_plan.from_side,
                        "toNode": node_canvas_id,
                        "toSide": edge_plan.to_side,
                        "toEnd": "arrow",
                        "color": color,
                    }
                )
    else:
        node_canvas_ids = {node.id: _id("node", node.id) for node in graph.nodes}
        for node in graph.nodes:
            box = plan.boxes[node.id]
            text = f"# {_markdown_text(node.label)}"
            if node.description:
                text += f"\n\n{_markdown_text(node.description)}"
            color = node.canvas_color
            item = {
                "id": node_canvas_ids[node.id],
                "type": "text",
                "text": text,
                "x": box.x,
                "y": box.y,
                "width": box.w,
                "height": box.h,
            }
            if color:
                item["color"] = color
            nodes.append(item)
        for index, edge in enumerate(graph.edges):
            edge_plan = plan.edges[index]
            item = {
                "id": _id("edge", f"{edge.from_id}:{edge.to_id}:{index}"),
                "fromNode": node_canvas_ids[edge.from_id],
                "fromSide": edge_plan.from_side,
                "toNode": node_canvas_ids[edge.to_id],
                "toSide": edge_plan.to_side,
                # JSON Canvas defaults toEnd to "arrow"; undirected edges must
                # opt out explicitly or they gain an arrowhead.
                "toEnd": "arrow" if edge.directed else "none",
            }
            if edge.label:
                item["label"] = edge.label
            if edge.color:
                item["color"] = edge.color
            edges.append(item)

    return {"nodes": nodes, "edges": edges}


def dumps_canvas(
    graph: dict[str, Any],
    plan: DiagramLayout | None = None,
    *,
    options: LayoutOptions | None = None,
    measurer: TextMeasurer | None = None,
) -> str:
    return (
        json.dumps(
            render_canvas(graph, plan, options=options, measurer=measurer),
            ensure_ascii=False,
            indent=2,
        )
        + "\n"
    )
