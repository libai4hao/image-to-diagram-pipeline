"""Extractor seam: injection, the caching decorator, and extract() vs run()."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image

from img2diagram import (
    CachingExtractor,
    DiagramPipeline,
    Extraction,
    Extractor,
    ExtractRequest,
    InputError,
    PipelineConfig,
    VisionExtractor,
)
from img2diagram.cache import DirCache

ROOT = Path(__file__).resolve().parents[1]
SPRING = ROOT / "samples/spring-mvc/graph.json"


class DictCache:
    def __init__(self):
        self.data: dict[str, dict] = {}
        self.puts = 0

    def get(self, key):
        return self.data.get(key)

    def put(self, key, graph):
        self.puts += 1
        self.data[key] = graph


class FixtureExtractor:
    """Stands in for the paid call: records requests, returns a fixed sample."""

    def __init__(self):
        self.requests: list[ExtractRequest] = []

    def extract(self, request: ExtractRequest) -> Extraction:
        self.requests.append(request)
        return Extraction(json.loads(SPRING.read_text(encoding="utf-8")))


def _image(tmp_path, name="in.png"):
    path = tmp_path / name
    Image.new("RGB", (24, 24), "white").save(path)
    return path


def test_injected_extractor_replaces_the_paid_call(tmp_path):
    fixture = FixtureExtractor()
    image = _image(tmp_path)
    result = DiagramPipeline(extractor=fixture).run(
        [image], kind="process", title="T", direction="TB", output_dir=tmp_path / "out"
    )

    assert result.graph["kind"] == "process"
    assert set(result.output_paths) == {"canvas", "mermaid"}
    assert result.graph_path is not None
    (request,) = fixture.requests
    assert request.images == (image,)
    assert (request.kind, request.title, request.direction) == ("process", "T", "TB")


def test_duck_typed_extractor_satisfies_the_protocol():
    assert isinstance(FixtureExtractor(), Extractor)
    assert isinstance(VisionExtractor(), Extractor)


def test_pipeline_extract_bypasses_the_cache(tmp_path):
    """`run()` caches; `extract()` is the one-shot paid call and must not."""
    fixture = FixtureExtractor()
    cache = DictCache()
    pipe = DiagramPipeline(cache=cache, extractor=fixture)
    image = _image(tmp_path)

    pipe.extract([image])
    pipe.extract([image])

    assert len(fixture.requests) == 2
    assert cache.puts == 0


def test_caching_extractor_serves_hits_and_honours_force_refresh(tmp_path):
    fixture = FixtureExtractor()
    cache = DictCache()
    caching = CachingExtractor(fixture, cache, config=PipelineConfig(model="m"))
    image = _image(tmp_path)
    request = ExtractRequest((image,), kind="process")

    first = caching.extract(request)
    second = caching.extract(request)
    assert first.cached is False
    assert second.cached is True
    assert len(fixture.requests) == 1

    refreshed = caching.extract(ExtractRequest((image,), kind="process", force_refresh=True))
    assert refreshed.cached is False
    assert len(fixture.requests) == 2


def test_caching_extractor_separates_request_intent(tmp_path):
    fixture = FixtureExtractor()
    caching = CachingExtractor(fixture, DictCache(), config=PipelineConfig(model="m"))
    image = _image(tmp_path)

    caching.extract(ExtractRequest((image,), kind="process", direction="LR"))
    caching.extract(ExtractRequest((image,), kind="process", direction="TB"))

    assert len(fixture.requests) == 2


def test_cache_sits_in_front_of_an_injected_extractor(tmp_path):
    fixture = FixtureExtractor()
    image = _image(tmp_path)
    pipe = DiagramPipeline(cache=DirCache(tmp_path / "cache"), extractor=fixture)

    pipe.run([image], output_dir=tmp_path / "out")
    pipe.run([image], output_dir=tmp_path / "out")

    assert len(fixture.requests) == 1
    assert len(list((tmp_path / "cache").glob("*.json"))) == 1


def test_custom_extractor_errors_reach_the_caller(tmp_path):
    class Broken:
        def extract(self, request):
            raise InputError("fixture says no")

    image = _image(tmp_path)
    with pytest.raises(InputError, match="fixture says no"):
        DiagramPipeline(extractor=Broken()).run([image])


def test_default_extractor_still_validates_the_request_first(tmp_path):
    with pytest.raises(InputError, match="do not exist"):
        DiagramPipeline().extract([tmp_path / "missing.png"])


@pytest.mark.parametrize("intent", [{"direction": "XY"}, {"matrix_type": "boston"}])
def test_bad_request_intent_is_an_input_error_before_the_paid_call(tmp_path, intent):
    """A typo must map to InputError (HTTP 400), not to a rendering failure."""

    class Fixture:
        def extract(self, request):  # pragma: no cover - must not run
            raise AssertionError("extraction must not start")

    image = _image(tmp_path)
    with pytest.raises(InputError, match="must be one of"):
        DiagramPipeline(extractor=Fixture()).run([image], **intent)


def test_vision_extractor_reconciles_and_validates(tmp_path, monkeypatch):
    """The default extractor must hand back a renderable graph, not the raw answer."""
    import img2diagram.pipeline as pipeline_module

    graph = json.loads(SPRING.read_text(encoding="utf-8"))
    graph["title"] = "model title"
    monkeypatch.setattr(pipeline_module, "extract_graph", lambda *a, **k: graph)

    image = _image(tmp_path)
    extraction = VisionExtractor(PipelineConfig(model="m")).extract(
        ExtractRequest((image,), title="requested", kind="process", direction="TB")
    )

    assert extraction.graph["title"] == "requested"
    assert extraction.graph["direction"] == "TB"
    assert any("标题" in warning for warning in extraction.warnings)
