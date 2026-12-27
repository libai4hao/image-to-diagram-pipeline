"""Regressions for the 0.7.3 review fixes: truncation, optional coordinates, batch resume/retry."""

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from img2diagram import (
    DiagramPipeline,
    Extraction,
    ExtractionError,
    ExtractionTimeout,
    ExtractRequest,
    LayoutOptions,
    PipelineConfig,
    PipelineResult,
    VisionExtractor,
    layout,
)
from img2diagram import batch as batch_module
from img2diagram import extract as ex
from img2diagram.batch import BatchError, _effective_workers, run_manifest
from img2diagram.cache import DirCache, cache_key
from img2diagram.layout.measure import HeuristicMeasurer
from img2diagram.render_canvas import render_canvas

ROOT = Path(__file__).resolve().parents[1]


def _process_graph(*, kind="process", nodes=None):
    return {
        "schema_version": "1.0",
        "title": "t",
        "kind": kind,
        "nodes": nodes if nodes is not None else [{"id": "a", "label": "A"}],
        "edges": [],
    }


class CountingExtractor:
    def __init__(self):
        self.calls = 0

    def extract(self, request):
        self.calls += 1
        return Extraction(_process_graph())


class FlakyExtractor(CountingExtractor):
    def __init__(self, failures, *, retryable=True, timeout=False):
        super().__init__()
        self.failures = failures
        self.retryable = retryable
        self.timeout = timeout

    def extract(self, request):
        self.calls += 1
        if self.calls <= self.failures:
            if self.timeout:
                raise ExtractionTimeout(f"timed out {self.calls}")
            raise ExtractionError(f"rate limited {self.calls}", retryable=self.retryable)
        return Extraction(_process_graph())


# --- batch workers: absolute-path output collision -----------------------------


@pytest.mark.parametrize(
    ("jobs", "expected"),
    [
        ([{"id": "a"}, {"id": "b", "output_dir": "build/a"}], 1),
        ([{"id": "a", "output_dir": "shared"}, {"id": "b", "output_dir": "shared"}], 1),
    ],
)
def test_effective_workers_detects_default_and_relative_collisions(tmp_path, jobs, expected):
    engine = DiagramPipeline(extractor=CountingExtractor())
    job_dirs = [job["id"] for job in jobs]
    assert _effective_workers(engine, jobs, job_dirs, 4, tmp_path) == expected


def test_effective_workers_detects_relative_vs_absolute_collision(tmp_path):
    engine = DiagramPipeline(extractor=CountingExtractor())
    jobs = [{"id": "a", "output_dir": "out"}, {"id": "b", "output_dir": str(tmp_path / "out")}]
    assert _effective_workers(engine, jobs, ["a", "b"], 4, tmp_path) == 1
    other = [{"id": "a", "output_dir": "out"}, {"id": "b", "output_dir": str(tmp_path / "other")}]
    assert _effective_workers(engine, other, ["a", "b"], 4, tmp_path) == 4


class SlowRenderPipeline(DiagramPipeline):
    def __init__(self):
        super().__init__(extractor=CountingExtractor())
        self.active = 0
        self.max_active = 0
        self._lock = threading.Lock()

    def render(self, *args, **kwargs):
        with self._lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            time.sleep(0.05)
            return super().render(*args, **kwargs)
        finally:
            with self._lock:
                self.active -= 1


def test_batch_falls_back_to_serial_for_relative_and_absolute_same_dir(tmp_path):
    graph = _process_graph()
    graph_path = tmp_path / "g.json"
    graph_path.write_text(json.dumps(graph), encoding="utf-8")
    manifest = tmp_path / "m.json"
    manifest.write_text(
        json.dumps(
            {
                "jobs": [
                    {"id": "a", "graph": "g.json", "output_dir": "shared"},
                    {"id": "b", "graph": "g.json", "output_dir": str(tmp_path / "shared")},
                ]
            }
        ),
        encoding="utf-8",
    )
    pipeline = SlowRenderPipeline()
    report = run_manifest(manifest, pipeline=pipeline, allowed_root=tmp_path, workers=4)
    assert report["succeeded"] == 2
    assert pipeline.max_active == 1


