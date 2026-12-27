"""Regression tests for the v0.5.1 architecture/code review findings."""

from __future__ import annotations

import base64
import io
import itertools
import random
from pathlib import Path

import pytest
from PIL import Image

import img2diagram.extract as ex
import img2diagram.pipeline as pipeline_module
from img2diagram import DiagramPipeline, GraphValidationError, PipelineConfig, layout, render_graph, validate_graph
from img2diagram.cache import DirCache
from img2diagram.pipeline import reconcile


def _process(nodes, edges):
    return {
        "schema_version": "1.0",
        "title": "t",
        "kind": "process",
        "direction": "LR",
        "nodes": [{"id": n, "label": n} for n in nodes],
        "edges": [{"from": e[0], "to": e[1], **(e[2] if len(e) > 2 else {})} for e in edges],
    }


CHAIN = list("ABCDEFGHIJ")
CHAIN_EDGES = list(itertools.pairwise(CHAIN))


# --- layered ranking: self-loops and undirected back edges -------------------------


def test_self_loop_does_not_collapse_downstream_nodes():
    plan = layout(_process(CHAIN, [*CHAIN_EDGES, ("D", "D")]))
    assert plan.strategy == "layered"
    assert [plan.levels[n] for n in CHAIN] == list(range(10))


def test_self_loop_alone_does_not_force_grid_on_small_flowchart():
    plan = layout(_process("ABC", [("A", "B"), ("B", "B"), ("B", "C")]))
    assert plan.strategy == "layered"
    assert plan.levels == {"A": 0, "B": 1, "C": 2}


@pytest.mark.parametrize("stored", [("D", "G"), ("G", "D")])
def test_undirected_shortcut_keeps_chain_levels_in_either_stored_direction(stored):
    plan = layout(_process(CHAIN, [*CHAIN_EDGES, (*stored, {"directed": False})]))
    assert plan.strategy == "layered"
    assert [plan.levels[n] for n in CHAIN] == list(range(10))


@pytest.mark.parametrize("seed", range(12))
def test_directed_forward_edges_always_increase_level(seed):
    rng = random.Random(seed)
    ids = [f"n{i}" for i in range(40)]
    edges = []
    for _ in range(60):
        a, b = rng.sample(ids, 2)
        edges.append((a, b, {"directed": False}) if rng.random() < 0.2 else (a, b))
    edges += [(n, n) for n in rng.sample(ids, 4)]
    graph = _process(ids, edges)
    plan = layout(graph)
    if plan.strategy != "layered":
        pytest.skip("grid fallback has no levels")
    for index, edge in enumerate(graph["edges"]):
        if edge["from"] == edge["to"] or index in plan.back_edges or edge.get("directed") is False:
            continue
        assert plan.levels[edge["to"]] > plan.levels[edge["from"]], (seed, edge)


# --- image preparation -------------------------------------------------------------


def _sent_image(path: Path) -> Image.Image:
    url, _ = ex._image_data_url(path)
    return Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1])))


def test_resized_transparent_png_is_flattened_onto_white(tmp_path):
    source = Image.new("RGBA", (3000, 600), (0, 0, 0, 0))
    path = tmp_path / "t.png"
    source.save(path)
    sent = _sent_image(path)
    assert sent.size[0] == ex.MAX_EDGE
    assert sent.getpixel((5, 5)) == (255, 255, 255)


def test_exif_orientation_is_applied_before_upload(tmp_path):
    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90 degrees: a 3000x1000 raster displays as 1000x3000
    path = tmp_path / "e.jpg"
    Image.new("RGB", (3000, 1000), "white").save(path, exif=exif)
    sent = _sent_image(path)
    assert sent.height > sent.width


def test_small_untagged_image_is_still_sent_byte_for_byte(tmp_path):
    path = tmp_path / "s.png"
    Image.new("RGB", (200, 100), "white").save(path)
    url, _ = ex._image_data_url(path)
    assert base64.b64decode(url.split(",", 1)[1]) == path.read_bytes()


# --- cache key / cache hygiene -----------------------------------------------------


def test_fingerprint_changes_when_user_instruction_or_limits_change(monkeypatch):
    base = ex.extraction_fingerprint()
    monkeypatch.setattr(ex, "_build_instruction", lambda kind, title, include_coordinates=False: "a different prompt")
    assert ex.extraction_fingerprint() != base
    monkeypatch.undo()
    monkeypatch.setattr(ex, "MAX_EDGE", ex.MAX_EDGE + 1)
    assert ex.extraction_fingerprint() != base


class _DictCache:
    def __init__(self):
        self.data: dict[str, dict] = {}

    def get(self, key):
        return self.data.get(key)

    def put(self, key, graph):
        self.data[key] = graph


