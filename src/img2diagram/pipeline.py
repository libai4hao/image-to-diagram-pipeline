"""Stable public Python API for embedding the diagram pipeline in other projects.

The module is intentionally the preferred integration surface. Callers should
avoid importing private CLI helpers or individual renderer implementation
modules unless they are developing a custom renderer.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .extract import ExtractTimeout, extract_graph
from .layout import LayoutOptions, layout
from .layout.measure import TextMeasurer
from .merge import merge_pair
from .registry import get_renderer, list_renderers
from .schema import validate_graph

SUPPORTED_KINDS = frozenset({"auto", "mindmap", "process", "graph", "matrix"})


class PipelineError(RuntimeError):
    """Base exception raised by the public pipeline API."""


class InputError(PipelineError):
    """Raised when input paths or options are invalid."""


class ExtractionError(PipelineError):
    """Raised when graph extraction fails."""


class ExtractionTimeout(ExtractionError):
    """Raised when the vision endpoint does not answer within the configured timeout."""


class RenderingError(PipelineError):
    """Raised when graph validation or rendering fails."""


@dataclass(frozen=True)
class PipelineConfig:
    """Runtime configuration; omitted model credentials are read from env vars."""

    base_url: str | None = None
    api_key: str | None = field(default=None, repr=False)
    model: str | None = None
    timeout: float = 300.0
    verify_tls: bool = True

    def __post_init__(self) -> None:
        if self.timeout <= 0:
            raise ValueError("timeout must be greater than zero")


@dataclass
class PipelineResult:
    """Output of a conversion or render operation."""

    graph: dict[str, Any]
    artifacts: dict[str, str] = field(default_factory=dict)
    output_paths: dict[str, str] = field(default_factory=dict)
    graph_path: str | None = None
    merged_image: str | None = None
    merge_offset: tuple[int, int] | None = None
    warnings: list[str] = field(default_factory=list)

    def to_dict(self, include_artifacts: bool = False) -> dict[str, Any]:
        result = asdict(self)
        if not include_artifacts:
            result.pop("artifacts", None)
        return result


def normalise_formats(formats: str | Iterable[str]) -> tuple[str, ...]:
    """Expand ``both`` and reject unknown formats before any expensive work."""
    values = (formats,) if isinstance(formats, str) else tuple(formats)
    if not values:
        raise InputError("At least one output format is required")
    expanded: list[str] = []
    for value in values:
        name = str(value).lower()
        expanded.extend(("canvas", "mermaid") if name == "both" else (name,))
    normalised = tuple(dict.fromkeys(expanded))
    available = set(list_renderers())
    invalid = sorted(set(normalised) - available)
    if invalid:
        raise InputError(f"Unsupported output format(s): {', '.join(invalid)}. Available: {', '.join(sorted(available))}")
    return normalised


def slugify(value: str) -> str:
    """Filesystem-safe basename shared by the API, CLI and batch runner."""
    slug = re.sub(r"[^\w\-]+", "-", value, flags=re.UNICODE).strip("-._").lower()
    return slug or "diagram"


# Backwards-compatible alias for internal callers that predate the rename.
_slug = slugify


def collect_warnings(graph: Mapping[str, Any]) -> list[str]:
    """Turn extraction uncertainties and layout compromises into user-visible warnings.

    Layout degradations (grid fallback, back edges, pinned coordinates, manual
    overlaps) are reported by the layout engine itself; this function only adds
    the non-layout warnings and merges them.
    """
    warnings: list[str] = []
    for item in graph.get("uncertain") or []:
        warnings.append(f"未确认内容：{item}")
    if graph.get("kind") in {"process", "graph"}:
        undirected = [edge for edge in graph.get("edges", []) if not edge.get("directed", True)]
        if undirected:
            warnings.append(f"{len(undirected)} 条无向边按无箭头连接渲染")
    try:
        warnings.extend(layout(dict(graph)).warnings)
    except Exception:  # noqa: BLE001, S110 - 告警收集不应因布局异常而中断渲染结果
        pass
    return warnings


def load_graph(path: str | Path) -> dict[str, Any]:
    """Load and validate a graph JSON file."""
    graph_path = Path(path)
    if not graph_path.is_file():
        raise InputError(f"Graph file does not exist: {graph_path}")
    try:
        graph = json.loads(graph_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InputError(f"Unable to read graph JSON '{graph_path}': {exc}") from exc
    try:
        return validate_graph(graph)
    except (ValueError, TypeError) as exc:
        raise RenderingError(str(exc)) from exc


def save_graph(graph: Mapping[str, Any], path: str | Path) -> Path:
    """Validate and write the canonical graph JSON document."""
    try:
        validated = validate_graph(dict(graph))
    except (ValueError, TypeError) as exc:
        raise RenderingError(str(exc)) from exc
    destination = Path(path)
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(
            json.dumps(validated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except OSError as exc:
        raise RenderingError(f"Unable to write graph JSON '{destination}': {exc}") from exc
    return destination


def render_graph(
    graph: Mapping[str, Any],
    formats: str | Iterable[str] = ("canvas", "mermaid"),
    *,
    layout_options: LayoutOptions | None = None,
    measurer: TextMeasurer | None = None,
) -> dict[str, str]:
    """Render a graph into in-memory artifacts without touching the filesystem.

    The layout is computed once per graph and shared by every renderer that
    declares ``wants_layout``; legacy single-argument renderers are unaffected.
    """
    selected = normalise_formats(formats)
    try:
        validated = validate_graph(dict(graph))
        specs = [get_renderer(artifact_format) for artifact_format in selected]
        plan = None
        if any(spec.wants_layout for spec in specs):
            plan = layout(validated, layout_options, measurer)
        result: dict[str, str] = {}
        for artifact_format, spec in zip(selected, specs):
            content = spec.render(validated, plan) if spec.wants_layout else spec.render(validated)
            if not isinstance(content, str):
                raise RenderingError(f"Renderer '{artifact_format}' must return str")
            result[artifact_format] = content
        return result
    except Exception as exc:
        if isinstance(exc, PipelineError):
            raise
        raise RenderingError(str(exc)) from exc


class DiagramPipeline:
    """Reusable pipeline façade for Python applications and existing workflows.

    Example::

        from img2diagram import DiagramPipeline, PipelineConfig

        pipeline = DiagramPipeline(PipelineConfig(model="vision-model"))
        result = pipeline.run(["diagram.png"], kind="auto", output_dir="build")
    """

    def __init__(self, config: PipelineConfig | None = None):
        self.config = config or PipelineConfig()

    def extract(
        self,
        images: Sequence[str | Path],
        *,
        title: str | None = None,
        kind: str = "auto",
    ) -> dict[str, Any]:
        paths = [Path(path) for path in images]
        if not paths:
            raise InputError("At least one input image is required")
        kind = kind.strip().lower()
        if kind not in SUPPORTED_KINDS:
            raise InputError(f"Unsupported diagram kind '{kind}'. Available: {', '.join(sorted(SUPPORTED_KINDS))}")
        missing = [str(path) for path in paths if not path.is_file()]
        if missing:
            raise InputError("Input image(s) do not exist: " + ", ".join(missing))
        try:
            graph = extract_graph(
                paths,
                title=title,
                kind=kind,
                base_url=self.config.base_url,
                api_key=self.config.api_key,
                model=self.config.model,
                timeout=self.config.timeout,
                verify_tls=self.config.verify_tls,
            )
            return validate_graph(graph)
        except ExtractTimeout as exc:
            raise ExtractionTimeout(str(exc)) from exc
        except Exception as exc:
            if isinstance(exc, PipelineError):
                raise
            raise ExtractionError(str(exc)) from exc

    def render(
        self,
        graph: Mapping[str, Any],
        *,
        formats: str | Iterable[str] = ("canvas", "mermaid"),
        output_dir: str | Path | None = None,
        basename: str | None = None,
        layout_options: LayoutOptions | None = None,
        measurer: TextMeasurer | None = None,
    ) -> PipelineResult:
        artifacts = render_graph(graph, formats, layout_options=layout_options, measurer=measurer)
        paths: dict[str, str] = {}
        if output_dir is not None:
            destination = Path(output_dir)
            try:
                destination.mkdir(parents=True, exist_ok=True)
                name = _slug(basename or str(graph.get("title", "diagram")))
                for artifact_format, content in artifacts.items():
                    extension = get_renderer(artifact_format).extension
                    path = destination / f"{name}{extension}"
                    path.write_text(content, encoding="utf-8")
                    paths[artifact_format] = str(path.resolve())
            except OSError as exc:
                raise RenderingError(f"Unable to write rendered artifacts to '{destination}': {exc}") from exc
        return PipelineResult(
            graph=dict(graph),
            artifacts=artifacts,
            output_paths=paths,
            warnings=collect_warnings(graph),
        )

    def run(
        self,
        images: Sequence[str | Path],
        *,
        title: str | None = None,
        kind: str = "auto",
        formats: str | Iterable[str] = ("canvas", "mermaid"),
        output_dir: str | Path | None = None,
        basename: str | None = None,
        merge: Mapping[str, Any] | None = None,
    ) -> PipelineResult:
        """Extract and render one diagram; optionally stitch exactly two images.

        `merge` accepts the arguments of :func:`merge_pair` except image paths
        and output path, for example ``{"offset": (40, 120)}``.
        """
        # Validate the cheap, synchronous options before any paid model call.
        selected_formats = normalise_formats(formats)
        paths = [Path(path) for path in images]
        if not paths:
            raise InputError("At least one input image is required")
        output_root = Path(output_dir) if output_dir is not None else None
        merged_image: str | None = None
        merge_offset: tuple[int, int] | None = None
        if merge is not None:
            if len(paths) != 2:
                raise InputError("Screenshot merge currently requires exactly two images")
            if output_root is None:
                raise InputError("output_dir is required when merge options are provided")
            merged_path = output_root / "_work" / "merged-input.png"
            options = dict(merge)
            try:
                merge_offset = merge_pair(paths[0], paths[1], merged_path, **options)
            except Exception as exc:
                raise InputError(f"Unable to merge input screenshots: {exc}") from exc
            paths = [merged_path]
            merged_image = str(merged_path.resolve())

        graph = self.extract(paths, title=title, kind=kind)
        result = self.render(graph, formats=selected_formats, output_dir=output_root, basename=basename)
        result.merged_image = merged_image
        result.merge_offset = merge_offset
        if output_root is not None:
            graph_path = save_graph(graph, output_root / "graph.json")
            result.graph_path = str(graph_path.resolve())
        return result


def convert_images(
    images: Sequence[str | Path],
    *,
    config: PipelineConfig | None = None,
    **kwargs: Any,
) -> PipelineResult:
    """Convenience function for one-off integrations."""
    return DiagramPipeline(config).run(images, **kwargs)


def render_file(
    graph_path: str | Path,
    *,
    formats: str | Iterable[str] = ("canvas", "mermaid"),
    output_dir: str | Path | None = None,
    layout_options: LayoutOptions | None = None,
) -> PipelineResult:
    """Load a graph JSON file and render it through the public API."""
    selected = normalise_formats(formats)
    graph = load_graph(graph_path)
    return DiagramPipeline().render(
        graph, formats=selected, output_dir=output_dir, layout_options=layout_options
    )
