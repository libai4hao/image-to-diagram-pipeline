"""Regression tests for the correctness fixes (v0.3.2 → v0.3.3)."""

import json
import re
import shutil
from pathlib import Path

import pytest

from img2diagram import (
    DiagramPipeline,
    GraphValidationError,
    InputError,
    LayoutOptions,
    PipelineConfig,
    layout,
    load_graph,
)
from img2diagram.cli import build_parser, main
from img2diagram.extract import _image_data_url
from img2diagram.pipeline import collect_warnings
from img2diagram.registry import (
    RendererRegistrationError,
    register_renderer,
    unregister_renderer,
)
from img2diagram.render_canvas import render_canvas
from img2diagram.render_mermaid import render_mermaid
from img2diagram.schema import child_map, validate_graph

ROOT = Path(__file__).resolve().parents[1]


def _graph(nodes, edges, **extra):
    graph = {"schema_version": "1.0", "title": "regression", "kind": "graph", "nodes": nodes, "edges": edges}
    graph.update(extra)
    return graph


def _centre(node):
    return (
        node["x"] + node["width"] / 2,
        node["y"] + node["height"] / 2,
    )


def _expected_side(source, target):
    sx, sy = _centre(source)
    tx, ty = _centre(target)
    dx, dy = tx - sx, ty - sy
    if abs(dx) >= abs(dy):
        return ("right", "left") if dx >= 0 else ("left", "right")
    return ("bottom", "top") if dy >= 0 else ("top", "bottom")


# --------------------------------------------------------------- Mermaid IDs
def test_mermaid_ids_do_not_collide_for_sanitised_names():
    graph = _graph(
        [{"id": "node-1", "label": "A"}, {"id": "node_1", "label": "B"}],
        [{"from": "node-1", "to": "node_1"}],
    )
    validate_graph(graph)
    mermaid = render_mermaid(graph)
    lines = [line.strip() for line in mermaid.splitlines() if line.strip()]
    node_lines = [line for line in lines if '"A"' in line or '"B"' in line]
    assert len({line.split("[")[0] for line in node_lines}) == 2
    edge_line = next(line for line in lines if "-->" in line)
    source, target = edge_line.split("-->")
    assert source.strip() != target.strip()


# ------------------------------------------------------------ Canvas edge tips
def test_canvas_undirected_edge_has_no_arrowhead():
    graph = _graph(
        [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}], [{"from": "a", "to": "b", "directed": False}]
    )
    validate_graph(graph)
    edge = render_canvas(graph)["edges"][0]
    assert edge["toEnd"] == "none"


def test_canvas_directed_edge_is_explicitly_arrowed():
    graph = _graph([{"id": "a", "label": "A"}, {"id": "b", "label": "B"}], [{"from": "a", "to": "b"}])
    validate_graph(graph)
    assert render_canvas(graph)["edges"][0]["toEnd"] == "arrow"


