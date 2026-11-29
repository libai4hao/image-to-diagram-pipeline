"""Minimal graph schema helpers used by extractors and renderers."""

from __future__ import annotations

from typing import Any


class GraphValidationError(ValueError):
    """Raised when a graph document does not match the expected schema."""


def validate_graph(graph: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(graph, dict):
        raise GraphValidationError("Graph root must be a JSON object")
    kind = graph.get("kind")
    if kind not in {"mindmap", "process", "graph"}:
        raise GraphValidationError("kind must be one of: mindmap, process, graph")
    nodes = graph.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        raise GraphValidationError("nodes must be a non-empty array")
    ids: set[str] = set()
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
