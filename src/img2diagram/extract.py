"""Vision-model extraction through an OpenAI-compatible Chat Completions API."""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import io
import json
import logging
import math
import mimetypes
import os
import re
import threading
import time
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from PIL import Image, ImageOps, UnidentifiedImageError

from .imageutil import (
    DEFAULT_RASTER_MAX_BYTES,
    DEFAULT_RASTER_MAX_PIXELS,
    flatten_to_rgb,
    preflight_raster,
)


class _LazyRequests:
    """首次访问属性时才导入 requests（约占 CLI 启动时间一半，render/merge 用不到）。"""

    def __getattr__(self, name: str) -> Any:
        import requests as module

        return getattr(module, name)


# 只做 canvas/mermaid 导出时不必安装 requests
requests = _LazyRequests() if importlib.util.find_spec("requests") else None

REQUESTS_AVAILABLE = requests is not None

logger = logging.getLogger(__name__)

# 重试至少要有一段可用预算才有意义：低于这个秒数就直接把首次的解析错误返回，
# 而不是再发起一次注定超时的请求（用户看到的是"解析失败"，不是"超时"）。
_MIN_RETRY_BUDGET = 2.0

DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"

SYSTEM_PROMPT = """You convert diagrams in images into faithful structured graphs.
Do not invent missing labels or silently correct the source. Preserve the
source language, hierarchy, sequence, branch relationships, and visible labels.
When several screenshots overlap, merge them mentally, deduplicate repeated
content, and use the clearest occurrence of each label. If a word is uncertain,
mark it in `uncertain` rather than guessing. Return JSON only, without Markdown
fences. Use the schema described by the user prompt.
"""

RETRY_SYSTEM_HINT = (
    "\nThe previous answer could not be parsed. Return one JSON object only: no"
    " Markdown fences, no commentary before or after it."
)

_FENCE = re.compile(r"^(?:```(?:json)?)?\s*(.*?)\s*(?:```)?$", re.DOTALL | re.IGNORECASE)


class ExtractError(RuntimeError):
    """Extraction failed: upstream error, unusable payload or malformed JSON.

    ``retryable`` tells the caller whether another attempt can plausibly succeed
    (429 / 5xx / network / timeout) or would only burn another paid call
    (401, 403, 404, schema mismatch). ``status`` carries the upstream HTTP status
    when there was one, so adapters can report it instead of parsing a sentence.
    """

    def __init__(self, message: str = "", *, status: int | None = None, retryable: bool = False) -> None:
        super().__init__(message)
        self.status = status
        self.retryable = retryable


class ExtractTimeout(ExtractError):
    """The vision endpoint did not answer within the configured timeout."""

    def __init__(self, message: str = "") -> None:
        super().__init__(message, retryable=True)


class ExtractBusy(ExtractError):
    """Too many concurrent upstream calls; the caller should retry later."""

    def __init__(self, message: str = "") -> None:
        super().__init__(message, retryable=True)


# Per-process cap on simultaneous paid upstream calls. With N workers the total
# concurrency is N * IMG2DIAGRAM_MAX_CONCURRENCY; put nginx limit_req in front.
DEFAULT_MAX_CONCURRENCY = 2
DEFAULT_QUEUE_TIMEOUT = 30.0


def _env_int(name: str, default: int, minimum: int, env: Mapping[str, str]) -> int:
    try:
        return max(minimum, int(env.get(name, str(default))))
    except ValueError:
        return default


def _env_nonnegative_float(name: str, default: float, env: Mapping[str, str]) -> float:
    try:
        value = float(env.get(name, str(default)))
    except ValueError:
        return default
    return value if math.isfinite(value) and value >= 0 else default