# ------------------------------------------------------------- cyclic layouts
def test_cyclic_graph_uses_grid_without_overlapping_nodes():
    graph = _graph(
        [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
        [{"from": "a", "to": "b"}, {"from": "b", "to": "a"}],
    )
    validate_graph(graph)
    canvas = render_canvas(graph)
    boxes = {(node["x"], node["y"]) for node in canvas["nodes"]}
    assert len(boxes) == len(graph["nodes"])
    assert len(canvas["edges"]) == 2


def test_cycle_back_edge_is_drawn_as_loop_not_forward_geometry():
    graph = _graph(
        [
            {"id": "start", "label": "Start"},
            {"id": "tail", "label": "Tail"},
            {"id": "a", "label": "A"},
            {"id": "b", "label": "B"},
        ],
        [
            {"from": "start", "to": "tail"},
            {"from": "a", "to": "b"},
            {"from": "b", "to": "a"},
            {"from": "b", "to": "tail"},
        ],
    )
    validate_graph(graph)
    plan = layout(graph)
    # 0.4.0：少量回边的环图按分层布局绘制，回边被识别而不是整体退回网格
    assert plan.cycle and plan.strategy == "layered"
    assert 2 in plan.back_edges
    canvas = render_canvas(graph, plan)
    by_id = {node["id"]: node for node in canvas["nodes"]}
    for index in (0, 1, 3):  # 前向边仍按最终几何选择附着侧
        rendered = canvas["edges"][index]
        source = by_id[rendered["fromNode"]]
        target = by_id[rendered["toNode"]]
        assert (rendered["fromSide"], rendered["toSide"]) == _expected_side(source, target)
    # a→b 与回边 b→a 不再完全重合
    forward, backward = canvas["edges"][1], canvas["edges"][2]
    assert (forward["fromSide"], forward["toSide"]) != (backward["fromSide"], backward["toSide"])


def test_cyclic_graph_without_coordinates_emits_warning():
    graph = _graph(
        [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
        [{"from": "a", "to": "b"}, {"from": "b", "to": "a"}],
    )
    warnings = collect_warnings(graph)
    assert any("环状关系" in item for item in warnings)


def test_explicit_coordinates_win_over_grid_fallback():
    graph = _graph(
        [
            {"id": "a", "label": "A", "x": 100, "y": 100},
            {"id": "b", "label": "B", "x": 2000, "y": 100},
        ],
        [{"from": "a", "to": "b"}, {"from": "b", "to": "a"}],
    )
    validate_graph(graph)
    canvas = render_canvas(graph)
    positions = {node["text"].splitlines()[0].lstrip("# ").strip(): (node["x"], node["y"]) for node in canvas["nodes"]}
    assert positions["A"] == (100, 100)
    assert positions["B"] == (2000, 100)


# ---------------------------------------------------------- schema contract
@pytest.mark.parametrize("missing_field", ["schema_version", "title"])
def test_validation_requires_schema_version_and_title(missing_field):
    graph = {"kind": "mindmap", "root": "r", "nodes": [{"id": "r", "label": "R"}]}
    graph.pop(missing_field, None)
    graph["schema_version"] = "1.0" if missing_field != "schema_version" else None
    graph["title"] = "T" if missing_field != "title" else None
    with pytest.raises(GraphValidationError):
        validate_graph(graph)


def test_validation_rejects_non_integer_order():
    graph = {
        "schema_version": "1.0",
        "title": "T",
        "kind": "mindmap",
        "root": "r",
        "nodes": [
            {"id": "r", "label": "R"},
            {"id": "c", "label": "C", "parent": "r", "order": "2"},
        ],
    }
    with pytest.raises(GraphValidationError, match="order must be an integer"):
        validate_graph(graph)


def test_child_map_reports_mixed_order_explicitly():
    graph = {
        "schema_version": "1.0",
        "title": "T",
        "kind": "mindmap",
        "root": "r",
        "nodes": [
            {"id": "r", "label": "R"},
            {"id": "c1", "label": "C1", "parent": "r", "order": 1},
            {"id": "c2", "label": "C2", "parent": "r", "order": "2"},
        ],
    }
    with pytest.raises(GraphValidationError, match="non-integer order"):
        child_map(graph)


def test_load_graph_reports_validation_error_instead_of_type_error(tmp_path):
    path = tmp_path / "graph.json"
    path.write_text(json.dumps({"kind": "process", "nodes": []}), encoding="utf-8")
    with pytest.raises(Exception) as excinfo:
        load_graph(path)
    assert type(excinfo.value).__name__ == "RenderingError"


def test_schema_accepts_canvas_colour_as_int_or_digit_string():
    for colour in (4, "4"):
        graph = {
            "schema_version": "1.0",
            "title": "T",
            "kind": "mindmap",
            "root": "r",
            "nodes": [{"id": "r", "label": "R", "color": colour}],
        }
        validate_graph(graph)
    bad = {
        "schema_version": "1.0",
        "title": "T",
        "kind": "mindmap",
        "root": "r",
        "nodes": [{"id": "r", "label": "R", "color": "pink"}],
    }
    with pytest.raises(GraphValidationError, match="Canvas colour"):
        validate_graph(bad)


# ------------------------------------------------------------------- escaping
def test_matrix_renderer_escapes_html_in_labels_and_items():
    quadrants = [
        {
            "id": f"q{index}",
            "label": "<img src=x onerror=alert(1)>",
            "position": position,
            "color": "#1683D8",
            "items": ["</strong><script>alert(1)</script>"],
        }
        for index, position in enumerate(("top-left", "top-right", "bottom-left", "bottom-right"), 1)
    ]
    graph = {"schema_version": "1.0", "title": "esc", "kind": "matrix", "quadrants": quadrants}
    validate_graph(graph)
    canvas = render_canvas(graph)
    text = canvas["nodes"][0]["text"]
    assert "<img" not in text
    assert "<script" not in text
    assert "&lt;img" in text


def test_canvas_escapes_markdown_links_and_images():
    graph = _graph(
        [{"id": "a", "label": "![alt](https://example.test/pixel.png)", "description": "[click](javascript:alert(1))"}],
        [],
    )
    text = render_canvas(graph)["nodes"][0]["text"]
    assert "![alt](https://" not in text
    assert "[click](javascript:" not in text
    assert r"!\[alt\]\(https://example.test/pixel.png\)" in text
    assert r"\[click\]\(javascript:alert\(1\)\)" in text


def test_canvas_matrix_items_escape_markdown_links():
    quadrants = [
        {"id": f"q{index}", "label": "Q", "position": position, "items": ["![x](https://example.test/x.png)"]}
        for index, position in enumerate(("top-left", "top-right", "bottom-left", "bottom-right"), 1)
    ]
    graph = {"schema_version": "1.0", "title": "esc", "kind": "matrix", "quadrants": quadrants}
    text = render_canvas(graph)["nodes"][0]["text"]
    assert "![x](https://" not in text
    assert r"!\[x\]\(https://example.test/x.png\)" in text


def test_mindmap_tree_edge_ids_are_unique_for_colon_containing_ids():
    graph = {
        "schema_version": "1.0",
        "title": "ids",
        "kind": "mindmap",
        "root": "root",
        "nodes": [
            {"id": "root", "label": "Root"},
            {"id": "a:b", "label": "AB", "parent": "root"},
            {"id": "c", "label": "C", "parent": "a:b"},
            {"id": "a", "label": "A", "parent": "root"},
            {"id": "b:c", "label": "BC", "parent": "a"},
        ],
    }
    canvas = render_canvas(graph, layout(graph, LayoutOptions(density="node")))
    edge_ids = [edge["id"] for edge in canvas["edges"]]
    assert len(edge_ids) == len(set(edge_ids)) == 4


def test_matrix_renderer_rejects_injected_colour():
    quadrants = [
        {"id": f"q{index}", "label": "Q", "position": position, "color": "#1683D8", "items": ["item"]}
        for index, position in enumerate(("top-left", "top-right", "bottom-left", "bottom-right"), 1)
    ]
    quadrants[0]["color"] = "red;} body{background:url(x)"
    graph = {"schema_version": "1.0", "title": "esc", "kind": "matrix", "quadrants": quadrants}
    with pytest.raises(GraphValidationError, match="hex colour"):
        validate_graph(graph)


def test_mermaid_escapes_angle_brackets_and_quotes():
    graph = _graph(
        [{"id": "a", "label": 'x"] <b>bold</b>'}, {"id": "b", "label": "B"}],
        [{"from": "a", "to": "b", "label": '"><script>'}],
    )
    validate_graph(graph)
    mermaid = render_mermaid(graph)
    assert "<b>bold</b>" not in mermaid
    assert "&lt;b&gt;" in mermaid
    assert "<script>" not in mermaid


def test_mermaid_title_cannot_inject_new_markdown_blocks():
    graph = _graph([{"id": "a", "label": "A"}], [])
    graph["title"] = "safe\n```mermaid\nflowchart LR\n```\n[click](javascript:alert(1))"
    mermaid = render_mermaid(graph)
    assert mermaid.splitlines()[0].startswith("# safe")
    assert "[click](javascript:" not in mermaid.splitlines()[0]
    assert sum(line.strip().startswith("```mermaid") for line in mermaid.splitlines()) == 1


def test_mindmap_quotes_structural_parentheses():
    graph = {
        "schema_version": "1.0",
        "title": "T",
        "kind": "mindmap",
        "root": "r",
        "nodes": [
            {"id": "r", "label": "路线(初版)"},
            {"id": "c", "label": "构建工具(Maven)", "parent": "r", "order": 1},
        ],
    }
    validate_graph(graph)
    mermaid = render_mermaid(graph)
    assert '"构建工具(Maven)"' in mermaid
    # 根节点位于 root((...)) 内，自身括号必须被中和，不能提前闭合
    assert "root((路线（初版）))" in mermaid


# -------------------------------------------------------------- warnings/MIME
def test_uncertain_entries_become_pipeline_warnings():
    graph = {
        "schema_version": "1.0",
        "title": "T",
        "kind": "process",
        "nodes": [{"id": "a", "label": "A"}],
        "edges": [],
        "uncertain": ["右下角批注看不清"],
    }
    result = DiagramPipeline(PipelineConfig()).render(graph)
    assert "右下角批注看不清" in "\n".join(result.warnings)


def test_undirected_edges_are_reported_as_warnings():
    graph = _graph(
        [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}], [{"from": "a", "to": "b", "directed": False}]
    )
    assert any("无向边" in item for item in collect_warnings(graph))


def test_mime_type_follows_content_not_extension(tmp_path):
    source = next((ROOT / "samples").rglob("*.PNG"))
    disguised = tmp_path / "actually-png.jpg"
    shutil.copyfile(source, disguised)
    url, _pixels = _image_data_url(disguised)
    assert url.startswith("data:image/png;base64,")


# ------------------------------------------------------------------- CLI/plug
def test_cli_run_forwards_all_merge_tuning_flags(tmp_path, monkeypatch):
    from types import SimpleNamespace

    calls = []

    def fake_run(self, images, **kwargs):
        calls.append((images, kwargs))
        return SimpleNamespace(merged_image=None, graph_path=None, graph={}, output_paths={}, warnings=[])

    monkeypatch.setattr(DiagramPipeline, "run", fake_run)
    output = tmp_path / "out"
    code = main(
        [
            "run",
            "a.png",
            "b.png",
            "--offset",
            "12,34",
            "--no-cache",
            "--prefer-second-from-y",
            "56",
            "--clear-uncovered",
            "--crop-bottom",
            "7",
            "--output-dir",
            str(output),
        ]
    )

    assert code == 0
    assert calls[0][1]["merge"] == {
        "offset": (12, 34),
        "prefer_second_from_y": 56,
        "clear_uncovered": True,
        "crop_bottom": 7,
    }


def test_cli_run_rejects_merge_tuning_without_alignment(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("pipeline must not run for invalid merge options")

    monkeypatch.setattr(DiagramPipeline, "run", fail)
    assert (
        main(
            [
                "run",
                "a.png",
                "b.png",
                "--crop-bottom",
                "10",
                "--no-cache",
            ]
        )
        == 2
    )


def test_cli_run_rejects_clear_uncovered_without_patch_start(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("pipeline must not run for invalid merge options")

    monkeypatch.setattr(DiagramPipeline, "run", fail)
    assert (
        main(
            [
                "run",
                "a.png",
                "b.png",
                "--offset",
                "1,2",
                "--clear-uncovered",
                "--no-cache",
            ]
        )
        == 2
    )


def test_cli_rejects_offset_together_with_auto_stitch():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["run", "a.png", "b.png", "--offset", "1,2", "--auto-stitch"])


def test_registry_rejects_duplicate_extension():
    with pytest.raises(RendererRegistrationError, match="already used"):
        register_renderer("drawio", lambda graph: "<mxfile/>", extension=".md")
    # 被拒绝的注册不得留下半成品条目：改用独立后缀仍可注册
    register_renderer("drawio", lambda graph: "<mxfile/>", extension=".drawio")
    unregister_renderer("drawio")


def test_registry_still_allows_distinct_extensions():
    register_renderer("drawio", lambda graph: "<mxfile/>", extension=".drawio")
    try:
        assert Path("x.drawio").suffix == ".drawio"
    finally:
        unregister_renderer("drawio")


# ------------------------------------------------- null / non-finite coordinates
def test_null_coordinates_fall_back_to_defaults_in_mindmap():
    graph = {
        "schema_version": "1.0",
        "title": "T",
        "kind": "mindmap",
        "root": "r",
        "nodes": [
            {"id": "r", "label": "R", "x": None, "y": None, "width": None, "height": None},
            {"id": "c", "label": "C", "parent": "r", "x": None, "y": None},
        ],
    }
    validate_graph(graph)
    canvas = render_canvas(graph)
    for node in canvas["nodes"]:
        assert isinstance(node["x"], int) and isinstance(node["y"], int)
        assert isinstance(node["width"], int) and isinstance(node["height"], int)


def test_null_coordinates_fall_back_to_defaults_in_process():
    graph = _graph(
        [{"id": "a", "label": "A", "x": None, "y": None}, {"id": "b", "label": "B", "y": None}],
        [{"from": "a", "to": "b"}],
    )
    validate_graph(graph)
    canvas = render_canvas(graph)
    assert len(canvas["nodes"]) == 2
    assert all(isinstance(node["x"], int) for node in canvas["nodes"])


def test_non_finite_coordinates_are_rejected():
    graph = _graph([{"id": "a", "label": "A", "x": float("nan")}], [])
    with pytest.raises(GraphValidationError, match="finite"):
        validate_graph(graph)


def test_unhashable_schema_fields_raise_validation_errors():
    for field, value in (("kind", []), ("direction", [])):
        graph = _graph([{"id": "a", "label": "A"}], [])
        graph[field] = value
        with pytest.raises(GraphValidationError):
            validate_graph(graph)
    graph = _graph([{"id": "a", "label": "A", "shape": []}], [])
    with pytest.raises(GraphValidationError, match="shape"):
        validate_graph(graph)


def test_out_of_range_integer_coordinates_are_rejected():
    huge = 10**1000
    graph = _graph([{"id": "a", "label": "A", "x": huge, "y": 0}], [])
    with pytest.raises(GraphValidationError, match="finite"):
        validate_graph(graph)


def test_fractional_positive_dimensions_never_become_zero_boxes():
    graph = _graph([{"id": "a", "label": "A", "width": 0.5, "height": 0.5}], [])
    validate_graph(graph)
    box = layout(graph).boxes["a"]
    assert box.w >= 1 and box.h >= 1


def test_matrix_quadrant_dimensions_are_validated():
    graph = {
        "schema_version": "1.0",
        "title": "m",
        "kind": "matrix",
        "quadrants": [
            {"id": f"q{index}", "label": "Q", "position": position, "items": []}
            for index, position in enumerate(("top-left", "top-right", "bottom-left", "bottom-right"), 1)
        ],
    }
    graph["quadrants"][0]["width"] = -1
    with pytest.raises(GraphValidationError, match="width"):
        validate_graph(graph)


# --------------------------------------------------- Mermaid labels / reserved ids
def test_mermaid_labelled_undirected_edge_has_no_arrow():
    graph = _graph(
        [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
        [{"from": "a", "to": "b", "label": "rel", "directed": False}],
    )
    validate_graph(graph)
    mermaid = render_mermaid(graph)
    assert '---|"rel"|' in mermaid
    assert "-->|" not in mermaid


def test_mermaid_reserved_node_ids_are_prefixed():
    graph = _graph(
        [
            {"id": "end", "label": "End"},
            {"id": "graph", "label": "Graph"},
            {"id": "subgraph", "label": "Sub"},
            {"id": "2start", "label": "Two"},
        ],
        [{"from": "end", "to": "graph"}],
    )
    validate_graph(graph)
    mermaid = render_mermaid(graph)
    assert re.search(r"(?m)^\s*(end|graph|subgraph|style|class|click)\[", mermaid) is None
    assert '  n_end["End"]' in mermaid
    assert '  n_2start["Two"]' in mermaid


# ---------------------------------------------------------- Canvas colour typing
def test_canvas_colour_is_always_a_string():
    graph = {
        "schema_version": "1.0",
        "title": "T",
        "kind": "mindmap",
        "root": "r",
        "nodes": [
            {"id": "r", "label": "R", "color": 3},
            {"id": "c", "label": "C", "parent": "r", "color": "5"},
        ],
    }
    validate_graph(graph)
    canvas = render_canvas(graph)
    assert canvas["nodes"][0]["color"] == "3"
    assert canvas["nodes"][1]["color"] == "5"
    assert all(isinstance(node["color"], str) for node in canvas["nodes"] if "color" in node)


def test_canvas_omits_null_colour_instead_of_emitting_null():
    graph = _graph([{"id": "a", "label": "A", "color": None}], [])
    validate_graph(graph)
    assert "color" not in render_canvas(graph)["nodes"][0]


# ------------------------------------------------------------ config / validation
def test_pipeline_config_repr_hides_api_key():
    assert "sk-SECRET" not in repr(PipelineConfig(api_key="sk-SECRET"))


def test_run_rejects_unknown_format_before_calling_the_model(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("extraction must not run for an invalid format")

    monkeypatch.setattr("img2diagram.pipeline.extract_graph", fail)
    image = tmp_path / "input.png"
    image.write_bytes(b"placeholder")
    with pytest.raises(InputError, match="Unsupported output format"):
        DiagramPipeline().run([image], formats="canvs")


# --------------------------------------------------------------- batch hardening
def test_batch_rejects_duplicate_job_ids(tmp_path):
    from img2diagram.batch import BatchError, run_manifest

    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {"manifest_version": 1, "jobs": [{"id": "dup", "graph": "a.json"}, {"id": "dup", "graph": "b.json"}]}
        ),
        encoding="utf-8",
    )
    with pytest.raises(BatchError, match="Duplicate job id"):
        run_manifest(manifest)


def test_batch_job_id_cannot_escape_the_manifest_directory(tmp_path):
    from img2diagram.batch import run_manifest

    sample = ROOT / "samples/swot-flat-management/graph.json"
    local_sample = tmp_path / "sample.json"
    local_sample.write_bytes(sample.read_bytes())
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps({"manifest_version": 1, "jobs": [{"id": "../../evil", "graph": str(local_sample)}]}),
        encoding="utf-8",
    )
    report = run_manifest(manifest)
    assert report["succeeded"] == 1
    assert (tmp_path / "build" / "evil" / "graph.json").is_file()
    assert not (tmp_path.parent / "evil").exists()


def test_batch_rejects_images_that_are_not_an_array(tmp_path):
    from img2diagram.batch import run_manifest

    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps({"manifest_version": 1, "jobs": [{"id": "one", "images": "a.png"}]}),
        encoding="utf-8",
    )
    report = run_manifest(manifest)
    assert report["failed"] == 1
    assert "non-empty array" in report["results"][0]["error"]


