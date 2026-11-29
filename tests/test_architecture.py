"""M5: reconcile, config precedence, registry instances, cache, concurrency."""

import base64
import io

import pytest
from PIL import Image

from img2diagram import DiagramPipeline, PipelineConfig, RenderingError
from img2diagram import extract as ex
from img2diagram.cache import DirCache, cache_key
from img2diagram.config import resolve
from img2diagram.pipeline import reconcile
from img2diagram.registry import DEFAULT_REGISTRY, RendererRegistrationError


def _png(path, size=(8, 8)):
    Image.new("RGB", size, "white").save(path, format="PNG")
    return path


# ------------------------------------------------------------------ reconcile
def test_reconcile_overrides_title_and_warns():
    graph = {"kind": "mindmap", "title": "model", "nodes": []}
    out, warnings = reconcile(graph, title="requested")
    assert out["title"] == "requested"
    assert any("标题" in w for w in warnings)


def test_reconcile_hard_kind_mismatch_raises():
    with pytest.raises(RenderingError):
        reconcile({"kind": "graph"}, kind="mindmap")


def test_reconcile_fills_and_flags_order():
    graph = {
        "kind": "mindmap",
        "nodes": [
            {"id": "r", "parent": None},
            {"id": "a", "parent": "r"},
            {"id": "b", "parent": "r", "order": 0},
        ],
    }
    out, warnings = reconcile(graph)
    assert out["nodes"][1]["order"] == 0
    assert any("order 重复" in w for w in warnings)


# --------------------------------------------------------------------- config
def test_config_precedence_chain():
    values, prov = resolve(
        overrides={"model": "explicit"},
        cli={"model": "cli", "base_url": "cli-url"},
        env={"IMG2DIAGRAM_MODEL": "env-img", "OPENAI_MODEL": "env-oai", "OPENAI_BASE_URL": "oai-url"},
        file={"model": "file", "base_url": "file-url", "timeout": 9},
    )
    assert values["model"] == "explicit" and prov["model"] == "explicit"
    assert values["base_url"] == "cli-url"
    assert values["timeout"] == 9.0


def test_config_file_uses_api_key_env_not_raw_key():
    values, _ = resolve(env={"MY_KEY": "secret"}, file={"api_key_env": "MY_KEY"})
    assert values["api_key"] == "secret"


def test_from_sources_returns_config_and_provenance():
    config, prov = PipelineConfig.from_sources(cli={"model": "m"})
    assert config.model == "m" and prov["model"] == "cli"


# ------------------------------------------------------------------- registry
def test_registry_child_inherits_and_freeze_blocks_mutation():
    child = DEFAULT_REGISTRY.child()
    assert "canvas" in child.list()
    child.freeze()
    with pytest.raises(RendererRegistrationError):
        child.register("x", lambda g: "")
    # 父注册表不受子冻结影响
    DEFAULT_REGISTRY.register("temp-fmt", lambda g: "")
    DEFAULT_REGISTRY.unregister("temp-fmt")


def test_registry_load_error_isolated_to_requested_format():
    child = DEFAULT_REGISTRY.child()
    child.load_errors["broken"] = "import failed"
    with pytest.raises(RendererRegistrationError, match="import failed"):
        child.get("broken")
    assert child.get("canvas").name == "canvas"


# ---------------------------------------------------------------------- cache
def test_dir_cache_roundtrip_and_prompt_hash_in_key(tmp_path):
    cache = DirCache(tmp_path)
    graph = {"schema_version": "1.0", "title": "t", "kind": "graph", "nodes": [], "edges": []}
    key = cache_key([b"img"], kind="graph", title=None, model="m", prompt_hash="p1")
    assert cache.get(key) is None
    cache.put(key, graph)
    assert cache.get(key) == graph
    other = cache_key([b"img"], kind="graph", title=None, model="m", prompt_hash="p2")
    assert other != key


def test_pipeline_run_uses_cache_and_force_refresh(tmp_path, monkeypatch):
    image = _png(tmp_path / "in.png")
    cache = DirCache(tmp_path / "cache")
    calls = []

    def fake_extract(self, images, **kwargs):
        calls.append(1)
        return {"schema_version": "1.0", "title": "t", "kind": "graph",
                "nodes": [{"id": "a", "label": "A"}], "edges": []}

    monkeypatch.setattr(DiagramPipeline, "extract", fake_extract)
    pipe = DiagramPipeline(PipelineConfig(), cache=cache)
    pipe.run([image], output_dir=tmp_path / "out")
    pipe.run([image], output_dir=tmp_path / "out")
    assert len(calls) == 1  # 第二次命中缓存
    pipe.run([image], output_dir=tmp_path / "out", force_refresh=True)
    assert len(calls) == 2


# ------------------------------------------------------- concurrency & budget
def test_upstream_busy_raises_when_saturated(tmp_path, monkeypatch):
    image = _png(tmp_path / "in.png")
    monkeypatch.setattr(ex, "_QUEUE_TIMEOUT", 0.0)
    monkeypatch.setenv("OPENAI_MODEL", "m")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://127.0.0.1:9/v1")
    for _ in range(ex._MAX_CONCURRENCY):
        ex._UPSTREAM_SEM.acquire()
    try:
        with pytest.raises(ex.ExtractBusy):
            ex.extract_graph([image])
    finally:
        for _ in range(ex._MAX_CONCURRENCY):
            ex._UPSTREAM_SEM.release()


def test_image_count_budget(tmp_path):
    images = [_png(tmp_path / f"i{n}.png") for n in range(5)]
    with pytest.raises(ValueError, match="At most"):
        ex.extract_graph(images, model="m")


def test_oversized_image_is_downscaled(tmp_path):
    image = _png(tmp_path / "wide.png", size=(3000, 20))
    url, pixels = ex._image_data_url(image)
    assert pixels == 3000 * 20
    raw = base64.b64decode(url.split(",", 1)[1])
    with Image.open(io.BytesIO(raw)) as decoded:
        assert max(decoded.size) <= ex.MAX_EDGE
