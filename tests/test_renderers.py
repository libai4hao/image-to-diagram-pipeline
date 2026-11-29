import json
from pathlib import Path

from img2diagram.render_canvas import render_canvas
from img2diagram.render_mermaid import render_mermaid
from img2diagram.schema import validate_graph

ROOT = Path(__file__).resolve().parents[1]


def load_sample(name: str):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def test_linux_mindmap_is_valid_and_renders_both_formats():
    graph = validate_graph(load_sample("samples/linux-roadmap/graph.json"))
    assert graph["kind"] == "mindmap"
    mermaid = render_mermaid(graph)
    canvas = render_canvas(graph)
    assert "mindmap" in mermaid
    assert "Linux应用开发学习路线" in mermaid
    assert len(canvas["nodes"]) == 1 + 9
    assert len(canvas["edges"]) == 9


def test_spring_mvc_process_preserves_11_steps():
    graph = validate_graph(load_sample("samples/spring-mvc/graph.json"))
    mermaid = render_mermaid(graph)
    canvas = render_canvas(graph)
    assert graph["kind"] == "process"
    assert len(graph["edges"]) == 11
    assert "11. HTTP响应" in mermaid
    assert len(canvas["nodes"]) == 7
    assert len(canvas["edges"]) == 11
