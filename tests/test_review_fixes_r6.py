"""Regressions for the 0.7.2 performance patch and the review that followed it."""

import base64
import io
import json
import random
import threading
import time
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from img2diagram import (
    CachingExtractor,
    DiagramPipeline,
    Extraction,
    LayoutOptions,
    RenderingError,
    VisionExtractor,
    layout,
    render_graph,
)
from img2diagram.batch import BatchError, _effective_workers, run_manifest
from img2diagram.cache import DirCache
from img2diagram.extract import UpstreamLimiter, _image_data_url
from img2diagram.layout.contract import Box
from img2diagram.layout.layered import _overlapping_ids
from img2diagram.layout.measure import HeuristicMeasurer
from img2diagram.render_canvas import render_canvas
from img2diagram.schema import (
    MAX_GRAPH_EDGES,
    MAX_GRAPH_NODES,
    MAX_MATRIX_ITEMS,
    GraphValidationError,
    validate_graph,
)

# --- image preparation / merge -------------------------------------------------


def test_resized_jpeg_stays_jpeg(tmp_path):
    path = tmp_path / "a.jpg"
    Image.new("RGB", (3000, 1000), "white").save(path)
    url, _ = _image_data_url(path)
    assert url.startswith("data:image/jpeg;base64,")
    assert max(Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1]))).size) == 2048


def test_resized_png_stays_png(tmp_path):
    path = tmp_path / "a.png"
    Image.new("RGBA", (3000, 1000), (255, 0, 0, 128)).save(path)
    url, _ = _image_data_url(path)
    assert url.startswith("data:image/png;base64,")


def _textured_png(path: Path, size=(640, 480)) -> Path:
    rng = random.Random(20261227)
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    for _ in range(220):
        left = rng.randrange(0, size[0] - 20)
        top = rng.randrange(0, size[1] - 20)
        draw.rectangle(
            [left, top, left + rng.randrange(10, 90), top + rng.randrange(10, 90)],
            fill=(rng.randrange(256), rng.randrange(256), rng.randrange(256)),
            outline="black",
        )
    image.save(path)
    return path


def test_orb_retries_only_when_matches_are_insufficient(tmp_path, monkeypatch):
    pytest.importorskip("cv2")
    from img2diagram import merge

    first = _textured_png(tmp_path / "a.png")
    second = _textured_png(tmp_path / "b.png")
    calls = []

    def fake_align(cv2, np, a, b, features):
        calls.append(features)
        if features == merge.ORB_FAST_FEATURES:
            raise merge._InsufficientMatches("few matches")
        return (3, 4)

    monkeypatch.setattr(merge, "_align_orb", fake_align)
    assert merge.estimate_translation(first, second) == (3, 4)
    assert calls == [merge.ORB_FAST_FEATURES, merge.ORB_MAX_FEATURES]


def test_orb_does_not_retry_a_confirmed_zoom_mismatch(tmp_path, monkeypatch):
    pytest.importorskip("cv2")
    from img2diagram import merge

    first = _textured_png(tmp_path / "a.png")
    second = _textured_png(tmp_path / "b.png")
    calls = []

    def fake_align(cv2, np, a, b, features):
        calls.append(features)
        raise RuntimeError("Images appear to have different zoom/rotation")

    monkeypatch.setattr(merge, "_align_orb", fake_align)
    with pytest.raises(RuntimeError, match="zoom/rotation"):
        merge.estimate_translation(first, second)
    assert calls == [merge.ORB_FAST_FEATURES]


# --- layout --------------------------------------------------------------------


def test_sweep_matches_bruteforce():
    rng = random.Random(0)
    boxes = {str(i): Box(rng.randrange(900), rng.randrange(900), rng.randrange(1, 90), 40) for i in range(200)}
    brute = {k for k, a in boxes.items() if any(a.overlaps(b) for j, b in boxes.items() if j != k)}
    assert _overlapping_ids(boxes) == brute


def test_hybrid_root_is_sized_for_its_title_only():
    options = LayoutOptions(density="hybrid")
    nodes = [{"id": "r", "label": "根"}] + [{"id": f"n{i}", "label": f"子{i}", "parent": "r"} for i in range(30)]
    graph = {"schema_version": "1.0", "title": "m", "kind": "mindmap", "root": "r", "nodes": nodes}
    expected = max(150, HeuristicMeasurer(text_scale=options.text_scale).card_size("根", "", width=430)[1])
    assert layout(graph, options).boxes["r"].h == expected