# --- finish_reason -------------------------------------------------------------


class _PayloadResponse:
    def __init__(self, finish_reason, content='{"kind": "process", "nodes": ['):
        self.finish_reason = finish_reason
        self.content = content

    def raise_for_status(self):
        return None

    def json(self):
        return {"choices": [{"message": {"content": self.content}, "finish_reason": self.finish_reason}]}


def _png(tmp_path, name="shot.png"):
    path = tmp_path / name
    Image.new("RGB", (16, 16), "white").save(path)
    return path


def test_finish_reason_length_fails_without_paid_parse_retry(tmp_path, monkeypatch):
    image = _png(tmp_path)
    calls = []

    def fake_post(url, **kwargs):
        calls.append(kwargs)
        return _PayloadResponse("length")

    monkeypatch.setattr("img2diagram.extract.requests.post", fake_post)
    with pytest.raises(ex.ExtractError, match="truncated at the 8192-token limit") as info:
        ex.extract_graph([image], kind="process", model="m", api_key="k", timeout=30)
    assert info.value.retryable is False
    assert len(calls) == 1, "truncated JSON must not trigger a second paid extraction"


def test_finish_reason_content_filter_fails_fast(tmp_path, monkeypatch):
    image = _png(tmp_path, "filter.png")
    calls = []

    def fake_post(url, **kwargs):
        calls.append(kwargs)
        return _PayloadResponse("content_filter", content='{"kind": "process", "nodes": []}')

    monkeypatch.setattr("img2diagram.extract.requests.post", fake_post)
    with pytest.raises(ex.ExtractError, match="content_filter"):
        ex.extract_graph([image], kind="process", model="m", api_key="k", timeout=30)
    assert len(calls) == 1


def test_truncation_surfaces_as_non_retryable_pipeline_error(tmp_path, monkeypatch):
    image = _png(tmp_path, "pipeline.png")
    monkeypatch.setattr(
        "img2diagram.extract.requests.post",
        lambda *args, **kwargs: _PayloadResponse("length"),
    )
    extractor = VisionExtractor(PipelineConfig(base_url="http://localhost:1/v1", api_key="k", model="m", timeout=30))
    request = ExtractRequest((image,), kind="process")
    with pytest.raises(ExtractionError) as info:
        extractor.extract(request)
    assert info.value.retryable is False
    assert "truncated" in str(info.value)


# --- optional coordinates ------------------------------------------------------


def test_instruction_omits_coordinates_by_default_and_includes_them_on_opt_in():
    default_prompt = ex._build_instruction("process", "T")
    assert '"x"' not in default_prompt
    assert '"width"' not in default_prompt
    assert "Do not include x/y/width/height" in default_prompt

    coordinate_prompt = ex._build_instruction("process", "T", include_coordinates=True)
    assert '"x"' in coordinate_prompt and '"width"' in coordinate_prompt
    assert "approximate pixel coordinates" in coordinate_prompt
    assert "Do not include x/y/width/height" not in coordinate_prompt


def test_extract_graph_strips_unrequested_coordinates_and_keeps_requested_ones(tmp_path, monkeypatch):
    image = _png(tmp_path)
    graph = _process_graph(nodes=[{"id": "a", "label": "A", "x": 10, "y": 20, "width": 100, "height": 40}])
    prompts = []

    def fake_post(url, **kwargs):
        prompts.append(kwargs["json"]["messages"][1]["content"][0]["text"])
        return _PayloadResponse("stop", content=json.dumps(graph))

    monkeypatch.setattr("img2diagram.extract.requests.post", fake_post)
    default_result = ex.extract_graph([image], kind="process", model="m", api_key="k", timeout=30)
    node = default_result["nodes"][0]
    assert "x" not in node and "y" not in node and "width" not in node and "height" not in node
    assert '"x"' not in prompts[-1]

    kept = ex.extract_graph([image], kind="process", model="m", api_key="k", timeout=30, include_coordinates=True)
    assert kept["nodes"][0]["x"] == 10 and kept["nodes"][0]["height"] == 40
    assert '"x"' in prompts[-1]