# ------------------------------------------------------------------- merge guards
def test_merge_ratio_filter_tolerates_single_neighbour_pairs():
    from img2diagram.merge import filter_ratio_matches

    class Match:
        def __init__(self, distance):
            self.distance = distance

    pairs = [[Match(10), Match(40)], [Match(5)], [Match(20), Match(20)]]
    assert len(filter_ratio_matches(pairs)) == 1


# ------------------------------------------------------------------ extractor IO
def _fake_response(content: str):
    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"message": {"content": content}}]}

    return FakeResponse()


def _png(tmp_path):
    from PIL import Image

    path = tmp_path / "diagram.png"
    Image.new("RGB", (16, 16), "white").save(path)
    return path


def test_extractor_strips_markdown_fence_without_a_second_call(tmp_path, monkeypatch):
    from img2diagram.extract import extract_graph

    graph = json.loads((ROOT / "samples/spring-mvc/graph.json").read_text(encoding="utf-8"))
    fenced = "```json\n" + json.dumps(graph, ensure_ascii=False) + "\n```"
    calls = []

    def fake_post(url, **kwargs):
        calls.append(kwargs)
        return _fake_response(fenced)

    monkeypatch.setattr("img2diagram.extract.requests.post", fake_post)
    result = extract_graph(
        [_png(tmp_path)],
        kind="process",
        api_key="local",
        base_url="http://localhost:11434/v1",
        model="vision-test",
    )
    assert result["kind"] == "process"
    assert len(calls) == 1


