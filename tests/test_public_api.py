import json
from pathlib import Path

import pytest
from PIL import Image

import img2diagram.pipeline as pipeline_module
from img2diagram import (
    DiagramPipeline,
    InputError,
    PipelineConfig,
    load_graph,
    render_graph,
    save_graph,
)

ROOT = Path(__file__).resolve().parents[1]
SPRING_GRAPH = ROOT / "samples/spring-mvc/graph.json"


def test_public_imports_and_render_in_memory():
    graph = load_graph(SPRING_GRAPH)
    artifacts = render_graph(graph, ("canvas", "mermaid"))
    assert set(artifacts) == {"canvas", "mermaid"}
    assert '"nodes"' in artifacts["canvas"]
    assert "flowchart LR" in artifacts["mermaid"]


def test_public_api_save_and_render_to_disk(tmp_path):
    graph = load_graph(SPRING_GRAPH)
    path = save_graph(graph, tmp_path / "data" / "graph.json")
    assert json.loads(path.read_text(encoding="utf-8"))["kind"] == "process"
    result = DiagramPipeline(PipelineConfig()).render(graph, formats="both", output_dir=tmp_path / "rendered")
    assert set(result.output_paths) == {"canvas", "mermaid"}
    assert all(Path(item).is_file() for item in result.output_paths.values())
    assert result.to_dict()["graph_path"] is None


def test_pipeline_run_uses_public_api_and_persists_graph(tmp_path, monkeypatch):
    graph = load_graph(SPRING_GRAPH)

    def fake_extract_graph(*args, **kwargs):
        return graph

    monkeypatch.setattr(pipeline_module, "extract_graph", fake_extract_graph)
    image = tmp_path / "input.png"
    # 预检会在付费调用前解码图片（数量 / 像素预算），所以这里用真实 PNG 而不是占位字节
    Image.new("RGB", (8, 8), "white").save(image, format="PNG")
    result = DiagramPipeline().run([image], kind="process", title="Process", output_dir=tmp_path / "out")
    assert result.graph_path is not None
    assert Path(result.graph_path).is_file()
    assert Path(result.output_paths["canvas"]).is_file()
    assert Path(result.output_paths["mermaid"]).is_file()


def test_pipeline_rejects_empty_inputs():
    with pytest.raises(InputError, match="At least one"):
        DiagramPipeline().run([])


def test_pipeline_rejects_missing_image():
    with pytest.raises(InputError, match="do not exist"):
        DiagramPipeline().extract([ROOT / "missing.png"])


def test_custom_renderer_can_be_registered_and_used(tmp_path):
    from img2diagram import register_renderer, unregister_renderer

    def debug_json(graph):
        # Renderers receive the typed Graph; it still answers mapping access, and
        # to_dict() is the documented way to get a JSON-ready document.
        assert graph["kind"] == "process"
        assert [node["id"] for node in graph["nodes"]] == [node.id for node in graph.nodes]
        return json.dumps(graph.to_dict(), ensure_ascii=False)

    register_renderer("debug-json", debug_json, extension=".debug.json")
    try:
        graph = load_graph(SPRING_GRAPH)
        result = DiagramPipeline().render(graph, formats="debug-json", output_dir=tmp_path)
        output = Path(result.output_paths["debug-json"])
        assert output.name.endswith(".debug.json")
        assert json.loads(output.read_text(encoding="utf-8"))["kind"] == "process"
    finally:
        unregister_renderer("debug-json")


def test_pipeline_rejects_unknown_diagram_kind(tmp_path):
    image = tmp_path / "input.png"
    image.write_bytes(b"placeholder")
    with pytest.raises(InputError, match="Unsupported diagram kind"):
        DiagramPipeline().extract([image], kind="not-a-diagram")


