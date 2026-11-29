"""Compass-sector mindmap placement (one card per first-level branch).

0.4.0 keeps the historical presets byte-for-byte; the balanced radial layout
and per-node density arrive in M4. Presets are absolute for now (the known
centre drift for >9 branches is tracked there too).
"""

from __future__ import annotations

import math
from typing import Any

from ..schema import child_map, int_field
from .contract import Box, DiagramLayout, EdgePlan, LayoutOptions, bounding_box

# x, y, width, height, attachment side from the root, branch colour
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
        return x, y, w, h, side
    angle = 2 * math.pi * index / max(1, total)
    return (
        int(1180 + 1050 * math.cos(angle)),
        int(950 + 850 * math.sin(angle)),
        520,
        300,
        "right",
    )


def plan_compass(
    graph: dict[str, Any],
    options: LayoutOptions | None = None,
    measurer: Any = None,
) -> DiagramLayout:
    options = options or LayoutOptions()
    children = child_map(graph)
    root_id = graph["root"]
    root_node = next(n for n in graph["nodes"] if n["id"] == root_id)
    boxes: dict[str, Box] = {
        root_id: Box(
            int_field(root_node, "x", 1050),
            int_field(root_node, "y", 860),
            int_field(root_node, "width", 430),
            int_field(root_node, "height", 150),
        )
    }
    branches = children[root_id]
    plans: list[EdgePlan] = []
    for index, branch in enumerate(branches):
        x, y, w, h, side = _preset(index, len(branches))
        boxes[branch["id"]] = Box(
            int_field(branch, "x", x),
            int_field(branch, "y", y),
            int_field(branch, "width", w),
            int_field(branch, "height", h),
        )
        plans.append(EdgePlan(index, side, _OPPOSITE[side]))
    return DiagramLayout(
        kind="mindmap",
        strategy="compass",
        boxes=boxes,
        edges=plans,
        bounds=bounding_box(boxes),
    )