def test_extractor_retries_once_with_stricter_instructions(tmp_path, monkeypatch):
    from img2diagram.extract import extract_graph

    graph = json.loads((ROOT / "samples/spring-mvc/graph.json").read_text(encoding="utf-8"))
    replies = ["I cannot help with that.", json.dumps(graph, ensure_ascii=False)]
    calls = []

    def fake_post(url, **kwargs):
        calls.append(kwargs)
        return _fake_response(replies.pop(0))

    monkeypatch.setattr("img2diagram.extract.requests.post", fake_post)
    result = extract_graph(
        [_png(tmp_path)],
        kind="auto",
        api_key="local",
        base_url="http://localhost:11434/v1",
        model="vision-test",
    )
    assert result["kind"] == "process"
    assert len(calls) == 2
    assert "previous answer could not be parsed" in calls[1]["json"]["messages"][0]["content"]


def test_extractor_redacts_upstream_error_body_and_credentials(tmp_path, monkeypatch):
    import requests

    from img2diagram.extract import ExtractError, extract_graph

    class ErrorResponse:
        status_code = 401
        text = "invalid api key secret-response-body"

        def raise_for_status(self):
            raise requests.HTTPError("401 Client Error")

    monkeypatch.setattr("img2diagram.extract.requests.post", lambda *a, **k: ErrorResponse())
    with pytest.raises(ExtractError) as excinfo:
        extract_graph(
            [_png(tmp_path)],
            api_key="bad",
            base_url="http://user:password@localhost:11434/v1",
            model="vision-test",
        )
    message = str(excinfo.value)
    assert "HTTP 401" in message
    assert "localhost:11434/v1/chat/completions" in message
    assert "password" not in message and "secret" not in message