def test_pipeline_run_can_merge_overlapping_screenshots_before_extract(tmp_path, monkeypatch):
    graph = load_graph(ROOT / "samples/linux-roadmap/graph.json")

    def fake_extract_graph(*args, **kwargs):
        return graph

    monkeypatch.setattr(pipeline_module, "extract_graph", fake_extract_graph)
    inputs = ROOT / "samples/linux-roadmap/inputs"
    result = DiagramPipeline().run(
        [inputs / "Linux学习路线1.PNG", inputs / "Linux学习路线2.PNG"],
        kind="mindmap",
        output_dir=tmp_path / "pipeline-output",
        merge={
            "offset": (52, 207),
            "prefer_second_from_y": 593,
            "clear_uncovered": True,
            "crop_bottom": 30,
        },
    )
    assert result.merge_offset == (52, 207)
    assert result.merged_image is not None and Path(result.merged_image).is_file()
    assert result.graph_path is not None and Path(result.graph_path).is_file()


def test_version_matches_pyproject():
    """包内 __version__ 与 pyproject 的 version 必须一致，避免发布漂移。"""
    import img2diagram
    from img2diagram.config import load_config_file

    # 用包内 loader 而不是 tomllib：Python 3.10 没有 tomllib
    pyproject = load_config_file(ROOT / "pyproject.toml")
    assert img2diagram.__version__ == pyproject["project"]["version"]


def test_render_plans_the_layout_once(monkeypatch):
    """布局只算一次：渲染与告警必须共用同一份 plan。"""
    calls = []
    real_layout = pipeline_module.layout

    def counting_layout(graph, options=None, measurer=None):
        calls.append(graph.get("title"))
        return real_layout(graph, options, measurer)

    monkeypatch.setattr(pipeline_module, "layout", counting_layout)
    graph = load_graph(SPRING_GRAPH)

    result = DiagramPipeline().render(graph, formats=("canvas", "mermaid"))
    assert len(calls) == 1
    assert set(result.output_paths) == set()


def test_render_warnings_come_from_the_shared_plan():
    graph = load_graph(ROOT / "samples/spring-mvc/graph.json")
    result = DiagramPipeline().render(graph, formats=("canvas",))
    from img2diagram.layout import layout
    from img2diagram.pipeline import collect_warnings

    assert result.warnings == collect_warnings(graph, plan=layout(graph))


def test_render_graph_rejects_a_plan_from_another_graph():
    from img2diagram import RenderingError, layout, render_graph

    graph = load_graph(SPRING_GRAPH)
    other = {
        "schema_version": "1.0",
        "title": "other",
        "kind": "process",
        "nodes": [{"id": "x", "label": "X"}, {"id": "y", "label": "Y"}],
        "edges": [{"from": "x", "to": "y"}],
    }
    with pytest.raises(RenderingError, match="does not belong to this graph"):
        render_graph(graph, ("canvas",), plan=layout(other))


def test_render_file_loads_a_document_and_writes_artifacts(tmp_path):
    from img2diagram import render_file

    source = save_graph(load_graph(SPRING_GRAPH), tmp_path / "graph.json")
    result = render_file(source, formats="canvas,mermaid", output_dir=tmp_path / "rendered")
    assert set(result.output_paths) == {"canvas", "mermaid"}
    mermaid = Path(result.output_paths["mermaid"]).read_text(encoding="utf-8")
    assert "flowchart LR" in mermaid
    assert result.graph_path is None


def test_render_file_rejects_an_unknown_format_before_reading_the_file(tmp_path):
    from img2diagram import InputError, render_file

    with pytest.raises(InputError, match="Unsupported output format"):
        render_file(tmp_path / "missing.json", formats="canvs")


def test_convert_images_is_a_thin_wrapper_around_run(tmp_path, monkeypatch):
    from img2diagram import convert_images

    graph = load_graph(SPRING_GRAPH)
    monkeypatch.setattr(pipeline_module, "extract_graph", lambda *args, **kwargs: graph)
    image = tmp_path / "input.png"
    Image.new("RGB", (8, 8), "white").save(image, format="PNG")
    result = convert_images(
        [image],
        config=PipelineConfig(model="vision-test"),
        kind="process",
        output_dir=tmp_path / "converted",
    )
    assert result.graph_path is not None and Path(result.graph_path).is_file()
    assert Path(result.output_paths["canvas"]).is_file()
