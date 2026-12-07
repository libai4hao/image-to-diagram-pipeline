"""M5: reconcile, config precedence, registry instances, cache, concurrency."""

import base64
import io
import json
import os
import threading
import time

import pytest
from PIL import Image

from img2diagram import DiagramPipeline, Extraction, PipelineConfig, RenderingError
from img2diagram import extract as ex
from img2diagram.cache import DirCache, SingleFlight, cache_key
from img2diagram.config import resolve
from img2diagram.pipeline import reconcile
from img2diagram.registry import DEFAULT_REGISTRY, RendererRegistrationError
from img2diagram.render_mermaid import render_mermaid


def _png(path, size=(8, 8)):
    Image.new("RGB", size, "white").save(path, format="PNG")
    return path


def _graph(title="t"):
    return {
        "schema_version": "1.0",
        "title": title,
        "kind": "graph",
        "nodes": [{"id": "a", "label": "A"}],
        "edges": [],
    }


class _RecordingExtractor:
    """Test double for the paid call: records requests, never touches the network."""

    def __init__(self, delay: float = 0.0):
        self.requests = []
        self.delay = delay
        self._lock = threading.Lock()

    def extract(self, request):
        with self._lock:
            self.requests.append(request)
            count = len(self.requests)
        if self.delay:
            time.sleep(self.delay)
        return Extraction(_graph(f"t{count}"))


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


def test_reconcile_appends_missing_order_after_explicit_max():
    graph = {
        "kind": "mindmap",
        "nodes": [
            {"id": "r", "parent": None},
            {"id": "a", "parent": "r", "order": 1},
            {"id": "b", "parent": "r"},
        ],
    }
    out, warnings = reconcile(graph)
    # 旧实现按同级下标补 1，与 a 撞车且只报"重复"；现在接在最大序号之后
    assert out["nodes"][2]["order"] == 2
    assert any("缺少 order" in w and "2" in w for w in warnings)


def test_reconcile_keeps_input_order_with_sparse_explicit_orders():
    graph = {
        "schema_version": "1.0",
        "kind": "mindmap",
        "title": "sparse",
        "root": "r",
        "nodes": [
            {"id": "r", "label": "root", "parent": None},
            {"id": "a", "label": "A", "parent": "r", "order": 5},
            {"id": "b", "label": "B", "parent": "r"},
            {"id": "c", "label": "C", "parent": "r", "order": 6},
        ],
    }
    out, _ = reconcile(graph)
    assert out["nodes"][2]["order"] == 6
    # 渲染按 order 稳定排序：补齐的分支不应被挪到最前
    from img2diagram.model import Graph

    ordered = [node.id for node in Graph.coerce(out).children()["r"]]
    assert ordered == ["a", "b", "c"]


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


def test_cache_key_frames_images_and_includes_request_constraints():
    common = {"kind": "process", "title": None, "model": "m", "prompt_hash": "p"}
    assert cache_key([b"ab", b"c"], **common) != cache_key([b"a", b"bc"], **common)
    base = cache_key([b"img"], **common)
    assert cache_key([b"img"], **common, direction="LR") != base
    assert cache_key([b"img"], **common, matrix_type="swot") != base
    assert cache_key([b"img"], **common, base_url="http://localhost:11434/v1") != base


def test_dir_cache_treats_expired_entries_as_misses(tmp_path):
    """TTL 到期的条目按未命中处理，并顺手删掉，避免目录只增不减。"""
    cache = DirCache(tmp_path, max_entries=0, ttl=60)
    key = cache_key([b"img"], kind="graph", title=None, model="m", prompt_hash="p")
    cache.put(key, {"kind": "graph"})
    stored = tmp_path / f"{key}.json"
    stale = stored.stat().st_mtime - 120
    os.utime(stored, (stale, stale))
    assert cache.get(key) is None
    assert not stored.exists()


def test_dir_cache_evicts_oldest_beyond_max_entries(tmp_path):
    """容量上限：只淘汰最旧的缓存条目，目录里的其他文件不许碰。"""
    cache = DirCache(tmp_path, max_entries=2, ttl=0)
    keys = [
        cache_key([f"img-{index}".encode()], kind="graph", title=None, model="m", prompt_hash="p") for index in range(3)
    ]
    unrelated = tmp_path / "notes.txt"
    unrelated.write_text("not a cache entry", encoding="utf-8")
    cache.put(keys[0], {"order": 0})
    oldest = tmp_path / f"{keys[0]}.json"
    old = oldest.stat().st_mtime - 30
    os.utime(oldest, (old, old))
    cache.put(keys[1], {"order": 1})
    cache.put(keys[2], {"order": 2})
    assert not oldest.exists()
    assert (tmp_path / f"{keys[2]}.json").exists()
    assert unrelated.read_text(encoding="utf-8") == "not a cache entry"


def test_dir_cache_without_limits_never_prunes(tmp_path):
    cache = DirCache(tmp_path, max_entries=0, ttl=0)
    for index in range(3):
        cache.put(cache_key([bytes([index])], kind="graph", title=None, model="m", prompt_hash="p"), {"i": index})
    assert len(list(tmp_path.glob("*.json"))) == 3


