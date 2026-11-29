"""Layout invariant tests (M2/M3): sizing, spacing, pinning, cycles, determinism."""

import random

import pytest

from img2diagram import GraphValidationError, LayoutOptions, layout
from img2diagram.render_canvas import dumps_canvas, render_canvas


def _graph(nodes, edges, **extra):
    graph = {"schema_version": "1.0", "title": "inv", "kind": "graph", "nodes": nodes, "edges": edges}
    graph.update(extra)
    return graph


def _overlaps(a, b):
    return a.x < b.x + b.w and b.x < a.x + a.w and a.y < b.y + b.h and b.y < a.y + a.h


def _assert_no_overlap(plan):
    boxes = list(plan.boxes.values())
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            assert not _overlaps(boxes[i], boxes[j]), (boxes[i], boxes[j])


# ------------------------------------------------------------------ M2 sizing
def test_long_label_grows_card_height():
    long_label = "这是一个非常非常长的中文节点标签" * 5
    plan = layout(_graph([{"id": "a", "label": long_label}], []))
    assert plan.boxes["a"].h > 120


def test_fit_strict_keeps_explicit_height_and_warns():
    long_label = "这是一个非常非常长的中文节点标签" * 5
    graph = _graph([{"id": "a", "label": long_label, "height": 100}], [])
    plan = layout(graph, LayoutOptions(fit="strict"))
    assert plan.boxes["a"].h == 100
    assert any("strict" in w for w in plan.warnings)


