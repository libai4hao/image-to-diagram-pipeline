"""Layout data contract shared by every renderer.

``DiagramLayout`` is the single source of geometry: node boxes, edge attachment
sides and layout-level degradation warnings. Renderers consume it instead of
re-deriving coordinates, so Canvas / Mermaid / custom plugins cannot drift.
"""

from __future__ import annotations

from dataclasses import dataclass, field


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
        return (
            self.x < other.right
            and other.x < self.right
            and self.y < other.bottom
            and other.y < self.bottom
        )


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
    strategy: str  # layered / grid / manual / pinned / compass / quadrants
    boxes: dict[str, Box]
    edges: list[EdgePlan]
    bounds: Box
    warnings: list[str] = field(default_factory=list)
    levels: dict[str, int] = field(default_factory=dict)
    cycle: bool = False
    direction: str = "LR"
    back_edges: set[int] = field(default_factory=set)
    density: str = "branch"  # mindmap card granularity actually used


@dataclass(frozen=True)
class LayoutOptions:
    """Tuning knobs for the layout engine.

    These live outside ``graph.json`` on purpose: the vision model must not
    decide typography. Defaults are the 0.4.0 behaviour; ``compat()`` freezes
    the pre-0.4 geometry for byte-identical regression goldens.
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


def bounding_box(boxes: dict[str, Box]) -> Box:
    if not boxes:
        return Box(0, 0, 0, 0)
    x0 = min(b.x for b in boxes.values())
    y0 = min(b.y for b in boxes.values())
    x1 = max(b.right for b in boxes.values())
    y1 = max(b.bottom for b in boxes.values())
    return Box(x0, y0, x1 - x0, y1 - y0)