def test_default_cache_root_honours_explicit_directory(tmp_path, monkeypatch):
    from img2diagram.cache import default_cache_root

    monkeypatch.setenv("IMG2DIAGRAM_CACHE_DIR", str(tmp_path / "custom"))
    assert default_cache_root() == tmp_path / "custom"


@pytest.mark.skipif(os.name != "nt", reason="%LOCALAPPDATA% 是 Windows 约定")
def test_default_cache_root_uses_local_appdata_on_windows(tmp_path, monkeypatch):
    """~/.cache 是 POSIX 惯例；Windows 上应落在本地应用数据目录，而不是主目录点文件。"""
    from img2diagram.cache import default_cache_root

    monkeypatch.delenv("IMG2DIAGRAM_CACHE_DIR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert default_cache_root() == tmp_path / "img2diagram" / "Cache"


def test_pipeline_cache_separates_direction_constraints(tmp_path, monkeypatch):
    image = _png(tmp_path / "in.png")
    cache = DirCache(tmp_path / "cache")
    calls = []

    def fake_extract(paths, **kwargs):
        calls.append(1)
        return {
            "schema_version": "1.0",
            "title": "t",
            "kind": "process",
            "direction": "TB",
            "nodes": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
            "edges": [{"from": "a", "to": "b"}],
        }

    monkeypatch.setattr("img2diagram.pipeline.extract_graph", fake_extract)
    pipe = DiagramPipeline(PipelineConfig(model="m"), cache=cache)
    first = pipe.run([image], direction="LR", output_dir=tmp_path / "out")
    second = pipe.run([image], direction="RL", output_dir=tmp_path / "out")

    assert len(calls) == 2
    assert first.graph["direction"] == "LR"
    assert second.graph["direction"] == "RL"


def test_pipeline_cache_uses_effective_environment_endpoint_and_model(tmp_path, monkeypatch):
    image = _png(tmp_path / "in.png")
    cache = DirCache(tmp_path / "cache")
    calls = []

    def fake_extract(paths, **kwargs):
        calls.append(
            (
                kwargs["base_url"] or os.getenv("OPENAI_BASE_URL"),
                kwargs["model"] or os.getenv("OPENAI_MODEL"),
            )
        )
        return {
            "schema_version": "1.0",
            "title": "t",
            "kind": "graph",
            "nodes": [{"id": "a", "label": "A"}],
            "edges": [],
        }

    monkeypatch.setattr("img2diagram.pipeline.extract_graph", fake_extract)
    monkeypatch.setenv("OPENAI_BASE_URL", "http://localhost:11434/v1")
    monkeypatch.setenv("OPENAI_MODEL", "model-a")
    pipe = DiagramPipeline(cache=cache)
    pipe.run([image], output_dir=tmp_path / "out")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://localhost:1234/v1")
    monkeypatch.setenv("OPENAI_MODEL", "model-b")
    pipe.run([image], output_dir=tmp_path / "out")

    assert calls == [
        ("http://localhost:11434/v1", "model-a"),
        ("http://localhost:1234/v1", "model-b"),
    ]


def test_cache_hit_is_reconciled_without_mutating_cached_graph(tmp_path):
    image = _png(tmp_path / "in.png")
    cached = {
        "schema_version": "1.0",
        "title": "old",
        "kind": "process",
        "direction": "TB",
        "nodes": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
        "edges": [{"from": "a", "to": "b"}],
    }

    class StubCache:
        def get(self, key):
            return cached

        def put(self, key, graph):
            raise AssertionError("cache hit must not be rewritten")

    result = DiagramPipeline(cache=StubCache()).run(
        [image], title="requested", direction="RL", output_dir=tmp_path / "out"
    )

    assert result.graph["title"] == "requested"
    assert result.graph["direction"] == "RL"
    assert cached["title"] == "old" and cached["direction"] == "TB"


def test_invalid_cache_entry_is_a_miss_not_a_failure(tmp_path):
    """A cache entry that no longer satisfies the request must self-heal.

    The key already carries kind/matrix_type, so a mismatch means the entry is
    corrupt (hand-edited, truncated, written by an older build). Surfacing it as
    a hard error left the pipeline broken until someone cleared the cache; it is
    now treated exactly like a miss and overwritten by the fresh result.
    """
    image = _png(tmp_path / "in.png")
    cached = {
        "schema_version": "1.0",
        "title": "matrix",
        "kind": "matrix",
        "matrix_type": "generic",
        "quadrants": [
            {"id": f"q{index}", "label": f"Q{index}", "position": position, "items": []}
            for index, position in enumerate(("top-left", "top-right", "bottom-left", "bottom-right"), 1)
        ],
    }
    fresh = json.loads(json.dumps(cached))
    fresh["matrix_type"] = "swot"

    class StubCache:
        def __init__(self):
            self.written = []

        def get(self, key):
            return cached

        def put(self, key, graph):
            self.written.append(graph)

    class StubExtractor:
        def extract(self, request):
            return Extraction(fresh)

    cache = StubCache()
    pipeline = DiagramPipeline(cache=cache, extractor=StubExtractor())
    result = pipeline.run([image], kind="matrix", matrix_type="swot", output_dir=tmp_path / "out")

    assert result.graph["matrix_type"] == "swot"
    assert cache.written and cache.written[0]["matrix_type"] == "swot"


def test_pipeline_run_uses_cache_and_force_refresh(tmp_path):
    image = _png(tmp_path / "in.png")
    cache = DirCache(tmp_path / "cache")
    extractor = _RecordingExtractor()
    pipe = DiagramPipeline(PipelineConfig(), cache=cache, extractor=extractor)
    pipe.run([image], output_dir=tmp_path / "out")
    pipe.run([image], output_dir=tmp_path / "out")
    assert len(extractor.requests) == 1  # 第二次命中缓存
    pipe.run([image], output_dir=tmp_path / "out", force_refresh=True)
    assert len(extractor.requests) == 2


# ------------------------------------------------------- concurrency & budget
def test_upstream_busy_raises_when_saturated(tmp_path):
    image = _png(tmp_path / "in.png")
    limiter = ex.UpstreamLimiter(limit=1, queue_timeout=0)
    with limiter.slot(), pytest.raises(ex.ExtractBusy):
        ex.extract_graph([image], model="m", base_url="http://127.0.0.1:9/v1", limiter=limiter)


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


def test_force_refresh_replaces_cache_entry(tmp_path):
    image = _png(tmp_path / "in.png")
    cache = DirCache(tmp_path / "cache")
    extractor = _RecordingExtractor()
    pipe = DiagramPipeline(PipelineConfig(), cache=cache, extractor=extractor)
    pipe.run([image], output_dir=tmp_path / "out")
    pipe.run([image], output_dir=tmp_path / "out", force_refresh=True)
    assert len(extractor.requests) == 2
    # force_refresh 后缓存应已是新结果，再普通 run 不再调用
    result = pipe.run([image], output_dir=tmp_path / "out")
    assert len(extractor.requests) == 2
    assert result.graph["title"] == "t2"


def test_single_flight_never_evicts_an_active_lock():
    flights = SingleFlight(max_entries=1)
    with flights.key("active"):
        active = flights._locks["active"]
        with flights.key("other"):
            assert flights._locks["active"] is active
    assert len(flights._locks) <= 1


def test_single_flight_collapses_concurrent_identical_runs(tmp_path):
    image = _png(tmp_path / "in.png")
    cache = DirCache(tmp_path / "cache")
    extractor = _RecordingExtractor(delay=0.15)

    pipe = DiagramPipeline(PipelineConfig(), cache=cache, extractor=extractor)
    threads = [threading.Thread(target=lambda: pipe.run([image], output_dir=tmp_path / "out")) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    # 三个并发同键请求只应触发一次上游提取
    assert len(extractor.requests) == 1


# ---------------------------------------------------------------- capabilities
def test_mermaid_capability_table_matches_behaviour():
    from img2diagram.render_mermaid import CAPABILITIES, DEGRADATIONS, capabilities

    mindmap = {
        "schema_version": "1.0",
        "title": "mm",
        "kind": "mindmap",
        "root": "r",
        "nodes": [{"id": "r", "label": "R"}, {"id": "a", "label": "A", "parent": "r", "description": "说明"}],
    }
    assert "description" not in capabilities("mindmap")
    assert "description" in DEGRADATIONS["mindmap"]
    assert "备注：说明" in render_mermaid(mindmap)

    process = {
        "schema_version": "1.0",
        "title": "p",
        "kind": "process",
        "nodes": [{"id": "a", "label": "A", "description": "说明"}],
        "edges": [],
    }
    assert "description" not in CAPABILITIES["process"]
    assert "说明" in render_mermaid(process)

    for kind in ("mindmap", "process", "graph", "matrix"):
        assert kind in CAPABILITIES and kind in DEGRADATIONS


def test_registry_exposes_capabilities():
    canvas = DEFAULT_REGISTRY.get("canvas")
    mermaid = DEFAULT_REGISTRY.get("mermaid")
    assert "coordinates" in canvas.capabilities
    # JSON Canvas 没有形状概念：canvas 不能声称无损保留 shape
    assert "shape" not in canvas.capabilities
    assert "shape" in mermaid.capabilities
    assert "description" not in mermaid.capabilities


# ---------------------------------------------------------------------- tomli
def test_toml_fallback_parser_matches_stdlib(tmp_path, monkeypatch):
    tomli = pytest.importorskip("tomli", reason="3.10 回退解析器未安装")
    from img2diagram import config as cfg

    text = 'base_url = "http://127.0.0.1:9/v1"\napi_key_env = "MY_KEY"\ntimeout = 12.5\n'
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    monkeypatch.setattr(cfg, "_toml_loader", lambda: tomli)
    data = cfg.load_config_file(path)
    assert data == {"base_url": "http://127.0.0.1:9/v1", "api_key_env": "MY_KEY", "timeout": 12.5}
