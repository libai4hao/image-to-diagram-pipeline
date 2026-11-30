"""Upstream admission control and retryable error classification."""

from __future__ import annotations

import io
import json
import time

import pytest
import requests
from fastapi.testclient import TestClient
from PIL import Image

from img2diagram import DiagramPipeline, ExtractionError, ExtractRequest, PipelineConfig, VisionExtractor
from img2diagram import extract as ex
from img2diagram.api import create_app
from img2diagram.extract import ExtractBusy, UpstreamLimiter


def _png(path):
    Image.new("RGB", (16, 16), "white").save(path, format="PNG")
    return path


def _png_bytes() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (16, 16), "white").save(buffer, format="PNG")
    return buffer.getvalue()


def _graph():
    return {
        "schema_version": "1.0",
        "title": "t",
        "kind": "graph",
        "nodes": [{"id": "a", "label": "A"}],
        "edges": [],
    }


class _Response:
    """Minimal stand-in for a requests response, enough for _request_text."""

    def __init__(self, status: int):
        self.status_code = status
        self.headers: dict[str, str] = {}

    def raise_for_status(self) -> None:
        error = requests.HTTPError(f"HTTP {self.status_code}")
        error.response = self
        raise error

    def close(self) -> None:
        pass


# ------------------------------------------------------------------- limiter
def test_limiter_fails_fast_and_releases_on_error():
    limiter = UpstreamLimiter(limit=1, queue_timeout=30)
    assert limiter.available == 1
    with limiter.slot():
        assert limiter.in_flight == 1
        with pytest.raises(ExtractBusy), limiter.slot(wait=0):
            pass
    assert limiter.in_flight == 0
    with pytest.raises(RuntimeError), limiter.slot():
        raise RuntimeError("boom")
    assert limiter.in_flight == 0  # 异常也必须归还槽位


def test_limiters_do_not_share_process_state():
    first = UpstreamLimiter(limit=1, queue_timeout=0)
    second = UpstreamLimiter(limit=1, queue_timeout=0)
    with first.slot(), second.slot():  # 各自独立，不会互相饿死
        pass


def test_limiter_reads_the_environment_when_built():
    limiter = UpstreamLimiter.from_env({"IMG2DIAGRAM_MAX_CONCURRENCY": "3", "IMG2DIAGRAM_QUEUE_TIMEOUT": "1.5"})
    assert (limiter.limit, limiter.queue_timeout) == (3, 1.5)
    fallback = UpstreamLimiter.from_env({"IMG2DIAGRAM_MAX_CONCURRENCY": "nope"})
    assert fallback.limit == ex.DEFAULT_MAX_CONCURRENCY


@pytest.mark.parametrize("limit", [0, -1, True, 1.5, "2"])
def test_limiter_rejects_a_bad_limit(limit):
    with pytest.raises(ValueError):
        UpstreamLimiter(limit=limit)


@pytest.mark.parametrize("queue_timeout", [float("nan"), float("inf"), -1])
def test_limiter_rejects_a_bad_queue_timeout(queue_timeout):
    with pytest.raises(ValueError):
        UpstreamLimiter(limit=1, queue_timeout=queue_timeout)


def test_extract_graph_uses_the_injected_limiter(tmp_path, monkeypatch):
    image = _png(tmp_path / "in.png")
    limiter = UpstreamLimiter(limit=1, queue_timeout=0)
    monkeypatch.setattr(ex, "_request_text", lambda *a, **k: json.dumps(_graph()))
    with limiter.slot(), pytest.raises(ExtractBusy):
        ex.extract_graph([image], model="m", base_url="http://127.0.0.1:9/v1", limiter=limiter)
    assert ex.extract_graph([image], model="m", base_url="http://127.0.0.1:9/v1", limiter=limiter)["kind"] == "graph"


def test_slot_wait_zero_reaches_the_extractor_as_busy(tmp_path):
    image = _png(tmp_path / "in.png")
    limiter = UpstreamLimiter(limit=1, queue_timeout=30)  # 队列超时很长，必须靠 wait=0 立刻返回
    extractor = VisionExtractor(PipelineConfig(model="m", base_url="http://127.0.0.1:9/v1"), limiter=limiter)
    with limiter.slot():
        started = time.perf_counter()
        with pytest.raises(ExtractionError) as info:
            extractor.extract(ExtractRequest((image,), slot_wait=0))
        assert time.perf_counter() - started < 1.0
    assert "concurrency limit" in str(info.value)
    assert info.value.retryable is True


