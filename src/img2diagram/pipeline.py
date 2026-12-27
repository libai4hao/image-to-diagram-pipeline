"""Stable public Python API for embedding the diagram pipeline in other projects.

The module is intentionally the preferred integration surface. Callers should
avoid importing private CLI helpers or individual renderer implementation
modules unless they are developing a custom renderer.
"""

from __future__ import annotations

import copy
import hashlib
import inspect
import json
import logging
import math
import os
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from .extract import (
    DEFAULT_OPENAI_BASE_URL,
    MAX_IMAGES,
    MAX_TOTAL_PIXELS,
    ExtractBusy,
    ExtractError,
    ExtractTimeout,
    UpstreamLimiter,
    _preflight_image,
    extract_graph,
    extraction_fingerprint,
)
from .fsutil import write_text_atomic
from .layout import DiagramLayout, LayoutOptions, layout
from .layout.measure import TextMeasurer
from .merge import merge_pair
from .model import Graph
from .registry import DEFAULT_REGISTRY, RendererRegistry
from .schema import DIRECTIONS, MATRIX_TYPES, GraphValidationError, is_directed, validate_graph

# merge_pair 自身的关键字选项，从签名推导：新增选项时校验不会漂移。
_MERGE_PAIR_OPTIONS = frozenset(inspect.signature(merge_pair).parameters) - {
    "image_a",
    "image_b",
    "output",
}

SUPPORTED_KINDS = frozenset({"auto", "mindmap", "process", "graph", "matrix"})

logger = logging.getLogger(__name__)


class PipelineError(RuntimeError):
    """Base exception raised by the public pipeline API."""


class InputError(PipelineError):
    """Raised when input paths or options are invalid."""


class ExtractionError(PipelineError):
    """Raised when graph extraction fails.

    ``retryable`` says whether another attempt can plausibly succeed (upstream
    429/5xx, network, timeout) or would only spend money again (401/403/404,
    kind mismatch). ``status_code`` is the upstream HTTP status when known, so
    adapters can surface it without parsing the message.
    """

    def __init__(self, message: str = "", *, status_code: int | None = None, retryable: bool = False) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


class ExtractionTimeout(ExtractionError):
    """Raised when the vision endpoint does not answer within the configured timeout."""

    def __init__(self, message: str = "", *, status_code: int | None = None) -> None:
        super().__init__(message, status_code=status_code, retryable=True)


class ExtractionBusy(ExtractionError):
    """Raised when the per-process upstream concurrency limit is saturated."""

    def __init__(self, message: str = "", *, status_code: int | None = None) -> None:
        super().__init__(message, status_code=status_code, retryable=True)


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
        # ``nan <= 0`` is False, so a bare comparison would let NaN straight
        # through to the HTTP layer, where it fails far away from the caller.
        if not math.isfinite(self.timeout) or self.timeout <= 0:
            raise ValueError("timeout must be a positive finite number")

    @classmethod
    def from_sources(
        cls,
        *,
        overrides: Mapping[str, Any] | None = None,
        cli: Mapping[str, Any] | None = None,
        env: Mapping[str, str] | None = None,
        file: Mapping[str, Any] | None = None,
    ) -> tuple[PipelineConfig, dict[str, str]]:
        """Build a config from the documented precedence chain.

        Returns the config plus a per-field provenance map for ``--show-config``.
        """
        from .config import resolve

        values, provenance = resolve(overrides=overrides, cli=cli, env=env, file=file)
        return cls(**values), provenance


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


def normalise_formats(formats: str | Iterable[str], registry: RendererRegistry | None = None) -> tuple[str, ...]:
    """Expand ``both``/comma-joined lists and reject unknown formats early.

    A comma-joined string is accepted because the CLI documents
    ``--format canvas,mermaid`` and the HTTP adapter already splits on commas;
    keeping the split here means every entry point behaves the same.
    """
    values = (formats,) if isinstance(formats, str) else tuple(formats)
    expanded: list[str] = []
    for value in values:
        for name in str(value).split(","):
            name = name.strip().lower()
            if not name:
                continue
            expanded.extend(("canvas", "mermaid") if name == "both" else (name,))
    if not expanded:
        raise InputError("At least one output format is required")
    normalised = tuple(dict.fromkeys(expanded))
    available = set((registry or DEFAULT_REGISTRY).list())
    invalid = sorted(set(normalised) - available)
    if invalid:
        raise InputError(
            f"Unsupported output format(s): {', '.join(invalid)}. Available: {', '.join(sorted(available))}"
        )
    return normalised


