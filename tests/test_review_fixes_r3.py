"""Regressions for the third review pass (0.7.0 → 0.7.1).

Each test pins one finding from the review: geometry/contract mismatches that
produced renders that looked fine but were wrong, silent degradation, and
contract/robustness gaps. F5/F10 are covered in ``test_review_fixes_r2`` and
``test_architecture``; F13 is covered by the golden renders and the typed
renderer migration itself.
"""

from __future__ import annotations

import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from PIL import Image

from img2diagram import (
    DiagramPipeline,
    ExtractRequest,
    LayoutOptions,
    PipelineConfig,
    layout,
    slugify,
    validate_graph,
)
from img2diagram import extract as ex
from img2diagram.api import create_app
from img2diagram.cache import SingleFlight
from img2diagram.pipeline import CachingExtractor
from img2diagram.registry import DEFAULT_REGISTRY
from img2diagram.schema import GraphValidationError

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "schemas" / "graph.schema.json"


def _png(path: Path, size: tuple[int, int] = (8, 8)) -> Path:
    Image.new("RGB", size, "white").save(path, format="PNG")
    return path


def _process(nodes: list[str], edges: list[dict] | None = None) -> dict:
    return {
        "schema_version": "1.0",
        "title": "t",
        "kind": "process",
        "direction": "LR",
        "nodes": [{"id": node, "label": node} for node in nodes],
        "edges": edges or [],
    }


def _mindmap(branches: list[dict], root: dict | None = None) -> dict:
    nodes = [{"id": "r", "label": "Root", **(root or {})}]
    for index, extra in enumerate(branches):
        nodes.append({"id": f"b{index}", "label": f"B{index}", "parent": "r", "order": index, **extra})
    return {"schema_version": "1.0", "title": "mm", "kind": "mindmap", "root": "r", "nodes": nodes}


# ------------------------------------------------------- F1 compass attachment
def test_compass_edge_faces_a_branch_moved_by_explicit_coordinates():
    """预设说“分支在上”，坐标说“分支在下”：出边必须跟着坐标走。"""
    graph = _mindmap([{"x": 900, "y": 1900}], root={"x": 1000, "y": 800})

    plan = layout(graph)

    assert plan.strategy == "compass"
    edge = plan.edges[0]
    assert (edge.from_side, edge.to_side) == ("bottom", "top")
    assert plan.warnings == []


def test_compass_edge_faces_a_branch_moved_to_the_left():
    graph = _mindmap([{"x": -400, "y": 860}], root={"x": 1000, "y": 800})

    plan = layout(graph)

    edge = plan.edges[0]
    assert (edge.from_side, edge.to_side) == ("left", "right")


def test_compass_keeps_the_preset_side_when_the_card_still_matches():
    """默认坐标（相对根原点）不能被这次修正改动，否则 golden 全红。"""
    graph = _mindmap([{}])

    plan = layout(graph)

    assert (plan.edges[0].from_side, plan.edges[0].to_side) == ("top", "bottom")


# ------------------------------------------------------------- F2 slug length
def test_long_title_is_truncated_with_a_hash_tail():
    slug = slugify("标" * 300)

    assert len(slug) <= 60 + 1 + 6
    assert slug != slugify("标" * 299)  # 不同标题不会塌成同一个文件名


def test_long_basename_can_be_written_to_disk(tmp_path):
    pipeline = DiagramPipeline(PipelineConfig())
    result = pipeline.render(
        _process(["a"]),
        formats=("canvas",),
        output_dir=tmp_path,
        basename="标" * 300,
    )

    path = Path(result.output_paths["canvas"])
    assert path.exists()
    assert len(path.stem) <= 67


# ------------------------------------------- F3 plugins discovered before freeze
class _EntryPoint:
    name = "demo-format"

    @staticmethod
    def load():
        return lambda graph: "demo-format output"


def test_http_app_discovers_entry_point_plugins_before_freezing(monkeypatch):
    import importlib.metadata

    # DEFAULT_REGISTRY 可能已被别的用例标记为已加载；本用例要真的走一次发现。
    real_entry_points = importlib.metadata.entry_points

    def fake_entry_points(*args, **kwargs):
        if kwargs.get("group") == "img2diagram.renderers":
            return [_EntryPoint()]
        return real_entry_points(*args, **kwargs)

    monkeypatch.setattr(importlib.metadata, "entry_points", fake_entry_points)
    monkeypatch.setattr(DEFAULT_REGISTRY, "_loaded", False)
    monkeypatch.setattr(DEFAULT_REGISTRY, "load_errors", {})

    from fastapi.testclient import TestClient

    client = TestClient(create_app())
    response = client.post(
        "/v1/diagrams/render",
        json={"graph": _process(["a"]), "formats": ["demo-format"]},
    )

    assert response.status_code == 200, response.text
    assert response.json()["artifacts"]["demo-format"] == "demo-format output"


# --------------------------------------------- F4 single-flight shares failures
class _DictCache:
    def __init__(self) -> None:
        self._data: dict[str, dict] = {}
        self._lock = threading.Lock()

    def get(self, key: str):
        with self._lock:
            return None if key not in self._data else json.loads(json.dumps(self._data[key]))

    def put(self, key: str, graph: dict) -> None:
        with self._lock:
            self._data[key] = json.loads(json.dumps(graph))


class _CountingFailure:
    def __init__(self) -> None:
        self.calls = 0
        self._lock = threading.Lock()

    def extract(self, request):
        with self._lock:
            self.calls += 1
        if self.calls == 1:
            # 让所有等待者都挤进同一把锁。
            threading.Event().wait(0.2)
        raise RuntimeError("upstream exploded")


