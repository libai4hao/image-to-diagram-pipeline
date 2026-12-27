"""Mindmap placement: compass sectors, balanced columns, or per-node trees.

``density='branch'`` (default) keeps one card per first-level branch. Up to nine
branches use the historical compass presets, now derived relative to the root
box so an explicitly-positioned root no longer drifts from the fallback ring.
More than nine branches switch to a balanced two-column stack that cannot
collide regardless of branch count.

``density='node'`` / ``'hybrid'`` give independent cards to every node (or to
nodes down to ``hybrid_depth``) using a tidy block tree whose subtree heights
come from the shared text measurer.
"""

from __future__ import annotations

import math
from typing import Any

from ..schema import child_map, int_field
from .contract import Box, DiagramLayout, EdgePlan, LayoutOptions, bounding_box, facing_sides
from .measure import HeuristicMeasurer, TextMeasurer

# x, y, width, height, attachment side from the root, branch colour.
# Offsets are relative to the historical default root origin (1050, 860).
_ROOT_ORIGIN = (1050, 860)
_PRESETS = [
    (240, 80, 560, 360, "top", "6"),
    (1650, 100, 620, 420, "top", "5"),
    (80, 620, 600, 420, "left", "3"),
    (1840, 650, 520, 310, "right", "5"),
    (60, 1120, 610, 340, "left", "4"),
    (1860, 1090, 520, 280, "right", "3"),
    (330, 1570, 620, 350, "bottom", "4"),
    (1680, 1500, 700, 220, "bottom", "2"),
    (1040, 1770, 520, 220, "bottom", "1"),
]
_OPPOSITE = {"top": "bottom", "bottom": "top", "left": "right", "right": "left"}


def branch_color(index: int) -> str:
    if index < len(_PRESETS):
        return _PRESETS[index][5]
    return "5"


def _preset(index: int, total: int) -> tuple[int, int, int, int, str]:
    if index < len(_PRESETS):
        x, y, w, h, side, _ = _PRESETS[index]
        return x - _ROOT_ORIGIN[0], y - _ROOT_ORIGIN[1], w, h, side
    angle = 2 * math.pi * index / max(1, total)
    return (
        int(1050 * math.cos(angle)),
        int(850 * math.sin(angle)),
        520,
        300,
        "right",
    )


def _subtree_lines(
    node: dict[str, Any], children: dict[str, list[dict[str, Any]]], stop_ids: set[str] | frozenset[str] = frozenset()
) -> list[str]:
    """Descendant lines; subtrees rooted at ``stop_ids`` are skipped.

    In hybrid mode the independent nodes have cards of their own, so folding
    them into an ancestor too would show the same node twice. Every node
    therefore belongs to exactly one card: a node at ``hybrid_depth`` folds all
    of its descendants, shallower nodes only fold what has no card of its own
    (for depth < hybrid_depth that is just their own description).
    """
    lines: list[str] = []
    stack: list[tuple[dict[str, Any], int]] = [
        (child, 0) for child in reversed(children[node["id"]]) if child["id"] not in stop_ids
    ]
    while stack:
        child, depth = stack.pop()
        lines.append("  " * depth + child["label"])
        if child.get("description"):
            lines.append("  " * (depth + 1) + "备注：" + child["description"])
        for grandchild in reversed(children[child["id"]]):
            if grandchild["id"] not in stop_ids:
                stack.append((grandchild, depth + 1))
    if node.get("description"):
        lines.append(node["description"])
    return lines


def _root_box(graph: dict[str, Any]) -> Box:
    root_node = next(n for n in graph["nodes"] if n["id"] == graph["root"])
    return Box(
        int_field(root_node, "x", _ROOT_ORIGIN[0]),
        int_field(root_node, "y", _ROOT_ORIGIN[1]),
        int_field(root_node, "width", 430),
        int_field(root_node, "height", 150),
    )


def _attachment(root: Box, branch: Box, preferred: str) -> tuple[str, str]:
    """Keep the preset feel when it still matches, otherwise face the card.

    The compass presets describe the historical ring; a model-supplied ``x``/``y``
    can move a card to the opposite side without changing its preset index, so
    the preset is only kept while the card is actually on that side.
    """
    if preferred in {"top", "bottom"}:
        aligned = branch.cy < root.cy if preferred == "top" else branch.cy > root.cy
    else:
        aligned = branch.cx < root.cx if preferred == "left" else branch.cx > root.cx
    if aligned:
        return preferred, _OPPOSITE[preferred]
    return facing_sides(root, branch, (preferred, _OPPOSITE[preferred]))


