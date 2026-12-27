"""Optional FastAPI adapter for Node, Java, .NET and other HTTP callers.

Install with ``pip install image-to-diagram-pipeline[api]`` and expose this
application only on a trusted network or behind an authenticated reverse proxy.
"""

import json
import logging
import os
import secrets
import tempfile
from functools import partial
from pathlib import Path
from typing import Any

from . import __version__
from .extract import MAX_IMAGES
from .layout import LayoutOptions
from .pipeline import (
    DiagramPipeline,
    ExtractionBusy,
    ExtractionError,
    ExtractionTimeout,
    InputError,
    PipelineConfig,
    PipelineError,
    normalise_formats,
)
from .registry import DEFAULT_REGISTRY, RendererRegistry

logger = logging.getLogger(__name__)

MAX_RENDER_BODY_BYTES = 8 * 1024 * 1024
MAX_CONVERT_BODY_BYTES = 64 * 1024 * 1024
# 上传大小上限独立于核心栅格预算（imageutil.DEFAULT_RASTER_MAX_BYTES 为 50 MiB）：
# HTTP 层为防 DoS 设更小上限，用独立命名常量避免与共享预算混淆。
MAX_UPLOAD_FILE_BYTES = 20 * 1024 * 1024
MAX_UPLOAD_TOTAL_BYTES = 60 * 1024 * 1024


class _BodyTooLarge(Exception):
    pass


async def _send_body_too_large(scope, receive, send) -> None:
    from starlette.responses import JSONResponse

    response = JSONResponse(status_code=413, content={"detail": "Request body too large"})
    await response(scope, receive, send)


class _BodySizeLimitMiddleware:
    def __init__(self, app, render_limit: int, convert_limit: int):
        self.app = app
        self.render_limit = render_limit
        self.convert_limit = convert_limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = (
            self.render_limit
            if scope["path"] == "/v1/diagrams/render"
            else (self.convert_limit if scope["path"] == "/v1/diagrams/convert" else None)
        )
        if limit is None:
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers", []))
        try:
            declared_size = int(headers.get(b"content-length", b"0"))
        except ValueError:
            declared_size = 0
        if declared_size > limit:
            await _send_body_too_large(scope, receive, send)
            return
        total = 0
        too_large = False
        replaced = False
        started = False

        async def limited_receive():
            nonlocal total, too_large
            message = await receive()
            if message["type"] == "http.request":
                total += len(message.get("body", b""))
                if total > limit:
                    too_large = True
                    raise _BodyTooLarge
            return message

        async def limited_send(message):
            nonlocal replaced, started
            if message["type"] == "http.response.start":
                if too_large:
                    replaced = True
                    await _send_body_too_large(scope, receive, send)
                    return
                started = True
            elif too_large and message["type"] == "http.response.body":
                # The response already started before the body was read (an early
                # 4xx, for example). A second http.response.start would be an ASGI
                # protocol error, so only the body is suppressed here.
                return
            await send(message)

        try:
            await self.app(scope, limited_receive, limited_send)
        except _BodyTooLarge:
            if not replaced and not started:
                await _send_body_too_large(scope, receive, send)


def _frozen_default_registry() -> RendererRegistry:
    """Snapshot built-ins *and* discovered plugins, then freeze.

    Freezing before discovery would make the lazy ``register`` call inside
    ``_ensure_loaded`` hit the frozen guard, recording every entry-point renderer
    as a load failure and turning a valid format into "Unsupported".
    """
    registry = DEFAULT_REGISTRY.child()
    registry.load_plugins()
    registry.freeze()
    return registry


