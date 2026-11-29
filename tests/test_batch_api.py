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
