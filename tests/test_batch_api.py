import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from img2diagram import cli
from img2diagram.api import create_app
from img2diagram.batch import BatchError, run_manifest
from img2diagram.cli import main
from img2diagram.pipeline import DiagramPipeline

ROOT = Path(__file__).resolve().parents[1]


def test_batch_manifest_renders_existing_graphs(tmp_path):
    manifest = {
        "manifest_version": 1,
        "jobs": [
            {
                "id": "mvc",
                "graph": str(ROOT / "samples/spring-mvc/graph.json"),
                "formats": ["canvas", "mermaid"],
                "output_dir": str(tmp_path / "mvc"),
            },
            {
                "id": "swot",
                "graph": str(ROOT / "samples/swot-flat-management/graph.json"),
                "formats": ["canvas"],
                "output_dir": str(tmp_path / "swot"),
            },
        ],
    }
    manifest_path = tmp_path / "manifest.json"
    for sample in ("spring-mvc", "swot-flat-management"):
        source = ROOT / "samples" / sample / "graph.json"
        (tmp_path / f"{sample}.json").write_bytes(source.read_bytes())
    manifest["jobs"][0]["graph"] = "spring-mvc.json"
    manifest["jobs"][0]["output_dir"] = "mvc"
    manifest["jobs"][1]["graph"] = "swot-flat-management.json"
    manifest["jobs"][1]["output_dir"] = "swot"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    result = run_manifest(manifest_path)
    assert (result["total"], result["succeeded"], result["failed"]) == (2, 2, 0)
    assert (tmp_path / "mvc" / "spring-mvc执行流程.canvas").exists()
    assert (tmp_path / "swot" / "扁平化管理swot分析.canvas").exists()


def test_batch_manifest_rejects_paths_outside_allowed_root(tmp_path):
    inside = tmp_path / "inside"
    inside.mkdir()
    sample = ROOT / "samples/spring-mvc/graph.json"
    outside = tmp_path / "outside.json"
    outside.write_bytes(sample.read_bytes())
    manifest = inside / "manifest.json"
    manifest.write_text(
        json.dumps(
            {"manifest_version": 1, "jobs": [{"id": "escape", "graph": "../outside.json", "output_dir": "out"}]}
        ),
        encoding="utf-8",
    )

    report = run_manifest(manifest, allowed_root=inside)

    assert report["failed"] == 1
    assert "escapes allowed root" in report["results"][0]["error"]
    assert not (inside / "out").exists()


def test_batch_python_api_preserves_legacy_trusted_manifest_default(tmp_path):
    inside = tmp_path / "inside"
    inside.mkdir()
    sample = ROOT / "samples/spring-mvc/graph.json"
    outside = tmp_path / "outside.json"
    outside.write_bytes(sample.read_bytes())
    manifest = inside / "manifest.json"
    manifest.write_text(
        json.dumps(
            {"manifest_version": 1, "jobs": [{"id": "legacy", "graph": "../outside.json", "output_dir": "out"}]}
        ),
        encoding="utf-8",
    )

    report = run_manifest(manifest)

    assert (report["total"], report["succeeded"], report["failed"]) == (1, 1, 0)
    assert (inside / "out" / "graph.json").exists()


def test_batch_manifest_size_limit_uses_bounded_read(tmp_path, monkeypatch):
    from img2diagram import batch

    monkeypatch.setattr(batch, "MAX_MANIFEST_BYTES", 16)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(" " * 17, encoding="utf-8")

    def fail_unbounded_read(self):
        raise AssertionError("manifest must not be read without a byte limit")

    monkeypatch.setattr(Path, "read_bytes", fail_unbounded_read)
    with pytest.raises(BatchError, match="byte limit"):
        run_manifest(manifest)


def test_batch_manifest_can_use_an_explicit_trusted_root(tmp_path):
    inside = tmp_path / "manifests"
    inside.mkdir()
    sample = ROOT / "samples/spring-mvc/graph.json"
    local_sample = tmp_path / "sample.json"
    local_sample.write_bytes(sample.read_bytes())
    manifest = inside / "manifest.json"
    manifest.write_text(
        json.dumps(
            {"manifest_version": 1, "jobs": [{"id": "trusted", "graph": "../sample.json", "output_dir": "../out"}]}
        ),
        encoding="utf-8",
    )

    report = run_manifest(manifest, allowed_root=tmp_path)

    assert (report["total"], report["succeeded"], report["failed"]) == (1, 1, 0)
    assert (tmp_path / "out" / "graph.json").exists()


def test_http_body_limit_rejects_before_endpoint_parsing(monkeypatch):
    from img2diagram import api

    monkeypatch.setattr(api, "MAX_RENDER_BODY_BYTES", 128)
    client = TestClient(create_app())
    response = client.post(
        "/v1/diagrams/render",
        json={"graph": {"title": "x" * 1000}, "formats": ["mermaid"]},
    )
    assert response.status_code == 413
    assert response.json()["detail"] == "Request body too large"