class UpstreamLimiter:
    """Bounded admission for paid calls, explicit instead of import-time state.

    A limiter instance owns its semaphore, so two pipelines in one process (a
    test next to a batch run, a server next to a CLI) do not share a hidden
    global, and the limits are read when the limiter is built rather than when
    the module is imported. ``slot(wait=0)`` answers immediately instead of
    parking the caller for the whole queue timeout, which is what an HTTP
    adapter wants: reject fast, let the client retry.
    """

    def __init__(self, limit: int = DEFAULT_MAX_CONCURRENCY, queue_timeout: float = DEFAULT_QUEUE_TIMEOUT) -> None:
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
            raise ValueError("limit must be an integer of at least 1")
        if not math.isfinite(queue_timeout) or queue_timeout < 0:
            raise ValueError("queue_timeout must be a non-negative finite number")
        self.limit = limit
        self.queue_timeout = float(queue_timeout)
        self._slots = threading.BoundedSemaphore(limit)
        self._state = threading.Lock()
        self._in_flight = 0

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> UpstreamLimiter:
        env = os.environ if env is None else env
        return cls(
            _env_int("IMG2DIAGRAM_MAX_CONCURRENCY", DEFAULT_MAX_CONCURRENCY, 1, env),
            _env_nonnegative_float("IMG2DIAGRAM_QUEUE_TIMEOUT", DEFAULT_QUEUE_TIMEOUT, env),
        )

    @property
    def in_flight(self) -> int:
        with self._state:
            return self._in_flight

    @property
    def available(self) -> int:
        return self.limit - self.in_flight

    @contextmanager
    def slot(self, wait: float | None = None) -> Iterator[None]:
        """Hold one slot; ``wait=None`` uses the configured queue timeout."""
        budget = self.queue_timeout if wait is None else max(0.0, float(wait))
        if not self._slots.acquire(timeout=budget):
            raise ExtractBusy(f"Upstream concurrency limit ({self.limit}) reached; retry shortly")
        with self._state:
            self._in_flight += 1
        try:
            yield
        finally:
            with self._state:
                self._in_flight -= 1
            self._slots.release()


_DEFAULT_LIMITER: UpstreamLimiter | None = None
_DEFAULT_LIMITER_LOCK = threading.Lock()


def default_limiter() -> UpstreamLimiter:
    """Process-wide limiter for callers that do not pass one (built on first use)."""
    global _DEFAULT_LIMITER
    if _DEFAULT_LIMITER is None:
        with _DEFAULT_LIMITER_LOCK:
            if _DEFAULT_LIMITER is None:
                _DEFAULT_LIMITER = UpstreamLimiter.from_env()
    return _DEFAULT_LIMITER


MAX_IMAGES = 4
MAX_TOTAL_PIXELS = DEFAULT_RASTER_MAX_PIXELS
MAX_IMAGE_BYTES = DEFAULT_RASTER_MAX_BYTES
MAX_EDGE = 2048
MAX_TOKENS = 8192
MAX_RESPONSE_BYTES = 4 * 1024 * 1024


class _InvalidGraphJSON(ExtractError):
    """The model's answer was not a JSON object; retrying is worth one attempt."""


def _truncate(value: Any, limit: int = 400) -> str:
    text = value if isinstance(value, str) else str(value)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + "…"


def _strip_json_fence(text: str) -> str:
    """Recover the JSON object even when the model wraps it in prose or fences."""
    value = text.strip()
    match = _FENCE.match(value)
    if match and match.group(1).strip() != value:
        value = match.group(1).strip()
    if value.startswith("{") and value.endswith("}"):
        return value
    # Last resort: take the outermost object, which tolerates "Here is the JSON:".
    start, end = value.find("{"), value.rfind("}")
    if start != -1 and end > start:
        return value[start : end + 1]
    return value


_PREFLIGHT_CACHE: dict[tuple[str, int, int], int] = {}
_PREFLIGHT_CACHE_LIMIT = 512


def _preflight_image(path: Path) -> int:
    """Validate one upload candidate and return its pixel count.

    The limits and the decode check live in :func:`img2diagram.imageutil.preflight_raster`
    so screenshot merging cannot drift to a different per-file cap. Results are
    memoised on (path, size, mtime_ns): one extract+render run asks the same
    question from the cache key, the extractor and the request builder, and each
    answer used to re-open the image.
    """
    try:
        stat = path.stat()
    except OSError:
        # Fall through so preflight_raster raises the documented message.
        return preflight_raster(path, max_bytes=MAX_IMAGE_BYTES, max_pixels=MAX_TOTAL_PIXELS)
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    cached = _PREFLIGHT_CACHE.get(key)
    if cached is not None:
        return cached
    pixels = preflight_raster(path, max_bytes=MAX_IMAGE_BYTES, max_pixels=MAX_TOTAL_PIXELS)
    if len(_PREFLIGHT_CACHE) >= _PREFLIGHT_CACHE_LIMIT:
        _PREFLIGHT_CACHE.clear()
    _PREFLIGHT_CACHE[key] = pixels
    return pixels


