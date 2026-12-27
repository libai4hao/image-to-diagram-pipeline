"""Parity check between the JSON Schema contract and the runtime validator."""

import json
from pathlib import Path

import pytest

from img2diagram.schema import GraphValidationError, validate_graph

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "schemas" / "graph.schema.json"
SAMPLE = ROOT / "samples/linux-roadmap/graph.json"
MATRIX_SAMPLE = ROOT / "samples/swot-flat-management/graph.json"


def _build_cases():
    valid = json.loads(SAMPLE.read_text(encoding="utf-8"))

    def mutate(**replacements):
        clone = json.loads(json.dumps(valid))
        for key, value in replacements.items():
            clone[key] = value
        return clone

    missing_version = {key: value for key, value in valid.items() if key != "schema_version"}
    missing_title = {key: value for key, value in valid.items() if key != "title"}
    bad_order = json.loads(json.dumps(valid))
    bad_order["nodes"][1]["order"] = "2"
    bad_color = json.loads(json.dumps(valid))
    bad_color["nodes"][1]["color"] = "pink"
    nullable_node = json.loads(json.dumps(valid))
    nullable_node["nodes"][0].update(
        {
            "description": None,
            "shape": None,
            "color": None,
            "x": None,
            "y": None,
            "width": None,
            "height": None,
        }
    )
    nullable_edge = json.loads(json.dumps(valid))
    if nullable_edge.get("edges"):
        nullable_edge["edges"][0].update({"label": None, "directed": None, "color": None})
    nullable_top = json.loads(json.dumps(valid))
    nullable_top.update({"direction": None, "uncertain": None})
    matrix = json.loads(MATRIX_SAMPLE.read_text(encoding="utf-8"))
    nullable_quadrant = json.loads(json.dumps(matrix))
    nullable_quadrant["quadrants"][0].update(
        {
            "color": None,
            "fill": None,
            "x": None,
            "y": None,
            "width": None,
            "height": None,
        }
    )
    bad_quadrant_width = json.loads(json.dumps(matrix))
    bad_quadrant_width["quadrants"][0]["width"] = -1
    bad_quadrant_canvas_color = json.loads(json.dumps(matrix))
    bad_quadrant_canvas_color["quadrants"][0]["canvas_color"] = "<script>"
    good_quadrant_canvas_color = json.loads(json.dumps(matrix))
    good_quadrant_canvas_color["quadrants"][0]["canvas_color"] = "3"
    padded_node_color = json.loads(json.dumps(valid))
    padded_node_color["nodes"][0]["color"] = " 3 "
    padded_quadrant_canvas_color = json.loads(json.dumps(matrix))
    padded_quadrant_canvas_color["quadrants"][0]["canvas_color"] = " 3 "
    too_many_nodes = json.loads(json.dumps(valid))
    too_many_nodes["nodes"] = [{"id": f"n{i}", "label": "x"} for i in range(5001)]
    too_many_nodes["root"] = "n0"
    too_many_edges = {
        "schema_version": "1.0",
        "title": "t",
        "kind": "process",
        "nodes": [{"id": "a", "label": "a"}, {"id": "b", "label": "b"}],
        "edges": [{"from": "a", "to": "b"} for _ in range(10001)],
    }
    # 样例是 mindmap，没有 edges，边的颜色契约要用一张带边的小图来钉
    with_edges = {
        "schema_version": "1.0",
        "title": "t",
        "kind": "process",
        "nodes": [{"id": "a", "label": "a"}, {"id": "b", "label": "b"}],
        "edges": [{"from": "a", "to": "b"}],
    }
    bad_edge_color = json.loads(json.dumps(with_edges))
    bad_edge_color["edges"][0]["color"] = "red; x"
    null_mindmap_root = mutate(root=None)
    huge_coordinate = json.loads(json.dumps(valid))
    huge_coordinate["nodes"][0]["x"] = 10**1000
    return [
        pytest.param(valid, True, id="完整样例"),
        pytest.param(missing_version, False, id="缺少 schema_version"),
        pytest.param(missing_title, False, id="缺少 title"),
        pytest.param(bad_order, False, id="order 为字符串"),
        pytest.param(bad_color, False, id="节点颜色非法"),
        pytest.param(mutate(kind="process"), False, id="kind 与结构不匹配"),
        pytest.param(nullable_node, True, id="节点可空字段"),
        pytest.param(nullable_edge, True, id="边可空字段"),
        pytest.param(nullable_top, True, id="顶层可空字段"),
        pytest.param(nullable_quadrant, True, id="象限可空字段"),
        pytest.param(bad_quadrant_width, False, id="象限宽度为负"),
        pytest.param(bad_quadrant_canvas_color, False, id="象限 canvas_color 非法"),
        pytest.param(good_quadrant_canvas_color, True, id="象限 canvas_color 合法"),
        pytest.param(padded_node_color, True, id="节点 color 允许首尾空白"),
        pytest.param(padded_quadrant_canvas_color, True, id="象限 canvas_color 允许首尾空白"),
        pytest.param(too_many_nodes, False, id="节点数超过 5000"),
        pytest.param(too_many_edges, False, id="边数超过 10000"),
        pytest.param(bad_edge_color, False, id="边颜色非法"),
        pytest.param(null_mindmap_root, False, id="思维导图根节点为 null"),
        pytest.param(huge_coordinate, False, id="坐标超出安全整数范围"),
    ]


def _json_schema_errors(graph):
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return list(jsonschema.Draft202012Validator(schema).iter_errors(graph))


@pytest.mark.parametrize("graph,should_pass", _build_cases())
def test_runtime_validator_agrees_with_json_schema(graph, should_pass):
    schema_errors = _json_schema_errors(graph)
    try:
        validate_graph(graph)
        runtime_ok = True
    except GraphValidationError:
        runtime_ok = False
    assert runtime_ok is should_pass
    assert (not schema_errors) is should_pass
