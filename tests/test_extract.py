import json
from pathlib import Path

import pytest
from PIL import Image

from img2diagram.extract import ExtractError, extract_graph

ROOT = Path(__file__).resolve().parents[1]


class FakeResponse:
    def __init__(self, content):
        self.content = content

    def raise_for_status(self):
        return None

    def json(self):
        return {"choices": [{"message": {"content": self.content}}]}


def test_extractor_sends_timeout_and_tls_options_and_parses_graph(tmp_path, monkeypatch):
    image_path = tmp_path / "diagram.png"
    Image.new("RGB", (16, 16), "white").save(image_path)
    graph = json.loads((ROOT / "samples/spring-mvc/graph.json").read_text(encoding="utf-8"))
    calls = {}

    def fake_post(url, **kwargs):
        calls["url"] = url
        calls.update(kwargs)
        return FakeResponse(json.dumps(graph, ensure_ascii=False))

    monkeypatch.setattr("img2diagram.extract.requests.post", fake_post)
    result = extract_graph(
        [image_path],
        title="Spring MVC",
        kind="process",
        base_url="http://localhost:11434/v1",
        api_key="local-token",
        model="vision-test",
        timeout=77,
        verify_tls=False,
    )
    assert result["kind"] == "process"
    assert calls["url"] == "http://localhost:11434/v1/chat/completions"
    # 单次请求的 timeout 会被收敛到「剩余预算」，与总预算只差毫秒级
    assert calls["timeout"] == pytest.approx(77, rel=1e-3)
    assert calls["verify"] is False
    assert calls["json"]["model"] == "vision-test"


def test_extractor_rejects_non_image_before_network_call(tmp_path, monkeypatch):
    bad_image = tmp_path / "not-image.png"
    bad_image.write_text("not an image", encoding="utf-8")

    def should_not_call(*args, **kwargs):
        raise AssertionError("network must not be called for invalid image")

    monkeypatch.setattr("img2diagram.extract.requests.post", should_not_call)
    try:
        extract_graph([bad_image], model="vision-test")
    except ValueError as exc:
        assert "supported readable raster image" in str(exc)
    else:
        raise AssertionError("Expected invalid image error")


def test_extractor_rejects_oversized_streamed_response(tmp_path, monkeypatch):
    image_path = tmp_path / "diagram.png"
    Image.new("RGB", (16, 16), "white").save(image_path)

    class StreamingResponse:
        encoding = "utf-8"

        def raise_for_status(self):
            return None

        def iter_content(self, chunk_size):
            yield b"x" * 129

        def close(self):
            return None

    monkeypatch.setattr("img2diagram.extract.MAX_RESPONSE_BYTES", 128)
    monkeypatch.setattr("img2diagram.extract.requests.post", lambda *a, **k: StreamingResponse())
    with pytest.raises(ExtractError, match="response exceeds"):
        extract_graph([image_path], model="vision-test", api_key="local")


def test_strip_json_fence_recovers_fenced_and_prose_wrapped_answers():
    """兜底分支：模型把 JSON 夹在说明文字里时不必付费重试。"""
    from img2diagram.extract import _strip_json_fence

    assert _strip_json_fence('```json\n{"a": 1}\n```') == '{"a": 1}'
    assert _strip_json_fence('Here is the JSON:\n{"a": 1}\nHope it helps.') == '{"a": 1}'
    # 没有任何花括号时原样返回，交给 json.loads 报出可读错误
    assert _strip_json_fence("no braces here") == "no braces here"


def test_extractor_accepts_prose_wrapped_answer_without_a_second_call(tmp_path, monkeypatch):
    image_path = tmp_path / "diagram.png"
    Image.new("RGB", (16, 16), "white").save(image_path)
    graph = json.loads((ROOT / "samples/spring-mvc/graph.json").read_text(encoding="utf-8"))
    calls = []

    def fake_post(url, **kwargs):
        calls.append(kwargs)
        return FakeResponse("Sure! Here is the diagram you asked for:\n" + json.dumps(graph, ensure_ascii=False))

    monkeypatch.setattr("img2diagram.extract.requests.post", fake_post)
    result = extract_graph([image_path], model="vision-test", api_key="local", timeout=30)
    assert result["kind"] == "process"
    assert len(calls) == 1, "能就地剥离围栏/说明文字时不该再付一次调用"


def test_extractor_without_requests_dependency_gives_actionable_error(tmp_path, monkeypatch):
    """纯渲染场景允许不装 requests；一旦真要提取，报错必须指到安装项。"""
    image_path = tmp_path / "diagram.png"
    Image.new("RGB", (16, 16), "white").save(image_path)
    monkeypatch.setattr("img2diagram.extract.requests", None)
    try:
        extract_graph([image_path], model="vision-test")
    except RuntimeError as exc:
        message = str(exc)
        assert "requests" in message and "image-to-diagram-pipeline[extract]" in message, message
    else:
        raise AssertionError("Expected actionable RuntimeError when requests is absent")
