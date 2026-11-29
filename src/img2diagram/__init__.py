"""Public package API for Image-to-Diagram Pipeline."""

from .pipeline import (
    DiagramPipeline,
    ExtractionError,
    InputError,
    PipelineConfig,
    PipelineError,
    PipelineResult,
    RenderingError,
    convert_images,
    load_graph,
    render_file,
    render_graph,
    save_graph,
)
from .registry import (
    RendererRegistrationError,
    list_renderers,
    register_renderer,
    unregister_renderer,
)
from .schema import GraphValidationError, validate_graph

__version__ = "0.3.1"

__all__ = [
    "DiagramPipeline",
    "ExtractionError",
    "GraphValidationError",
    "InputError",
    "PipelineConfig",
    "PipelineError",
    "PipelineResult",
    "RendererRegistrationError",
    "RenderingError",
    "convert_images",
    "list_renderers",
    "load_graph",
    "register_renderer",
    "render_file",
    "render_graph",
    "save_graph",
    "unregister_renderer",
    "validate_graph",
]
