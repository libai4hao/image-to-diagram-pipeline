"""The typed graph model: parsing, immutability, and dict compatibility."""

from __future__ import annotations

import copy
import json
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

import img2diagram.model as model
from img2diagram import DiagramPipeline, ExtractionError, Graph, GraphValidationError, render_graph
from img2diagram.pipeline import Extraction, reconcile

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = sorted((ROOT / "samples").glob("*/graph.json"))
KINDS = {"mindmap", "process", "graph", "matrix"}


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("path", SAMPLES, ids=lambda item: item.parent.name)
def test_from_dict_parses_the_typed_view(path):
    raw = _load(path)
    graph = Graph.from_dict(raw)

    assert isinstance(graph, Graph)
    assert graph.title == raw["title"]
    assert graph.kind == raw["kind"]
    assert graph.schema_version == raw["schema_version"]
    assert graph.direction == raw.get("direction")
    assert graph.root == raw.get("root")
    assert len(graph.nodes) == len(raw.get("nodes") or [])
    assert len(graph.edges) == len(raw.get("edges") or [])
    assert len(graph.quadrants) == len(raw.get("quadrants") or [])
    assert all(isinstance(node.id, str) and node.label for node in graph.nodes)


@pytest.mark.parametrize("path", SAMPLES, ids=lambda item: item.parent.name)
def test_to_dict_round_trips_the_document(path):
    raw = _load(path)
    assert Graph.from_dict(raw).to_dict() == raw


@pytest.mark.parametrize("path", SAMPLES, ids=lambda item: item.parent.name)
def test_to_dict_returns_an_independent_copy(path):
    graph = Graph.from_dict(_load(path))
    first = graph.to_dict()
    first["title"] = "mutated"
    first.setdefault("nodes", []).clear()
    assert graph.title != "mutated"
    assert graph.to_dict()["title"] == graph.title
    assert graph.to_dict().get("nodes") == (graph.to_dict().get("nodes"))


@pytest.mark.parametrize("path", SAMPLES, ids=lambda item: item.parent.name)
def test_mapping_access_matches_the_json(path):
    raw = _load(path)
    graph = Graph.from_dict(raw)
    assert dict(graph) == raw
    assert graph["kind"] == raw["kind"]
    assert graph.get("missing", "fallback") == "fallback"
    assert [node["id"] for node in graph.get("nodes") or []] == [node.id for node in graph.nodes]
    if graph.kind != "matrix":
        assert [edge["from"] for edge in graph.get("edges") or []] == [edge.source for edge in graph.edges]
    else:
        assert [item["position"] for item in graph["quadrants"]] == [quadrant.position for quadrant in graph.quadrants]


def test_model_objects_compare_like_the_documents_they_wrap():
    raw = _load(ROOT / "samples/spring-mvc/graph.json")
    graph = Graph.from_dict(raw)
    assert graph == raw
    assert graph.nodes[0] == raw["nodes"][0]
    assert Graph.from_dict(raw) == graph
    with pytest.raises(TypeError):
        hash(graph)  # mutable containers are unhashable for the same reason


def test_graph_is_frozen_and_does_not_alias_the_source():
    raw = _load(ROOT / "samples/spring-mvc/graph.json")
    graph = Graph.from_dict(raw)

    with pytest.raises(FrozenInstanceError):
        graph.title = "other"  # type: ignore[misc]

    raw["title"] = "mutated after parsing"
    raw["nodes"].clear()
    assert graph.title != "mutated after parsing"
    assert graph.nodes


def test_coerce_returns_an_existing_graph_without_revalidating(monkeypatch):
    graph = Graph.from_dict(_load(ROOT / "samples/spring-mvc/graph.json"))
    calls = []
    monkeypatch.setattr(model, "validate_graph", lambda value: calls.append(value) or value)

    assert Graph.coerce(graph) is graph
    assert calls == []


