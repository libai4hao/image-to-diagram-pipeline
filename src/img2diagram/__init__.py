"""Public package API for Image-to-Diagram Pipeline."""

from .layout import Box, DiagramLayout, EdgePlan, LayoutOptions, layout
from .pipeline import (
    DiagramPipeline,
    ExtractionBusy,
    ExtractionError,
    ExtractionTimeout,
    InputError,
    PipelineConfig,
    PipelineError,
    PipelineResult,
    RenderingError,
    convert_images,
    load_graph,
    normalise_formats,
    render_file,
    render_graph,
    save_graph,
    slugify,
)
from .registry import (
    RendererRegistrationError,
    list_renderers,
    register_renderer,
    unregister_renderer,
)
from .schema import GraphValidationError, validate_graph

__version__ = "0.5.0"

__all__ = [
    "Box",
    "DiagramLayout",
    "DiagramPipeline",
    "EdgePlan",
    "ExtractionBusy",
    "ExtractionError",
    "ExtractionTimeout",
    "GraphValidationError",
    "InputError",
    "LayoutOptions",
    "PipelineConfig",
    "PipelineError",
    "PipelineResult",
    "RendererRegistrationError",
    "RenderingError",
    "convert_images",
    "layout",
    "list_renderers",
    "load_graph",
    "normalise_formats",
    "register_renderer",
    "render_file",
    "render_graph",
    "save_graph",
    "slugify",
    "unregister_renderer",
    "validate_graph",
]
