"""Typed, immutable view of a validated graph document.

The interchange format is untyped JSON, so every consumer used to re-read it with
``dict.get`` plus local guards (``int_field``, ``canvas_color``, blank-text
checks) because nothing guaranteed the shape. :class:`Graph` validates the
document once — through :func:`img2diagram.schema.validate_graph` — and then
exposes typed fields, so downstream code (layout, renderers, adapters) can rely
on ``node.label`` instead of re-deriving it.

Compatibility is deliberate: every model object is also a read-only mapping over
the JSON object it came from, so ``node["label"]``, ``edge.get("directed")`` and
``dict(graph)`` keep working, and :meth:`Graph.to_dict` returns a fresh
JSON-ready copy. Third-party renderers and plugins keep their existing contract.

Invariants:

* construction always validates, so an instance is a *validated* document;
* the object is frozen — transforms such as :func:`img2diagram.pipeline.reconcile`
  return a new instance instead of mutating in place;
* the source mapping is copied on construction, so later mutation by the caller
  cannot leak into a model instance.
"""

from __future__ import annotations

import copy
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from .schema import (
    DEFAULT_MATRIX_COLUMNS,
    DEFAULT_MATRIX_ROWS,
    SCHEMA_VERSION,
    GraphValidationError,
    canvas_color,
    child_map,
    int_field,
    is_directed,
    validate_graph,
)

__all__ = ["Edge", "Graph", "Node", "Quadrant"]


class _JsonView(Mapping[str, Any]):
    """Read-only mapping façade over the JSON object a model instance came from."""

    _raw: Mapping[str, Any]

    def __getitem__(self, key: str) -> Any:
        return self._raw[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._raw)

    def __len__(self) -> int:
        return len(self._raw)

    def __eq__(self, other: object) -> bool:
        # Compare as data: ``node == {...}`` behaves like the dict it wraps while
        # ``node == other_node`` compares the parsed view.
        if isinstance(other, _JsonView):
            return self.to_dict() == other.to_dict()
        if isinstance(other, Mapping):
            return self.to_dict() == dict(other)
        return NotImplemented

    # Mutable containers are unhashable; mirror that instead of hashing by identity.
    __hash__ = None  # type: ignore[assignment]

    def to_dict(self) -> dict[str, Any]:  # pragma: no cover - overridden
        raise NotImplementedError


