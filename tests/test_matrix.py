import json
from pathlib import Path

import pytest

from img2diagram.render_canvas import render_canvas
from img2diagram.render_mermaid import render_mermaid
from img2diagram.schema import GraphValidationError, validate_graph

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples/swot-flat-management/graph.json"


def load_sample():
    return json.loads(SAMPLE.read_text(encoding="utf-8"))


def test_swot_sample_validates_and_contains_all_19_source_items():
    graph = validate_graph(load_sample())
    assert graph["kind"] == "matrix"
    assert graph["matrix_type"] == "swot"
    assert len(graph["quadrants"]) == 4
    assert [len(q["items"]) for q in graph["quadrants"]] == [7, 6, 3, 3]
    assert sum(len(q["items"]) for q in graph["quadrants"]) == 19


def test_swot_renders_as_fixed_2x2_canvas_cards():
    graph = validate_graph(load_sample())
    canvas = render_canvas(graph)
    assert len(canvas["nodes"]) == 4
    assert canvas["edges"] == []
    coords = {(node["x"], node["y"]) for node in canvas["nodes"]}
    assert coords == {(60, 70), (620, 70), (60, 550), (620, 550)}
    assert all(node["width"] == 500 and node["height"] == 420 for node in canvas["nodes"])
    assert "管理层更容易受到基层员工爱戴" in "\n".join(n["text"] for n in canvas["nodes"])


def test_swot_renders_mermaid_two_rows_and_all_items():
    graph = validate_graph(load_sample())
    mermaid = render_mermaid(graph)
    assert "flowchart TB" in mermaid
    assert "subgraph top_row" in mermaid
    assert "subgraph bottom_row" in mermaid
    assert "S 优势" in mermaid and "W 劣势" in mermaid
    assert "O 机会" in mermaid and "T 威胁" in mermaid
    assert "真正硬仗打起来时，不确定自身战斗力" in mermaid


def test_swot_validation_requires_all_four_positions():
    graph = load_sample()
    graph["quadrants"] = graph["quadrants"][:-1]
    with pytest.raises(GraphValidationError, match="all four quadrants"):
        validate_graph(graph)


def test_matrix_validation_rejects_duplicate_positions():
    graph = load_sample()
    graph["quadrants"][3]["position"] = "bottom-left"
    with pytest.raises(GraphValidationError, match="Duplicate matrix position"):
        validate_graph(graph)
