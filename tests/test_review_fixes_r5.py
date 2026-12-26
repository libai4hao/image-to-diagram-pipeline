"""Regression tests for review round 5 (cache resilience, layout bounds and deep mindmaps)."""

from __future__ import annotations

import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from PIL import Image

from img2diagram.api import create_app
from img2diagram.cache import DirCache
from img2diagram.layout import LayoutOptions, layout
from img2diagram.pipeline import (
    CachingExtractor,
    DiagramPipeline,
    Extraction,
    ExtractRequest,
    InputError,
    PipelineConfig,
)
from img2diagram.render_mermaid import render_mermaid
from img2diagram.schema import validate_graph


def _png(path: Path, size: tuple[int, int] = (40, 40)) -> Path:
    Image.new("RGB", size, (120, 180, 90)).save(path, format="PNG")
    return path


def _process_graph(title: str = "t", kind: str = "process") -> dict:
    return {
        "schema_version": "1.0",
        "title": title,
        "kind": kind,
        "nodes": [{"id": "a", "label": "A"}],
        "edges": [],
    }


# ---------------------------------------------- F1 cache write failure isolation
class _BrokenWriteCache:
    def get(self, key: str):
        return None

    def put(self, key: str, graph: dict) -> None:
        raise OSError("No space left on device")


def test_cache_write_failure_does_not_discard_paid_result(tmp_path, monkeypatch):
    image = _png(tmp_path / "in.png")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr("img2diagram.pipeline.extract_graph", lambda *a, **k: _process_graph())
    pipeline = DiagramPipeline(PipelineConfig(model="m"), cache=_BrokenWriteCache())

    result = pipeline.run([image], output_dir=tmp_path / "out")

    assert result.graph["kind"] == "process"
    assert Path(result.graph_path).is_file()
    assert any("缓存写入失败" in warning for warning in result.warnings)
    assert (tmp_path / "out" / "graph.json").is_file()


def test_cache_write_failure_does_not_poison_single_flight(tmp_path):
    image = _png(tmp_path / "in.png")
    shared = Extraction(_process_graph(), warnings=["inner warning"])
    calls = 0

    class SharedExtractor:
        def extract(self, request):
            nonlocal calls
            calls += 1
            return shared

    caching = CachingExtractor(SharedExtractor(), _BrokenWriteCache(), config=PipelineConfig(model="m"))

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: caching.extract(request=_req(image)), range(4)))

    assert all("缓存写入失败" in r.warnings[-1] for r in results)
    assert shared.warnings == ["inner warning"]
    # Always-miss cache means queued single-flight callers re-run inner after
    # reading an empty cache, but none of them fails with OSError.
    assert calls == 4


def _req(image: Path, kind: str = "process") -> ExtractRequest:
    return ExtractRequest((image,), kind=kind)


# ------------------------------------------------- F2 normalized kind cache key
def test_non_lowercase_kind_hits_its_own_cache(tmp_path, monkeypatch):
    image = _png(tmp_path / "in.png")
    calls: list[str] = []

    def fake_extract(paths, **kwargs):
        calls.append(kwargs["kind"])
        return _process_graph()

    monkeypatch.setattr("img2diagram.pipeline.extract_graph", fake_extract)
    cache = DirCache(tmp_path / "cache")
    pipeline = DiagramPipeline(PipelineConfig(model="m"), cache=cache)

    first = pipeline.run([image], kind="Process", output_dir=tmp_path / "out1")
    second = pipeline.run([image], kind=" process ", output_dir=tmp_path / "out2")
    third = pipeline.run([image], kind="process", output_dir=tmp_path / "out3")

    assert calls == ["process"]
    assert first.graph == second.graph == third.graph