def _compass(
    graph: dict[str, Any],
    children: dict[str, list[dict[str, Any]]],
    root_box: Box,
    branches: list[dict[str, Any]],
    options: LayoutOptions,
    measurer: TextMeasurer,
) -> DiagramLayout:
    boxes: dict[str, Box] = {graph["root"]: root_box}
    plans: list[EdgePlan] = []
    warnings: list[str] = []
    for index, branch in enumerate(branches):
        dx, dy, w, h, side = _preset(index, len(branches))
        width = int_field(branch, "width", w)
        height = int_field(branch, "height", h)
        needed = measurer.card_size(branch["label"], "\n".join(_subtree_lines(branch, children)), width=width)[1]
        if options.fit == "grow":
            height = max(height, needed)
        elif needed > height:
            warnings.append(f"分支 {branch['id']} 的文本可能超出 strict 固定高度")
        box = Box(
            int_field(branch, "x", root_box.x + dx),
            int_field(branch, "y", root_box.y + dy),
            width,
            height,
        )
        boxes[branch["id"]] = box
        from_side, to_side = _attachment(root_box, box, side)
        plans.append(EdgePlan(index, from_side, to_side))
    return DiagramLayout(
        kind="mindmap",
        strategy="compass",
        boxes=boxes,
        edges=plans,
        bounds=bounding_box(boxes),
        warnings=warnings,
    )


def _has_overlap(boxes: dict[str, Box]) -> bool:
    items = list(boxes.values())
    return any(left.overlaps(right) for index, left in enumerate(items) for right in items[index + 1 :])


def _balanced(
    graph: dict[str, Any],
    children: dict[str, list[dict[str, Any]]],
    root_box: Box,
    branches: list[dict[str, Any]],
    options: LayoutOptions,
    measurer: TextMeasurer,
) -> DiagramLayout:
    width = options.mindmap_branch_width
    gutter = options.mindmap_gutter
    heights = [measurer.card_size(b["label"], "\n".join(_subtree_lines(b, children)), width=width)[1] for b in branches]
    left: list[int] = []
    right: list[int] = []
    lh = rh = 0
    for index, height in enumerate(heights):
        if lh <= rh:
            left.append(index)
            lh += height + gutter
        else:
            right.append(index)
            rh += height + gutter
    span = max(lh - gutter if left else 0, rh - gutter if right else 0)
    top = root_box.cy - span / 2
    boxes: dict[str, Box] = {graph["root"]: root_box}
    plans: list[EdgePlan] = []
    cursor = top
    for index in left:
        h = heights[index]
        boxes[branches[index]["id"]] = Box(int(root_box.x - options.mindmap_hgap - width), int(cursor), width, h)
        plans.append(EdgePlan(index, "left", "right"))
        cursor += h + gutter
    cursor = top
    for index in right:
        h = heights[index]
        boxes[branches[index]["id"]] = Box(int(root_box.right + options.mindmap_hgap), int(cursor), width, h)
        plans.append(EdgePlan(index, "right", "left"))
        cursor += h + gutter
    plans.sort(key=lambda plan: plan.index)
    warnings: list[str] = []
    ignored = [branch["id"] for branch in branches if branch.get("x") is not None or branch.get("y") is not None]
    if ignored:
        warnings.append("分支数超过罗盘预设，已改用双列堆叠布局，忽略分支显式坐标：" + ", ".join(ignored))
    ignored_sizes = [
        branch["id"] for branch in branches if branch.get("width") is not None or branch.get("height") is not None
    ]
    if ignored_sizes:
        warnings.append("双列堆叠布局按文本重新计算尺寸，忽略分支显式尺寸：" + ", ".join(ignored_sizes))
    return DiagramLayout(
        kind="mindmap",
        strategy="balanced",
        boxes=boxes,
        edges=plans,
        bounds=bounding_box(boxes),
        warnings=warnings,
    )