def test_hybrid_depth_two_shows_each_node_in_exactly_one_card():
    nodes = [
        {"id": "r", "label": "根"},
        {"id": "a", "label": "甲", "parent": "r"},
        {"id": "b", "label": "乙", "parent": "a"},
        {"id": "c", "label": "丙", "parent": "b"},
        {"id": "d", "label": "丁", "parent": "b"},
    ]
    graph = {"schema_version": "1.0", "title": "m", "kind": "mindmap", "root": "r", "nodes": nodes}
    options = LayoutOptions(density="hybrid", hybrid_depth=2)
    plan = layout(graph, options)
    assert set(plan.boxes) == {"r", "a", "b"}

    canvas = render_canvas(graph, plan)
    texts = [node["text"] for node in canvas["nodes"]]
    all_text = "\n".join(texts)
    for label in ("根", "甲", "乙", "丙", "丁"):
        assert all_text.count(label) == 1, label
    a_card = next(text for text in texts if text.startswith("# 甲"))
    assert "乙" not in a_card
    b_card = next(text for text in texts if text.startswith("# 乙"))
    assert "丙" in b_card and "丁" in b_card

    measurer = HeuristicMeasurer(text_scale=options.text_scale)
    width = options.mindmap_branch_width
    assert plan.boxes["a"].h == measurer.card_size("甲", "", width=width)[1]
    assert plan.boxes["b"].h == measurer.card_size("乙", "丙\n丁", width=width)[1]


def test_hybrid_depth_zero_is_rejected_instead_of_dropping_descendants():
    graph = {
        "schema_version": "1.0",
        "title": "m",
        "kind": "mindmap",
        "root": "r",
        "nodes": [{"id": "r", "label": "根"}, {"id": "a", "label": "甲", "parent": "r"}],
    }
    with pytest.raises(ValueError, match="hybrid_depth"):
        LayoutOptions(density="hybrid", hybrid_depth=0)
    with pytest.raises(ValueError, match="hybrid_depth"):
        LayoutOptions.from_dict({"density": "hybrid", "hybrid_depth": 0})
    with pytest.raises(RenderingError, match="hybrid_depth"):
        render_graph(graph, ("canvas",), layout_options={"density": "hybrid", "hybrid_depth": 0})


def test_hybrid_depth_one_still_folds_the_whole_branch_subtree():
    nodes = [
        {"id": "r", "label": "根"},
        {"id": "a", "label": "甲", "parent": "r"},
        {"id": "b", "label": "乙", "parent": "a"},
        {"id": "c", "label": "丙", "parent": "b"},
    ]
    graph = {"schema_version": "1.0", "title": "m", "kind": "mindmap", "root": "r", "nodes": nodes}
    plan = layout(graph, LayoutOptions(density="hybrid", hybrid_depth=1))
    assert set(plan.boxes) == {"r", "a"}
    texts = [node["text"] for node in render_canvas(graph, plan)["nodes"]]
    assert texts[0] == "# 根"
    a_card = next(text for text in texts if text.startswith("# 甲"))
    assert "乙" in a_card and "丙" in a_card


# --- batch concurrency / cache -------------------------------------------------


class SlowExtractor:
    def __init__(self, delay=0.05):
        self.delay = delay
        self.calls = 0
        self.active = 0
        self.max_active = 0
        self._lock = threading.Lock()

    def extract(self, request):
        with self._lock:
            self.active += 1
            self.calls += 1
            self.max_active = max(self.max_active, self.active)
        try:
            if "bad" in request.images[0].name:
                raise RuntimeError("boom")
            time.sleep(self.delay)
            node = {"id": "a", "label": "a"}
            graph = {"schema_version": "1.0", "title": "t", "kind": "process", "nodes": [node], "edges": []}
            return Extraction(graph)
        finally:
            with self._lock:
                self.active -= 1


class CountingExtractor:
    def __init__(self):
        self.calls = 0

    def extract(self, request):
        self.calls += 1
        node = {"id": "a", "label": "a"}
        return Extraction({"schema_version": "1.0", "title": "t", "kind": "process", "nodes": [node], "edges": []})


def _manifest(tmp_path, names):
    for name in names:
        (tmp_path / f"{name}.png").write_bytes(b"x")
    path = tmp_path / "m.json"
    path.write_text(json.dumps({"jobs": [{"id": n, "images": [f"{n}.png"]} for n in names]}), encoding="utf-8")
    return path


def test_parallel_batch_keeps_order_and_runs_concurrently(tmp_path):
    extractor = SlowExtractor()
    engine = DiagramPipeline(extractor=extractor)
    report = run_manifest(_manifest(tmp_path, list("abcdefgh")), pipeline=engine, allowed_root=tmp_path, workers=4)
    assert [item["id"] for item in report["results"]] == list("abcdefgh")
    assert report["succeeded"] == 8
    assert 2 <= extractor.max_active <= 4