# -------------------------------------------------------- error classification
@pytest.mark.parametrize(
    ("status", "retryable"),
    [(429, True), (500, True), (503, True), (401, False), (403, False), (404, False), (400, False)],
)
def test_upstream_status_maps_to_retryability(tmp_path, monkeypatch, status, retryable):
    image = _png(tmp_path / "in.png")
    monkeypatch.setattr(ex.requests, "post", lambda *a, **k: _Response(status))
    with pytest.raises(ex.ExtractError) as info:
        ex.extract_graph(
            [image],
            model="m",
            base_url="https://upstream.test/v1",
            api_key="k",
            limiter=UpstreamLimiter(2),
        )
    assert (info.value.status, info.value.retryable) == (status, retryable)


def test_unreachable_upstream_is_retryable(tmp_path, monkeypatch):
    image = _png(tmp_path / "in.png")

    def explode(*args, **kwargs):
        raise requests.ConnectionError("down")

    monkeypatch.setattr(ex.requests, "post", explode)
    with pytest.raises(ex.ExtractError) as info:
        ex.extract_graph(
            [image], model="m", base_url="https://upstream.test/v1", api_key="k", limiter=UpstreamLimiter(2)
        )
    assert info.value.retryable is True
    assert info.value.status is None


def test_pipeline_keeps_the_classification(tmp_path, monkeypatch):
    image = _png(tmp_path / "in.png")

    def fake_extract(*args, **kwargs):
        raise ex.ExtractError("rate limited", status=429, retryable=True)

    monkeypatch.setattr("img2diagram.pipeline.extract_graph", fake_extract)
    with pytest.raises(ExtractionError) as info:
        DiagramPipeline(PipelineConfig(model="m", base_url="http://127.0.0.1:9/v1")).extract([image])
    assert (info.value.status_code, info.value.retryable) == (429, True)


def test_kind_mismatch_is_not_marked_retryable(tmp_path, monkeypatch):
    image = _png(tmp_path / "in.png")
    monkeypatch.setattr(ex, "_request_text", lambda *a, **k: json.dumps(_graph()))
    with pytest.raises(ex.ExtractError) as info:
        ex.extract_graph([image], model="m", base_url="http://127.0.0.1:9/v1", kind="process")
    assert info.value.retryable is False


# ---------------------------------------------------------------------- HTTP
def _app(**kwargs):
    config = PipelineConfig(model="m", base_url="http://127.0.0.1:9/v1")
    return create_app(DiagramPipeline(config, extractor=VisionExtractor(config, **kwargs)))


def _post(client):
    return client.post(
        "/v1/diagrams/convert",
        data={"formats": "mermaid"},
        files={"files": ("x.png", _png_bytes(), "image/png")},
    )


def test_convert_rejects_fast_when_saturated():
    limiter = UpstreamLimiter(limit=1, queue_timeout=30)
    client = TestClient(_app(limiter=limiter))
    with limiter.slot():
        started = time.perf_counter()
        response = _post(client)
        elapsed = time.perf_counter() - started
    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"
    assert elapsed < 2.0  # 不再占着线程排队 30 秒


@pytest.mark.parametrize(
    ("status_code", "retryable", "expected_status", "retry_after"),
    [
        (500, True, 502, "5"),
        (429, True, 503, "10"),
        (401, False, 502, None),
    ],
)
def test_convert_exposes_upstream_failure_details(status_code, retryable, expected_status, retry_after):
    class Failing:
        def extract(self, request):
            raise ExtractionError("upstream says no", status_code=status_code, retryable=retryable)

    client = TestClient(
        create_app(DiagramPipeline(PipelineConfig(model="m", base_url="http://127.0.0.1:9/v1"), extractor=Failing()))
    )
    response = _post(client)
    assert response.status_code == expected_status
    assert response.headers["x-upstream-status"] == str(status_code)
    if retry_after is None:
        assert "retry-after" not in response.headers
    else:
        assert response.headers["retry-after"] == retry_after


def test_convert_timeout_asks_the_client_to_retry():
    from img2diagram import ExtractionTimeout

    class Slow:
        def extract(self, request):
            raise ExtractionTimeout("timed out")

    client = TestClient(
        create_app(DiagramPipeline(PipelineConfig(model="m", base_url="http://127.0.0.1:9/v1"), extractor=Slow()))
    )
    response = _post(client)
    assert response.status_code == 504
    assert response.headers["retry-after"] == "5"
