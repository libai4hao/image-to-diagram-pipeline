"""Embed img2diagram directly in another Python project's existing workflow."""

from pathlib import Path

from img2diagram import DiagramPipeline, PipelineConfig, load_graph, render_graph

PROJECT_ROOT = Path(__file__).resolve().parents[1]

# Existing workflow stage: collect/export source screenshots.
source_images = [PROJECT_ROOT / "samples/linux-roadmap/outputs/Linux应用开发学习路线-合并图.png"]

# Preferred stable integration: instantiate once and reuse between jobs.
pipeline = DiagramPipeline(
    PipelineConfig(
        # Read model credentials from OPENAI_BASE_URL / OPENAI_API_KEY / OPENAI_MODEL
        timeout=240,
        verify_tls=True,
    )
)

# Uncomment when you want to extract a NEW graph from images (requires a vision model):
# result = pipeline.run(
#     source_images,
#     title="Linux 应用开发学习路线",
#     kind="mindmap",
#     formats=("canvas", "mermaid"),
#     output_dir=PROJECT_ROOT / "build" / "linux-roadmap",
# )
# print(result.to_dict())

# Recommended for an existing pipeline that already stores graph.json:
graph = load_graph(PROJECT_ROOT / "samples/spring-mvc/graph.json")
artifacts = render_graph(graph, formats=("canvas", "mermaid"))
for name, content in artifacts.items():
    destination = PROJECT_ROOT / "build" / f"spring-mvc.{ 'canvas' if name == 'canvas' else 'md' }"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(content, encoding="utf-8")