def test_http_auth_runs_before_body_limit(monkeypatch):
    from img2diagram import api

    monkeypatch.setattr(api, "MAX_RENDER_BODY_BYTES", 1)
    client = TestClient(create_app(service_token="integration-test-token"))
    response = client.post("/v1/diagrams/render", content=b"{}")
    assert response.status_code == 401


def test_batch_cli_accepts_explicit_trusted_root(tmp_path, monkeypatch):
    monkeypatch.setenv("IMG2DIAGRAM_CACHE_DIR", str(tmp_path / "cache"))
    inside = tmp_path / "manifests"
    inside.mkdir()
    sample = ROOT / "samples/spring-mvc/graph.json"
    local_sample = tmp_path / "sample.json"
    local_sample.write_bytes(sample.read_bytes())
    manifest = inside / "manifest.json"
    manifest.write_text(
        json.dumps(
            {"manifest_version": 1, "jobs": [{"id": "trusted", "graph": "../sample.json", "output_dir": "../out"}]}
        ),
        encoding="utf-8",
    )

    assert main(["batch", str(manifest), "--root", str(tmp_path)]) == 0
    assert (tmp_path / "out" / "graph.json").exists()


def test_batch_cli_defaults_to_manifest_directory_boundary(tmp_path, monkeypatch):
    monkeypatch.setenv("IMG2DIAGRAM_CACHE_DIR", str(tmp_path / "cache"))
    inside = tmp_path / "manifests"
    inside.mkdir()
    sample = ROOT / "samples/spring-mvc/graph.json"
    local_sample = tmp_path / "sample.json"
    local_sample.write_bytes(sample.read_bytes())
    manifest = inside / "manifest.json"
    manifest.write_text(
        json.dumps(
            {"manifest_version": 1, "jobs": [{"id": "escape", "graph": "../sample.json", "output_dir": "../out"}]}
        ),
        encoding="utf-8",
    )

    assert main(["batch", str(manifest)]) == 2
    assert not (tmp_path / "out").exists()


def test_batch_cli_default_root_uses_resolved_manifest_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("IMG2DIAGRAM_CACHE_DIR", str(tmp_path / "cache"))
    link_dir = tmp_path / "links"
    real_dir = tmp_path / "real"
    link_dir.mkdir()
    real_dir.mkdir()
    manifest = link_dir / "manifest.json"
    resolved_manifest = real_dir / "manifest.json"
    original_resolve = Path.resolve

    def resolve(path):
        if path == manifest:
            return resolved_manifest
        return original_resolve(path)

    monkeypatch.setattr(Path, "resolve", resolve)
    captured = {}

    def fake_run_manifest(
        manifest_path, *, continue_on_error, allowed_root, cache=None, workers=1, report_path=None, **kwargs
    ):
        captured["root"] = allowed_root
        captured["cache"] = cache
        captured["workers"] = workers
        return {"total": 0, "succeeded": 0, "failed": 0, "skipped": 0, "results": []}

    monkeypatch.setattr(cli, "run_manifest", fake_run_manifest)

    assert main(["batch", str(manifest)]) == 0
    assert captured["root"] == real_dir


def test_http_render_endpoint_for_cross_language_callers():
    graph = json.loads((ROOT / "samples/swot-flat-management/graph.json").read_text(encoding="utf-8"))
    client = TestClient(create_app(DiagramPipeline()))
    health = client.get("/health")
    assert health.status_code == 200
    response = client.post("/v1/diagrams/render", json={"graph": graph, "formats": ["mermaid"]})
    assert response.status_code == 200
    payload = response.json()
    assert "mermaid" in payload["artifacts"]
    assert "S 优势" in payload["artifacts"]["mermaid"]


def test_http_render_returns_422_for_invalid_graph():
    client = TestClient(create_app())
    response = client.post("/v1/diagrams/render", json={"graph": {"kind": "unknown"}})
    assert response.status_code == 422


