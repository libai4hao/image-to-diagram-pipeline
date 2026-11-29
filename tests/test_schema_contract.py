"""Parity check between the JSON Schema contract and the runtime validator."""

import json
from pathlib import Path

import pytest

from img2diagram.schema import GraphValidationError, validate_graph

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "schemas" / "graph.schema.json"
SAMPLE = ROOT / "samples/linux-roadmap/graph.json"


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
    return [
        pytest.param(valid, True, id="完整样例"),
        pytest.param(missing_version, False, id="缺少 schema_version"),
        pytest.param(missing_title, False, id="缺少 title"),
        pytest.param(bad_order, False, id="order 为字符串"),
        pytest.param(bad_color, False, id="节点颜色非法"),
        pytest.param(mutate(kind="process"), False, id="kind 与结构不匹配"),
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
