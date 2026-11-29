import json
from pathlib import Path

from fastapi.testclient import TestClient

from img2diagram.api import create_app
from img2diagram.batch import run_manifest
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
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    result = run_manifest(manifest_path)
    assert (result["total"], result["succeeded"], result["failed"]) == (2, 2, 0)
    assert (tmp_path / "mvc" / "spring-mvc执行流程.canvas").exists()
    assert (tmp_path / "swot" / "扁平化管理swot分析.canvas").exists()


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
        def extract(self, images, *, title=None, kind="auto"):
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
        def extract(self, images, *, title=None, kind="auto"):
            raise AssertionError("extraction must not run for an invalid format")

    client = TestClient(create_app(StubPipeline()))
    response = client.post(
        "/v1/diagrams/convert",
        data={"formats": "canvs"},
        files={"files": ("roadmap.png", b"test-upload", "image/png")},
    )
    assert response.status_code == 400
    assert "canvs" in response.json()["detail"]


def test_http_convert_maps_upstream_failure_to_502():
    from img2diagram import ExtractionError

    class FailingPipeline(DiagramPipeline):
        def extract(self, images, *, title=None, kind="auto"):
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
        def extract(self, images, *, title=None, kind="auto"):
            raise ExtractionBusy("concurrency limit reached")

    client = TestClient(create_app(BusyPipeline()))
    response = client.post(
        "/v1/diagrams/convert",
        data={"formats": "mermaid"},
        files={"files": ("roadmap.png", b"test-upload", "image/png")},
    )
    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"