def test_extract_graph_rejects_non_boolean_include_coordinates(tmp_path):
    image = _png(tmp_path)
    with pytest.raises(ValueError, match="include_coordinates must be a boolean"):
        ex.extract_graph([image], include_coordinates="yes")  # type: ignore[arg-type]


def test_cache_key_distinguishes_include_coordinates():
    base = cache_key([b"img"], kind="process", title=None, model="m", prompt_hash="p")
    with_coords = cache_key([b"img"], kind="process", title=None, model="m", prompt_hash="p", include_coordinates=True)
    assert base != with_coords


def test_extract_and_run_share_one_cache_and_coordinates_use_a_new_key(tmp_path):
    image = _png(tmp_path)
    extractor = CountingExtractor()
    pipeline = DiagramPipeline(cache=DirCache(tmp_path / "cache"), extractor=extractor)
    pipeline.extract([image], kind="process", use_cache=True)
    pipeline.extract([image], kind="process", use_cache=True)
    assert extractor.calls == 1
    pipeline.run([image], kind="process", output_dir=tmp_path / "out")
    assert extractor.calls == 1, "run() should hit the entry written by extract()"
    pipeline.extract([image], kind="process", include_coordinates=True, use_cache=True)
    assert extractor.calls == 2


# --- card content shared by layout and rendering --------------------------------


def test_node_density_layout_and_canvas_measure_the_same_description_card():
    graph = {
        "schema_version": "1.0",
        "title": "m",
        "kind": "mindmap",
        "root": "r",
        "nodes": [
            {"id": "r", "label": "根"},
            {"id": "a", "label": "甲", "parent": "r", "description": "说明文字"},
            {"id": "b", "label": "乙", "parent": "r"},
        ],
    }
    options = LayoutOptions(density="node")
    plan = layout(graph, options)
    measurer = HeuristicMeasurer(text_scale=options.text_scale)
    width = options.mindmap_branch_width
    assert plan.boxes["a"].h == measurer.card_size("甲", "说明文字", width=width)[1]
    canvas = render_canvas(graph, plan)
    a_text = next(node["text"] for node in canvas["nodes"] if node["text"].startswith("# 甲"))
    assert a_text == "# 甲\n\n说明文字"
    assert plan.boxes["r"].h == max(150, measurer.card_size("根", "", width=430)[1])


# --- batch resume / retry / incremental report ----------------------------------


def _images_manifest(tmp_path, specs):
    jobs = []
    for spec in specs:
        job_id = spec["id"]
        image = tmp_path / f"{job_id}.png"
        image.write_bytes(b"x")
        job = {"id": job_id, "images": [image.name]}
        job.update({key: value for key, value in spec.items() if key != "id"})
        jobs.append(job)
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps({"manifest_version": 1, "jobs": jobs}), encoding="utf-8")
    return path


def test_batch_report_is_written_after_each_job(tmp_path):
    manifest = _images_manifest(tmp_path, [{"id": "a"}, {"id": "b"}])
    report_path = tmp_path / "report.json"
    seen_during_run = []

    class ObservingExtractor(CountingExtractor):
        def extract(self, request):
            if report_path.exists():
                seen_during_run.append(json.loads(report_path.read_text(encoding="utf-8")))
            return super().extract(request)

    report = run_manifest(
        manifest,
        pipeline=DiagramPipeline(extractor=ObservingExtractor()),
        allowed_root=tmp_path,
        report_path=report_path,
    )
    assert report["complete"] is True
    assert report["succeeded"] == 2
    assert seen_during_run, "second job should see the report written after the first"
    partial = seen_during_run[-1]
    assert partial["complete"] is False
    assert [item["id"] for item in partial["results"]] == ["a"]
    final = json.loads(report_path.read_text(encoding="utf-8"))
    assert final["complete"] is True
    assert all(item["attempts"] == 1 and len(item["job_hash"]) == 64 for item in final["results"])


