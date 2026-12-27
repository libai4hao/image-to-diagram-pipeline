"""Minimal graph schema helpers used by extractors and renderers.

The runtime validator mirrors ``schemas/graph.schema.json`` for the fields the
pipeline actually consumes, and additionally enforces the reference rules that
JSON Schema cannot express (parent existence, parent cycles, edge endpoints,
unique matrix positions).
"""

from __future__ import annotations

import math
import re
from typing import Any

SCHEMA_VERSION = "1.0"
MAX_LAYOUT_NUMBER = 2**53 - 1
#: Resource caps enforced by every entry point (HTTP /render included): layout
#: is at best O(n log n) and pinned placement is superlinear, so an 8 MiB body
#: must not be able to hand us an arbitrarily large graph.
MAX_GRAPH_NODES = 5_000
MAX_GRAPH_EDGES = 10_000
MAX_MATRIX_ITEMS = 5_000
KINDS = frozenset({"mindmap", "process", "graph", "matrix"})
SHAPES = frozenset({"rect", "round", "pill", "diamond"})
DIRECTIONS = frozenset({"LR", "RL", "TB", "BT"})
MATRIX_TYPES = frozenset({"generic", "swot"})
MATRIX_POSITIONS = frozenset({"top-left", "top-right", "bottom-left", "bottom-right"})
#: The only matrix geometry the renderer supports today (2×2, four quadrants).
DEFAULT_MATRIX_ROWS = 2
DEFAULT_MATRIX_COLUMNS = 2