def test_extractor_requires_a_key_for_the_hosted_openai_endpoint(tmp_path, monkeypatch):
    from img2diagram.extract import ExtractError, extract_graph

    posted = []
    monkeypatch.setattr("img2diagram.extract.requests.post", lambda *a, **k: posted.append(k))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(ExtractError, match="OPENAI_API_KEY"):
        extract_graph([_png(tmp_path)], model="vision-test", base_url="https://api.openai.com/v1")
    assert posted == []


# ----------------------------------------------------------------- packaging
def test_packaged_schema_copy_matches_repository_schema():
    repo_schema = ROOT / "schemas" / "graph.schema.json"
    packaged = ROOT / "src" / "img2diagram" / "schemas" / "graph.schema.json"
    assert packaged.is_file()
    assert repo_schema.read_text(encoding="utf-8") == packaged.read_text(encoding="utf-8")


def test_py_typed_marker_is_shipped():
    """PEP 561：没有 py.typed，下游类型检查器会忽略包内注解。"""
    marker = ROOT / "src" / "img2diagram" / "py.typed"
    assert marker.is_file()
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'img2diagram = ["py.typed", "schemas/*.json"]' in pyproject


# ------------------------------------------------------------ atomic writes
def test_write_text_atomic_keeps_previous_content_on_failure(tmp_path, monkeypatch):
    from img2diagram import fsutil

    target = tmp_path / "out" / "a.canvas"
    target.parent.mkdir(parents=True)
    target.write_text("old", encoding="utf-8")

    def boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(fsutil.os, "replace", boom)
    with pytest.raises(OSError, match="disk full"):
        fsutil.write_text_atomic(target, "new")
    assert target.read_text(encoding="utf-8") == "old"
    # 临时文件不能残留，否则 Obsidian 目录里会多出隐藏文件
    assert [path.name for path in target.parent.iterdir()] == ["a.canvas"]