def test_batch_resume_skips_successful_reruns_changed_and_missing_outputs(tmp_path):
    manifest = _images_manifest(tmp_path, [{"id": "a"}, {"id": "b"}])
    report_path = tmp_path / "report.json"
    extractor = CountingExtractor()
    first = run_manifest(
        manifest,
        pipeline=DiagramPipeline(extractor=extractor),
        allowed_root=tmp_path,
        report_path=report_path,
    )
    assert extractor.calls == 2
    assert first["succeeded"] == 2 and first["resumed"] == 0

    resumed_extractor = CountingExtractor()
    second = run_manifest(
        manifest,
        pipeline=DiagramPipeline(extractor=resumed_extractor),
        allowed_root=tmp_path,
        report_path=report_path,
        resume=True,
    )
    assert resumed_extractor.calls == 0
    assert second["succeeded"] == 2 and second["resumed"] == 2
    assert all(item.get("resumed") is True for item in second["results"])

    # Changing job b's definition invalidates only b; a stays resumed.
    specs = [{"id": "a"}, {"id": "b", "title": "changed"}]
    manifest = _images_manifest(tmp_path, specs)
    changed_extractor = CountingExtractor()
    third = run_manifest(
        manifest,
        pipeline=DiagramPipeline(extractor=changed_extractor),
        allowed_root=tmp_path,
        report_path=report_path,
        resume=True,
    )
    assert changed_extractor.calls == 1
    assert third["resumed"] == 1
    assert third["results"][0].get("resumed") is True
    assert not third["results"][1].get("resumed")

    # Deleting a's output file forces a to rerun while b (now unchanged) is reused.
    Path(third["results"][0]["output_paths"]["canvas"]).unlink()
    missing_extractor = CountingExtractor()
    fourth = run_manifest(
        manifest,
        pipeline=DiagramPipeline(extractor=missing_extractor),
        allowed_root=tmp_path,
        report_path=report_path,
        resume=True,
    )
    assert missing_extractor.calls == 1
    assert fourth["resumed"] == 1
    assert fourth["results"][0].get("resumed") is None
    assert fourth["results"][1].get("resumed") is True


def test_batch_resume_rejects_report_from_another_manifest(tmp_path):
    manifest = _images_manifest(tmp_path, [{"id": "a"}])
    report_path = tmp_path / "report.json"
    run_manifest(
        manifest,
        pipeline=DiagramPipeline(extractor=CountingExtractor()),
        allowed_root=tmp_path,
        report_path=report_path,
    )
    other_manifest = tmp_path / "other.json"
    other_manifest.write_text(
        json.dumps({"manifest_version": 1, "jobs": [{"id": "a", "images": ["a.png"]}]}),
        encoding="utf-8",
    )
    with pytest.raises(BatchError, match="different manifest"):
        run_manifest(
            other_manifest,
            pipeline=DiagramPipeline(extractor=CountingExtractor()),
            allowed_root=tmp_path,
            report_path=report_path,
            resume=True,
        )


def test_batch_retries_retryable_errors_with_exponential_backoff(tmp_path, monkeypatch):
    manifest = _images_manifest(tmp_path, [{"id": "a"}])
    extractor = FlakyExtractor(failures=2)
    sleeps = []
    monkeypatch.setattr(batch_module, "time", SimpleNamespace(sleep=sleeps.append))
    report = run_manifest(
        manifest,
        pipeline=DiagramPipeline(extractor=extractor),
        allowed_root=tmp_path,
        max_retries=2,
        retry_backoff=2.0,
    )
    assert report["succeeded"] == 1
    assert extractor.calls == 3
    assert report["results"][0]["attempts"] == 3
    assert len(sleeps) == 2
    assert 1.6 <= sleeps[0] <= 2.0
    assert 3.2 <= sleeps[1] <= 4.0


def test_batch_retry_timeout_and_exhaustion(tmp_path, monkeypatch):
    manifest = _images_manifest(tmp_path, [{"id": "a"}])
    extractor = FlakyExtractor(failures=3, timeout=True)
    monkeypatch.setattr(batch_module, "time", SimpleNamespace(sleep=lambda _seconds: None))
    report = run_manifest(
        manifest,
        pipeline=DiagramPipeline(extractor=extractor),
        allowed_root=tmp_path,
        max_retries=2,
        retry_backoff=1.0,
    )
    assert report["failed"] == 1
    assert extractor.calls == 3
    assert report["results"][0]["attempts"] == 3
    assert report["results"][0]["status"] == "error"