def test_coerce_validates_a_raw_mapping_once(monkeypatch):
    raw = _load(ROOT / "samples/spring-mvc/graph.json")
    original = model.validate_graph
    calls = []
    monkeypatch.setattr(model, "validate_graph", lambda value: calls.append(value) or original(value))

    Graph.coerce(raw)
    assert len(calls) == 1


def test_render_validates_a_dict_once_and_a_graph_zero_times(monkeypatch):
    """The whole point of the model: the document is checked exactly once."""
    raw = _load(ROOT / "samples/spring-mvc/graph.json")
    original = model.validate_graph
    calls = []
    monkeypatch.setattr(model, "validate_graph", lambda value: calls.append(value) or original(value))

    render_graph(raw, formats=("mermaid",))
    assert len(calls) == 1

    parsed = Graph.from_dict(raw)
    calls.clear()
    render_graph(parsed, formats=("mermaid",))
    assert calls == []


def test_pipeline_render_parses_the_document_once(monkeypatch):
    raw = _load(ROOT / "samples/spring-mvc/graph.json")
    original = model.validate_graph
    calls = []
    monkeypatch.setattr(model, "validate_graph", lambda value: calls.append(value) or original(value))

    result = DiagramPipeline().render(raw, formats=("canvas", "mermaid"))
    assert len(calls) == 1
    # The public result stays a plain, JSON-ready document.
    assert isinstance(result.graph, dict)
    assert json.dumps(result.graph)


def test_invalid_documents_are_rejected_with_the_schema_error():
    with pytest.raises(GraphValidationError):
        Graph.from_dict({"kind": "process", "title": "no schema version"})


def test_extraction_validates_a_raw_dict_from_a_custom_extractor():
    graph = Extraction(graph=_load(ROOT / "samples/spring-mvc/graph.json"))
    assert isinstance(graph.graph, Graph)

    with pytest.raises(ExtractionError):
        Extraction(graph={"kind": "process", "title": "still missing the version"})


def test_typed_accessors_wrap_the_null_and_float_quirks():
    raw = {
        "schema_version": "1.0",
        "kind": "process",
        "title": "quirks",
        "nodes": [
            {"id": "a", "label": "A", "width": None, "height": 120.7, "color": 3},
            {"id": "b", "label": "B", "parent": "a"},
        ],
        "edges": [{"from": "a", "to": "b"}],
    }
    graph = Graph.from_dict(raw)
    first, second = graph.nodes

    assert first.width_or(430) == 430  # null means "not provided", not 0
    assert first.height_or(150) == 120  # floats are truncated like int_field()
    assert first.canvas_color == "3"  # bare integer normalised to a Canvas colour
    assert second.order is None
    assert graph.by_id["b"].parent == "a"
    assert graph.edges[0].directed is True  # default when the field is absent


def test_children_groups_and_sorts_by_order():
    raw = _load(ROOT / "samples/linux-roadmap/graph.json")
    graph = Graph.from_dict(raw)
    children = graph.children()

    assert set(children) == set(graph.by_id)
    for parent_id, group in children.items():
        orders = [node.order if node.order is not None else 0 for node in group]
        assert orders == sorted(orders)
        assert all(node.parent == parent_id for node in group)
    assert sum(len(group) for group in children.values()) == len(graph.nodes) - 1


def test_reconcile_returns_a_copy_and_never_mutates_the_input():
    raw = _load(ROOT / "samples/spring-mvc/graph.json")
    before = copy.deepcopy(raw)

    adjusted, warnings = reconcile(raw, title="Requested")

    assert raw == before  # the caller's document is untouched
    assert adjusted["title"] == "Requested"
    assert "标题已按请求覆盖" in warnings

    graph = Graph.from_dict(raw)
    adjusted_graph, _ = reconcile(graph, direction="TB")
    assert adjusted_graph["direction"] == "TB"
    assert graph.direction != "TB"