def test_write_text_atomic_creates_parent_directories(tmp_path):
    from img2diagram.fsutil import write_text_atomic

    target = tmp_path / "deep" / "nested" / "b.md"
    write_text_atomic(target, "hello\n")
    assert target.read_text(encoding="utf-8") == "hello\n"
    assert [path.name for path in target.parent.iterdir()] == ["b.md"]


def test_render_writes_artifacts_without_leftover_temp_files(tmp_path):
    graph = load_graph(ROOT / "samples/spring-mvc/graph.json")
    result = DiagramPipeline().render(graph, formats=("canvas", "mermaid"), output_dir=tmp_path / "o")
    for path in result.output_paths.values():
        assert Path(path).is_file()
    assert sorted(path.suffix for path in (tmp_path / "o").iterdir()) == [".canvas", ".md"]


def test_concurrent_writes_to_one_path_do_not_fail(tmp_path):
    """Windows 上 os.replace 遇到目标被短暂占用会抛 WinError 5，需要退避重试。"""
    import threading

    from img2diagram.fsutil import write_text_atomic

    target = tmp_path / "same.canvas"
    errors = []

    def writer(index):
        try:
            write_text_atomic(target, f"payload-{index}")
        except OSError as exc:  # pragma: no cover - 失败即断言
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(index,)) for index in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert target.read_text(encoding="utf-8").startswith("payload-")
    assert [path.name for path in tmp_path.iterdir()] == ["same.canvas"]