def test_batch_does_not_retry_non_retryable_errors(tmp_path, monkeypatch):
    manifest = _images_manifest(tmp_path, [{"id": "a"}])
    extractor = FlakyExtractor(failures=5, retryable=False)
    monkeypatch.setattr(batch_module, "time", SimpleNamespace(sleep=lambda _seconds: None))
    report = run_manifest(
        manifest,
        pipeline=DiagramPipeline(extractor=extractor),
        allowed_root=tmp_path,
        max_retries=3,
        retry_backoff=1.0,
    )
    assert report["failed"] == 1
    assert extractor.calls == 1
    assert report["results"][0]["attempts"] == 1


def test_batch_forwards_include_coordinates_to_engine_run(tmp_path):
    manifest = _images_manifest(tmp_path, [{"id": "a", "include_coordinates": True}])
    pipeline = DiagramPipeline(extractor=CountingExtractor())
    seen = {}

    def fake_run(images, **kwargs):
        seen.update(kwargs)
        return PipelineResult(graph=_process_graph(), output_paths={}, graph_path=None)

    pipeline.run = fake_run  # type: ignore[method-assign]
    report = run_manifest(manifest, pipeline=pipeline, allowed_root=tmp_path)
    assert report["succeeded"] == 1
    assert seen["include_coordinates"] is True


# --- CLI extract cache / flag ---------------------------------------------------


def test_cli_extract_enables_cache_and_include_coordinates_flag(tmp_path, monkeypatch):
    from img2diagram import cli

    monkeypatch.setenv("IMG2DIAGRAM_CACHE_DIR", str(tmp_path / "cache"))
    image = _png(tmp_path)
    captured = {}

    class FakePipeline:
        def __init__(self, config, cache=None):
            captured["cache"] = cache

        def extract(self, *args, **kwargs):
            captured["kwargs"] = kwargs
            return _process_graph()

    monkeypatch.setattr(cli, "DiagramPipeline", FakePipeline)
    output = tmp_path / "graph.json"
    assert cli.main(["extract", str(image), "-o", str(output), "--include-coordinates"]) == 0
    assert isinstance(captured["cache"], DirCache)
    assert captured["kwargs"]["include_coordinates"] is True
    assert captured["kwargs"]["use_cache"] is True
    assert captured["kwargs"]["force_refresh"] is False

    assert cli.main(["extract", str(image), "-o", str(output), "--no-cache", "--force-refresh"]) == 0
    assert captured["cache"] is None
    assert captured["kwargs"]["include_coordinates"] is False
    assert captured["kwargs"]["use_cache"] is False
    assert captured["kwargs"]["force_refresh"] is True


# --- HTTP include_coordinates form field ---------------------------------------


def test_http_convert_parses_include_coordinates(tmp_path):
    from fastapi.testclient import TestClient

    from img2diagram.api import create_app

    graph = json.loads((ROOT / "samples/spring-mvc/graph.json").read_text(encoding="utf-8"))
    seen = []

    class RecordingPipeline(DiagramPipeline):
        def extract(self, images, *, title=None, kind="auto", **kwargs):
            seen.append(kwargs.get("include_coordinates"))
            return graph

    client = TestClient(create_app(RecordingPipeline()))
    for raw, expected in (("true", True), ("0", False), ("", False)):
        response = client.post(
            "/v1/diagrams/convert",
            data={"formats": "canvas", "include_coordinates": raw},
            files={"files": ("a.png", b"upload", "image/png")},
        )
        assert response.status_code == 200, response.text
        assert seen[-1] is expected

    bad = client.post(
        "/v1/diagrams/convert",
        data={"formats": "canvas", "include_coordinates": "maybe"},
        files={"files": ("a.png", b"upload", "image/png")},
    )
    assert bad.status_code == 400
    assert "include_coordinates" in bad.json()["detail"]