def test_changing_the_extraction_prompt_invalidates_stored_graphs(tmp_path, monkeypatch):
    image = tmp_path / "in.png"
    Image.new("RGB", (40, 40), "white").save(image)
    cache = _DictCache()
    calls = []

    def fake_extract(paths, **kwargs):
        calls.append(1)
        return _process("AB", [("A", "B")])

    monkeypatch.setattr("img2diagram.pipeline.extract_graph", fake_extract)
    pipe = DiagramPipeline(PipelineConfig(model="m"), cache=cache)
    pipe.run([image], output_dir=tmp_path / "out")
    pipe.run([image], output_dir=tmp_path / "out")
    assert len(calls) == 1  # identical request is served from the cache
    monkeypatch.setattr(ex, "_build_instruction", lambda kind, title, include_coordinates=False: "rewritten prompt")
    pipe.run([image], output_dir=tmp_path / "out")
    assert len(calls) == 2  # new prompt -> new key -> one more paid call
    assert len(cache.data) == 2


def test_invalid_cache_entry_is_treated_as_a_miss_and_overwritten(tmp_path, monkeypatch):
    image = tmp_path / "in.png"
    Image.new("RGB", (40, 40), "white").save(image)
    cache = _DictCache()
    calls = []

    def fake_extract(paths, **kwargs):
        calls.append(1)
        return _process("AB", [("A", "B")])

    monkeypatch.setattr("img2diagram.pipeline.extract_graph", fake_extract)
    pipe = DiagramPipeline(PipelineConfig(model="m"), cache=cache)
    pipe.run([image], output_dir=tmp_path / "out")
    (key,) = cache.data
    cache.data[key] = {"kind": "nonsense"}  # parseable JSON, not a graph

    pipe.run([image], output_dir=tmp_path / "out")
    assert len(calls) == 2
    validate_graph(cache.data[key])
    pipe.run([image], output_dir=tmp_path / "out")
    assert len(calls) == 2  # healed entry hits again


def test_dir_cache_put_goes_through_the_shared_atomic_writer(tmp_path, monkeypatch):
    seen = []
    import img2diagram.cache as cache_module
    from img2diagram.fsutil import write_text_atomic as real

    def spy(path, text, **kwargs):
        seen.append(Path(path).name)
        return real(path, text, **kwargs)

    monkeypatch.setattr(cache_module, "write_text_atomic", spy)
    cache = DirCache(tmp_path / "c")
    cache.put("k", {"a": 1})
    assert seen == ["k.json"]
    assert cache.get("k") == {"a": 1}
    assert not list((tmp_path / "c").glob("*.tmp"))


# --- warnings ----------------------------------------------------------------------


def test_mermaid_only_render_reports_no_canvas_layout_warnings():
    cyclic = _process("ABC", [("A", "B"), ("B", "C"), ("C", "A")])
    mermaid = DiagramPipeline().render(cyclic, formats="mermaid")
    canvas = DiagramPipeline().render(cyclic, formats="canvas")
    assert not any("网格" in w for w in mermaid.warnings)
    assert any("网格" in w for w in canvas.warnings)


def test_reconcile_reports_direction_override():
    graph, warnings = reconcile(_process("AB", [("A", "B")]), direction="TB")
    assert graph["direction"] == "TB"
    assert any("方向已按请求覆盖" in w for w in warnings)
    _, quiet = reconcile(_process("AB", [("A", "B")]), direction="LR")
    assert quiet == []


# --- HTTP render endpoint ----------------------------------------------------------


def test_http_render_plans_layout_once(monkeypatch):
    from fastapi.testclient import TestClient

    from img2diagram.api import create_app

    calls = []
    real = pipeline_module.layout
    monkeypatch.setattr(pipeline_module, "layout", lambda *a, **k: calls.append(1) or real(*a, **k))
    client = TestClient(create_app())
    response = client.post(
        "/v1/diagrams/render",
        json={"graph": _process("ABC", [("A", "B"), ("B", "C")]), "formats": ["canvas", "mermaid"]},
    )
    assert response.status_code == 200
    assert len(calls) == 1
    assert set(response.json()["artifacts"]) == {"canvas", "mermaid"}


@pytest.mark.parametrize(
    "payload",
    [{"graph": None}, {"graph": {"kind": "x"}}, {"graph": _process("AB", [("A", "B")]), "formats": 5}],
)
def test_http_render_rejects_bad_payloads_with_422(payload):
    from fastapi.testclient import TestClient

    from img2diagram.api import create_app

    assert TestClient(create_app()).post("/v1/diagrams/render", json=payload).status_code == 422


# --- colour contract ---------------------------------------------------------------


@pytest.mark.parametrize("color", ["red; x", "<script>", 3, "#12"])
def test_edge_color_rejects_non_canvas_values(color):
    with pytest.raises(GraphValidationError):
        validate_graph(_process("AB", [("A", "B", {"color": color})]))


@pytest.mark.parametrize("color", ["1", "6", "#f00", "#FF0000"])
def test_edge_color_accepts_canvas_values(color):
    graph = _process("AB", [("A", "B", {"color": color})])
    assert render_graph(graph, "canvas")


def test_quadrant_canvas_color_is_validated():
    positions = ["top-left", "top-right", "bottom-left", "bottom-right"]
    quadrants = [{"id": p, "label": p, "position": p, "items": ["x"]} for p in positions]
    graph = {"schema_version": "1.0", "title": "t", "kind": "matrix", "quadrants": quadrants}
    quadrants[0]["canvas_color"] = "<script>"
    with pytest.raises(GraphValidationError):
        validate_graph(graph)
    quadrants[0]["canvas_color"] = "3"
    validate_graph(graph)