#: Windows still resolves these stems as devices, even with an extension
#: ("con.canvas" is a device name), so a title has to change before writing.
_WINDOWS_RESERVED_NAMES = frozenset(
    {"con", "prn", "aux", "nul"} | {f"com{index}" for index in range(1, 10)} | {f"lpt{index}" for index in range(1, 10)}
)


#: Longest basename stem before a short content hash is appended. 60 chars keeps
#: even a CJK title under the 255-byte filename limit once the extension lands.
_MAX_SLUG_LENGTH = 60


def slugify(value: str) -> str:
    """Filesystem-safe basename shared by the API, CLI and batch runner."""
    slug = re.sub(r"[^\w\-]+", "-", value, flags=re.UNICODE).strip("-._").lower()
    slug = slug or "diagram"
    if len(slug) > _MAX_SLUG_LENGTH:
        # A model-written heading can be arbitrarily long; truncating blindly
        # would turn two different titles into the same silent overwrite, so the
        # tail carries a hash of the original value.
        digest = hashlib.sha1(slug.encode("utf-8")).hexdigest()[:6]
        slug = f"{slug[:_MAX_SLUG_LENGTH].rstrip('-._') or 'diagram'}-{digest}"
    if slug in _WINDOWS_RESERVED_NAMES:
        slug = f"{slug}-diagram"
    return slug


# Backwards-compatible alias for internal callers that predate the rename.
_slug = slugify

#: Stitched screenshots live in ``<output_dir>/_work``; keep the newest few so a
#: long-lived output directory does not collect one full-size PNG per run.
_WORK_DIR = "_work"
_KEEP_MERGED_INPUTS = 5


def _merged_work_path(output_root: Path, images: Sequence[Path], options: Mapping[str, Any]) -> Path:
    """Stable path per (input stat, merge options) so reruns overwrite, not pile up."""
    digest = hashlib.sha256()
    for path in images:
        stat = path.stat()
        digest.update(f"{path.name}\0{stat.st_size}\0{stat.st_mtime_ns}\0".encode())
    digest.update(repr(sorted((str(key), repr(value)) for key, value in options.items())).encode())
    return output_root / _WORK_DIR / f"merged-{digest.hexdigest()[:16]}.png"


def _prune_merged_inputs(work_dir: Path, keep: int, current: Path) -> None:
    """Drop old merge inputs, never the one this run is about to read."""
    try:
        candidates = sorted(work_dir.glob("merged-*.png"), key=lambda path: path.stat().st_mtime, reverse=True)
    except OSError:
        return
    for path in candidates[keep:]:
        if path == current:
            continue
        try:
            path.unlink()
        except OSError:
            continue


def collect_warnings(
    graph: Mapping[str, Any], *, plan: DiagramLayout | None = None, with_layout: bool = True
) -> list[str]:
    """Turn extraction uncertainties and layout compromises into user-visible warnings.

    Layout degradations (grid fallback, back edges, pinned coordinates, manual
    overlaps) are reported by the layout engine itself; this function only adds
    the non-layout warnings and merges them. Pass the ``plan`` already computed
    for rendering so the geometry is not planned a second time.
    """
    warnings: list[str] = []
    for item in graph.get("uncertain") or []:
        warnings.append(f"未确认内容：{item}")
    if graph.get("kind") in {"process", "graph"}:
        undirected = [edge for edge in graph.get("edges", []) if not is_directed(edge)]
        if undirected:
            warnings.append(f"{len(undirected)} 条无向边按无箭头连接渲染")
    if plan is not None:
        warnings.extend(plan.warnings)
        return warnings
    if not with_layout:
        return warnings
    try:
        warnings.extend(layout(dict(graph)).warnings)
    except Exception:
        logger.debug("layout failed while collecting warnings", exc_info=True)
    return warnings