def test_parallel_batch_stops_submitting_after_failure(tmp_path):
    extractor = SlowExtractor()
    engine = DiagramPipeline(extractor=extractor)
    manifest = _manifest(tmp_path, ["bad", "b", "c", "d"])
    report = run_manifest(manifest, pipeline=engine, allowed_root=tmp_path, workers=2)
    assert report["failed"] == 1
    assert report["skipped"] == 2
    assert extractor.calls == 2


def test_batch_rejects_non_positive_workers(tmp_path):
    manifest = _manifest(tmp_path, ["a"])
    engine = DiagramPipeline(extractor=SlowExtractor())
    with pytest.raises(BatchError, match="at least 1"):
        run_manifest(manifest, pipeline=engine, allowed_root=tmp_path, workers=0)


def test_effective_workers_clamps_to_upstream_limiter():
    engine = DiagramPipeline(extractor=VisionExtractor(limiter=UpstreamLimiter(limit=1)))
    assert _effective_workers(engine, [{"id": "a"}, {"id": "b"}], ["a", "b"], 8) == 1


def test_effective_workers_unwraps_caching_extractor():
    class TinyCache:
        def get(self, key):
            return None

        def put(self, key, graph):
            return None

    inner = VisionExtractor(limiter=UpstreamLimiter(limit=1))
    engine = DiagramPipeline(extractor=CachingExtractor(inner, TinyCache()))
    assert _effective_workers(engine, [{"id": "a"}], ["a"], 8) == 1


def test_batch_falls_back_to_serial_when_default_and_explicit_output_dirs_collide(tmp_path):
    for name in ("a", "b"):
        (tmp_path / f"{name}.png").write_bytes(b"x")
    manifest = tmp_path / "m.json"
    manifest.write_text(
        json.dumps(
            {
                "jobs": [
                    {"id": "a", "images": ["a.png"]},
                    {"id": "b", "images": ["b.png"], "output_dir": "build/a"},
                ]
            }
        ),
        encoding="utf-8",
    )
    extractor = SlowExtractor()
    report = run_manifest(manifest, pipeline=DiagramPipeline(extractor=extractor), allowed_root=tmp_path, workers=4)
    assert report["succeeded"] == 2
    assert extractor.max_active == 1


def test_batch_cache_skips_second_paid_extraction(tmp_path):
    Image.new("RGB", (32, 32), "white").save(tmp_path / "shot.png")
    manifest = tmp_path / "m.json"
    manifest.write_text(json.dumps({"jobs": [{"id": "one", "images": ["shot.png"]}]}), encoding="utf-8")
    extractor = CountingExtractor()
    first = run_manifest(
        manifest,
        pipeline=DiagramPipeline(cache=DirCache(tmp_path / "cache"), extractor=extractor),
        allowed_root=tmp_path,
    )
    second = run_manifest(
        manifest,
        pipeline=DiagramPipeline(cache=DirCache(tmp_path / "cache"), extractor=extractor),
        allowed_root=tmp_path,
    )
    assert first["succeeded"] == second["succeeded"] == 1
    assert extractor.calls == 1


def test_batch_cli_enables_cache_by_default_and_no_cache_disables(tmp_path, monkeypatch):
    from img2diagram import cli

    monkeypatch.setenv("IMG2DIAGRAM_CACHE_DIR", str(tmp_path / "cache"))
    manifest = tmp_path / "m.json"
    manifest.write_text(json.dumps({"jobs": []}), encoding="utf-8")
    captured = {}

    def fake_run_manifest(
        manifest_path,
        *,
        continue_on_error,
        allowed_root,
        cache=None,
        workers=1,
        report_path=None,
        resume=False,
        max_retries=0,
    ):
        captured.update(cache=cache, workers=workers, report_path=report_path, resume=resume, retries=max_retries)
        return {"total": 0, "succeeded": 0, "failed": 0, "skipped": 0, "results": []}

    monkeypatch.setattr(cli, "run_manifest", fake_run_manifest)
    assert cli.main(["batch", str(manifest)]) == 0
    assert isinstance(captured["cache"], DirCache)
    assert captured["workers"] == 1
    assert captured["resume"] is False
    assert captured["retries"] == 2
    assert cli.main(["batch", str(manifest), "--no-cache", "--workers", "3", "--resume", "--retries", "4"]) == 0
    assert captured["cache"] is None
    assert captured["workers"] == 3
    assert captured["resume"] is True
    assert captured["retries"] == 4


# --- HTTP cache opt-in ---------------------------------------------------------


def _png_bytes() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (32, 32), "white").save(buffer, format="PNG")
    return buffer.getvalue()


