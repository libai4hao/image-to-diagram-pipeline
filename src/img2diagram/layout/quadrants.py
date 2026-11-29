"""2x2 matrix placement with content-aware column widths and row heights."""

from __future__ import annotations

from typing import Any

from ..schema import int_field
from .contract import Box, DiagramLayout, LayoutOptions, bounding_box
from .measure import HeuristicMeasurer, TextMeasurer

_COLUMNS = (("top-left", "bottom-left"), ("top-right", "bottom-right"))
_ROWS = (("top-left", "top-right"), ("bottom-left", "bottom-right"))


def plan_quadrants(
    graph: dict[str, Any],
    options: LayoutOptions | None = None,
    measurer: TextMeasurer | None = None,
) -> DiagramLayout:
    options = options or LayoutOptions()
    measurer = measurer or HeuristicMeasurer(text_scale=options.text_scale)
    default_w, default_h = options.matrix_size
    origin_x, origin_y = options.matrix_origin
    gutter_x, gutter_y = options.matrix_gutter

    by_position = {q["position"]: q for q in graph["quadrants"]}
    sizes: dict[str, tuple[int, int]] = {}
    for position, quadrant in by_position.items():
        width = int_field(quadrant, "width", default_w)
        height = int_field(quadrant, "height", default_h)
        if options.fit == "grow":
            items = [
                item if isinstance(item, str) else item["label"]
                for item in quadrant["items"]
            ]
            description = "\n".join(f"- {item}" for item in items)
            _, needed = measurer.card_size(quadrant["label"], description, width=width)
            height = max(height, needed)
        sizes[position] = (width, height)

    col_width = [max(sizes[p][0] for p in column) for column in _COLUMNS]
    row_height = [max(sizes[p][1] for p in row) for row in _ROWS]
    col_x = [origin_x, origin_x + col_width[0] + gutter_x]
    row_y = [origin_y, origin_y + row_height[0] + gutter_y]

    boxes: dict[str, Box] = {}
    for quadrant in graph["quadrants"]:
        position = quadrant["position"]
        col = 0 if position in _COLUMNS[0] else 1
        row = 0 if position in _ROWS[0] else 1
        w, h = sizes[position]
        boxes[quadrant["id"]] = Box(col_x[col], row_y[row], w, h)
    return DiagramLayout(
        kind="matrix",
        strategy="quadrants",
        boxes=boxes,
        edges=[],
        bounds=bounding_box(boxes),
    )