def test_http_convert_accepts_uploaded_images_and_returns_artifacts(tmp_path):
    graph = json.loads((ROOT / "samples/linux-roadmap/graph.json").read_text(encoding="utf-8"))

    class StubPipeline(DiagramPipeline):
        def extract(self, images, *, title=None, kind="auto", **_kwargs):
            assert len(images) == 1
            assert Path(images[0]).is_file()
            return graph

    client = TestClient(create_app(StubPipeline()))
    response = client.post(
        "/v1/diagrams/convert",
        data={"title": "Linux roadmap", "kind": "mindmap", "formats": "mermaid"},
        files={"files": ("roadmap.png", b"test-upload", "image/png")},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["graph"]["kind"] == "mindmap"
    assert "mermaid" in payload["artifacts"]


def test_http_api_can_require_bearer_token():
    graph = json.loads((ROOT / "samples/spring-mvc/graph.json").read_text(encoding="utf-8"))
    client = TestClient(create_app(service_token="integration-test-token"))
    unauthorised = client.post("/v1/diagrams/render", json={"graph": graph})
    assert unauthorised.status_code == 401
    authorised = client.post(
        "/v1/diagrams/render",
        json={"graph": graph, "formats": ["canvas"]},
        headers={"Authorization": "Bearer integration-test-token"},
    )
    assert authorised.status_code == 200
    assert client.get("/health").status_code == 200


def test_http_api_returns_401_for_non_ascii_authorization_header():
    graph = json.loads((ROOT / "samples/spring-mvc/graph.json").read_text(encoding="utf-8"))
    client = TestClient(create_app(service_token="integration-test-token"))
    response = client.post(
        "/v1/diagrams/render",
        json={"graph": graph},
        # 用原始字节绕过 httpx 客户端对非 ASCII 头的编码限制
        headers={"Authorization": b"Bearer \xe9"},
    )
    # compare_digest 只接受 ASCII str；编码成字节后非 ASCII 请求应得 401 而不是 500
    assert response.status_code == 401


def test_http_convert_validates_format_before_extraction():
    class StubPipeline(DiagramPipeline):
        def extract(self, images, *, title=None, kind="auto", **_kwargs):
            raise AssertionError("extraction must not run for an invalid format")

    client = TestClient(create_app(StubPipeline()))
    response = client.post(
        "/v1/diagrams/convert",
        data={"formats": "canvs"},
        files={"files": ("roadmap.png", b"test-upload", "image/png")},
    )
    assert response.status_code == 400
    assert "canvs" in response.json()["detail"]


def test_http_convert_rejects_oversized_single_file(monkeypatch):
    from img2diagram import api

    # 与 docs/API.md 的 413 条目对齐：单文件 20 MiB、合计 60 MiB
    assert (api.MAX_UPLOAD_FILE_BYTES, api.MAX_UPLOAD_TOTAL_BYTES) == (20 * 1024 * 1024, 60 * 1024 * 1024)
    monkeypatch.setattr(api, "MAX_UPLOAD_FILE_BYTES", 4)
    client = TestClient(create_app())
    response = client.post(
        "/v1/diagrams/convert",
        data={"formats": "mermaid"},
        files={"files": ("big.png", b"12345", "image/png")},
    )
    assert response.status_code == 413
    assert response.json()["detail"] == "File too large: big.png"


def test_http_convert_rejects_oversized_combined_upload(monkeypatch):
    from img2diagram import api

    monkeypatch.setattr(api, "MAX_UPLOAD_FILE_BYTES", 8)
    monkeypatch.setattr(api, "MAX_UPLOAD_TOTAL_BYTES", 6)
    client = TestClient(create_app())
    response = client.post(
        "/v1/diagrams/convert",
        data={"formats": "mermaid"},
        files=[
            ("files", ("a.png", b"1234", "image/png")),
            ("files", ("b.png", b"5678", "image/png")),
        ],
    )
    assert response.status_code == 413
    assert response.json()["detail"].startswith("Combined upload exceeds")


def test_http_convert_maps_upstream_failure_to_502():
    from img2diagram import ExtractionError

    class FailingPipeline(DiagramPipeline):
        def extract(self, images, *, title=None, kind="auto", **_kwargs):
            raise ExtractionError("upstream returned HTTP 500")

    client = TestClient(create_app(FailingPipeline()))
    response = client.post(
        "/v1/diagrams/convert",
        data={"formats": "mermaid"},
        files={"files": ("roadmap.png", b"test-upload", "image/png")},
    )
    assert response.status_code == 502


def test_http_render_reports_mermaid_truncation_warning():
    graph = {
        "schema_version": "1.0",
        "title": "trunc",
        "kind": "process",
        "nodes": [{"id": "a", "label": "A", "description": "长" * 300}],
        "edges": [],
    }
    client = TestClient(create_app())
    response = client.post("/v1/diagrams/render", json={"graph": graph, "formats": ["mermaid"]})
    assert response.status_code == 200
    # 文档承诺所有截断都进 warnings：HTTP 适配器不能把渲染告警丢掉
    assert any("截断" in item for item in response.json()["warnings"])


def test_http_convert_maps_saturated_upstream_to_503():
    from img2diagram import ExtractionBusy

    class BusyPipeline(DiagramPipeline):
        def extract(self, images, *, title=None, kind="auto", **_kwargs):
            raise ExtractionBusy("concurrency limit reached")

    client = TestClient(create_app(BusyPipeline()))
    response = client.post(
        "/v1/diagrams/convert",
        data={"formats": "mermaid"},
        files={"files": ("roadmap.png", b"test-upload", "image/png")},
    )
    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"