def test_pipeline_extract_use_cache_routes_through_cache(tmp_path):
    extractor = CountingExtractor()
    pipe = DiagramPipeline(cache=DirCache(tmp_path / "cache"), extractor=extractor)
    image = tmp_path / "shot.png"
    Image.new("RGB", (32, 32), "white").save(image)
    pipe.extract([image], use_cache=True)
    pipe.extract([image], use_cache=True)
    assert extractor.calls == 1


def test_http_convert_caches_repeated_uploads_when_enabled(tmp_path):
    from fastapi.testclient import TestClient

    from img2diagram.api import create_app

    extractor = CountingExtractor()
    engine = DiagramPipeline(cache=DirCache(tmp_path / "cache"), extractor=extractor)
    client = TestClient(create_app(engine))
    payload = _png_bytes()
    for _ in range(2):
        response = client.post(
            "/v1/diagrams/convert",
            data={"formats": "canvas"},
            files={"files": ("a.png", payload, "image/png")},
        )
        assert response.status_code == 200
    assert extractor.calls == 1


def test_http_convert_does_not_cache_by_default():
    from fastapi.testclient import TestClient

    from img2diagram.api import create_app

    extractor = CountingExtractor()
    client = TestClient(create_app(DiagramPipeline(extractor=extractor)))
    payload = _png_bytes()
    for _ in range(2):
        response = client.post(
            "/v1/diagrams/convert",
            data={"formats": "canvas"},
            files={"files": ("a.png", payload, "image/png")},
        )
        assert response.status_code == 200
    assert extractor.calls == 2


def test_http_cache_env_flag_builds_disk_cache(tmp_path, monkeypatch):
    from img2diagram import api

    monkeypatch.setenv("IMG2DIAGRAM_HTTP_CACHE", "1")
    monkeypatch.setenv("IMG2DIAGRAM_CACHE_DIR", str(tmp_path / "cache"))
    captured = {}

    class RecordingPipeline:
        def __init__(self, *args, **kwargs):
            captured["cache"] = kwargs.get("cache")

    monkeypatch.setattr(api, "DiagramPipeline", RecordingPipeline)
    api.create_app()
    assert isinstance(captured["cache"], DirCache)


def test_http_cache_env_unset_keeps_cache_off(monkeypatch):
    from img2diagram import api

    monkeypatch.delenv("IMG2DIAGRAM_HTTP_CACHE", raising=False)
    captured = {}

    class RecordingPipeline:
        def __init__(self, *args, **kwargs):
            captured["cache"] = kwargs.get("cache")

    monkeypatch.setattr(api, "DiagramPipeline", RecordingPipeline)
    api.create_app()
    assert captured["cache"] is None


# --- graph resource limits -----------------------------------------------------


def _process_graph(nodes, edges=()):
    return {
        "schema_version": "1.0",
        "title": "big",
        "kind": "process",
        "nodes": nodes,
        "edges": list(edges),
    }


def test_graph_node_limit_rejects_oversized_graph():
    nodes = [{"id": f"n{i}", "label": "x"} for i in range(MAX_GRAPH_NODES + 1)]
    with pytest.raises(GraphValidationError, match="node limit"):
        validate_graph(_process_graph(nodes))


def test_graph_edge_limit_rejects_oversized_graph():
    nodes = [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}]
    edges = [{"from": "a", "to": "b"} for _ in range(MAX_GRAPH_EDGES + 1)]
    with pytest.raises(GraphValidationError, match="edge limit"):
        validate_graph(_process_graph(nodes, edges))


def test_matrix_item_limit_rejects_oversized_quadrant():
    quadrants = [
        {"id": "q1", "label": "Q1", "position": "top-left", "items": ["x"] * (MAX_MATRIX_ITEMS + 1)},
        {"id": "q2", "label": "Q2", "position": "top-right", "items": []},
        {"id": "q3", "label": "Q3", "position": "bottom-left", "items": []},
        {"id": "q4", "label": "Q4", "position": "bottom-right", "items": []},
    ]
    graph = {"schema_version": "1.0", "title": "m", "kind": "matrix", "quadrants": quadrants}
    with pytest.raises(GraphValidationError, match="item limit"):
        validate_graph(graph)


def test_http_render_rejects_graph_over_node_limit():
    from fastapi.testclient import TestClient

    from img2diagram.api import create_app

    graph = _process_graph([{"id": f"n{i}", "label": "x"} for i in range(MAX_GRAPH_NODES + 1)])
    client = TestClient(create_app(DiagramPipeline(extractor=CountingExtractor())))
    response = client.post("/v1/diagrams/render", json={"graph": graph, "formats": ["canvas"]})
    assert response.status_code == 422
    assert "node limit" in response.json()["detail"]