def reconcile(
    graph: Graph | Mapping[str, Any],
    *,
    title: str | None = None,
    kind: str = "auto",
    direction: str | None = None,
    matrix_type: str | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Align an extracted graph with the request before validation.

    Hard constraints (``kind``, ``matrix_type``) raise on mismatch; soft
    constraints (``title``, ``direction``, sibling ``order``) are overwritten or
    filled in and reported, never silently. No paid retry is triggered here.

    This runs on the model's raw output, so it deliberately skips validation and
    returns a plain dict — :class:`Extraction` validates the adjusted document
    once, when it is wrapped into a :class:`Graph`. The input is never mutated:
    a copy is returned, so callers can keep sharing a graph (the cache does).
    """
    warnings: list[str] = []
    graph = graph.to_dict() if isinstance(graph, Graph) else copy.deepcopy(dict(graph))
    if kind != "auto" and graph.get("kind") != kind:
        raise RenderingError(f"Vision model returned kind {graph.get('kind')!r}, but {kind!r} was requested.")
    if matrix_type and graph.get("matrix_type") != matrix_type:
        raise RenderingError(
            f"Vision model returned matrix_type {graph.get('matrix_type')!r}, but {matrix_type!r} was requested."
        )
    if title:
        graph["title"] = title
        warnings.append("标题已按请求覆盖")
    if direction and graph.get("kind") in {"process", "graph"}:
        previous = graph.get("direction")
        graph["direction"] = direction
        if previous is not None and previous != direction:
            warnings.append(f"方向已按请求覆盖：{previous} → {direction}")
    if graph.get("kind") == "mindmap":
        siblings: dict[Any, list[dict[str, Any]]] = {}
        for node in graph.get("nodes", []):
            siblings.setdefault(node.get("parent"), []).append(node)
        for group in siblings.values():
            seen: set[int] = set()
            for index, node in enumerate(group):
                order = node.get("order")
                if order is None:
                    # 同级已有显式序号时接在最大序号之后：显式序号常是 5、10 这类稀疏值，
                    # 直接拿下标补会把分支静默挪到最前面。同级尚无显式序号时，下标本身就是输入顺序。
                    order = max(seen) + 1 if seen else index
                    node["order"] = order
                    if seen:
                        warnings.append(f"节点 {node.get('id')} 缺少 order，已接在本级最大序号之后（{order}）")
                if order in seen:
                    warnings.append(f"节点 {node.get('id')} 的 order 重复，已按输入顺序理解")
                else:
                    seen.add(order)
    return graph, warnings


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


def save_graph(graph: Graph | Mapping[str, Any], path: str | Path) -> Path:
    """Validate and write the canonical graph JSON document."""
    try:
        validated = Graph.coerce(graph).to_dict()
    except (ValueError, TypeError) as exc:
        raise RenderingError(str(exc)) from exc
    destination = Path(path)
    try:
        write_text_atomic(destination, json.dumps(validated, ensure_ascii=False, indent=2) + "\n")
    except OSError as exc:
        raise RenderingError(f"Unable to write graph JSON '{destination}': {exc}") from exc
    return destination


def render_graph(
    graph: Graph | Mapping[str, Any],
    formats: str | Iterable[str] = ("canvas", "mermaid"),
    *,
    layout_options: LayoutOptions | Mapping[str, Any] | None = None,
    measurer: TextMeasurer | None = None,
    warnings: list[str] | None = None,
    registry: RendererRegistry | None = None,
    plan: DiagramLayout | None = None,
) -> dict[str, str]:
    """Render a graph into in-memory artifacts without touching the filesystem.

    ``graph`` may be a :class:`Graph` (already validated) or the raw JSON dict;
    the dict form is validated here, exactly once.

    The layout is computed once per graph and shared by every renderer that
    declares ``wants_layout``; legacy single-argument renderers are unaffected.
    Pass ``plan`` to reuse a layout the caller already computed for this graph
    (a plan built for a different graph is rejected instead of silently
    misplacing cards). Renderer-side degradations (e.g. Mermaid description
    truncation) are appended to ``warnings`` when the caller supplies a list.
    """
    selected = normalise_formats(formats, registry)
    registry = registry or DEFAULT_REGISTRY
    try:
        validated = Graph.coerce(graph)
        specs = [registry.get(artifact_format) for artifact_format in selected]
        needs_layout = any(spec.wants_layout for spec in specs)
        if needs_layout:
            if plan is None:
                plan = layout(validated, layout_options, measurer)
            else:
                _check_plan_matches(plan, validated)
        result: dict[str, str] = {}
        for artifact_format, spec in zip(selected, specs, strict=True):
            if spec.wants_layout:
                content = spec.render(validated, plan)
            elif spec.accepts_warnings:
                content = spec.render(validated, warnings=warnings)
            else:
                content = spec.render(validated)
            if not isinstance(content, str):
                raise RenderingError(f"Renderer '{artifact_format}' must return str")
            result[artifact_format] = content
        return result
    except Exception as exc:
        if isinstance(exc, PipelineError):
            raise
        raise RenderingError(str(exc)) from exc


def _check_plan_matches(plan: DiagramLayout, graph: Mapping[str, Any]) -> None:
    """Reject a caller-supplied layout that was planned for another graph.

    A mindmap branch layout only boxes the root and its first-level branches, so
    the check is "every planned box belongs to this graph" rather than equality;
    the root must additionally be present, which pins the plan to this document.
    """
    if graph.get("kind") == "matrix":
        expected = {quadrant["id"] for quadrant in graph.get("quadrants", [])}
    else:
        expected = {node["id"] for node in graph.get("nodes", [])}
    if plan.kind != graph.get("kind") or not set(plan.boxes) <= expected:
        raise RenderingError("The supplied layout does not belong to this graph; recompute it with layout()")
    if graph.get("kind") == "mindmap" and graph.get("root") not in plan.boxes:
        raise RenderingError("The supplied layout does not belong to this graph; recompute it with layout()")


@dataclass(frozen=True)
class ExtractRequest:
    """One extraction: the images plus every intent the caller pinned down.

    ``images``/``title``/``kind``/``direction``/``matrix_type``/
    ``include_coordinates`` are the cache-key material, so adding a semantic
    field here means a new key. ``force_refresh`` and ``slot_wait`` are control
    fields and stay out of the key.
    """

    images: tuple[Path, ...]
    title: str | None = None
    kind: str = "auto"
    direction: str | None = None
    matrix_type: str | None = None
    include_coordinates: bool = False
    force_refresh: bool = False
    slot_wait: float | None = None


@dataclass
class Extraction:
    """Outcome of one extraction, whether paid now or served from the cache.

    ``graph`` is always a validated :class:`Graph`: a custom extractor may hand
    in the raw dict, but it is validated (once) here, so nothing downstream has
    to check the document again.
    """

    graph: Graph
    warnings: list[str] = field(default_factory=list)
    cached: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.graph, Graph):
            try:
                object.__setattr__(self, "graph", Graph.from_dict(self.graph))
            except GraphValidationError as exc:
                raise ExtractionError(str(exc)) from exc


@runtime_checkable
class Extractor(Protocol):
    """The seam between request handling and the paid vision call.

    Implement it to swap providers, inject a fixture in a test, or attach a
    different caching policy. A successful result must already satisfy the
    request (reconciled and validated): everything downstream treats it as
    renderable without a second opinion.
    """

    def extract(self, request: ExtractRequest) -> Extraction: ...


def _validate_request(request: ExtractRequest) -> str:
    """Cheap, provider-agnostic pre-flight shared by ``run``, ``extract`` and ``VisionExtractor``.

    Returns the normalised kind. Everything here must fail before a paid call,
    and with ``InputError`` so HTTP can answer 400 rather than 500. Image
    decodability is deliberately *not* checked here: a custom extractor may
    accept inputs the vision provider cannot (tests inject fixtures with
    placeholder bytes), so those limits live in :func:`_validate_image_budget`.
    """
    if not request.images:
        raise InputError("At least one input image is required")
    kind = request.kind.strip().lower()
    if kind not in SUPPORTED_KINDS:
        raise InputError(f"Unsupported diagram kind '{kind}'. Available: {', '.join(sorted(SUPPORTED_KINDS))}")
    if request.direction is not None and request.direction not in DIRECTIONS:
        raise InputError(f"direction must be one of: {', '.join(sorted(DIRECTIONS))}")
    if request.matrix_type is not None and request.matrix_type not in MATRIX_TYPES:
        raise InputError(f"matrix_type must be one of: {', '.join(sorted(MATRIX_TYPES))}")
    if not isinstance(request.include_coordinates, bool):
        raise InputError("include_coordinates must be a boolean")
    missing = [str(path) for path in request.images if not path.is_file()]
    if missing:
        raise InputError("Input image(s) do not exist: " + ", ".join(missing))
    return kind


def _validate_image_budget(images: Sequence[Path]) -> None:
    """Limits of the vision provider: image count, per-file size, pixel budget.

    Raises :class:`InputError` — bad input (HTTP 400), not an upstream failure
    (HTTP 502) — and always before the paid call. Both extractors that talk to
    the provider run this: without it the same oversized request failed with
    ``InputError`` when a cache was configured (``CachingExtractor.key_for``) but
    with ``ExtractionError`` when it was not.
    """
    if len(images) > MAX_IMAGES:
        raise InputError(f"At most {MAX_IMAGES} images per request are supported")
    try:
        total_pixels = sum(_preflight_image(path) for path in images)
    except (OSError, ValueError) as exc:
        raise InputError(str(exc)) from exc
    if total_pixels > MAX_TOTAL_PIXELS:
        raise InputError(f"Combined input exceeds the {MAX_TOTAL_PIXELS} pixel budget")


class VisionExtractor:
    """Default extractor: one call to an OpenAI-compatible multimodal endpoint."""

    def __init__(self, config: PipelineConfig | None = None, limiter: UpstreamLimiter | None = None) -> None:
        self.config = config or PipelineConfig()
        # Built here rather than at import time, so limits are read when the
        # process is actually configured and two pipelines can differ.
        self.limiter = limiter if limiter is not None else UpstreamLimiter.from_env()

    def extract(self, request: ExtractRequest) -> Extraction:
        paths = list(request.images)
        kind = _validate_request(request)
        _validate_image_budget(paths)
        try:
            graph = extract_graph(
                paths,
                title=request.title,
                kind=kind,
                base_url=self.config.base_url,
                api_key=self.config.api_key,
                model=self.config.model,
                timeout=self.config.timeout,
                verify_tls=self.config.verify_tls,
                limiter=self.limiter,
                wait=request.slot_wait,
                include_coordinates=request.include_coordinates,
            )
        except ExtractTimeout as exc:
            raise ExtractionTimeout(str(exc), status_code=exc.status) from exc
        except ExtractBusy as exc:
            raise ExtractionBusy(str(exc)) from exc
        except ExtractError as exc:
            raise ExtractionError(str(exc), status_code=exc.status, retryable=exc.retryable) from exc
        except ValueError as exc:
            # Image decoding/budget failures are caller input errors (HTTP 400),
            # not upstream vision failures.
            raise InputError(str(exc)) from exc
        except Exception as exc:
            if isinstance(exc, PipelineError):
                raise
            raise ExtractionError(str(exc)) from exc
        graph, warnings = reconcile(
            graph,
            title=request.title,
            kind=kind,
            direction=request.direction,
            matrix_type=request.matrix_type,
        )
        # Extraction validates the reconciled document exactly once.
        return Extraction(graph, warnings)


class CachingExtractor:
    """Cache + single-flight decorator around any :class:`Extractor`.

    The key covers the image bytes, the request intent, the effective
    endpoint/model and the extraction fingerprint, so editing a prompt or an
    image limit misses instead of serving a graph produced under the old one.
    Entries are re-validated on the way out: a corrupt file counts as a miss
    instead of failing every run until the TTL expires.
    """

    def __init__(
        self,
        inner: Extractor,
        cache: Any,
        *,
        config: PipelineConfig | None = None,
        fingerprint: Callable[[], str] | None = None,
        singleflight: Any = None,
    ) -> None:
        from .cache import SingleFlight

        self.inner = inner
        self.cache = cache
        self.config = config or PipelineConfig()
        self._fingerprint = fingerprint or extraction_fingerprint
        self._flights = singleflight or SingleFlight()

    def key_for(self, request: ExtractRequest) -> str:
        """Compute the content key, enforcing the cheap image budgets on the way."""
        from .cache import cache_key

        paths = request.images
        _validate_image_budget(paths)
        try:
            image_bytes = [path.read_bytes() for path in paths]
        except OSError as exc:
            raise InputError(str(exc)) from exc
        base_url = (self.config.base_url or os.getenv("OPENAI_BASE_URL") or DEFAULT_OPENAI_BASE_URL).rstrip("/")
        model = self.config.model or os.getenv("OPENAI_MODEL")
        return cache_key(
            image_bytes,
            kind=request.kind.strip().lower(),
            title=request.title,
            model=model,
            direction=request.direction,
            matrix_type=request.matrix_type,
            include_coordinates=request.include_coordinates,
            base_url=base_url,
            prompt_hash=self._fingerprint(),
        )

    def extract(self, request: ExtractRequest) -> Extraction:
        key = self.key_for(request)
        if not request.force_refresh:
            hit = self._read(key, request)
            if hit is not None:
                return hit
            # A burst of identical requests must pay for one extraction only —
            # including when that extraction fails, which is shared through the
            # flight entry instead of each waiter retrying upstream.
            with self._flights.key(key) as flight:
                hit = self._read(key, request)
                if hit is not None:
                    return hit
                if flight.error is not None:
                    raise flight.error
                try:
                    return self._store(key, self.inner.extract(request))
                except Exception as exc:
                    flight.error = exc
                    raise
        # force_refresh still refreshes the stored entry.
        return self._store(key, self.inner.extract(request))

    def _store(self, key: str, result: Extraction) -> Extraction:
        try:
            self.cache.put(key, result.graph.to_dict())
        except OSError as exc:
            # Cache writes are best-effort just like reads: a full or read-only
            # cache directory must not discard a paid extraction or poison
            # flight.error for concurrent waiters.
            logger.warning("unable to write cache entry %s…: %s", key[:12], exc)
            return Extraction(
                result.graph,
                [*result.warnings, f"缓存写入失败，结果未入缓存：{exc}"],
                result.cached,
            )
        return result

    def _read(self, key: str, request: ExtractRequest) -> Extraction | None:
        graph = self.cache.get(key)
        if graph is None:
            return None
        try:
            # Aligning with this request parses the document once; a corrupt
            # entry raises here and counts as a miss instead of failing forever.
            restored, warnings = reconcile(
                graph,
                title=request.title,
                kind=request.kind.strip().lower(),
                direction=request.direction,
                matrix_type=request.matrix_type,
            )
            return Extraction(restored, warnings, cached=True)
        except (ExtractionError, PipelineError, ValueError, TypeError):
            logger.warning("ignoring invalid cache entry %s…", key[:12])
            return None


def _layout_options(value: LayoutOptions | Mapping[str, Any] | None) -> LayoutOptions | None:
    """Accept the Python object or its JSON form; reject the latter early."""
    if value is None or isinstance(value, LayoutOptions):
        return value
    try:
        return LayoutOptions.from_dict(value)
    except (TypeError, ValueError) as exc:
        raise InputError(f"Invalid layout options: {exc}") from exc


class DiagramPipeline:
    """Reusable pipeline façade for Python applications and existing workflows.

    Example::

        from img2diagram import DiagramPipeline, PipelineConfig

        pipeline = DiagramPipeline(PipelineConfig(model="vision-model"))
        result = pipeline.run(["diagram.png"], kind="auto", output_dir="build")

    The paid call sits behind :class:`Extractor`: pass ``extractor=`` to swap the
    provider or inject a fixture, and ``cache=`` to wrap it with
    :class:`CachingExtractor`.
    """

    def __init__(
        self,
        config: PipelineConfig | None = None,
        registry: RendererRegistry | None = None,
        cache: Any = None,
        extractor: Extractor | None = None,
    ):
        self.config = config or PipelineConfig()
        self.registry = registry or DEFAULT_REGISTRY
        self.cache = cache
        self.extractor: Extractor = extractor or VisionExtractor(self.config)
        self._caching: CachingExtractor | None = (
            CachingExtractor(self.extractor, cache, config=self.config) if cache is not None else None
        )

    def _extract_request(self, request: ExtractRequest, *, use_cache: bool) -> Extraction:
        """The single extraction entrance shared by run(), extract() and HTTP/batch.

        ``use_cache=False`` always goes straight to the wrapped extractor;
        ``use_cache=True`` routes through the cache/single-flight decorator when
        the pipeline was built with ``cache=`` (a request's ``force_refresh``
        still skips the read and refreshes the stored entry).
        """
        _validate_request(request)
        extractor = self._caching if use_cache and self._caching is not None else self.extractor
        return extractor.extract(request)

    def extract(
        self,
        images: Sequence[str | Path],
        *,
        title: str | None = None,
        kind: str = "auto",
        direction: str | None = None,
        matrix_type: str | None = None,
        include_coordinates: bool = False,
        force_refresh: bool = False,
        warnings: list[str] | None = None,
        slot_wait: float | None = None,
        use_cache: bool = False,
    ) -> Graph:
        """One-shot extraction that bypasses the cache unless ``use_cache=True``.

        Returns a validated :class:`Graph`; it still behaves like the JSON
        mapping (``graph["title"]``, ``dict(graph)``) and ``graph.to_dict()``
        gives a plain document to serialise.

        ``slot_wait=0`` fails fast with :class:`ExtractionBusy` instead of
        queueing for an upstream slot — what the HTTP adapter uses.
        ``use_cache=True`` routes through the cache/single-flight wrapper when
        the pipeline was built with ``cache=`` (the HTTP adapter opts in when
        the cache is enabled); the default keeps the documented bypass.
        ``include_coordinates`` opts the vision prompt into emitting estimated
        pixel coordinates (default off).
        """
        request = ExtractRequest(
            tuple(Path(path) for path in images),
            title=title,
            kind=kind,
            direction=direction,
            matrix_type=matrix_type,
            include_coordinates=include_coordinates,
            force_refresh=force_refresh,
            slot_wait=slot_wait,
        )
        extraction = self._extract_request(request, use_cache=use_cache)
        if warnings is not None:
            warnings.extend(extraction.warnings)
        return extraction.graph

    def render(
        self,
        graph: Graph | Mapping[str, Any],
        *,
        formats: str | Iterable[str] = ("canvas", "mermaid"),
        output_dir: str | Path | None = None,
        basename: str | None = None,
        layout_options: LayoutOptions | Mapping[str, Any] | None = None,
        measurer: TextMeasurer | None = None,
    ) -> PipelineResult:
        selected = normalise_formats(formats, self.registry)
        layout_options = _layout_options(layout_options)
        render_warnings: list[str] = []
        plan: DiagramLayout | None = None
        try:
            # Validate and parse once: a Graph is already trusted, so nothing
            # downstream validates again. Both the plan and the renderers below
            # consume this single parsed instance.
            graph = Graph.coerce(graph)
            # Plan the geometry once and hand the same plan to the renderers and
            # to collect_warnings(); re-planning here used to double the cost of
            # every render and throw one of the two results away.
            if any(self.registry.get(name).wants_layout for name in selected):
                plan = layout(graph, layout_options, measurer)
            artifacts = render_graph(
                graph,
                selected,
                layout_options=layout_options,
                measurer=measurer,
                warnings=render_warnings,
                registry=self.registry,
                plan=plan,
            )
        except PipelineError:
            raise
        except Exception as exc:
            raise RenderingError(str(exc)) from exc
        paths: dict[str, str] = {}
        if output_dir is not None:
            destination = Path(output_dir)
            try:
                name = _slug(basename or graph.title)
                for artifact_format, content in artifacts.items():
                    extension = self.registry.get(artifact_format).extension
                    path = destination / f"{name}{extension}"
                    if path.exists():
                        # Two titles can sanitise to one slug (or a rerun can hit
                        # yesterday's export); losing the old file silently is the
                        # one outcome a "writes artifacts" call must not hide.
                        render_warnings.append(f"产物已覆盖：{path.name}")
                    path = write_text_atomic(path, content)
                    paths[artifact_format] = str(path.resolve())
            except OSError as exc:
                raise RenderingError(f"Unable to write rendered artifacts to '{destination}': {exc}") from exc
        return PipelineResult(
            graph=graph.to_dict(),
            artifacts=artifacts,
            output_paths=paths,
            warnings=collect_warnings(graph, plan=plan, with_layout=plan is not None) + render_warnings,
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
        direction: str | None = None,
        matrix_type: str | None = None,
        include_coordinates: bool = False,
        force_refresh: bool = False,
        layout_options: LayoutOptions | Mapping[str, Any] | None = None,
    ) -> PipelineResult:
        """Extract and render one diagram; optionally stitch exactly two images.

        `merge` accepts the arguments of :func:`merge_pair` except image paths
        and output path, for example ``{"offset": (40, 120)}``. ``layout_options``
        may be the object or its JSON form. ``include_coordinates`` opts the
        vision prompt into model-estimated node coordinates (default off).
        """
        # Validate the cheap, synchronous options before any paid model call.
        selected_formats = normalise_formats(formats, self.registry)
        layout_options = _layout_options(layout_options)
        paths = [Path(path) for path in images]
        kind = _validate_request(
            ExtractRequest(
                tuple(paths),
                title=title,
                kind=kind,
                direction=direction,
                matrix_type=matrix_type,
                include_coordinates=include_coordinates,
            )
        )
        output_root = Path(output_dir) if output_dir is not None else None
        merged_image: str | None = None
        merge_offset: tuple[int, int] | None = None
        if merge is not None:
            if len(paths) != 2:
                raise InputError("Screenshot merge currently requires exactly two images")
            if output_root is None:
                raise InputError("output_dir is required when merge options are provided")
            if not isinstance(merge, Mapping):
                raise InputError("merge options must be a mapping, e.g. {'offset': [40, 120]}")
            options = dict(merge)
            unknown = sorted(str(key) for key in options if key not in _MERGE_PAIR_OPTIONS)
            if unknown:
                raise InputError(
                    f"Unknown merge option(s): {', '.join(unknown)}. "
                    f"Valid options: {', '.join(sorted(_MERGE_PAIR_OPTIONS))}"
                )
            # Content-addressed name: two concurrent runs sharing one output_dir
            # cannot overwrite each other's merge input, and rerunning the same
            # screenshots reuses one file instead of leaving a new PNG per run.
            merged_path = _merged_work_path(output_root, paths, options)
            try:
                merge_offset = merge_pair(paths[0], paths[1], merged_path, **options)
            except Exception as exc:
                raise InputError(f"Unable to merge input screenshots: {exc}") from exc
            _prune_merged_inputs(merged_path.parent, _KEEP_MERGED_INPUTS, merged_path)
            paths = [merged_path]
            merged_image = str(merged_path.resolve())

        request = ExtractRequest(
            tuple(paths),
            title=title,
            kind=kind,
            direction=direction,
            matrix_type=matrix_type,
            include_coordinates=include_coordinates,
            force_refresh=force_refresh,
        )
        extraction = self._extract_request(request, use_cache=True)
        result = self.render(
            extraction.graph,
            formats=selected_formats,
            output_dir=output_root,
            basename=basename,
            layout_options=layout_options,
        )
        result.warnings = extraction.warnings + result.warnings
        result.merged_image = merged_image
        result.merge_offset = merge_offset
        if output_root is not None:
            graph_name = f"{_slug(basename)}.graph.json" if basename else "graph.json"
            graph_file = output_root / graph_name
            if graph_file.exists():
                result.warnings.append(f"产物已覆盖：{graph_file.name}")
            graph_path = save_graph(extraction.graph, graph_file)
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
    layout_options: LayoutOptions | Mapping[str, Any] | None = None,
) -> PipelineResult:
    """Load a graph JSON file and render it through the public API."""
    selected = normalise_formats(formats)
    graph = load_graph(graph_path)
    return DiagramPipeline().render(graph, formats=selected, output_dir=output_dir, layout_options=layout_options)