def test_wide_node_pushes_next_layer_farther():
    narrow = layout(_graph([{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
                           [{"from": "a", "to": "b"}]))
    wide = layout(_graph([{"id": "a", "label": "A", "width": 600}, {"id": "b", "label": "B"}],
                         [{"from": "a", "to": "b"}]))
    assert wide.boxes["b"].x - wide.boxes["a"].x > narrow.boxes["b"].x - narrow.boxes["a"].x


def test_matrix_grows_with_many_items():
    quadrants = [
        {"id": f"q{i}", "label": f"Q{i}", "position": pos,
         "items": [f"条目{index}" for index in range(20)]}
        for i, pos in enumerate(("top-left", "top-right", "bottom-left", "bottom-right"))
    ]
    graph = {"schema_version": "1.0", "title": "m", "kind": "matrix", "quadrants": quadrants}
    plan = layout(graph)
    assert plan.boxes["q0"].h > 420
    # 行高自适应后，下排象限被推得更远
    assert plan.boxes["q2"].y > 550


def _matrix_with_widths(widths):
    positions = ("top-left", "top-right", "bottom-left", "bottom-right")
    quadrants = [
        {"id": f"q{index}", "label": f"Q{index}", "position": position,
         "items": ["条目"], "width": width}
        for index, (position, width) in enumerate(zip(positions, widths, strict=True))
    ]
    return {"schema_version": "1.0", "title": "m", "kind": "matrix", "quadrants": quadrants}


def test_matrix_cards_fill_their_column_and_row_cells():
    plan = layout(_matrix_with_widths([700, 500, 500, 500]))
    # 同一列的两张卡共享列宽与 x，不会出现参差的右边缘
    assert plan.boxes["q0"].w == plan.boxes["q2"].w == 700
    assert plan.boxes["q0"].x == plan.boxes["q2"].x
    assert plan.boxes["q1"].w == plan.boxes["q3"].w == 500
    assert plan.boxes["q1"].x == plan.boxes["q3"].x
    assert plan.boxes["q0"].right == plan.boxes["q2"].right


def test_matrix_explicit_quadrant_coordinates_are_ignored_with_a_warning():
    graph = _matrix_with_widths([500, 500, 500, 500])
    for quadrant in graph["quadrants"]:
        quadrant["x"], quadrant["y"] = 9000, 9000
    plan = layout(graph)
    assert plan.strategy == "quadrants"
    assert (plan.boxes["q0"].x, plan.boxes["q0"].y) != (9000, 9000)
    assert any("忽略象限显式坐标" in warning for warning in plan.warnings)


# ----------------------------------------------------------------- M3 pinning
def test_pinned_keeps_explicit_and_avoids_overlap():
    graph = _graph(
        [
            {"id": "a", "label": "A", "x": 80, "y": 80},
            {"id": "b", "label": "B"},
            {"id": "c", "label": "C"},
        ],
        [{"from": "a", "to": "b"}, {"from": "b", "to": "c"}],
    )
    plan = layout(graph)
    assert plan.strategy == "pinned"
    assert (plan.boxes["a"].x, plan.boxes["a"].y) == (80, 80)
    _assert_no_overlap(plan)
    assert any("部分节点缺少坐标" in w for w in plan.warnings)


def test_strict_rejects_partial_coordinates():
    graph = _graph([{"id": "a", "label": "A", "x": 10, "y": 10}, {"id": "b", "label": "B"}], [])
    with pytest.raises(GraphValidationError):
        layout(graph, LayoutOptions(coordinates="strict"))


def test_manual_overlap_is_warned():
    graph = _graph(
        [{"id": "a", "label": "A", "x": 0, "y": 0}, {"id": "b", "label": "B", "x": 50, "y": 50}],
        [],
    )
    plan = layout(graph)
    assert plan.strategy == "manual"
    assert any("重叠" in w for w in plan.warnings)


# ------------------------------------------------------------------ M3 cycles
def test_dense_cycle_grids_sparse_cycle_layers():
    dense = _graph(
        [{"id": str(i), "label": str(i)} for i in range(3)],
        [{"from": "0", "to": "1"}, {"from": "1", "to": "2"},
         {"from": "2", "to": "0"}, {"from": "1", "to": "0"}],
    )
    assert layout(dense).strategy == "grid"
    sparse = _graph(
        [{"id": str(i), "label": str(i)} for i in range(6)],
        [{"from": str(i), "to": str(i + 1)} for i in range(5)] + [{"from": "5", "to": "0"}],
    )
    assert layout(sparse).strategy == "layered"


def test_undirected_cycle_detection_is_direction_independent():
    graph = _graph(
        [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}, {"id": "c", "label": "C"}],
        [{"from": "a", "to": "b", "directed": False},
         {"from": "b", "to": "c", "directed": False},
         {"from": "a", "to": "c", "directed": False}],
    )
    plan = layout(graph)
    assert plan.cycle
    assert plan.back_edges
    _assert_no_overlap(plan)


def test_single_undirected_edge_is_not_a_cycle():
    graph = _graph(
        [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
        [{"from": "a", "to": "b", "directed": False}],
    )
    assert not layout(graph).cycle


# ------------------------------------------------- mindmap explicit coordinates
def _mindmap(branch_count, **node_extra):
    nodes = [{"id": "root", "label": "R", "parent": None}]
    nodes += [
        {"id": f"b{index}", "label": f"分支{index}", "parent": "root", **node_extra}
        for index in range(branch_count)
    ]
    return {"schema_version": "1.0", "title": "mm", "kind": "mindmap", "root": "root", "nodes": nodes}


def test_balanced_mindmap_warns_when_branch_coordinates_are_dropped():
    graph = _mindmap(10)
    graph["nodes"][1]["x"], graph["nodes"][1]["y"] = 7000, 7000
    plan = layout(graph)
    assert plan.strategy == "balanced"
    assert (plan.boxes["b0"].x, plan.boxes["b0"].y) != (7000, 7000)
    assert any("忽略分支显式坐标" in warning for warning in plan.warnings)


def test_node_density_mindmap_warns_when_coordinates_are_dropped():
    graph = _mindmap(3)
    graph["nodes"][2]["x"], graph["nodes"][2]["y"] = 6000, 6000
    plan = layout(graph, LayoutOptions(density="node"))
    assert plan.strategy == "tree"
    assert any("忽略非根节点显式坐标" in warning for warning in plan.warnings)


def test_compass_mindmap_honours_branch_coordinates_without_warning():
    graph = _mindmap(3)
    graph["nodes"][1]["x"], graph["nodes"][1]["y"] = 2600, 1200
    plan = layout(graph)
    assert plan.strategy == "compass"
    assert (plan.boxes["b0"].x, plan.boxes["b0"].y) == (2600, 1200)
    assert plan.warnings == []


# ------------------------------------------------------- random graph invariants
@pytest.mark.parametrize("seed", range(8))
@pytest.mark.parametrize("size", [1, 10, 60])
def test_random_graphs_are_non_overlapping_and_deterministic(seed, size):
    rng = random.Random(seed * 1000 + size)
    nodes = [{"id": f"n{i}", "label": f"节点{i}"} for i in range(size)]
    edges = []
    for i in range(size):
        for j in range(i + 1, size):
            if rng.random() < 0.12:
                edges.append({"from": f"n{i}", "to": f"n{j}"})
    if size > 2 and rng.random() < 0.5:
        edges.append({"from": f"n{size - 1}", "to": "n0"})  # 制造环
    graph = _graph(nodes, edges)
    plan = layout(graph)
    if plan.strategy != "manual":
        _assert_no_overlap(plan)
    for box in plan.boxes.values():
        assert plan.bounds.x <= box.x and plan.bounds.y <= box.y
        assert box.x + box.w <= plan.bounds.x + plan.bounds.w
        assert box.y + box.h <= plan.bounds.y + plan.bounds.h
    ids = set(plan.boxes)
    for edge_plan in plan.edges:
        assert edge_plan.from_side in {"left", "right", "top", "bottom"}
        assert edge_plan.to_side in {"left", "right", "top", "bottom"}
    assert ids == {n["id"] for n in nodes}
    assert dumps_canvas(graph) == dumps_canvas(graph)


def test_canvas_node_ids_unique_and_colours_are_strings():
    graph = _graph(
        [{"id": "a", "label": "A", "color": 3}, {"id": "b", "label": "B", "color": "5"}],
        [{"from": "a", "to": "b"}],
    )
    canvas = render_canvas(graph)
    ids = [node["id"] for node in canvas["nodes"]]
    assert len(ids) == len(set(ids))
    for node in canvas["nodes"]:
        if "color" in node:
            assert isinstance(node["color"], str)