def _image_data_url(path: Path, *, expected_pixels: int | None = None) -> tuple[str, int]:
    """Return (data URL, pixel count), downscaling oversized rasters first.

    Shrinking the long edge to MAX_EDGE before upload directly cuts the vision
    model's input cost; the pixel budget guards against decompression bombs.
    Callers that already preflighted pass ``expected_pixels`` so the header is
    not parsed a second time (``verify`` below still decodes the file).
    """
    pixels = expected_pixels if expected_pixels is not None else _preflight_image(path)
    try:
        with Image.open(path) as image:
            image_format = image.format
            image.verify()
    except (UnidentifiedImageError, OSError, SyntaxError, IndexError, ValueError, Image.DecompressionBombError) as exc:
        raise ValueError(f"Input is not a supported readable raster image: {path}") from exc
    with Image.open(path) as image:
        # Orientation 1 (or no tag) and a small raster can go out byte-for-byte.
        # Anything else is re-encoded from the *transposed* pixels: resizing
        # drops the EXIF tag, so a rotated phone photo would otherwise be sent
        # sideways, and RGBA->RGB would paint transparency black.
        orientation = image.getexif().get(0x0112, 1)
        if max(image.width, image.height) > MAX_EDGE or orientation not in (0, 1):
            oriented = ImageOps.exif_transpose(image)
            oriented.thumbnail((MAX_EDGE, MAX_EDGE))
            buffer = io.BytesIO()
            if image_format in ("JPEG", "MPO"):
                # 有损来源再存 PNG 只会放大噪点：编码慢、上传体积大好几倍。
                # 4:4:4 (subsampling=0) 保住彩色文字边缘。
                flatten_to_rgb(oriented).save(buffer, format="JPEG", quality=92, subsampling=0)
                mime = "image/jpeg"
            else:
                flatten_to_rgb(oriented).save(buffer, format="PNG")
                mime = "image/png"
            raw = buffer.getvalue()
        else:
            raw = path.read_bytes()
            mime = Image.MIME.get(image_format or "") or mimetypes.guess_type(path.name)[0] or "image/png"
    encoded = base64.b64encode(raw).decode("ascii")
    return f"data:{mime};base64,{encoded}", pixels


def _safe_endpoint(url: str) -> str:
    try:
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        port = f":{parsed.port}" if parsed.port else ""
        return urlunsplit((parsed.scheme, f"{host}{port}", parsed.path, "", ""))
    except ValueError:
        return "<invalid-endpoint>"


def _read_response_text(response: Any, *, deadline: float, endpoint: str) -> str:
    chunks: list[bytes] = []
    total = 0
    iterator = (
        response.iter_content(chunk_size=64 * 1024)
        if hasattr(response, "iter_content")
        else (getattr(response, "content", getattr(response, "text", "")),)
    )
    if isinstance(iterator, (str, bytes)):
        iterator = (iterator,)
    for chunk in iterator:
        if time.monotonic() > deadline:
            raise ExtractTimeout(f"Vision endpoint timed out at {endpoint}")
        raw = chunk.encode("utf-8") if isinstance(chunk, str) else bytes(chunk)
        total += len(raw)
        if total > MAX_RESPONSE_BYTES:
            raise ExtractError(f"Vision endpoint response exceeds the {MAX_RESPONSE_BYTES} byte limit")
        chunks.append(raw)
    encoding = getattr(response, "encoding", None) or "utf-8"
    return b"".join(chunks).decode(encoding, errors="replace")