_HEX_COLOR = re.compile(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?")
_CANVAS_COLOR = re.compile(r"[1-6]")


class GraphValidationError(ValueError):
    """Raised when a graph document does not match the expected schema."""


def safe_hex_color(value: Any, fallback: str) -> str:
    """Return ``value`` when it is a plain hex colour, otherwise ``fallback``.

    Renderers interpolate colours straight into CSS, so arbitrary strings must
    never reach the output.
    """
    if isinstance(value, str) and _HEX_COLOR.fullmatch(value.strip()):
        return value.strip()
    return fallback


def _is_finite_number(value: Any) -> bool:
    """Finite layout numbers that remain interoperable with JavaScript clients."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return abs(value) <= MAX_LAYOUT_NUMBER and math.isfinite(value)


def is_directed(edge: Any) -> bool:
    """Whether an edge carries an arrowhead; ``null`` means "unset", not "no".

    Models routinely emit ``"directed": null`` for optional booleans. Every
    reader (model, layout, both renderers, warnings) goes through this helper so
    an explicit ``null`` cannot silently turn a flow arrow into a plain line.
    """
    return edge.get("directed") is not False


def int_field(node: dict[str, Any], field: str, default: int) -> int:
    """Read an integer-ish layout field, treating null/NaN as "not provided".

    Vision models routinely emit ``"x": null`` for optional coordinates. The
    validator accepts null (it means "unset"), so renderers must not feed it to
    ``int()``; this helper keeps that rule in one place.
    """
    value = node.get(field)
    if _is_finite_number(value):
        converted = int(value)
        if field in {"width", "height"}:
            return max(1, converted)
        return converted
    return default


def canvas_color(value: Any) -> str | None:
    """Normalise an Obsidian Canvas colour to the string the spec requires.

    JSON Canvas stores colours as strings ``"1"``..``"6"``. The validator also
    accepts bare integers for convenience, and ``None`` means "no colour", so
    renderers coerce here instead of leaking ``3`` or ``null`` into the output.
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return value.strip() or None
    return None


def _is_blank_text(value: Any) -> bool:
    return not isinstance(value, str) or not value.strip()


def _valid_canvas_color(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return 1 <= value <= 6
    return isinstance(value, str) and bool(_CANVAS_COLOR.fullmatch(value.strip()))


def _valid_edge_color(value: Any) -> bool:
    """JSON Canvas edge colours: a preset ``"1"``..``"6"`` or a ``#RGB``/``#RRGGBB`` hex string."""
    if not isinstance(value, str):
        return False
    stripped = value.strip()
    return bool(_CANVAS_COLOR.fullmatch(stripped) or _HEX_COLOR.fullmatch(stripped))


def _validate_node(index: int, node: Any, seen_ids: set[str]) -> None:
    if not isinstance(node, dict):
        raise GraphValidationError(f"nodes[{index}] must be an object")
    node_id = node.get("id")
    if _is_blank_text(node_id):
        raise GraphValidationError(f"nodes[{index}].id must be a non-empty string")
    if node_id in seen_ids:
        raise GraphValidationError(f"Duplicate node id: {node_id}")
    seen_ids.add(node_id)
    if _is_blank_text(node.get("label")):
        raise GraphValidationError(f"nodes[{index}].label must be a non-empty string")
    parent = node.get("parent")
    if parent is not None and _is_blank_text(parent):
        raise GraphValidationError(f"nodes[{index}].parent must be a string or null")
    if "order" in node:
        order = node["order"]
        if not isinstance(order, int) or isinstance(order, bool):
            raise GraphValidationError(f"nodes[{index}].order must be an integer")
    description = node.get("description")
    if description is not None and not isinstance(description, str):
        raise GraphValidationError(f"nodes[{index}].description must be a string")
    shape = node.get("shape")
    if shape is not None and (not isinstance(shape, str) or shape not in SHAPES):
        raise GraphValidationError(f"nodes[{index}].shape must be one of {sorted(SHAPES)}")
    color = node.get("color")
    if color is not None and not _valid_canvas_color(color):
        raise GraphValidationError(f"nodes[{index}].color must be a Canvas colour 1-6")
    for field in ("x", "y"):
        value = node.get(field)
        if value is not None and not _is_finite_number(value):
            raise GraphValidationError(f"nodes[{index}].{field} must be a finite number or null")
    for field in ("width", "height"):
        value = node.get(field)
        if value is not None and (not _is_finite_number(value) or value <= 0):
            raise GraphValidationError(f"nodes[{index}].{field} must be a positive finite number")


def _validate_edge(index: int, edge: Any, ids: set[str]) -> None:
    if not isinstance(edge, dict):
        raise GraphValidationError(f"edges[{index}] must be an object")
    if _is_blank_text(edge.get("from")) or _is_blank_text(edge.get("to")):
        raise GraphValidationError(f"edges[{index}].from/to must be non-empty strings")
    if edge.get("from") not in ids or edge.get("to") not in ids:
        raise GraphValidationError(f"edges[{index}] must reference existing node ids")
    label = edge.get("label")
    if label is not None and not isinstance(label, str):
        raise GraphValidationError(f"edges[{index}].label must be a string")
    directed = edge.get("directed")
    if directed is not None and not isinstance(directed, bool):
        raise GraphValidationError(f"edges[{index}].directed must be a boolean")
    color = edge.get("color")
    if color is not None and not _valid_edge_color(color):
        raise GraphValidationError(f"edges[{index}].color must be a Canvas colour 1-6 or a hex colour")


def _validate_quadrant(index: int, quadrant: Any, seen_ids: set[str], seen_positions: set[str]) -> None:
    if not isinstance(quadrant, dict):
        raise GraphValidationError(f"quadrants[{index}] must be an object")
    quadrant_id = quadrant.get("id")
    if _is_blank_text(quadrant_id):
        raise GraphValidationError(f"quadrants[{index}].id must be a non-empty string")
    if quadrant_id in seen_ids:
        raise GraphValidationError(f"Duplicate quadrant id: {quadrant_id}")
    seen_ids.add(quadrant_id)
    if _is_blank_text(quadrant.get("label")):
        raise GraphValidationError(f"quadrants[{index}].label must be a non-empty string")
    position = quadrant.get("position")
    if not isinstance(position, str) or position not in MATRIX_POSITIONS:
        raise GraphValidationError(f"quadrants[{index}].position must be one of {sorted(MATRIX_POSITIONS)}")
    if position in seen_positions:
        raise GraphValidationError(f"Duplicate matrix position: {position}")
    seen_positions.add(position)
    for field in ("color", "fill"):
        value = quadrant.get(field)
        if value is not None and safe_hex_color(value, "") == "":
            raise GraphValidationError(f"quadrants[{index}].{field} must be a hex colour")
    canvas_value = quadrant.get("canvas_color")
    if canvas_value is not None and not _valid_canvas_color(canvas_value):
        raise GraphValidationError(f"quadrants[{index}].canvas_color must be a Canvas colour 1-6")
    for field in ("x", "y"):
        value = quadrant.get(field)
        if value is not None and not _is_finite_number(value):
            raise GraphValidationError(f"quadrants[{index}].{field} must be a finite number or null")
    for field in ("width", "height"):
        value = quadrant.get(field)
        if value is not None and (not _is_finite_number(value) or value <= 0):
            raise GraphValidationError(f"quadrants[{index}].{field} must be a positive finite number")
    items = quadrant.get("items")
    if not isinstance(items, list):
        raise GraphValidationError(f"quadrants[{index}].items must be an array")
    for item_index, item in enumerate(items):
        if isinstance(item, str):
            if not item.strip():
                raise GraphValidationError(f"quadrants[{index}].items[{item_index}] must not be empty")
        elif isinstance(item, dict):
            if _is_blank_text(item.get("label")):
                raise GraphValidationError(f"quadrants[{index}].items[{item_index}].label must be a non-empty string")
        else:
            raise GraphValidationError(f"quadrants[{index}].items[{item_index}] must be a string or object")


def validate_graph(graph: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(graph, dict):
        raise GraphValidationError("Graph root must be a JSON object")
    if graph.get("schema_version") != SCHEMA_VERSION:
        raise GraphValidationError(f"schema_version must be {SCHEMA_VERSION!r}, got {graph.get('schema_version')!r}")
    if _is_blank_text(graph.get("title")):
        raise GraphValidationError("title must be a non-empty string")
    kind = graph.get("kind")
    if not isinstance(kind, str) or kind not in KINDS:
        raise GraphValidationError("kind must be one of: mindmap, process, graph, matrix")
    direction = graph.get("direction")
    if direction is not None and (not isinstance(direction, str) or direction not in DIRECTIONS):
        raise GraphValidationError(f"direction must be one of {sorted(DIRECTIONS)}")
    uncertain = graph.get("uncertain")
    if uncertain is not None:
        if not isinstance(uncertain, list):
            raise GraphValidationError("uncertain must be an array of strings")
        for index, item in enumerate(uncertain):
            if _is_blank_text(item):
                raise GraphValidationError(f"uncertain[{index}] must be a non-empty string")

    nodes = graph.get("nodes", [])
    if not isinstance(nodes, list):
        raise GraphValidationError("nodes must be an array")
    if len(nodes) > MAX_GRAPH_NODES:
        raise GraphValidationError(f"nodes exceeds the {MAX_GRAPH_NODES} node limit")
    if kind != "matrix" and not nodes:
        raise GraphValidationError("nodes must be a non-empty array")
    ids: set[str] = set()
    # Validate every collection the document carries, not only the ones this kind
    # renders: model.Graph parses the whole document, so a malformed-but-unused
    # array must fail here as a validation error instead of raising KeyError in the
    # model layer, where every caller expects GraphValidationError.
    for index, node in enumerate(nodes):
        _validate_node(index, node, ids)

    edges = graph.get("edges")
    if edges is None:
        if kind in {"process", "graph"}:
            raise GraphValidationError("edges must be an array")
    elif not isinstance(edges, list):
        raise GraphValidationError("edges must be an array")
    if edges and len(edges) > MAX_GRAPH_EDGES:
        raise GraphValidationError(f"edges exceeds the {MAX_GRAPH_EDGES} edge limit")
    for index, edge in enumerate(edges or ()):
        _validate_edge(index, edge, ids)

    quadrants = graph.get("quadrants")
    if quadrants is not None and not isinstance(quadrants, list):
        raise GraphValidationError("quadrants must be an array")
    seen_quadrants: set[str] = set()
    seen_positions: set[str] = set()
    item_count = 0
    for index, quadrant in enumerate(quadrants or ()):
        _validate_quadrant(index, quadrant, seen_quadrants, seen_positions)
        items = quadrant.get("items") if isinstance(quadrant, dict) else None
        if isinstance(items, list):
            item_count += len(items)
            if item_count > MAX_MATRIX_ITEMS:
                raise GraphValidationError(f"quadrant items exceed the {MAX_MATRIX_ITEMS} item limit")

    if kind == "mindmap":
        by_id = {node["id"]: node for node in nodes}
        root_id = graph.get("root")
        if not isinstance(root_id, str) or root_id not in ids:
            raise GraphValidationError("mindmap.root must reference an existing node")
        for node in nodes:
            parent = node.get("parent")
            if node["id"] == root_id:
                if parent is not None:
                    raise GraphValidationError("Root node must not have a parent")
            elif parent not in ids:
                raise GraphValidationError(f"Mindmap node {node['id']} has missing parent {parent!r}")
        state: dict[str, int] = {}
        for node in nodes:
            start = node["id"]
            if state.get(start, 0) == 2:
                continue
            path: list[str] = []
            cursor: str | None = start
            while cursor is not None and state.get(cursor, 0) == 0:
                state[cursor] = 1
                path.append(cursor)
                cursor = by_id[cursor].get("parent")
            if cursor is not None and state.get(cursor) == 1:
                raise GraphValidationError(f"Parent cycle detected at {cursor}")
            for node_id in path:
                state[node_id] = 2
    elif kind == "matrix":
        matrix_type = graph.get("matrix_type", "generic")
        if not isinstance(matrix_type, str) or matrix_type not in MATRIX_TYPES:
            raise GraphValidationError("matrix_type must be generic or swot")
        if not quadrants:
            raise GraphValidationError("matrix.quadrants must be a non-empty array")
        matrix_layout = graph.get("matrix", {"rows": DEFAULT_MATRIX_ROWS, "columns": DEFAULT_MATRIX_COLUMNS})
        if not isinstance(matrix_layout, dict):
            raise GraphValidationError("matrix must be an object with rows and columns")
        if (
            matrix_layout.get("rows", DEFAULT_MATRIX_ROWS) != DEFAULT_MATRIX_ROWS
            or matrix_layout.get("columns", DEFAULT_MATRIX_COLUMNS) != DEFAULT_MATRIX_COLUMNS
        ):
            raise GraphValidationError("current matrix renderer supports 2 rows and 2 columns")
        if seen_positions != MATRIX_POSITIONS:
            missing = sorted(MATRIX_POSITIONS - seen_positions)
            raise GraphValidationError(f"matrix must define all four quadrants; missing: {missing}")
    return graph


def child_map(graph: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    children: dict[str, list[dict[str, Any]]] = {n["id"]: [] for n in graph["nodes"]}
    for node in graph["nodes"]:
        parent = node.get("parent")
        if parent is not None:
            children[parent].append(node)
    for items in children.values():
        try:
            items.sort(key=_order_key)
        except GraphValidationError:
            raise
        except TypeError as exc:  # pragma: no cover - defensive: mixed order types
            raise GraphValidationError(f"cannot sort siblings by order: {exc}") from exc
    return children


def _order_key(node: dict[str, Any]) -> int:
    order = node.get("order", 0)
    if not isinstance(order, int) or isinstance(order, bool):
        raise GraphValidationError(f"node {node.get('id')!r} has non-integer order: {order!r}")
    return order


def has_cycle(graph: dict[str, Any]) -> bool:
    """Return True when process/graph edges form at least one cycle.

    Delegates to the layout engine's DFS so there is a single cycle detector.
    """
    if graph.get("kind") not in {"process", "graph"}:
        return False
    from .layout import find_back_edges

    return bool(find_back_edges(graph.get("nodes", []), graph.get("edges", [])))