def _tree(
    graph: dict[str, Any],
    children: dict[str, list[dict[str, Any]]],
    root_box: Box,
    options: LayoutOptions,
    measurer: TextMeasurer,
) -> DiagramLayout:
    depth: dict[str, int] = {graph["root"]: 0}
    stack = [graph["root"]]
    while stack:
        current = stack.pop()
        for child in children[current]:
            depth[child["id"]] = depth[current] + 1
            stack.append(child["id"])
    limit = options.hybrid_depth if options.density == "hybrid" else math.inf
    independent = {nid for nid, d in depth.items() if d <= limit}
    width = options.mindmap_branch_width
    gutter = options.mindmap_gutter
    nodes_by_id = {n["id"]: n for n in graph["nodes"]}
    widths = {nid: (root_box.w if nid == graph["root"] else width) for nid in independent}
    height: dict[str, int] = {}
    root_measured = 0
    for nid in independent:
        node = nodes_by_id[nid]
        # 根卡片只渲染标题；hybrid 下独立成卡的子节点不再重复折叠进祖先卡片。
        if options.density == "node" or nid == graph["root"]:
            folded = ""
        else:
            stop_ids = independent if options.density == "hybrid" else frozenset()
            folded = "\n".join(_subtree_lines(node, children, stop_ids))
        measured = measurer.card_size(node["label"], folded, width=widths[nid])[1]
        if nid == graph["root"]:
            root_measured = measured
            height[nid] = max(root_box.h, measured) if options.fit == "grow" else root_box.h
        else:
            height[nid] = measured
    kids = {nid: [c["id"] for c in children[nid] if c["id"] in independent] for nid in independent}
    post_order: list[str] = []
    stack = [graph["root"]]
    while stack:
        current = stack.pop()
        post_order.append(current)
        stack.extend(kids[current])
    block: dict[str, int] = {}
    for nid in reversed(post_order):
        if not kids[nid]:
            block[nid] = height[nid]
        else:
            block[nid] = max(height[nid], sum(block[c] for c in kids[nid]) + gutter * (len(kids[nid]) - 1))

    boxes: dict[str, Box] = {}
    plans: list[EdgePlan] = []
    column_step = max(width, root_box.w) + options.mindmap_hgap
    # Frames of [node_id, depth, cursor_top, child_index]; iterative to avoid RecursionError.
    frames: list[list[Any]] = [[graph["root"], 0, root_box.y, 0]]
    while frames:
        frame = frames[-1]
        nid, d, cursor, child_index = frame
        if child_index == 0:
            y = cursor + (block[nid] - height[nid]) / 2
            boxes[nid] = Box(root_box.x + d * column_step, int(y), widths[nid], height[nid])
        if child_index >= len(kids[nid]):
            frames.pop()
            continue
        child = kids[nid][child_index]
        frame[2] = cursor + block[child] + gutter
        frame[3] = child_index + 1
        plans.append(EdgePlan(len(plans), "right", "left", from_id=nid, to_id=child))
        frames.append([child, d + 1, cursor, 0])
    warnings: list[str] = []
    if options.fit == "strict" and root_measured > root_box.h:
        warnings.append(f"根节点 {graph['root']} 的文本可能超出 strict 固定高度")
    ignored = [
        node["id"]
        for node in graph["nodes"]
        if node["id"] != graph["root"] and (node.get("x") is not None or node.get("y") is not None)
    ]
    if ignored:
        warnings.append(
            f"density='{options.density}' 按树结构重新放置节点，忽略非根节点显式坐标：" + ", ".join(ignored)
        )
    ignored_sizes = [
        node["id"]
        for node in graph["nodes"]
        if node["id"] != graph["root"] and (node.get("width") is not None or node.get("height") is not None)
    ]
    if ignored_sizes:
        warnings.append(
            f"density='{options.density}' 按树结构重新计算尺寸，忽略非根节点显式尺寸：" + ", ".join(ignored_sizes)
        )
    return DiagramLayout(
        kind="mindmap",
        strategy="tree",
        boxes=boxes,
        edges=plans,
        bounds=bounding_box(boxes),
        density=options.density,
        warnings=warnings,
    )


def plan_compass(
    graph: dict[str, Any],
    options: LayoutOptions | None = None,
    measurer: TextMeasurer | None = None,
) -> DiagramLayout:
    options = options or LayoutOptions()
    measurer = measurer or HeuristicMeasurer(text_scale=options.text_scale)
    children = child_map(graph)
    root_box = _root_box(graph)
    branches = children[graph["root"]]
    if options.density in {"node", "hybrid"}:
        return _tree(graph, children, root_box, options, measurer)
    if len(branches) <= len(_PRESETS):
        plan = _compass(graph, children, root_box, branches, options, measurer)
        if _has_overlap(plan.boxes):
            if options.fit == "grow":
                fallback = _balanced(graph, children, root_box, branches, options, measurer)
                # A layout that silently moves every card is exactly the kind of
                # degradation the layout contract promises to report.
                fallback.warnings.insert(0, "一级分支卡片重叠，已改用双列堆叠布局")
                return fallback
            plan.warnings.append("fit='strict' 下分支卡片重叠，已保留显式尺寸")
        return plan
    return _balanced(graph, children, root_box, branches, options, measurer)
