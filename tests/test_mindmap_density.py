"""M4: mindmap balanced/tree density and Mermaid description degradation."""

from img2diagram import LayoutOptions, layout
from img2diagram.layout.compass import plan_compass
from img2diagram.pipeline import render_graph
from img2diagram.render_canvas import render_canvas
from img2diagram.render_mermaid import render_mermaid


def _mindmap(branch_count, depth=2):
    nodes = [{"id": "root", "label": "根"}]
    for i in range(branch_count):
        bid = f"b{i}"
        nodes.append({"id": bid, "label": f"分支{i}", "parent": "root"})
        parent = bid
        for d in range(depth):
            cid = f"{bid}_{d}"
            nodes.append({"id": cid, "label": f"子{i}_{d}", "parent": parent})
            parent = cid
    return {"schema_version": "1.0", "title": "mm", "kind": "mindmap", "root": "root", "nodes": nodes}


def _no_overlap(plan):
    boxes = list(plan.boxes.values())
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            assert not boxes[i].overlaps(boxes[j]), (boxes[i], boxes[j])


def test_many_branches_use_balanced_without_collision():
    for count in (5, 9, 15):
        plan = layout(_mindmap(count))
        assert plan.strategy == ("compass" if count <= 9 else "balanced")
        _no_overlap(plan)


def test_compass_branch_grows_to_fit_long_text():
    graph = _mindmap(1, depth=0)
    graph["nodes"][1]["description"] = "长" * 1000
    plan = layout(graph)
    assert plan.strategy == "compass"
    assert plan.boxes["b0"].h > 360
    _no_overlap(plan)


def test_compass_strict_mode_warns_instead_of_growing():
    graph = _mindmap(1, depth=0)
    graph["nodes"][1]["description"] = "长" * 1000
    plan = layout(graph, LayoutOptions(fit="strict"))
    assert plan.boxes["b0"].h == 360
    assert any("strict" in warning for warning in plan.warnings)


def test_compass_fallback_keeps_balanced_edges_in_branch_order():
    graph = _mindmap(4, depth=0)
    for node in graph["nodes"][1:]:
        node.update({"x": 0, "y": 0, "width": 100, "height": 100})
    heights = [200, 100, 100, 100]

    class FixedMeasurer:
        def card_size(self, label, description, *, width):
            return width, heights[int(label[-1])]

    plan = plan_compass(graph, measurer=FixedMeasurer())

    assert plan.strategy == "balanced"
    assert [edge.index for edge in plan.edges] == [0, 1, 2, 3]
    canvas = render_canvas(graph, plan)
    assert [edge["fromSide"] for edge in canvas["edges"]] == ["left", "right", "right", "left"]
    assert [edge["toSide"] for edge in canvas["edges"]] == ["right", "left", "left", "right"]


def test_compass_presets_follow_explicit_root():
    graph = _mindmap(3)
    base = layout(graph)
    graph["nodes"][0]["x"] = 2050
    graph["nodes"][0]["y"] = 1860
    shifted = layout(graph)
    for nid, box in base.boxes.items():
        if nid == "root":
            continue
        assert shifted.boxes[nid].x - box.x == 1000
        assert shifted.boxes[nid].y - box.y == 1000


def test_density_node_gives_every_node_a_card():
    graph = _mindmap(4, depth=2)
    plan = layout(graph, LayoutOptions(density="node"))
    assert plan.strategy == "tree"
    assert set(plan.boxes) == {n["id"] for n in graph["nodes"]}
    assert len(plan.edges) == len(graph["nodes"]) - 1
    _no_overlap(plan)
    canvas = render_canvas(graph, plan)
    assert len(canvas["nodes"]) == len(graph["nodes"])


def test_density_hybrid_folds_deep_nodes_into_parent_card():
    graph = _mindmap(3, depth=2)
    plan = layout(graph, LayoutOptions(density="hybrid", hybrid_depth=1))
    assert set(plan.boxes) == {"root", "b0", "b1", "b2"}
    canvas = render_canvas(graph, plan)
    branch_card = next(n for n in canvas["nodes"] if "分支0" in n["text"])
    assert "子0_0" in branch_card["text"]  # 折叠进父卡片
    assert "子0_1" in branch_card["text"]


def test_mermaid_mindmap_keeps_description_as_leaf():
    graph = _mindmap(2, depth=0)
    graph["nodes"][1]["description"] = "补充说明"
    text = render_mermaid(graph)
    assert "备注：补充说明" in text


def test_mermaid_flowchart_inlines_description_and_warns_on_truncation():
    graph = {
        "schema_version": "1.0",
        "title": "fc",
        "kind": "process",
        "nodes": [
            {"id": "a", "label": "A", "description": "短描述"},
            {"id": "b", "label": "B", "description": "长" * 300},
        ],
        "edges": [{"from": "a", "to": "b"}],
    }
    warnings = []
    text = render_mermaid(graph, warnings=warnings)
    assert "短描述" in text
    assert "…" in text
    assert any("截断" in w for w in warnings)


def test_mermaid_matrix_item_description_is_rendered():
    graph = {
        "schema_version": "1.0",
        "title": "mx",
        "kind": "matrix",
        "quadrants": [
            {
                "id": "q1",
                "label": "Q1",
                "position": "top-left",
                "items": [{"label": "条目", "description": "条目说明"}],
            },
            {"id": "q2", "label": "Q2", "position": "top-right", "items": []},
            {"id": "q3", "label": "Q3", "position": "bottom-left", "items": []},
            {"id": "q4", "label": "Q4", "position": "bottom-right", "items": []},
        ],
    }
    assert "条目说明" in render_mermaid(graph)
    # Canvas 也不静默丢弃条目描述：输出为缩进子项
    from img2diagram.render_canvas import render_canvas

    texts = [n["text"] for n in render_canvas(graph)["nodes"]]
    assert any("条目说明" in text for text in texts)


def test_render_graph_collects_renderer_warnings():
    graph = {
        "schema_version": "1.0",
        "title": "fc",
        "kind": "process",
        "nodes": [{"id": "a", "label": "A", "description": "长" * 300}],
        "edges": [],
    }
    warnings = []
    render_graph(graph, ("mermaid",), warnings=warnings)
    assert any("截断" in w for w in warnings)