def test_concurrent_identical_failures_share_one_upstream_call(tmp_path):
    image = _png(tmp_path / "shot.png")
    inner = _CountingFailure()
    caching = CachingExtractor(inner, _DictCache(), config=PipelineConfig(), singleflight=SingleFlight())
    request = ExtractRequest((image,), title="t", kind="process")

    barrier = threading.Barrier(6)

    def call():
        barrier.wait()
        with pytest.raises(RuntimeError, match="upstream exploded"):
            caching.extract(request)

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(lambda _: call(), range(6)))

    assert inner.calls == 1

    # 失败不能粘住：下一次调用应重新打到上游。
    with pytest.raises(RuntimeError, match="upstream exploded"):
        caching.extract(request)
    assert inner.calls == 2


# ------------------------------------------------- F6 schema/runtime contract
def _with_edges(**edge_extra) -> dict:
    graph = _process(["a", "b"])
    graph["edges"] = [{"from": "a", "to": "b", **edge_extra}]
    return graph


@pytest.mark.parametrize(
    "graph,expected",
    [
        pytest.param({**_process(["a"]), "matrix_type": None}, True, id="matrix_type null"),
        pytest.param(_with_edges(color=" #fff "), True, id="边颜色带空白"),
        pytest.param({**_process(["a"]), "title": "   "}, False, id="title 全空白"),
        pytest.param({**_process(["a"]), "uncertain": ["  "]}, False, id="uncertain 全空白"),
    ],
)
def test_json_schema_and_runtime_validator_agree_on_edge_values(graph, expected):
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    schema_ok = not list(jsonschema.Draft202012Validator(schema).iter_errors(graph))
    try:
        validate_graph(graph)
        runtime_ok = True
    except GraphValidationError:
        runtime_ok = False
    assert schema_ok is expected
    assert runtime_ok is expected


# --------------------------------------------------------- F7 directed null
def test_directed_null_renders_as_an_arrow():
    graph = _with_edges(directed=None)

    result = DiagramPipeline(PipelineConfig()).render(graph, formats=("canvas", "mermaid"))

    canvas = json.loads(result.artifacts["canvas"])
    assert canvas["edges"][0]["toEnd"] == "arrow"
    assert "n_a --> n_b" in result.artifacts["mermaid"]
    assert "无向边" not in " ".join(result.warnings)


def test_directed_false_still_renders_a_plain_line():
    graph = _with_edges(directed=False)

    result = DiagramPipeline(PipelineConfig()).render(graph, formats=("canvas", "mermaid"))

    canvas = json.loads(result.artifacts["canvas"])
    assert canvas["edges"][0]["toEnd"] == "none"
    assert "n_a --- n_b" in result.artifacts["mermaid"]
    assert "1 条无向边按无箭头连接渲染" in " ".join(result.warnings)


# --------------------------------------------- F8 ignored explicit sizes warn
def test_balanced_layout_warns_about_ignored_branch_sizes():
    branches = [{"width": 900, "height": 400}] + [{} for _ in range(9)]

    plan = layout(_mindmap(branches))

    assert plan.strategy == "balanced"
    assert any("忽略分支显式尺寸" in warning and "b0" in warning for warning in plan.warnings)
    assert plan.boxes["b0"].w == LayoutOptions().mindmap_branch_width


def test_tree_density_warns_about_ignored_non_root_sizes():
    plan = layout(_mindmap([{"width": 900, "height": 400}]), LayoutOptions(density="node"))

    assert plan.strategy == "tree"
    assert any("忽略非根节点显式尺寸" in warning and "b0" in warning for warning in plan.warnings)
    assert plan.boxes["b0"].w == LayoutOptions().mindmap_branch_width


# ------------------------------------------- F9 slug collisions are reported
def test_two_basenames_that_share_a_slug_report_the_overwrite(tmp_path):
    pipeline = DiagramPipeline(PipelineConfig())

    first = pipeline.render(_process(["a"]), formats=("canvas",), output_dir=tmp_path, basename="A/B")
    second = pipeline.render(_process(["a"]), formats=("canvas",), output_dir=tmp_path, basename="A:B")

    assert first.output_paths == second.output_paths
    assert "产物已覆盖：a-b.canvas" in second.warnings


# ------------------------------------------------- F11 auth scheme casefold
def test_bearer_scheme_is_case_insensitive():
    from fastapi.testclient import TestClient

    client = TestClient(create_app(DiagramPipeline(PipelineConfig()), service_token="s3cret"))
    payload = {"graph": _process(["a"]), "formats": ["canvas"]}

    assert client.post("/v1/diagrams/render", json=payload).status_code == 401
    ok = client.post(
        "/v1/diagrams/render",
        json=payload,
        headers={"Authorization": "bearer s3cret"},
    )
    assert ok.status_code == 200, ok.text
    assert (
        client.post(
            "/v1/diagrams/render",
            json=payload,
            headers={"Authorization": "Bearer wrong"},
        ).status_code
        == 401
    )


# ------------------------------------------------ F12 preflight memoisation
def test_preflight_is_memoised_per_file_version(tmp_path, monkeypatch):
    image = _png(tmp_path / "shot.png")
    calls = []
    real = ex.preflight_raster

    def counting(path, **kwargs):
        calls.append(path)
        return real(path, **kwargs)

    monkeypatch.setattr(ex, "preflight_raster", counting)
    monkeypatch.setattr(ex, "_PREFLIGHT_CACHE", {})

    assert ex._preflight_image(image) == 64
    assert ex._preflight_image(image) == 64
    assert len(calls) == 1

    os.utime(image, (1_000_000, 1_000_000))
    stat = image.stat()
    os.utime(image, (stat.st_atime, stat.st_mtime + 5))

    ex._preflight_image(image)
    assert len(calls) == 2
