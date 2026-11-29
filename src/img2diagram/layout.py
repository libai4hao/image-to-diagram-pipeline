"""Placement planning for process/graph canvases.

Topological layering is a good fit for acyclic flowcharts. Cyclic relationship
graphs cannot be ranked that way, so they fall back to a grid unless the
extractor supplied coordinates. Both paths return final coordinates that the
renderer uses to decide attachment sides.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from .schema import int_field

DIRECTIONS = ("LR", "RL", "TB", "BT")


@dataclass
class LayoutPlan:
    positions: dict[str, tuple[int, int]] = field(default_factory=dict)
    levels: dict[str, int] = field(default_factory=dict)
    cycle: bool = False
    gridded: bool = False
    direction: str = "LR"

    def fallback_sides(self, source: str, target: str) -> tuple[str, str]:
        source_level = self.levels.get(source, 0)
        target_level = self.levels.get(target, 0)
        if self.direction in {"TB", "BT"}:
            if (target_level >= source_level) == (self.direction == "TB"):
                return "bottom", "top"
            return "top", "bottom"
        if (target_level >= source_level) == (self.direction == "LR"):
            return "right", "left"
        return "left", "right"


def _topological_levels(graph: dict[str, Any]) -> tuple[dict[str, int], int, dict[str, list[str]]]:
    ids = [node["id"] for node in graph["nodes"]]
    incoming = {node_id: 0 for node_id in ids}
    outgoing: dict[str, list[str]] = {node_id: [] for node_id in ids}
    for edge in graph.get("edges", []):
        outgoing[edge["from"]].append(edge["to"])
        incoming[edge["to"]] += 1
    levels = {node_id: 0 for node_id, degree in incoming.items() if degree == 0}
    queue = list(levels)
    resolved = 0
    for node_id in queue:
        resolved += 1
        for target in outgoing[node_id]:
            levels[target] = max(levels.get(target, 0), levels[node_id] + 1)
            incoming[target] -= 1
            if incoming[target] == 0:
                queue.append(target)
    for node_id in ids:
        levels.setdefault(node_id, 0)
    return levels, resolved, outgoing


def plan_positions(graph: dict[str, Any]) -> LayoutPlan:
    nodes = graph["nodes"]
    direction = graph.get("direction", "LR")
    if direction not in DIRECTIONS:
        direction = "LR"
    levels, resolved, _ = _topological_levels(graph)
    cycle = resolved != len(nodes)
    explicit = any(node.get("x") is not None or node.get("y") is not None for node in nodes)
    plan = LayoutPlan(levels=levels, cycle=cycle, direction=direction)

    if cycle and not explicit:
        # Grid fallback: readable, and honest about being an approximation.
        columns = max(1, math.ceil(math.sqrt(len(nodes))))
        for index, node in enumerate(nodes):
            column, row = index % columns, index // columns
            plan.positions[node["id"]] = (80 + column * 520, 80 + row * 300)
        plan.gridded = True
        return plan

    columns: dict[int, list[dict[str, Any]]] = {}
    for node in nodes:
        columns.setdefault(levels[node["id"]], []).append(node)
    max_level = max(levels.values(), default=0)
    for level, items in columns.items():
        for row, node in enumerate(items):
            if direction == "TB":
                default_x, default_y = 80 + row * 420, 80 + level * 260
            elif direction == "BT":
                default_x, default_y = 80 + row * 420, 80 + (max_level - level) * 260
            elif direction == "RL":
                default_x, default_y = 80 + (max_level - level) * 460, 80 + row * 220
            else:
                default_x, default_y = 80 + level * 460, 80 + row * 220
            plan.positions[node["id"]] = (
                int_field(node, "x", int(default_x)),
                int_field(node, "y", int(default_y)),
            )
    return plan