@dataclass(frozen=True, eq=False)
class Node(_JsonView):
    """One mindmap/process/graph node with its layout hints already parsed."""

    id: str
    label: str
    description: str | None = None
    parent: str | None = None
    order: int | None = None
    shape: str | None = None
    color: Any = None
    x: float | None = None
    y: float | None = None
    width: float | None = None
    height: float | None = None
    _raw: Mapping[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @property
    def raw(self) -> Mapping[str, Any]:
        return self._raw

    @property
    def canvas_color(self) -> str | None:
        """Obsidian Canvas palette index, normalised to ``"1"``..``"6"``."""
        return canvas_color(self.color)

    def width_or(self, default: int) -> int:
        return int_field(self._raw, "width", default)

    def height_or(self, default: int) -> int:
        return int_field(self._raw, "height", default)

    def x_or(self, default: int) -> int:
        return int_field(self._raw, "x", default)

    def y_or(self, default: int) -> int:
        return int_field(self._raw, "y", default)

    def to_dict(self) -> dict[str, Any]:
        return copy.deepcopy(dict(self._raw))


@dataclass(frozen=True, eq=False)
class Edge(_JsonView):
    """A connection; untyped documents call the endpoints ``from``/``to``."""

    source: str
    target: str
    label: str | None = None
    directed: bool = True
    color: str | None = None
    _raw: Mapping[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @property
    def raw(self) -> Mapping[str, Any]:
        return self._raw

    @property
    def from_id(self) -> str:
        return self.source

    @property
    def to_id(self) -> str:
        return self.target

    def to_dict(self) -> dict[str, Any]:
        return copy.deepcopy(dict(self._raw))


@dataclass(frozen=True, eq=False)
class Quadrant(_JsonView):
    """One matrix quadrant; ``items`` stay in their raw string/object form."""

    id: str
    label: str
    position: str
    items: tuple[Any, ...] = ()
    canvas_color: Any = None
    color: Any = None
    fill: Any = None
    x: float | None = None
    y: float | None = None
    width: float | None = None
    height: float | None = None
    _raw: Mapping[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @property
    def raw(self) -> Mapping[str, Any]:
        return self._raw

    @property
    def palette_color(self) -> str | None:
        return canvas_color(self.canvas_color)

    def width_or(self, default: int) -> int:
        return int_field(self._raw, "width", default)

    def height_or(self, default: int) -> int:
        return int_field(self._raw, "height", default)

    def to_dict(self) -> dict[str, Any]:
        return copy.deepcopy(dict(self._raw))


@dataclass(frozen=True, eq=False)
class Graph(_JsonView):
    """A validated graph: parsed once, then read through typed fields."""

    title: str
    kind: str
    schema_version: str = SCHEMA_VERSION
    direction: str | None = None
    matrix_type: str | None = None
    root: str | None = None
    uncertain: tuple[str, ...] = ()
    nodes: tuple[Node, ...] = ()
    edges: tuple[Edge, ...] = ()
    quadrants: tuple[Quadrant, ...] = ()
    matrix_rows: int = DEFAULT_MATRIX_ROWS
    matrix_columns: int = DEFAULT_MATRIX_COLUMNS
    _raw: Mapping[str, Any] = field(default_factory=dict, repr=False, compare=False)

    # -- construction -----------------------------------------------------
    @classmethod
    def from_dict(cls, graph: Mapping[str, Any] | Graph) -> Graph:
        """Validate ``graph`` and wrap it; a :class:`Graph` is returned as is."""
        if isinstance(graph, Graph):
            return graph
        data = validate_graph(dict(graph))
        try:
            return cls._parse(data)
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            # validate_graph polices the documented shape; this guards the field
            # access in _parse, so constructing a Graph always fails with
            # GraphValidationError (renderers, save_graph and the cache all catch
            # that one type).
            raise GraphValidationError(f"malformed graph document ({type(exc).__name__}: {exc})") from exc

    @classmethod
    def coerce(cls, graph: Graph | Mapping[str, Any]) -> Graph:
        """Accept either representation; validation happens only for raw dicts."""
        return graph if isinstance(graph, cls) else cls.from_dict(graph)

    @classmethod
    def _parse(cls, data: Mapping[str, Any]) -> Graph:
        raw = copy.deepcopy(dict(data))
        nodes = tuple(_parse_node(item) for item in raw.get("nodes") or ())
        edges = tuple(_parse_edge(item) for item in raw.get("edges") or ())
        quadrants = tuple(_parse_quadrant(item) for item in raw.get("quadrants") or ())
        matrix = raw.get("matrix") or {}
        return cls(
            title=raw["title"],
            kind=raw["kind"],
            schema_version=raw.get("schema_version", SCHEMA_VERSION),
            direction=raw.get("direction"),
            matrix_type=raw.get("matrix_type"),
            root=raw.get("root"),
            uncertain=tuple(raw.get("uncertain") or ()),
            nodes=nodes,
            edges=edges,
            quadrants=quadrants,
            matrix_rows=int(matrix.get("rows", DEFAULT_MATRIX_ROWS)),
            matrix_columns=int(matrix.get("columns", DEFAULT_MATRIX_COLUMNS)),
            _raw=raw,
        )

    # -- view -------------------------------------------------------------
    @property
    def raw(self) -> Mapping[str, Any]:
        return self._raw

    def to_dict(self) -> dict[str, Any]:
        """A fresh, JSON-ready copy of the document (safe to mutate)."""
        return copy.deepcopy(dict(self._raw))

    @property
    def by_id(self) -> dict[str, Node]:
        return {node.id: node for node in self.nodes}

    @property
    def quadrant_by_position(self) -> dict[str, Quadrant]:
        return {quadrant.position: quadrant for quadrant in self.quadrants}

    def children(self) -> dict[str, tuple[Node, ...]]:
        """Siblings grouped by parent id, ordered by ``order`` (then input order).

        Shares :func:`img2diagram.schema.child_map` with the renderers, so the
        grouping and ordering rule exists in exactly one place. This instance is
        already validated, so the order-type check there can no longer fire.
        """
        by_id = self.by_id
        return {parent: tuple(by_id[node["id"]] for node in items) for parent, items in child_map(self._raw).items()}

    def __repr__(self) -> str:
        return f"Graph(kind={self.kind!r}, title={self.title!r}, nodes={len(self.nodes)}, edges={len(self.edges)})"


def _parse_node(raw: Mapping[str, Any]) -> Node:
    return Node(
        id=raw["id"],
        label=raw["label"],
        description=raw.get("description"),
        parent=raw.get("parent"),
        order=raw.get("order"),
        shape=raw.get("shape"),
        color=raw.get("color"),
        x=raw.get("x"),
        y=raw.get("y"),
        width=raw.get("width"),
        height=raw.get("height"),
        _raw=raw,
    )


def _parse_edge(raw: Mapping[str, Any]) -> Edge:
    return Edge(
        source=raw["from"],
        target=raw["to"],
        label=raw.get("label"),
        directed=is_directed(raw),
        color=raw.get("color"),
        _raw=raw,
    )


def _parse_quadrant(raw: Mapping[str, Any]) -> Quadrant:
    return Quadrant(
        id=raw["id"],
        label=raw["label"],
        position=raw["position"],
        items=tuple(raw.get("items") or ()),
        canvas_color=raw.get("canvas_color"),
        color=raw.get("color"),
        fill=raw.get("fill"),
        x=raw.get("x"),
        y=raw.get("y"),
        width=raw.get("width"),
        height=raw.get("height"),
        _raw=raw,
    )