def create_app(
    pipeline: DiagramPipeline | None = None,
    service_token: str | None = None,
    cache: Any = None,
):
    """Create a FastAPI app lazily so FastAPI is not a core dependency.

    If `service_token` or IMG2DIAGRAM_SERVICE_TOKEN is set, all /v1 routes
    require an Authorization: Bearer <token> header. /health remains public.

    Result caching is off by default: pass ``cache=DirCache(...)`` or start the
    CLI with ``serve --cache`` (sets ``IMG2DIAGRAM_HTTP_CACHE=1``) to cache
    ``/v1/diagrams/convert`` graphs on disk, keyed by the uploaded bytes.
    """
    try:
        from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
        from starlette.concurrency import run_in_threadpool
        from starlette.responses import JSONResponse
    except ImportError as exc:  # pragma: no cover - depends on optional extra
        raise RuntimeError("HTTP API requires the optional dependency: pip install .[api]") from exc

    if (
        pipeline is None
        and cache is None
        and os.getenv("IMG2DIAGRAM_HTTP_CACHE", "").strip().lower()
        in {
            "1",
            "true",
            "yes",
            "on",
        }
    ):
        from .cache import DirCache, default_cache_root

        cache = DirCache(default_cache_root())
    engine = pipeline or DiagramPipeline(PipelineConfig(), registry=_frozen_default_registry(), cache=cache)
    expected_token = service_token or os.getenv("IMG2DIAGRAM_SERVICE_TOKEN")
    app = FastAPI(title="Image-to-Diagram Pipeline API", version=__version__)
    app.add_middleware(
        _BodySizeLimitMiddleware,
        render_limit=MAX_RENDER_BODY_BYTES,
        convert_limit=MAX_CONVERT_BODY_BYTES,
    )
    # FastAPI 在路由注册时解析默认值；把 File(...) 提出参数默认位置，避免每次 import 都构造一次
    required_files = File(...)

    @app.middleware("http")
    async def optional_bearer_auth(request: Request, call_next):
        if expected_token and request.url.path.startswith("/v1/"):
            supplied = request.headers.get("authorization", "")
            scheme, _, token = supplied.partition(" ")
            # RFC 7235: the auth scheme is case-insensitive. Only the token is
            # compared in constant time; compare_digest also refuses non-ASCII,
            # so both sides go in as UTF-8 bytes.
            matched = scheme.casefold() == "bearer" and secrets.compare_digest(
                token.encode("utf-8", "replace"), expected_token.encode("utf-8")
            )
            if not matched:
                return JSONResponse(status_code=401, content={"detail": "Unauthorized"})
        return await call_next(request)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "img2diagram"}

    @app.post("/v1/diagrams/render")
    def render_endpoint(payload: dict[str, Any]) -> dict[str, Any]:
        graph = payload.get("graph")
        formats = payload.get("formats", ["canvas", "mermaid"])
        if not isinstance(graph, dict):
            raise HTTPException(status_code=422, detail="graph must be a JSON object")
        if not isinstance(formats, (str, list)) or (
            isinstance(formats, list) and not all(isinstance(f, str) for f in formats)
        ):
            raise HTTPException(status_code=422, detail="formats must be a string or a list of strings")
        layout_payload = payload.get("layout")
        try:
            layout_options = None if layout_payload is None else LayoutOptions.from_dict(layout_payload)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=f"layout: {exc}") from exc
        try:
            # engine.render plans the layout once and merges layout + renderer warnings.
            result = engine.render(graph, formats=formats, layout_options=layout_options)
        except PipelineError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception:
            logger.exception("Unhandled error while rendering a diagram")
            raise HTTPException(status_code=500, detail="Internal server error") from None
        return {"graph": graph, "artifacts": result.artifacts, "warnings": result.warnings}

    @app.post("/v1/diagrams/convert")
    async def convert_endpoint(
        files: list[UploadFile] = required_files,
        title: str | None = Form(default=None),
        kind: str = Form(default="auto"),
        formats: str = Form(default="canvas,mermaid"),
        direction: str | None = Form(default=None),
        matrix_type: str | None = Form(default=None),
        include_coordinates: str | None = Form(default=None),
        layout: str | None = Form(default=None),
    ) -> dict[str, Any]:
        if not files:
            raise HTTPException(status_code=400, detail="At least one image file is required")
        if include_coordinates is None or not include_coordinates.strip():
            want_coordinates = False
        else:
            flag = include_coordinates.strip().lower()
            if flag in {"1", "true", "yes", "on"}:
                want_coordinates = True
            elif flag in {"0", "false", "no", "off"}:
                want_coordinates = False
            else:
                raise HTTPException(status_code=400, detail="include_coordinates must be a boolean")
        if len(files) > MAX_IMAGES:
            raise HTTPException(status_code=400, detail=f"At most {MAX_IMAGES} images per request")
        raw_formats = [item.strip() for item in formats.split(",") if item.strip()]
        try:
            # Reject an invalid format before spending a vision-model call.
            selected = list(normalise_formats(raw_formats))
        except InputError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        layout_options = None
        if layout and layout.strip():
            try:
                layout_options = LayoutOptions.from_dict(json.loads(layout))
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=f"layout: {exc}") from exc
        paths: list[Path] = []
        total_bytes = 0
        try:
            with tempfile.TemporaryDirectory(prefix="img2diagram-api-") as temporary:
                root = Path(temporary)
                for index, upload in enumerate(files):
                    content = await upload.read(MAX_UPLOAD_FILE_BYTES + 1)
                    if len(content) > MAX_UPLOAD_FILE_BYTES:
                        raise HTTPException(status_code=413, detail=f"File too large: {upload.filename}")
                    if not content:
                        raise HTTPException(status_code=400, detail=f"Empty upload: {upload.filename}")
                    total_bytes += len(content)
                    if total_bytes > MAX_UPLOAD_TOTAL_BYTES:
                        raise HTTPException(
                            status_code=413,
                            detail=f"Combined upload exceeds {MAX_UPLOAD_TOTAL_BYTES // (1024 * 1024)} MiB",
                        )
                    suffix = Path(upload.filename or f"image-{index}.png").suffix or ".png"
                    path = root / f"image-{index}{suffix}"
                    path.write_bytes(content)
                    paths.append(path)
                # 模型请求是同步阻塞调用；放进线程池，避免卡住事件循环
                graph = await run_in_threadpool(
                    partial(
                        engine.extract,
                        paths,
                        title=title,
                        kind=kind,
                        direction=direction,
                        matrix_type=matrix_type,
                        include_coordinates=want_coordinates,
                        # 非阻塞准入：满员立刻 503，不占着线程池线程排 30 秒队
                        slot_wait=0,
                        # 仅在服务端启用缓存（serve --cache / cache=...）时生效
                        use_cache=True,
                    )
                )
                rendered = await run_in_threadpool(
                    partial(engine.render, graph, formats=selected, layout_options=layout_options)
                )
                return {
                    # Subclasses may still return a plain dict from extract().
                    "graph": graph.to_dict() if hasattr(graph, "to_dict") else graph,
                    "artifacts": rendered.artifacts,
                    "warnings": rendered.warnings,
                }
        except HTTPException:
            raise
        except InputError as exc:
            # Bad caller input (kind / direction / missing file) is a 400, not
            # the generic pipeline failure below.
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except ExtractionTimeout as exc:
            raise HTTPException(status_code=504, detail=str(exc), headers={"Retry-After": "5"}) from exc
        except ExtractionBusy as exc:
            return JSONResponse(status_code=503, content={"detail": str(exc)}, headers={"Retry-After": "5"})
        except ExtractionError as exc:
            # Upstream vision failure is a bad gateway, not a bad client request.
            # `retryable` / the upstream status travel as headers so a client can
            # back off without parsing the message.
            headers = {}
            if exc.status_code is not None:
                headers["X-Upstream-Status"] = str(exc.status_code)
            if exc.status_code == 429:
                return JSONResponse(
                    status_code=503,
                    content={"detail": str(exc)},
                    headers={**headers, "Retry-After": "10"},
                )
            if exc.retryable:
                headers["Retry-After"] = "5"
            raise HTTPException(status_code=502, detail=str(exc), headers=headers) from exc
        except PipelineError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception:
            # Never echo str(exc): it can contain upstream URLs or credentials.
            logger.exception("Unhandled error while converting a diagram")
            raise HTTPException(status_code=500, detail="Internal server error") from None

    return app