def _request_text(
    url: str,
    headers: dict[str, str],
    body: dict[str, Any],
    *,
    timeout: float,
    verify_tls: bool,
    deadline: float,
) -> str:
    """POST once and return the assistant message text, with actionable errors."""
    endpoint = _safe_endpoint(url)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ExtractTimeout(f"Vision endpoint timed out after {timeout:g}s: {endpoint}")
    started = time.monotonic()
    response = None
    try:
        response = requests.post(
            url,
            headers=headers,
            json=body,
            timeout=min(timeout, remaining),
            verify=verify_tls,
            stream=True,
        )
        response.raise_for_status()
        streamed = hasattr(response, "iter_content")
        text = _read_response_text(response, deadline=deadline, endpoint=endpoint) if streamed else ""
        logger.debug(
            "upstream %s returned HTTP %s in %.2fs (%d chars)",
            endpoint,
            getattr(response, "status_code", "?"),
            time.monotonic() - started,
            len(text),
        )
    except requests.Timeout as exc:
        logger.warning("upstream %s timed out after %.1fs", endpoint, time.monotonic() - started)
        raise ExtractTimeout(f"Vision endpoint timed out after {timeout:g}s: {endpoint}") from exc
    except requests.HTTPError as exc:
        raw_status = getattr(response, "status_code", None)
        status = raw_status if isinstance(raw_status, int) else None
        logger.warning("upstream %s rejected the request with HTTP %s", endpoint, raw_status)
        # 401/403/404 will fail again the same way; 408/429/5xx are worth another
        # attempt once the client backs off.
        retryable = status is None or status in {408, 409, 425, 429} or 500 <= status <= 599
        raise ExtractError(
            f"Vision endpoint rejected the request (HTTP {raw_status}) at {endpoint}",
            status=status,
            retryable=retryable,
        ) from exc
    except requests.RequestException as exc:
        logger.warning("upstream %s unreachable: %s", endpoint, type(exc).__name__)
        raise ExtractError(
            f"Vision endpoint is unreachable at {endpoint} ({type(exc).__name__})", retryable=True
        ) from exc
    finally:
        if response is not None and hasattr(response, "close"):
            response.close()

    try:
        payload: Any = json.loads(text) if streamed or not hasattr(response, "json") else response.json()
        choice = payload["choices"][0]
        content = choice["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        # Usually a proxy returning an HTML error page: transient, worth retrying.
        raise ExtractError(f"Vision endpoint returned an unexpected payload at {endpoint}", retryable=True) from exc
    # Truncation is a deterministic outcome: the JSON is cut mid-document, so
    # the stricter-prompt retry below would pay again and truncate again.
    finish_reason = choice.get("finish_reason") if isinstance(choice, dict) else None
    if finish_reason == "length":
        logger.warning("upstream %s stopped at the %d-token limit (finish_reason=length)", endpoint, MAX_TOKENS)
        raise ExtractError(
            f"Vision model output was truncated at the {MAX_TOKENS}-token limit ({endpoint}); "
            "split the diagram into smaller screenshots or reduce its content"
        )
    if finish_reason == "content_filter":
        raise ExtractError(f"Vision model stopped on content_filter at {endpoint}")
    if not isinstance(content, str):
        raise ExtractError(f"Vision endpoint returned non-text content at {endpoint}")
    return content


def _decode_graph(text: str) -> dict[str, Any]:
    candidate = _strip_json_fence(text)
    try:
        graph = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise _InvalidGraphJSON(f"Vision model did not return valid JSON: {_truncate(candidate)}") from exc
    if not isinstance(graph, dict):
        raise _InvalidGraphJSON(
            f"Vision model returned {type(graph).__name__}, expected a JSON object: {_truncate(candidate)}"
        )
    return graph


def _build_instruction(kind: str, title: str | None, *, include_coordinates: bool = False) -> str:
    """The user-side prompt: requested kind/title plus the JSON shape contract."""
    node_schema: dict[str, Any] = {
        "id": "stable_snake_case_id",
        "label": "exact visible text",
        "parent": "parent id (mindmap only; root has null)",
        "order": 0,
        "description": "optional source note",
        "color": "optional Obsidian Canvas color 1-6",
    }
    if include_coordinates:
        node_schema.update(
            {
                "x": "optional approximate Canvas x coordinate in pixels",
                "y": "optional approximate Canvas y coordinate in pixels",
                "width": "optional approximate node width in pixels",
                "height": "optional approximate node height in pixels",
            }
        )
    schema = {
        "schema_version": "1.0",
        "title": title or "Extracted diagram",
        "kind": "mindmap | process | graph | matrix",
        "matrix_type": "generic | swot (matrix only)",
        "quadrants": [
            {
                "id": "stable_id",
                "label": "exact quadrant heading, e.g. S 优势",
                "position": "top-left | top-right | bottom-left | bottom-right",
                "color": "heading text color as hex",
                "fill": "optional pale background color as hex",
                "items": ["exact visible list item text, without inferred corrections"],
            }
        ],
        "root": "root node id (mindmap only)",
        "direction": "LR | RL | TB | BT (process/graph only)",
        "nodes": [node_schema],
        "edges": [{"from": "source node id", "to": "target node id", "label": "optional edge label"}],
        "uncertain": ["text or relationship that cannot be read confidently"],
    }
    coordinate_rule = (
        "When node positions are visible and can be estimated, include x/y/width/height "
        "as approximate pixel coordinates using the original image canvas as reference. "
        if include_coordinates
        else "Do not include x/y/width/height coordinates on nodes; layout positions are "
        "computed automatically from the structure. "
    )
    instruction = (
        f"Extract the image(s) as a reusable diagram. Requested kind: {kind}. "
        f"Requested title: {title or 'infer from image'}.\n\n"
        "Classify a radial/tree learning roadmap as `mindmap`; classify a numbered "
        "execution sequence as `process`; use `matrix` for fixed row/column layouts such "
        "as SWOT, BCG, Eisenhower, or other quadrant matrices; use `graph` for other networks. "
        "For a SWOT matrix, set matrix_type to `swot` and define exactly four quadrants: "
        "top-left S strengths, top-right W weaknesses, bottom-left O opportunities, "
        "bottom-right T threats, using the source's exact titles and item text. Do not "
        "invent blank or missing quadrant content. The matrix layout is a 2x2 grid; keep "
        "each quadrant's list order. For mindmaps, "
        "every non-root node must have a parent and the root must have parent null. "
        "For process diagrams, use explicit directed edges and preserve arrow labels. "
        "Keep separate concepts separate; do not flatten meaningful subgroups. "
        + coordinate_rule
        + "Return exactly this JSON shape (optional fields may be omitted):\n"
        + json.dumps(schema, ensure_ascii=False, indent=2)
    )
    return instruction


def extraction_fingerprint() -> str:
    """Hash of everything that shapes extraction output besides the inputs.

    Covers the system prompt, both user-side instruction templates (with and
    without coordinates) and the image preparation limits, so editing any of
    them cannot serve stale cached graphs.
    """
    material = "\n".join(
        (
            SYSTEM_PROMPT,
            _build_instruction("{kind}", "{title}", include_coordinates=False),
            _build_instruction("{kind}", "{title}", include_coordinates=True),
            f"edge={MAX_EDGE};tokens={MAX_TOKENS}",
        )
    )
    return hashlib.sha256(material.encode()).hexdigest()


_COORDINATE_KEYS = ("x", "y", "width", "height")


def _strip_coordinates(graph: dict[str, Any]) -> int:
    """Drop model-supplied node coordinates when they were not requested."""
    nodes = graph.get("nodes")
    if not isinstance(nodes, list):
        return 0
    removed = 0
    for node in nodes:
        if not isinstance(node, dict):
            continue
        for key in _COORDINATE_KEYS:
            if key in node:
                node.pop(key, None)
                removed += 1
    return removed


def extract_graph(
    images: Iterable[Path],
    title: str | None = None,
    kind: str = "auto",
    base_url: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
    timeout: float = 300.0,
    verify_tls: bool = True,
    limiter: UpstreamLimiter | None = None,
    wait: float | None = None,
    include_coordinates: bool = False,
) -> dict[str, Any]:
    """Extract a graph using any OpenAI-compatible multimodal endpoint.

    Environment variables: OPENAI_BASE_URL, OPENAI_API_KEY, OPENAI_MODEL.
    Compatible local endpoints (for example, Ollama's OpenAI-compatible API)
    can be supplied through OPENAI_BASE_URL; they do not need a real API key.

    ``limiter`` defaults to the process-wide one; ``wait`` overrides how long to
    queue for a slot (``0`` fails fast with :class:`ExtractBusy`).
    ``include_coordinates`` asks the model for estimated pixel coordinates
    (opt-in: they lengthen the answer and steer layout to manual placement);
    when off, any coordinates the model still emits are stripped.
    """
    if not isinstance(include_coordinates, bool):
        raise ValueError("include_coordinates must be a boolean")
    base_url = (base_url or os.getenv("OPENAI_BASE_URL") or DEFAULT_OPENAI_BASE_URL).rstrip("/")
    model = model or os.getenv("OPENAI_MODEL")
    if not model:
        raise RuntimeError("Set OPENAI_MODEL before running image extraction")
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be a positive finite number")

    paths = [Path(p) for p in images]
    if not paths:
        raise ValueError("At least one image is required")
    if len(paths) > MAX_IMAGES:
        raise ValueError(f"At most {MAX_IMAGES} images per request are supported")

    instruction = _build_instruction(kind, title, include_coordinates=include_coordinates)
    content: list[dict[str, Any]] = [{"type": "text", "text": instruction}]
    prepared = [(path, _preflight_image(path)) for path in paths]
    total_pixels = sum(pixels for _, pixels in prepared)
    if total_pixels > MAX_TOTAL_PIXELS:
        raise ValueError(f"Combined input exceeds the {MAX_TOTAL_PIXELS} pixel budget")
    for path, pixels in prepared:
        data_url, _ = _image_data_url(path, expected_pixels=pixels)
        content.append({"type": "image_url", "image_url": {"url": data_url}})

    if requests is None:
        raise RuntimeError(
            "Vision extraction requires the 'requests' package: pip install 'image-to-diagram-pipeline[extract]'"
        )

    api_key = api_key or os.getenv("OPENAI_API_KEY")
    if not api_key:
        # A silent "ollama" placeholder against the hosted OpenAI API only
        # produces a confusing 401 further down, so fail with the real cause.
        if "api.openai.com" in base_url:
            raise ExtractError("Set OPENAI_API_KEY (or pass api_key=...) when calling api.openai.com")
        api_key = "ollama"

    url = f"{base_url}/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    def body(retry: bool) -> dict[str, Any]:
        system = SYSTEM_PROMPT + (RETRY_SYSTEM_HINT if retry else "")
        return {
            "model": model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": content},
            ],
            "response_format": {"type": "json_object"},
            "max_tokens": MAX_TOKENS,
        }

    limiter = limiter if limiter is not None else default_limiter()
    started = time.monotonic()
    deadline = started + timeout
    logger.info(
        "extracting %d image(s) via %s (model=%s, timeout=%gs, %d px)",
        len(paths),
        _safe_endpoint(url),
        model,
        timeout,
        total_pixels,
    )
    with limiter.slot(wait):
        text = _request_text(
            url,
            headers,
            body(retry=False),
            timeout=timeout,
            verify_tls=verify_tls,
            deadline=deadline,
        )
        try:
            graph = _decode_graph(text)
        except _InvalidGraphJSON as exc:
            # Some endpoints still ignore response_format and wrap JSON in fences or
            # prose. One stricter retry is cheaper than failing an already-paid call —
            # but only if there is enough budget left to actually finish it.
            remaining = deadline - time.monotonic()
            if remaining < _MIN_RETRY_BUDGET:
                logger.warning(
                    "parse retry skipped: %.1fs used of the %gs budget (%.1fs left)",
                    time.monotonic() - started,
                    timeout,
                    max(remaining, 0.0),
                )
                raise ExtractError(
                    f"{exc} (retry skipped: only {max(remaining, 0.0):.1f}s of the {timeout:g}s budget left)"
                ) from exc
            logger.info("retrying once with a stricter system prompt (%.1fs left)", remaining)
            text = _request_text(
                url,
                headers,
                body(retry=True),
                timeout=min(timeout, remaining),
                verify_tls=verify_tls,
                deadline=deadline,
            )
            try:
                graph = _decode_graph(text)
            except _InvalidGraphJSON as exc:
                raise ExtractError(f"{exc} (retried once)") from exc

    logger.info(
        "extraction finished in %.1fs (kind=%s)",
        time.monotonic() - started,
        graph.get("kind", "unknown"),
    )

    if not include_coordinates:
        stripped = _strip_coordinates(graph)
        if stripped:
            logger.info("ignored %d model-supplied coordinate field(s): include_coordinates is off", stripped)

    if kind != "auto" and graph.get("kind") != kind:
        raise ExtractError(
            f"Vision model returned kind {graph.get('kind')!r}, but {kind!r} was requested. "
            "Pass kind='auto' to accept the model's classification."
        )
    return graph
