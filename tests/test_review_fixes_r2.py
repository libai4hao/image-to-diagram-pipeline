"""Regression tests for the 0.7.x code review findings.

One test per reported defect: Mermaid matrix item escaping, validation/model
parity for collections a kind does not render, cheap pre-flight image budgets,
a silent compass→balanced fallback, a false cycle from duplicate undirected
relations, the HTTP image cap, matrix `strict` overflow and `--show-config`
masking.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from PIL import Image

from img2diagram import (
    DiagramPipeline,
    Graph,
    GraphValidationError,
    InputError,
    LayoutOptions,
    PipelineConfig,
    RenderingError,
    layout,
    save_graph,
    slugify,
    validate_graph,
)
from img2diagram.config import masked
from img2diagram.extract import MAX_IMAGES, MAX_TOTAL_PIXELS
from img2diagram.render_mermaid import render_mermaid

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "schemas" / "graph.schema.json"
POSITIONS = ("top-left", "top-right", "bottom-left", "bottom-right")


def _png(path: Path, size: tuple[int, int] = (8, 8)) -> Path:
    Image.new("RGB", size, "white").save(path, format="PNG")
    return path


def _process(nodes: list[str], edges: list[tuple]) -> dict:
    return {
        "schema_version": "1.0",
        "title": "t",
        "kind": "process",
        "direction": "LR",
        "nodes": [{"id": node, "label": node} for node in nodes],
        "edges": [{"from": edge[0], "to": edge[1], **(edge[2] if len(edge) > 2 else {})} for edge in edges],
    }


def _mindmap(branches: list[dict]) -> dict:
    nodes = [{"id": "r", "label": "Root"}]
    for index, extra in enumerate(branches):
        nodes.append({"id": f"b{index}", "label": f"B{index}", "parent": "r", "order": index, **extra})
    return {"schema_version": "1.0", "title": "mm", "kind": "mindmap", "root": "r", "nodes": nodes}


def _matrix(items: list, quadrant_kwargs: dict | None = None) -> dict:
    quadrant_kwargs = quadrant_kwargs or {}
    quadrants = [
        {"id": f"q{index}", "label": f"Q{index}", "position": position, "items": items, **quadrant_kwargs}
        for index, position in enumerate(POSITIONS)
    ]
    return {"schema_version": "1.0", "title": "m", "kind": "matrix", "quadrants": quadrants}


# ------------------------------------------------- renderer: matrix escaping
def test_matrix_item_description_is_escaped_exactly_once():
    """二次转义会把分隔符和实体变成字面量（&lt;br/&gt;），而不是换行。"""
    graph = _matrix(["one"])
    graph["quadrants"][0]["items"] = [{"label": "A & B", "description": "说明 <b>重点</b>"}]

    mermaid = render_mermaid(graph)

    assert "1. A &amp; B<br/>说明 &lt;b&gt;重点&lt;/b&gt;" in mermaid
    assert "&amp;lt;" not in mermaid
    assert "&lt;br/&gt;" not in mermaid


def test_matrix_plain_items_stay_byte_identical():
    """修复只影响带描述的条目：纯字符串条目的输出不变。"""
    mermaid = render_mermaid(_matrix(["one", "two"]))

    assert 'TL["<b>Q0</b><br/>1. one<br/>2. two"]' in mermaid


# ------------------------------------ validation / model parsing consistency
def test_unused_malformed_edges_are_rejected_by_both_validators():
    """mindmap 不渲染 edges，但文档里存在就必须合法，否则 Graph._parse 抛 KeyError。"""
    graph = _mindmap([{}])
    graph["edges"] = [{"from": "r"}]

    with pytest.raises(GraphValidationError):
        validate_graph(graph)

    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert list(jsonschema.Draft202012Validator(schema).iter_errors(graph))


def test_unused_malformed_nodes_are_rejected_by_both_validators():
    """matrix 不渲染 nodes，但列表里出现就是文档的一部分，必须校验。"""
    graph = _matrix(["one"])
    graph["nodes"] = [{"id": "x"}]

    with pytest.raises(GraphValidationError):
        validate_graph(graph)

    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert list(jsonschema.Draft202012Validator(schema).iter_errors(graph))


def test_malformed_optional_block_fails_as_a_validation_error(tmp_path):
    """_parse 的字段访问失败也必须收口成 GraphValidationError，不能泄漏 KeyError。"""
    graph = _process(["A", "B"], [("A", "B")])
    graph["matrix"] = ["rows", 2]  # validate_graph 只在 kind=matrix 时检查它
    validate_graph(graph)

    with pytest.raises(GraphValidationError, match="malformed graph document"):
        Graph.from_dict(graph)
    with pytest.raises(RenderingError):
        save_graph(graph, tmp_path / "graph.json")


def test_non_numeric_matrix_rows_fails_as_a_validation_error(tmp_path):
    """int(matrix.rows) 的 ValueError 也必须收口成 GraphValidationError，不能泄漏裸 ValueError。"""
    graph = _process(["A", "B"], [("A", "B")])
    graph["matrix"] = {"rows": "abc"}  # validate_graph 只在 kind=matrix 时检查 rows/columns
    validate_graph(graph)

    with pytest.raises(GraphValidationError, match="malformed graph document"):
        Graph.from_dict(graph)
    with pytest.raises(RenderingError):
        save_graph(graph, tmp_path / "graph.json")


# --------------------------------------------------- cheap pre-flight budgets
def test_too_many_images_is_an_input_error_before_any_paid_call(tmp_path, monkeypatch):
    images = [_png(tmp_path / f"i{index}.png") for index in range(MAX_IMAGES + 1)]
    calls: list[int] = []
    monkeypatch.setattr("img2diagram.pipeline.extract_graph", lambda *a, **k: calls.append(1) or {})

    with pytest.raises(InputError, match="At most"):
        DiagramPipeline(PipelineConfig(model="m")).run(images)

    assert calls == []


def test_pixel_budget_is_an_input_error_without_a_cache(tmp_path, monkeypatch):
    images = [_png(tmp_path / "i.png", size=(40, 40))]
    calls: list[int] = []
    monkeypatch.setattr("img2diagram.pipeline.extract_graph", lambda *a, **k: calls.append(1) or {})
    monkeypatch.setattr("img2diagram.pipeline.MAX_TOTAL_PIXELS", 10)
    assert MAX_TOTAL_PIXELS > 10

    with pytest.raises(InputError, match="pixel budget"):
        DiagramPipeline(PipelineConfig(model="m")).run(images)

    assert calls == []


# ------------------------------------------------------- layout degradations
def test_compass_overlap_fallback_is_reported():
    """罗盘卡片重叠时会整图换成双列堆叠，这个降级必须出现在 warnings 里。"""
    plan = layout(_mindmap([{"x": 100, "y": 100}, {"x": 100, "y": 100}]))

    assert plan.strategy == "balanced"
    assert plan.warnings[0].startswith("一级分支卡片重叠")


def test_compass_strict_overlap_is_reported_and_kept():
    plan = layout(_mindmap([{"x": 100, "y": 100}, {"x": 100, "y": 100}]), LayoutOptions(fit="strict"))

    assert plan.strategy == "compass"
    assert any("strict" in warning for warning in plan.warnings)


def test_matrix_strict_overflow_is_reported():
    plan = layout(_matrix([f"条目 {index}" for index in range(12)], {"height": 200}), LayoutOptions(fit="strict"))

    assert any("strict" in warning for warning in plan.warnings)


# --------------------------------------------------- cycle detection fidelity
def test_duplicate_undirected_relations_are_not_a_cycle():
    """同一对节点的两条无向边是并行关系，不是环；此前会被判成回边并退回网格。"""
    graph = _process(["A", "B"], [("A", "B", {"directed": False}), ("B", "A", {"directed": False})])

    plan = layout(graph)

    assert plan.strategy == "layered"
    assert plan.cycle is False
    assert not any("环状" in warning for warning in plan.warnings)


def test_genuine_undirected_cycle_is_still_detected():
    graph = _process(
        ["A", "B", "C"],
        [
            ("A", "B", {"directed": False}),
            ("B", "C", {"directed": False}),
            ("C", "A", {"directed": False}),
        ],
    )

    assert layout(graph).cycle is True


# ------------------------------------------------------------- integration
def test_http_convert_caps_at_max_images(tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from img2diagram.api import create_app

    payload = _png(tmp_path / "cap.png").read_bytes()
    upload = [("files", (f"i{index}.png", payload, "image/png")) for index in range(MAX_IMAGES + 1)]

    response = TestClient(create_app()).post("/v1/diagrams/convert", files=upload)

    assert response.status_code == 400
    assert str(MAX_IMAGES) in response.json()["detail"]


def test_show_config_reports_unset_api_key_as_unset():
    values = {"base_url": None, "api_key": None, "model": None, "timeout": 300.0, "verify_tls": True}

    assert masked({}, values)["api_key"] == "default (unset)"
    assert masked({"api_key": "env:OPENAI"}, {**values, "api_key": "secret"})["api_key"] == "env:OPENAI (masked)"


# ------------------------------------------------- shared image pre-flight
def test_merge_and_extract_share_one_preflight_implementation(tmp_path):
    """两份私有副本会把每文件上限改在一侧、另一侧静默停留在旧值。"""
    from img2diagram import extract as extract_module
    from img2diagram import merge as merge_module

    broken = tmp_path / "broken.png"
    broken.write_bytes(b"not an image")

    for preflight in (extract_module._preflight_image, merge_module._preflight_image):
        with pytest.raises(ValueError, match="not a supported readable raster image"):
            preflight(broken)


def test_merge_and_extract_agree_on_the_pixel_cap(tmp_path, monkeypatch):
    from img2diagram import extract as extract_module
    from img2diagram import merge as merge_module

    image = _png(tmp_path / "small.png", size=(10, 10))
    monkeypatch.setattr(extract_module, "MAX_TOTAL_PIXELS", 10)
    monkeypatch.setattr(merge_module, "MAX_INPUT_PIXELS", 10)

    for preflight in (extract_module._preflight_image, merge_module._preflight_image):
        with pytest.raises(ValueError, match="pixel budget"):
            preflight(image)


# ------------------------------------------------------- body size middleware
def _http_scope(path: str) -> dict:
    return {"type": "http", "path": path, "headers": []}


def test_body_limit_replaces_a_response_that_never_started():
    from img2diagram.api import _BodySizeLimitMiddleware

    sent: list[dict] = []

    async def app(scope, receive, send):
        await receive()  # over the limit: _BodyTooLarge, no response started yet

    async def receive():
        return {"type": "http.request", "body": b"x" * 8, "more_body": False}

    async def send(message):
        sent.append(message)

    middleware = _BodySizeLimitMiddleware(app, render_limit=1024, convert_limit=4)
    asyncio.run(middleware(_http_scope("/v1/diagrams/convert"), receive, send))

    starts = [message for message in sent if message["type"] == "http.response.start"]
    assert [message["status"] for message in starts] == [413]


def test_body_limit_does_not_respond_twice_after_a_started_response():
    """已经发过 response.start 时再发一次是 ASGI 协议错误，只能截断 body。"""
    from img2diagram.api import _BodySizeLimitMiddleware

    sent: list[dict] = []

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await receive()  # raises _BodyTooLarge after the response already started
        await send({"type": "http.response.body", "body": b"ok"})

    async def receive():
        return {"type": "http.request", "body": b"x" * 8, "more_body": False}

    async def send(message):
        sent.append(message)

    middleware = _BodySizeLimitMiddleware(app, render_limit=1024, convert_limit=4)
    asyncio.run(middleware(_http_scope("/v1/diagrams/convert"), receive, send))

    starts = [message for message in sent if message["type"] == "http.response.start"]
    assert [message["status"] for message in starts] == [200]
    assert not [message for message in sent if message["type"] == "http.response.body"]


# --------------------------------------------------------- per-run artifacts
def test_merge_input_path_is_content_addressed(tmp_path, monkeypatch):
    graph = {"schema_version": "1.0", "title": "t", "kind": "graph", "nodes": [{"id": "a", "label": "A"}], "edges": []}
    monkeypatch.setattr("img2diagram.pipeline.extract_graph", lambda *args, **kwargs: graph)
    first_image = _png(tmp_path / "a.png")
    second_image = _png(tmp_path / "b.png")
    pipeline = DiagramPipeline(PipelineConfig(model="m"))

    first = pipeline.run([first_image, second_image], merge={"offset": (0, 0)}, output_dir=tmp_path / "out")
    second = pipeline.run([first_image, second_image], merge={"offset": (0, 0)}, output_dir=tmp_path / "out")
    other = pipeline.run([first_image, second_image], merge={"offset": (5, 5)}, output_dir=tmp_path / "out")

    # Same screenshots and same offset: one file, reused instead of piling up.
    assert first.merged_image and second.merged_image
    assert first.merged_image == second.merged_image
    assert Path(first.merged_image).is_file()
    # Different stitch parameters are a different merge input.
    assert other.merged_image and other.merged_image != first.merged_image


def test_merge_work_dir_keeps_only_the_newest_inputs(tmp_path, monkeypatch):
    graph = {"schema_version": "1.0", "title": "t", "kind": "graph", "nodes": [{"id": "a", "label": "A"}], "edges": []}
    monkeypatch.setattr("img2diagram.pipeline.extract_graph", lambda *args, **kwargs: graph)
    first_image = _png(tmp_path / "a.png")
    second_image = _png(tmp_path / "b.png")
    pipeline = DiagramPipeline(PipelineConfig(model="m"))

    for offset in range(7):
        pipeline.run([first_image, second_image], merge={"offset": (offset, offset)}, output_dir=tmp_path / "out")

    work = tmp_path / "out" / "_work"
    kept = sorted(work.glob("merged-*.png"))
    assert len(kept) == 5  # 7 distinct merges, newest five retained
    assert max(kept, key=lambda path: path.stat().st_mtime).is_file()


@pytest.mark.parametrize("title", ["CON", "NUL", "com1", "LPT9"])
def test_slugify_avoids_windows_reserved_device_names(title):
    """Windows 上 "con.canvas" 仍是设备名，扩展名不能救。"""
    assert slugify(title).endswith("-diagram")


def test_slugify_keeps_ordinary_titles_stable():
    assert slugify("Hello World") == "hello-world"
    assert slugify("Linux 应用开发学习路线") == "linux-应用开发学习路线"
