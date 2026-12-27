"""Layout options are one JSON object away from every entry point."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image

from img2diagram import DiagramPipeline, Extraction, InputError, LayoutOptions, layout, render_graph
from img2diagram.batch import run_manifest
from img2diagram.cli import main

ROOT = Path(__file__).resolve().parents[1]
MINDMAP = ROOT / "samples/linux-roadmap/graph.json"


def _mindmap():
    return json.loads(MINDMAP.read_text(encoding="utf-8"))


def _process():
    return {
        "schema_version": "1.0",
        "title": "p",
        "kind": "process",
        "direction": "LR",
        "nodes": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
        "edges": [{"from": "a", "to": "b"}],
    }


def _cards(artifact: str) -> int:
    """Canvas text cards; the JSON Canvas type for a node is ``text``."""
    return artifact.count('"type": "text"')


def _serve(graph, request):
    """Behave like a real extractor: align the graph with the request intent."""
    from img2diagram.pipeline import reconcile

    graph, warnings = reconcile(
        graph,
        title=request.title,
        kind=request.kind,
        direction=request.direction,
        matrix_type=request.matrix_type,
    )
    return Extraction(graph, warnings)


# ------------------------------------------------------------------ round trip
def test_defaults_and_compat_round_trip_through_json():
    for options in (LayoutOptions(), LayoutOptions.compat(), LayoutOptions(density="node", hybrid_depth=2)):
        assert LayoutOptions.from_dict(options.to_dict()) == options


def test_to_dict_is_json_serialisable():
    payload = LayoutOptions(density="hybrid").to_dict()
    assert payload["origin"] == [80, 80]
    assert json.loads(json.dumps(payload))["density"] == "hybrid"


def test_partial_object_layers_over_the_defaults():
    options = LayoutOptions.from_dict({"density": "node"})
    assert options.density == "node"
    assert options.fit == LayoutOptions().fit


@pytest.mark.parametrize(
    "payload",
    [
        {"densitiy": "node"},  # 拼错：必须报错，不能静默忽略
        {"density": "cards"},
        {"crossing_min": 1},
        {"origin": [80]},
        {"origin": ["80", 80]},
        {"node_size": "300x120"},
        {"text_scale": 0},
        {"text_scale": float("inf")},
        {"cycle_backedge_ratio": 1.5},
        {"hybrid_depth": -1},
        {"hybrid_depth": 0},
        {"max_side_edges": "2"},
    ],
)
def test_bad_layout_objects_are_rejected(payload):
    with pytest.raises((TypeError, ValueError)):
        LayoutOptions.from_dict(payload)


def test_non_object_layout_is_rejected():
    with pytest.raises(TypeError):
        LayoutOptions.from_dict(["density"])  # type: ignore[arg-type]


# --------------------------------------------------------------- in-process
def test_render_accepts_the_json_form_and_matches_the_object_form():
    graph = _mindmap()
    from_json = render_graph(graph, ("canvas",), layout_options={"density": "node"})
    from_object = render_graph(graph, ("canvas",), layout_options=LayoutOptions(density="node"))
    assert from_json == from_object
    assert _cards(from_json["canvas"]) > _cards(render_graph(graph, ("canvas",))["canvas"])


def test_layout_accepts_the_json_form():
    graph = _mindmap()
    assert layout(graph, {"density": "node"}).density == "node"


def test_run_rejects_a_bad_layout_before_the_paid_call(tmp_path):
    calls = []

    class Fixture:
        def extract(self, request):
            calls.append(request)
            return _serve(_mindmap(), request)

    image = tmp_path / "in.png"
    Image.new("RGB", (24, 24), "white").save(image)
    with pytest.raises(InputError, match="Invalid layout options"):
        DiagramPipeline(extractor=Fixture()).run([image], layout_options={"density": "cards"})
    assert calls == []


# ------------------------------------------------------------------------ CLI
def test_cli_render_applies_layout_options(tmp_path):
    assert main(["render", str(MINDMAP), "--format", "canvas", "--output-dir", str(tmp_path)]) == 0
    default = next(tmp_path.glob("*.canvas")).read_text(encoding="utf-8")

    out = tmp_path / "node"
    assert (
        main(
            [
                "render",
                str(MINDMAP),
                "--format",
                "canvas",
                "--output-dir",
                str(out),
                "--layout",
                '{"density": "node"}',
            ]
        )
        == 0
    )
    per_node = next(out.glob("*.canvas")).read_text(encoding="utf-8")
    assert _cards(per_node) > _cards(default)


def test_cli_render_rejects_a_bad_layout_object(tmp_path, capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["render", str(MINDMAP), "--output-dir", str(tmp_path), "--layout", '{"densitiy": "node"}'])
    assert exit_info.value.code == 2
    assert "densitiy" in capsys.readouterr().err


def test_cli_render_reads_layout_from_a_file(tmp_path):
    layout_file = tmp_path / "layout.json"
    layout_file.write_text('{"density": "node"}', encoding="utf-8")
    out = tmp_path / "out"
    args = ["render", str(MINDMAP), "--format", "canvas", "--output-dir", str(out), "--layout", f"@{layout_file}"]
    assert main(args) == 0
    assert _cards(next(out.glob("*.canvas")).read_text(encoding="utf-8")) > 10


# ----------------------------------------------------------------------- HTTP
def test_http_render_applies_layout_options():
    from fastapi.testclient import TestClient

    from img2diagram.api import create_app

    client = TestClient(create_app())
    graph = _mindmap()
    default = client.post("/v1/diagrams/render", json={"graph": graph, "formats": ["canvas"]})
    per_node = client.post(
        "/v1/diagrams/render",
        json={"graph": graph, "formats": ["canvas"], "layout": {"density": "node"}},
    )
    assert default.status_code == 200 and per_node.status_code == 200
    assert _cards(per_node.json()["artifacts"]["canvas"]) > _cards(default.json()["artifacts"]["canvas"])


@pytest.mark.parametrize("payload", [{"layout": {"density": "cards"}}, {"layout": "node"}, {"layout": {"typo": 1}}])
def test_http_render_rejects_bad_layout_with_422(payload):
    from fastapi.testclient import TestClient

    from img2diagram.api import create_app

    body = {"graph": _mindmap(), "formats": ["canvas"], **payload}
    assert TestClient(create_app()).post("/v1/diagrams/render", json=body).status_code == 422


def test_http_convert_forwards_layout(tmp_path):
    from fastapi.testclient import TestClient

    from img2diagram.api import create_app

    calls = []

    class Fixture:
        def extract(self, request):
            calls.append(request)
            return _serve(_mindmap(), request)

    client = TestClient(create_app(DiagramPipeline(extractor=Fixture())))
    response = client.post(
        "/v1/diagrams/convert",
        data={"kind": "mindmap", "formats": "canvas", "layout": '{"density": "node"}'},
        files={"files": ("x.png", b"not-read", "image/png")},
    )
    assert response.status_code == 200
    assert _cards(response.json()["artifacts"]["canvas"]) > 10


def test_http_convert_forwards_direction_and_matrix_type(tmp_path):
    from fastapi.testclient import TestClient

    from img2diagram.api import create_app

    calls = []

    class Fixture:
        def extract(self, request):
            calls.append(request)
            return _serve(_process(), request)

    client = TestClient(create_app(DiagramPipeline(extractor=Fixture())))
    response = client.post(
        "/v1/diagrams/convert",
        data={"kind": "process", "formats": "mermaid", "direction": "TB"},
        files={"files": ("x.png", b"not-read", "image/png")},
    )
    assert response.status_code == 200
    assert calls[0].direction == "TB"
    assert "flowchart TB" in response.json()["artifacts"]["mermaid"]


def test_http_convert_rejects_bad_direction_with_400():
    from fastapi.testclient import TestClient

    from img2diagram.api import create_app

    client = TestClient(create_app())
    response = client.post(
        "/v1/diagrams/convert",
        data={"direction": "XY"},
        files={"files": ("x.png", b"not-read", "image/png")},
    )
    assert response.status_code == 400
    assert "direction" in response.json()["detail"]


# ------------------------------------------------------------------- manifest
def _manifest(tmp_path, **job):
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps({"manifest_version": 1, "jobs": [{"id": "one", **job}]}), encoding="utf-8")
    return path


def test_manifest_forwards_layout(tmp_path):
    image = tmp_path / "in.png"
    Image.new("RGB", (24, 24), "white").save(image)

    class Fixture:
        def extract(self, request):
            return _serve(_mindmap(), request)

    manifest = _manifest(
        tmp_path,
        images=["./in.png"],
        kind="mindmap",
        output_dir="./out",
        formats=["canvas"],
        layout={"density": "node"},
    )
    report = run_manifest(manifest, pipeline=DiagramPipeline(extractor=Fixture()), allowed_root=tmp_path)
    assert (report["total"], report["succeeded"]) == (1, 1)
    canvas = next((tmp_path / "out").glob("*.canvas")).read_text(encoding="utf-8")
    assert _cards(canvas) > 10  # density=node 每节点一张卡


def test_manifest_forwards_direction_and_force_refresh(tmp_path):
    image = tmp_path / "in.png"
    Image.new("RGB", (24, 24), "white").save(image)

    class Fixture:
        def __init__(self):
            self.requests = []

        def extract(self, request):
            self.requests.append(request)
            return _serve(_process(), request)

    fixture = Fixture()
    manifest = _manifest(
        tmp_path,
        images=["./in.png"],
        kind="process",
        output_dir="./out",
        formats=["mermaid"],
        direction="TB",
        force_refresh=True,
    )
    report = run_manifest(manifest, pipeline=DiagramPipeline(extractor=fixture), allowed_root=tmp_path)
    assert report["succeeded"] == 1
    assert (fixture.requests[0].direction, fixture.requests[0].force_refresh) == ("TB", True)
    written = json.loads((tmp_path / "out" / "graph.json").read_text(encoding="utf-8"))
    assert written["direction"] == "TB"
    mermaid = next((tmp_path / "out").glob("*.md")).read_text(encoding="utf-8")
    assert "flowchart TB" in mermaid


def test_manifest_rejects_a_non_boolean_force_refresh(tmp_path):
    manifest = _manifest(tmp_path, images=["./in.png"], force_refresh="yes")
    report = run_manifest(manifest, allowed_root=tmp_path)
    assert report["failed"] == 1
    assert "force_refresh" in report["results"][0]["error"]