# --------------------------------------------------- extract logging & retry
def test_extract_skips_retry_when_budget_is_gone(tmp_path, monkeypatch):
    from img2diagram import extract as extract_module

    monkeypatch.setattr(extract_module, "_request_text", lambda *a, **k: "not json at all")
    with pytest.raises(extract_module.ExtractError, match="retry skipped"):
        extract_module.extract_graph([_png(tmp_path)], api_key="k", model="m", timeout=0.5)


def test_extract_logs_request_and_result(tmp_path, monkeypatch, caplog):
    import logging as logging_module

    from img2diagram import extract as extract_module

    monkeypatch.setattr(extract_module, "_request_text", lambda *a, **k: '{"kind": "process"}')
    with caplog.at_level(logging_module.INFO, logger="img2diagram.extract"):
        extract_module.extract_graph([_png(tmp_path)], api_key="k", model="m")
    assert "extracting 1 image(s)" in caplog.text
    assert "extraction finished" in caplog.text


# ------------------------------------------------------- format list handling
def test_normalise_formats_accepts_comma_separated_string():
    from img2diagram.pipeline import normalise_formats

    assert normalise_formats("canvas,mermaid") == ("canvas", "mermaid")
    assert normalise_formats(" canvas , mermaid , canvas ") == ("canvas", "mermaid")
    assert normalise_formats("both,canvas") == ("canvas", "mermaid")
    with pytest.raises(InputError, match="canvs"):
        normalise_formats("canvs,mermaid")


