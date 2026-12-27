"""Layout data contract shared by every renderer.

``DiagramLayout`` is the single source of geometry: node boxes, edge attachment
sides and layout-level degradation warnings. Renderers consume it instead of
re-deriving coordinates, so Canvas / Mermaid / custom plugins cannot drift.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Box:
    x: int
    y: int
    w: int
    h: int

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h

    @property
    def cx(self) -> float:
        return self.x + self.w / 2

    @property
    def cy(self) -> float:
        return self.y + self.h / 2

    def overlaps(self, other: Box) -> bool:
        return self.x < other.right and other.x < self.right and self.y < other.bottom and other.y < self.bottom


def facing_sides(source: Box, target: Box, fallback: tuple[str, str]) -> tuple[str, str]:
    """Attachment sides implied by where ``target`` sits relative to ``source``.

    Shared by the layered engine and the mindmap compass, so an explicitly
    positioned card is attached on the side that actually faces it instead of
    keeping a preset that no longer matches the geometry.
    """
    dx = target.cx - source.cx
    dy = target.cy - source.cy
    if abs(dx) >= abs(dy) and abs(dx) >= 1:
        return ("right", "left") if dx >= 0 else ("left", "right")
    if abs(dy) >= 1:
        return ("bottom", "top") if dy >= 0 else ("top", "bottom")
    return fallback


@dataclass(frozen=True)
class EdgePlan:
    index: int  # index into graph['edges']; compass uses branch order
    from_side: str  # left / right / top / bottom
    to_side: str
    from_id: str | None = None  # mindmap tree edges carry explicit endpoints
    to_id: str | None = None


@dataclass
class DiagramLayout:
    kind: str
    strategy: str  # layered / grid / manual / pinned / compass / balanced / tree / quadrants
    boxes: dict[str, Box]
    edges: list[EdgePlan]
    bounds: Box
    warnings: list[str] = field(default_factory=list)
    levels: dict[str, int] = field(default_factory=dict)
    cycle: bool = False
    direction: str = "LR"
    back_edges: set[int] = field(default_factory=set)
    density: str = "branch"  # mindmap card granularity actually used


# JSON-facing schema for ``LayoutOptions.from_dict``. The tables exist so a
# typo ("densitiy") or a bool-where-int ("crossing_min": 1) fails at the entry
# point instead of silently falling back to a default geometry.
_LAYOUT_ENUMS: dict[str, tuple[str, ...]] = {
    "align": ("center", "start"),
    "coordinates": ("auto", "manual", "pinned", "strict"),
    "fit": ("grow", "strict"),
    "density": ("branch", "node", "hybrid"),
}
_LAYOUT_PAIRS = ("origin", "grid_gutter", "node_size", "matrix_origin", "matrix_gutter", "matrix_size")
_LAYOUT_INTS = (
    "gutter_main",
    "gutter_cross",
    "max_side_edges",
    "channel_width",
    "max_crossing_nodes",
    "hybrid_depth",
    "mindmap_branch_width",
    "mindmap_gutter",
    "mindmap_hgap",
)
_LAYOUT_NUMBERS = ("text_scale", "cycle_backedge_ratio")
_LAYOUT_BOOLS = ("crossing_min", "vary_parallel_edges", "long_edge_channels")
_LAYOUT_NULLABLE_INTS = frozenset({"gutter_main", "gutter_cross", "max_side_edges"})


@dataclass(frozen=True)
class LayoutOptions:
    """Tuning knobs for the layout engine.

    These live outside ``graph.json`` on purpose: the vision model must not
    decide typography. Defaults are the 0.4.0 behaviour; ``compat()`` freezes
    the pre-0.4 geometry for byte-identical regression goldens.
    ``to_dict()`` / ``from_dict()`` keep the same options reachable from JSON
    entry points (CLI ``--layout``, HTTP ``layout``, manifest ``layout``).
    """

    origin: tuple[int, int] = (80, 80)
    gutter_main: int | None = None  # None -> LR/RL 160, TB/BT 140
    gutter_cross: int | None = None  # None -> LR/RL 100, TB/BT 120
    grid_gutter: tuple[int, int] = (220, 180)  # 300+220=520, 120+180=300
    align: str = "center"  # center / start (cross-axis alignment of layers)
    crossing_min: bool = True
    coordinates: str = "auto"  # auto / manual / pinned / strict
    fit: str = "grow"  # grow / strict
    text_scale: float = 1.1
    cycle_backedge_ratio: float = 0.3  # above this, a cyclic graph grids
    max_side_edges: int | None = 2  # None disables side spilling
    vary_parallel_edges: bool = True  # rotate extra edges between the same pair
    long_edge_channels: bool = True
    channel_width: int = 40
    node_size: tuple[int, int] = (300, 120)
    matrix_origin: tuple[int, int] = (60, 70)
    matrix_gutter: tuple[int, int] = (60, 60)
    matrix_size: tuple[int, int] = (500, 420)
    max_crossing_nodes: int = 200
    density: str = "branch"  # mindmap card granularity: branch / node / hybrid
    hybrid_depth: int = 1  # hybrid: nodes at depth <= this stay independent
    mindmap_branch_width: int = 560
    mindmap_gutter: int = 60  # vertical gap between stacked branch cards
    mindmap_hgap: int = 120  # horizontal gap between root and branch columns

    def __post_init__(self) -> None:
        # hybrid_depth=0 会让根节点成为唯一独立卡片，而根卡片按设计只显示标题，
        # 导致所有后代从版面消失；最小可用值是 1（一级分支独立成卡）。
        if isinstance(self.hybrid_depth, bool) or not isinstance(self.hybrid_depth, int) or self.hybrid_depth < 1:
            raise ValueError("hybrid_depth must be an integer of at least 1")

    @classmethod
    def compat(cls) -> LayoutOptions:
        """Pre-0.4 geometry: start alignment, no crossing pass, grid on any cycle."""
        return cls(
            align="start",
            crossing_min=False,
            cycle_backedge_ratio=0.0,
            max_side_edges=None,
            vary_parallel_edges=False,
            long_edge_channels=False,
        )

    def to_dict(self) -> dict[str, Any]:
        """JSON-serialisable form: tuples become arrays, everything else is primitive."""
        data: dict[str, Any] = {}
        for item in dataclasses.fields(self):
            value = getattr(self, item.name)
            data[item.name] = list(value) if item.name in _LAYOUT_PAIRS else value
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], *, base: LayoutOptions | None = None) -> LayoutOptions:
        """Build options from a JSON object, rejecting unknown or mistyped keys.

        ``base`` lets an entry point layer a partial object over defaults (or
        over ``compat()``); unknown keys raise instead of being dropped, because
        silently ignoring ``"densitiy": "node"`` would look like the option has
        no effect.
        """
        if not isinstance(data, Mapping):
            raise TypeError(f"layout options must be a JSON object, got {type(data).__name__}")
        unknown = sorted(set(data) - {item.name for item in dataclasses.fields(cls)})
        if unknown:
            raise ValueError(f"unknown layout option(s): {', '.join(unknown)}")
        values: dict[str, Any] = {}
        for name, raw in data.items():
            values[name] = _coerce_layout_value(name, raw)
        return dataclasses.replace(base or cls(), **values)

    def gutters(self, direction: str) -> tuple[int, int]:
        if direction in {"TB", "BT"}:
            return (
                self.gutter_main if self.gutter_main is not None else 140,
                self.gutter_cross if self.gutter_cross is not None else 120,
            )
        return (
            self.gutter_main if self.gutter_main is not None else 160,
            self.gutter_cross if self.gutter_cross is not None else 100,
        )


def _coerce_layout_value(name: str, raw: Any) -> Any:
    """Validate one JSON-supplied option; raise ValueError with the field name."""
    if name in _LAYOUT_ENUMS:
        if not isinstance(raw, str) or raw not in _LAYOUT_ENUMS[name]:
            raise ValueError(f"{name} must be one of: {', '.join(_LAYOUT_ENUMS[name])}")
        return raw
    if name in _LAYOUT_BOOLS:
        if not isinstance(raw, bool):
            raise ValueError(f"{name} must be a boolean")
        return raw
    if name in _LAYOUT_PAIRS:
        if isinstance(raw, str) or not isinstance(raw, Sequence) or len(raw) != 2:
            raise ValueError(f"{name} must be an array of two integers")
        values = []
        for item in raw:
            if isinstance(item, bool) or not isinstance(item, int):
                raise ValueError(f"{name} must be an array of two integers")
            values.append(item)
        return tuple(values)
    if name in _LAYOUT_INTS:
        if raw is None and name in _LAYOUT_NULLABLE_INTS:
            return None
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise ValueError(f"{name} must be an integer")
        if raw < 0:
            raise ValueError(f"{name} must not be negative")
        if name == "hybrid_depth" and raw < 1:
            raise ValueError("hybrid_depth must be at least 1")
        return raw
    if name in _LAYOUT_NUMBERS:
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise ValueError(f"{name} must be a number")
        value = float(raw)
        if not math.isfinite(value):
            raise ValueError(f"{name} must be finite")
        if name == "text_scale" and value <= 0:
            raise ValueError("text_scale must be positive")
        if name == "cycle_backedge_ratio" and not 0 <= value <= 1:
            raise ValueError("cycle_backedge_ratio must be between 0 and 1")
        return value
    return raw


def bounding_box(boxes: dict[str, Box]) -> Box:
    if not boxes:
        return Box(0, 0, 0, 0)
    x0 = min(b.x for b in boxes.values())
    y0 = min(b.y for b in boxes.values())
    x1 = max(b.right for b in boxes.values())
    y1 = max(b.bottom for b in boxes.values())
    return Box(x0, y0, x1 - x0, y1 - y0)
