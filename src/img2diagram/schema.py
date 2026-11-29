"""Minimal graph schema helpers used by extractors and renderers."""

from __future__ import annotations

from typing import Any


class GraphValidationError(ValueError):
    """Raised when a graph document does not match the expected schema."""


def validate_graph(graph: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(graph, dict):
        raise GraphValidationError("Graph root must be a JSON object")
    kind = graph.get("kind")
    if kind not in {"mindmap", "process", "graph", "matrix"}:
        raise GraphValidationError("kind must be one of: mindmap, process, graph, matrix")
    nodes = graph.get("nodes", [])
    ids: set[str] = set()
    if kind != "matrix":
        if not isinstance(nodes, list) or not nodes:
            raise GraphValidationError("nodes must be a non-empty array")
        for index, node in enumerate(nodes):
            if not isinstance(node, dict):
                raise GraphValidationError(f"nodes[{index}] must be an object")
            node_id = node.get("id")
            label = node.get("label")
            if not isinstance(node_id, str) or not node_id.strip():
                raise GraphValidationError(f"nodes[{index}].id must be a non-empty string")
            if node_id in ids:
                raise GraphValidationError(f"Duplicate node id: {node_id}")
            ids.add(node_id)
            if not isinstance(label, str) or not label.strip():
                raise GraphValidationError(f"nodes[{index}].label must be a non-empty string")
    if kind == "mindmap":
        root_id = graph.get("root")
        if root_id not in ids:
            raise GraphValidationError("mindmap.root must reference an existing node")
        by_id = {n["id"]: n for n in nodes}
        for node in nodes:
            parent = node.get("parent")
            if node["id"] == root_id:
                if parent is not None:
                    raise GraphValidationError("Root node must not have a parent")
            elif parent not in ids:
                raise GraphValidationError(
                    f"Mindmap node {node['id']} has missing parent {parent!r}"
                )
            # Walk parents to guard against cycles.
            seen = {node["id"]}
            cursor = parent
            while cursor is not None:
                if cursor in seen:
                    raise GraphValidationError(f"Parent cycle detected at {cursor}")
                seen.add(cursor)
                cursor = by_id[cursor].get("parent")
    elif kind == "matrix":
        matrix_type = graph.get("matrix_type", "generic")
        if matrix_type not in {"generic", "swot"}:
            raise GraphValidationError("matrix_type must be generic or swot")
        quadrants = graph.get("quadrants")
        if not isinstance(quadrants, list) or not quadrants:
            raise GraphValidationError("matrix.quadrants must be a non-empty array")
        matrix_layout = graph.get("matrix", {"rows": 2, "columns": 2})
        if not isinstance(matrix_layout, dict):
            raise GraphValidationError("matrix must be an object with rows and columns")
        if matrix_layout.get("rows", 2) != 2 or matrix_layout.get("columns", 2) != 2:
            raise GraphValidationError("current matrix renderer supports 2 rows and 2 columns")
        allowed_positions = {"top-left", "top-right", "bottom-left", "bottom-right"}
        seen_positions: set[str] = set()
        seen_ids: set[str] = set()
        for index, quadrant in enumerate(quadrants):
            if not isinstance(quadrant, dict):
                raise GraphValidationError(f"quadrants[{index}] must be an object")
            quadrant_id = quadrant.get("id")
            label = quadrant.get("label")
            position = quadrant.get("position")
            items = quadrant.get("items")
            if not isinstance(quadrant_id, str) or not quadrant_id.strip():
                raise GraphValidationError(f"quadrants[{index}].id must be a non-empty string")
            if quadrant_id in seen_ids:
                raise GraphValidationError(f"Duplicate quadrant id: {quadrant_id}")
            seen_ids.add(quadrant_id)
            if not isinstance(label, str) or not label.strip():
                raise GraphValidationError(f"quadrants[{index}].label must be a non-empty string")
            if position not in allowed_positions:
                raise GraphValidationError(
                    f"quadrants[{index}].position must be one of {sorted(allowed_positions)}"
                )
            if position in seen_positions:
                raise GraphValidationError(f"Duplicate matrix position: {position}")
            seen_positions.add(position)
            if not isinstance(items, list):
                raise GraphValidationError(f"quadrants[{index}].items must be an array")
            for item_index, item in enumerate(items):
                if isinstance(item, str):
                    if not item.strip():
                        raise GraphValidationError(
                            f"quadrants[{index}].items[{item_index}] must not be empty"
                        )
                elif isinstance(item, dict):
                    if not isinstance(item.get("label"), str) or not item["label"].strip():
                        raise GraphValidationError(
                            f"quadrants[{index}].items[{item_index}].label must be a non-empty string"
                        )
                else:
                    raise GraphValidationError(
                        f"quadrants[{index}].items[{item_index}] must be a string or object"
                    )
        if seen_positions != allowed_positions:
            missing = sorted(allowed_positions - seen_positions)
            raise GraphValidationError(f"matrix must define all four quadrants; missing: {missing}")
    else:
        edges = graph.get("edges", [])
        if not isinstance(edges, list):
            raise GraphValidationError("edges must be an array")
        for index, edge in enumerate(edges):
            if not isinstance(edge, dict):
                raise GraphValidationError(f"edges[{index}] must be an object")
            if edge.get("from") not in ids or edge.get("to") not in ids:
                raise GraphValidationError(
                    f"edges[{index}] must reference existing node ids"
                )
    return graph


def child_map(graph: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    children: dict[str, list[dict[str, Any]]] = {n["id"]: [] for n in graph["nodes"]}
    for node in graph["nodes"]:
        parent = node.get("parent")
        if parent is not None:
            children[parent].append(node)
    for items in children.values():
        items.sort(key=lambda item: item.get("order", 0))
    return children
