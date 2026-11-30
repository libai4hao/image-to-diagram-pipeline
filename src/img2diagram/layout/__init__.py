"""Single layout entry point for every renderer.

``layout(graph, options, measurer)`` returns a :class:`DiagramLayout`; renderers
consume its boxes and edge sides instead of re-deriving geometry. The legacy
``plan_positions`` / ``LayoutPlan`` remain as deprecated shims.
"""

from __future__ import annotations

import warnings
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .compass import branch_color, plan_compass
from .contract import Box, DiagramLayout, EdgePlan, LayoutOptions, bounding_box
from .layered import find_back_edges, plan_layered, rank_levels
from .measure import FontMeasurer, HeuristicMeasurer, TextMeasurer
from .quadrants import plan_quadrants

__all__ = [
    "Box",
    "DiagramLayout",
    "EdgePlan",
    "FontMeasurer",
    "HeuristicMeasurer",
    "LayoutOptions",
    "LayoutPlan",
    "TextMeasurer",
    "bounding_box",
    "branch_color",
    "find_back_edges",
    "layout",
    "plan_positions",
    "rank_levels",
]


def layout(
    graph: dict[str, Any],
    options: LayoutOptions | Mapping[str, Any] | None = None,
    measurer: TextMeasurer | None = None,
) -> DiagramLayout:
    """Plan geometry for a validated graph of any kind.

    ``options`` also accepts the JSON form (see ``LayoutOptions.from_dict``) so
    the CLI / HTTP / manifest entry points can hand over a plain object.
    """
    if isinstance(options, Mapping):
        options = LayoutOptions.from_dict(options)
    kind = graph.get("kind")
    if kind == "mindmap":
        return plan_compass(graph, options, measurer)
    if kind == "matrix":
        return plan_quadrants(graph, options, measurer)
    return plan_layered(graph, options, measurer)


@dataclass
class LayoutPlan:
    """Deprecated pre-0.4 plan kept for external callers."""

    positions: dict[str, tuple[int, int]] = field(default_factory=dict)
    levels: dict[str, int] = field(default_factory=dict)
    cycle: bool = False
    gridded: bool = False
    direction: str = "LR"

    def fallback_sides(self, source: str, target: str) -> tuple[str, str]:
        forward = (self.levels.get(target, 0) >= self.levels.get(source, 0)) == (self.direction in {"LR", "TB"})
        if self.direction in {"TB", "BT"}:
            return ("bottom", "top") if forward else ("top", "bottom")
        return ("right", "left") if forward else ("left", "right")


def plan_positions(graph: dict[str, Any]) -> LayoutPlan:
    """Deprecated: use :func:`layout` instead."""
    warnings.warn(
        "plan_positions is deprecated; use img2diagram.layout.layout()",
        DeprecationWarning,
        stacklevel=2,
    )
    result = plan_layered(graph, LayoutOptions.compat())
    return LayoutPlan(
        positions={node_id: (box.x, box.y) for node_id, box in result.boxes.items()},
        levels=result.levels,
        cycle=result.cycle,
        gridded=result.strategy == "grid",
        direction=result.direction,
    )