def test_cli_render_accepts_comma_separated_format(tmp_path):
    graph = load_graph(ROOT / "samples/spring-mvc/graph.json")
    graph_path = tmp_path / "graph.json"
    graph_path.write_text(json.dumps(graph, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "rendered"
    assert main(["render", str(graph_path), "--format", "canvas,mermaid", "--output-dir", str(out)]) == 0
    assert {path.suffix for path in out.iterdir()} == {".canvas", ".md"}


# --------------------------------------------------------- config validation
@pytest.mark.parametrize("timeout", [float("nan"), float("inf"), 0, -1])
def test_pipeline_config_rejects_non_finite_or_non_positive_timeout(timeout):
    with pytest.raises(ValueError, match="positive finite"):
        PipelineConfig(timeout=timeout)


def test_pipeline_config_accepts_normal_timeout():
    assert PipelineConfig(timeout=12.5).timeout == 12.5


# ---------------------------------------------------- batch output directory
def test_batch_rejects_ids_that_share_a_sanitised_output_directory(tmp_path):
    graph = _graph([{"id": "a", "label": "A"}], [])
    (tmp_path / "a.json").write_text(json.dumps(graph), encoding="utf-8")
    (tmp_path / "b.json").write_text(json.dumps(graph), encoding="utf-8")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "manifest_version": 1,
                "jobs": [
                    {"id": "g/one", "graph": "a.json"},
                    {"id": "g-one", "graph": "b.json"},
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    from img2diagram.batch import BatchError, run_manifest

    with pytest.raises(BatchError, match="same output directory"):
        run_manifest(manifest, allowed_root=tmp_path)
    assert not (tmp_path / "build").exists()