# ------------------------------------------ F3 corrupt raster is InputError/400
def test_truncated_png_with_valid_header_raises_input_error(tmp_path):
    source = _png(tmp_path / "full.png", size=(300, 300))
    raw = source.read_bytes()
    truncated = tmp_path / "trunc.png"
    truncated.write_bytes(raw[: len(raw) // 2])

    with Image.open(truncated) as header_only:
        assert header_only.size == (300, 300)

    with pytest.raises(InputError, match="readable raster image"):
        DiagramPipeline(PipelineConfig(model="m")).extract([truncated])


def test_convert_endpoint_returns_400_for_truncated_png(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("OPENAI_MODEL", "test-model")
    source = _png(tmp_path / "full.png", size=(300, 300))
    raw = source.read_bytes()
    client = TestClient(create_app(service_token="tok"))

    response = client.post(
        "/v1/diagrams/convert",
        files=[("files", ("broken.png", raw[: len(raw) // 2], "image/png"))],
        data={"kind": "process"},
        headers={"Authorization": "Bearer tok"},
    )

    assert response.status_code == 400


def test_png_without_idat_chunk_is_rejected_as_input_error(tmp_path, monkeypatch):
    import struct
    import zlib

    from fastapi.testclient import TestClient

    monkeypatch.setenv("OPENAI_MODEL", "test-model")

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 10, 10, 8, 2, 0, 0, 0)) + chunk(b"IEND", b"")
    source = tmp_path / "no-idat.png"
    source.write_bytes(png)

    with pytest.raises(InputError, match="readable raster image"):
        DiagramPipeline(PipelineConfig(model="m")).extract([source])

    client = TestClient(create_app(service_token="tok"))
    response = client.post(
        "/v1/diagrams/convert",
        files=[("files", ("no-idat.png", png, "image/png"))],
        data={"kind": "process"},
        headers={"Authorization": "Bearer tok"},
    )
    assert response.status_code == 400


# ---------------------------------------------- F4 max_side_edges convergence
def test_side_spill_respects_max_side_edges_when_capacity_suffices():
    coords = [
        (-200, -600),
        (-200, -600),
        (-600, 600),
        (-600, -200),
        (-200, 600),
        (-200, 200),
        (600, -200),
        (-200, 200),
    ]
    nodes = [{"id": "root", "label": "root", "x": 0, "y": 0}] + [
        {"id": f"n{i}", "label": f"n{i}", "x": x, "y": y} for i, (x, y) in enumerate(coords)
    ]
    edges = [{"from": "root", "to": f"n{i}"} for i in range(len(coords))]
    graph = {
        "schema_version": "1.0",
        "title": "t",
        "kind": "process",
        "direction": "LR",
        "nodes": nodes,
        "edges": edges,
    }

    plan = layout(graph, LayoutOptions(max_side_edges=2))

    counts = Counter(plan.edges[i].from_side for i in range(len(edges)))
    assert max(counts.values()) <= 2


# ------------------------------------------- F5 tree root explicit box size
def test_tree_density_preserves_root_explicit_size():
    graph = {
        "schema_version": "1.0",
        "title": "mm",
        "kind": "mindmap",
        "root": "r",
        "nodes": [
            {"id": "r", "label": "root", "width": 300, "height": 100},
            {"id": "c", "label": "child", "parent": "r"},
        ],
    }

    plan = layout(graph, LayoutOptions(density="node"))

    assert plan.boxes["r"].w == 300
    assert plan.boxes["r"].h == 100
    assert plan.boxes["c"].w == LayoutOptions().mindmap_branch_width


def test_tree_density_strict_and_grow_root_height():
    graph = {
        "schema_version": "1.0",
        "title": "mm",
        "kind": "mindmap",
        "root": "r",
        "nodes": [
            {"id": "r", "label": "长" * 200, "width": 300, "height": 100},
            {"id": "c", "label": "child", "parent": "r"},
        ],
    }

    strict = layout(graph, LayoutOptions(density="node", fit="strict"))
    grow = layout(graph, LayoutOptions(density="node", fit="grow"))

    assert (strict.boxes["r"].w, strict.boxes["r"].h) == (300, 100)
    assert any("根节点" in warning and "strict" in warning for warning in strict.warnings)
    assert grow.boxes["r"].w == 300
    assert grow.boxes["r"].h > 100


# ---------------------------------------------------- F6 graph.json overwrite
def test_run_warns_before_overwriting_graph_json_and_uses_basename(tmp_path, monkeypatch):
    image = _png(tmp_path / "in.png")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(
        "img2diagram.pipeline.extract_graph",
        lambda *a, **k: _process_graph(),
    )
    pipeline = DiagramPipeline(PipelineConfig(model="m"))

    first = pipeline.run([image], output_dir=tmp_path / "out", basename="first")
    second = pipeline.run([image], output_dir=tmp_path / "out", basename="second")
    assert Path(first.graph_path).name == "first.graph.json"
    assert Path(second.graph_path).name == "second.graph.json"
    assert Path(first.graph_path).is_file() and Path(second.graph_path).is_file()

    third = pipeline.run([image], output_dir=tmp_path / "out")
    fourth = pipeline.run([image], output_dir=tmp_path / "out")
    assert Path(third.graph_path).name == "graph.json"
    assert not any("graph.json" in w for w in third.warnings)
    assert "产物已覆盖：graph.json" in fourth.warnings


def test_batch_jobs_sharing_output_dir_with_distinct_basenames_keep_their_graphs(tmp_path):
    source = tmp_path / "g.json"
    source.write_text(json.dumps(_process_graph("Original")), encoding="utf-8")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "manifest_version": 1,
                "jobs": [
                    {"id": "j1", "graph": "g.json", "basename": "one", "output_dir": "shared"},
                    {"id": "j2", "graph": "g.json", "basename": "two", "output_dir": "shared"},
                ],
            }
        ),
        encoding="utf-8",
    )
    from img2diagram.batch import run_manifest

    report = run_manifest(manifest, allowed_root=tmp_path)

    assert report["succeeded"] == 2 and report["failed"] == 0
    paths = [item["graph_path"] for item in report["results"]]
    assert len(set(paths)) == 2
    for path in paths:
        assert Path(path).is_file()


# ------------------------------------------------------ F7 deep mindmap walk
def _deep_mindmap(depth: int) -> dict:
    nodes = [{"id": "n0", "label": "n0", "parent": None}]
    for index in range(1, depth):
        nodes.append({"id": f"n{index}", "label": f"n{index}", "parent": f"n{index - 1}", "description": "d"})
    return {"schema_version": "1.0", "title": "deep", "kind": "mindmap", "root": "n0", "nodes": nodes}


def test_deep_mindmap_validates_and_renders_without_recursion_error(tmp_path):
    graph = _deep_mindmap(1200)
    validate_graph(graph)

    branch_plan = layout(graph)
    assert branch_plan.strategy == "compass"
    rendered = DiagramPipeline().render(graph, formats=("canvas", "mermaid"))
    assert "canvas" in rendered.artifacts and "mermaid" in rendered.artifacts

    node_plan = layout(graph, LayoutOptions(density="node"))
    assert len(node_plan.boxes) == 1200
    assert len(node_plan.edges) == 1199

    mermaid = render_mermaid(graph)
    assert mermaid.count("\n") > 1200
