"""Shared graph fixtures for the byte-identity golden tests.

These cases are rendered with ``LayoutOptions.compat()`` and compared against
frozen pre-0.4 output, so M1/M2 cannot silently change default-size geometry.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _dag(direction: str) -> dict:
    return {
        "schema_version": "1.0",
        "title": f"dag-{direction}",
        "kind": "process",
        "direction": direction,
        "nodes": [
            {"id": "a", "label": "A"},
            {"id": "b", "label": "B"},
            {"id": "c", "label": "C"},
            {"id": "d", "label": "D"},
        ],
        "edges": [
            {"from": "a", "to": "b"},
            {"from": "a", "to": "c"},
            {"from": "b", "to": "d"},
            {"from": "c", "to": "d"},
        ],
    }


def _cycle_grid() -> dict:
    return {
        "schema_version": "1.0",
        "title": "cycle-grid",
        "kind": "graph",
        "nodes": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
        "edges": [{"from": "a", "to": "b"}, {"from": "b", "to": "a"}],
    }


def _mindmap(count: int) -> dict:
    nodes = [{"id": "r", "label": "Root"}]
    for i in range(count):
        nodes.append({"id": f"b{i}", "label": f"B{i}", "parent": "r", "order": i})
    return {
        "schema_version": "1.0",
        "title": f"mindmap-{count}",
        "kind": "mindmap",
        "root": "r",
        "nodes": nodes,
    }


def _matrix() -> dict:
    quadrants = []
    for index, position in enumerate(("top-left", "top-right", "bottom-left", "bottom-right")):
        quadrants.append(
            {
                "id": f"q{index}",
                "label": f"Q{index}",
                "position": position,
                "color": "#1683D8",
                "items": ["one", "two", "three"],
            }
        )
    return {"schema_version": "1.0", "title": "matrix", "kind": "matrix", "quadrants": quadrants}


def _labelled() -> dict:
    return {
        "schema_version": "1.0",
        "title": "labelled",
        "kind": "graph",
        "nodes": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
        "edges": [
            {"from": "a", "to": "b", "label": "rel", "directed": False},
            {"from": "b", "to": "a", "label": "back"},
        ],
    }


def _manual() -> dict:
    return {
        "schema_version": "1.0",
        "title": "manual",
        "kind": "process",
        "nodes": [
            {"id": "a", "label": "A", "x": 100, "y": 100},
            {"id": "b", "label": "B", "x": 700, "y": 300},
        ],
        "edges": [{"from": "a", "to": "b"}],
    }


CASES = {
    "dag_lr": _dag("LR"),
    "dag_tb": _dag("TB"),
    "dag_rl": _dag("RL"),
    "dag_bt": _dag("BT"),
    "cycle_grid": _cycle_grid(),
    "mindmap3": _mindmap(3),
    "mindmap9": _mindmap(9),
    "matrix": _matrix(),
    "labelled": _labelled(),
    "manual": _manual(),
}

SAMPLES = ("linux-roadmap", "spring-mvc", "swot-flat-management")


def sample_graph(name: str) -> dict:
    return json.loads((ROOT / "samples" / name / "graph.json").read_text(encoding="utf-8"))


def sample_output(name: str, title_slug: str, extension: str) -> str:
    path = ROOT / "samples" / name / "outputs" / f"{title_slug}{extension}"
    return path.read_text(encoding="utf-8")
