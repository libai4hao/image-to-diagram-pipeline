"""Command-line interface for image-to-diagram.

The CLI is a thin argument-parsing shell over :class:`DiagramPipeline`; the
extract → render → save order, format validation and file naming live in the
public API so the CLI cannot drift away from it.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .batch import run_manifest
from .layout import LayoutOptions
from .merge import merge_pair
from .pipeline import (
    DiagramPipeline,
    PipelineConfig,
    collect_warnings,
    load_graph,
    save_graph,
)

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


def _parse_offset(raw: str) -> tuple[int, int]:
    try:
        x, y = raw.split(",", 1)
        return int(x.strip()), int(y.strip())
    except Exception as exc:
        raise argparse.ArgumentTypeError("offset must be written as X,Y") from exc


def _parse_layout(raw: str) -> LayoutOptions:
    """Parse ``--layout`` as inline JSON or ``@file.json``.

    Parsed here (not later) so a typo fails at argument parsing instead of
    after a paid extraction.
    """
    text = raw
    if raw.startswith("@"):
        path = Path(raw[1:])
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise argparse.ArgumentTypeError(f"cannot read layout file {path}: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise argparse.ArgumentTypeError(f"layout must be a JSON object: {exc}") from exc
    try:
        return LayoutOptions.from_dict(data)
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _print_warnings(messages: list[str]) -> None:
    for message in messages:
        print(f"WARN: {message}", file=sys.stderr)


def _report_warnings(graph: dict) -> None:
    _print_warnings(collect_warnings(graph))


def _add_config_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", type=Path, default=None, help="TOML/JSON config file")
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--model", default=None)
    parser.add_argument("--timeout", type=float, default=None)
    parser.add_argument("--no-verify-tls", action="store_true")
    parser.add_argument("--show-config", action="store_true", help="Print resolved config sources and exit")


def _config_from_args(args: argparse.Namespace) -> tuple[PipelineConfig, dict[str, str]]:
    from .config import load_config_file, masked

    file_data = load_config_file(args.config) if args.config else None
    cli = {
        "base_url": args.base_url,
        "model": args.model,
        "timeout": args.timeout,
        "verify_tls": False if args.no_verify_tls else None,
    }
    config, provenance = PipelineConfig.from_sources(cli=cli, file=file_data)
    return config, masked(
        provenance,
        {
            "base_url": config.base_url,
            "api_key": config.api_key,
            "model": config.model,
            "timeout": config.timeout,
            "verify_tls": config.verify_tls,
        },
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="img2diagram",
        description="Convert diagram screenshots into editable Obsidian Canvas or Mermaid files.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    merge = sub.add_parser("merge", help="Merge two overlapping screenshots")
    merge.add_argument("image_a", type=Path)
    merge.add_argument("image_b", type=Path)
    merge.add_argument("-o", "--output", required=True, type=Path)
    align = merge.add_mutually_exclusive_group(required=True)
    align.add_argument("--offset", type=_parse_offset, help="B's top-left relative to A, as X,Y")
    align.add_argument("--auto", action="store_true", help="Estimate translation using optional OpenCV")
    merge.add_argument(
        "--prefer-second-from-y",
        type=int,
        default=None,
        help="Replace the overlap with image B from this source-image y downward",
    )
    merge.add_argument(
        "--clear-uncovered",
        action="store_true",
        help="Clear the uncovered strip below the patch start (use only if it contains no diagram content)",
    )
    merge.add_argument("--crop-bottom", type=int, default=0, help="Crop blank rows from the bottom after stitching")

    extract = sub.add_parser("extract", help="Extract a JSON graph with a vision model")
    extract.add_argument("images", nargs="+", type=Path)
    extract.add_argument("-o", "--output", required=True, type=Path)
    extract.add_argument("--title", default=None)
    extract.add_argument("--kind", choices=["auto", "mindmap", "process", "graph", "matrix"], default="auto")
    extract.add_argument("--direction", choices=["LR", "RL", "TB", "BT"], default=None)
    extract.add_argument("--matrix-type", choices=["generic", "swot"], default=None)
    extract.add_argument(
        "--include-coordinates",
        action="store_true",
        help="Ask the vision model for estimated node x/y/width/height (default: off)",
    )
    extract.add_argument("--no-cache", action="store_true", help="Bypass the local graph cache")
    extract.add_argument("--force-refresh", action="store_true", help="Re-extract even if a cache entry exists")
    _add_config_flags(extract)

    render = sub.add_parser("render", help="Render an edited graph.json")
    render.add_argument("graph", type=Path)
    render.add_argument(
        "--format",
        default="both",
        help="Output format name, or a comma-joined list / 'both' (built-in: canvas, mermaid; "
        "custom renderers registered in-process are also accepted)",
    )
    render.add_argument("--output-dir", type=Path, default=Path("output"))
    render.add_argument(
        "--layout",
        type=_parse_layout,
        default=None,
        help='Layout options as a JSON object or @file.json, e.g. \'{"density": "node"}\'',
    )

    batch = sub.add_parser("batch", help="Run a JSON manifest for existing workflows")
    batch.add_argument("manifest", type=Path)
    batch.add_argument("--continue-on-error", action="store_true")
    batch.add_argument(
        "--workers",
        type=int,
        default=1,
        help="Jobs to run in parallel (capped by IMG2DIAGRAM_MAX_CONCURRENCY; default 1)",
    )
    batch.add_argument("--no-cache", action="store_true", help="Bypass the local graph cache")
    batch.add_argument(
        "--resume",
        action="store_true",
        help="Reuse successful jobs from the existing report (same id, same definition, outputs present)",
    )
    batch.add_argument(
        "--retries",
        type=int,
        default=2,
        help="Retry retryable upstream failures (429/5xx/timeout) per job with backoff; default 2",
    )
    batch.add_argument(
        "--root",
        type=Path,
        default=None,
        help="Trusted root for manifest paths (default: manifest directory)",
    )
    batch.add_argument(
        "--report", type=Path, default=None, help="Write a JSON result report (default: beside manifest)"
    )

    serve = sub.add_parser("serve", help="Start the optional HTTP API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--reload", action="store_true")
    serve.add_argument(
        "--cache",
        action="store_true",
        help="Cache /v1/diagrams/convert results in the local cache directory (default: off)",
    )

    run = sub.add_parser("run", help="End-to-end extract and render")
    run.add_argument("images", nargs="+", type=Path)
    run.add_argument("--output-dir", type=Path, default=Path("build"))
    run.add_argument("--title", default=None)
    run.add_argument("--kind", choices=["auto", "mindmap", "process", "graph", "matrix"], default="auto")
    run.add_argument("--direction", choices=["LR", "RL", "TB", "BT"], default=None)
    run.add_argument("--matrix-type", choices=["generic", "swot"], default=None)
    run.add_argument(
        "--include-coordinates",
        action="store_true",
        help="Ask the vision model for estimated node x/y/width/height (default: off)",
    )
    run.add_argument(
        "--layout",
        type=_parse_layout,
        default=None,
        help='Layout options as a JSON object or @file.json, e.g. \'{"density": "node"}\'',
    )
    run.add_argument(
        "--format",
        default="both",
        help="Output format name, or a comma-joined list / 'both' (built-in: canvas, mermaid)",
    )
    align = run.add_mutually_exclusive_group()
    align.add_argument(
        "--offset",
        type=_parse_offset,
        default=None,
        help="For two overlapping images, place image 2 at X,Y relative to image 1",
    )
    align.add_argument(
        "--auto-stitch", action="store_true", help="Try to align exactly two images using optional OpenCV"
    )
    run.add_argument("--prefer-second-from-y", type=int, default=None)
    run.add_argument("--clear-uncovered", action="store_true")
    run.add_argument("--crop-bottom", type=int, default=0)
    run.add_argument("--no-cache", action="store_true", help="Bypass the local graph cache")
    run.add_argument("--force-refresh", action="store_true", help="Re-extract even if a cache entry exists")
    _add_config_flags(run)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "merge":
            offset = None if args.auto else args.offset
            dx, dy = merge_pair(
                args.image_a,
                args.image_b,
                args.output,
                offset=offset,
                prefer_second_from_y=args.prefer_second_from_y,
                clear_uncovered=args.clear_uncovered,
                crop_bottom=args.crop_bottom,
            )
            print(f"Merged: {args.output} (image B offset: {dx},{dy})")
            return 0

        if args.command == "extract":
            config, sources = _config_from_args(args)
            if args.show_config:
                for field, line in sources.items():
                    print(f"{field}: {line}")
                return 0
            from .cache import DirCache, default_cache_root

            cache = None if args.no_cache else DirCache(default_cache_root())
            graph = DiagramPipeline(config, cache=cache).extract(
                args.images,
                title=args.title,
                kind=args.kind,
                direction=args.direction,
                matrix_type=args.matrix_type,
                include_coordinates=args.include_coordinates,
                force_refresh=args.force_refresh,
                use_cache=not args.no_cache,
            )
            graph_path = save_graph(graph, args.output)
            print(f"Graph JSON: {graph_path}")
            _report_warnings(graph)
            return 0

        if args.command == "render":
            graph = load_graph(args.graph)
            result = DiagramPipeline().render(
                graph, formats=args.format, output_dir=args.output_dir, layout_options=args.layout
            )
            _print_warnings(result.warnings)
            for path in result.output_paths.values():
                print(path)
            return 0

        if args.command == "batch":
            cache = None
            if not args.no_cache:
                from .cache import DirCache, default_cache_root

                cache = DirCache(default_cache_root())
            report_path = args.report or (args.manifest.parent / "batch-report.json")
            report = run_manifest(
                args.manifest,
                continue_on_error=args.continue_on_error,
                allowed_root=args.root or args.manifest.resolve().parent,
                cache=cache,
                workers=args.workers,
                report_path=report_path,
                resume=args.resume,
                max_retries=args.retries,
            )
            print(json.dumps({k: report[k] for k in ("total", "succeeded", "failed", "skipped")}, ensure_ascii=False))
            print(f"Batch report: {report_path}")
            return 0 if report["failed"] == 0 else 2

        if args.command == "serve":
            if args.host not in LOOPBACK_HOSTS and not os.getenv("IMG2DIAGRAM_SERVICE_TOKEN"):
                # Without a token, a public bind is an open proxy onto a paid
                # vision API: anyone who can reach the port can spend the key.
                raise RuntimeError(
                    "Refusing to listen on a non-loopback address without "
                    "IMG2DIAGRAM_SERVICE_TOKEN; set the token or bind 127.0.0.1"
                )
            if args.cache:
                # uvicorn 的 factory 模式不带参数，用环境变量把开关传给 create_app；
                # --reload 的子进程会继承它。
                os.environ["IMG2DIAGRAM_HTTP_CACHE"] = "1"
            try:
                import fastapi  # noqa: F401 - verify optional API dependency before starting
                import multipart  # noqa: F401 - FastAPI's multipart upload parser
                import uvicorn
            except ImportError as exc:
                raise RuntimeError("HTTP API requires: pip install -e .[api]") from exc
            uvicorn.run(
                "img2diagram.api:create_app",
                factory=True,
                host=args.host,
                port=args.port,
                reload=args.reload,
            )
            return 0

        if args.command == "run":
            config, sources = _config_from_args(args)
            if args.show_config:
                for field, line in sources.items():
                    print(f"{field}: {line}")
                return 0
            merge_requested = (
                args.offset is not None
                or args.auto_stitch
                or args.prefer_second_from_y is not None
                or args.clear_uncovered
                or args.crop_bottom != 0
            )
            merge_options = None
            if merge_requested:
                if len(args.images) != 2:
                    raise ValueError("Merge options require exactly two input images")
                if args.offset is None and not args.auto_stitch:
                    raise ValueError("Merge tuning options require --offset X,Y or --auto-stitch")
                if args.clear_uncovered and args.prefer_second_from_y is None:
                    raise ValueError("--clear-uncovered requires --prefer-second-from-y")
                merge_options = {
                    "offset": args.offset,
                    "prefer_second_from_y": args.prefer_second_from_y,
                    "clear_uncovered": args.clear_uncovered,
                    "crop_bottom": args.crop_bottom,
                }
            from .cache import DirCache, default_cache_root

            cache = None if args.no_cache else DirCache(default_cache_root())
            result = DiagramPipeline(config, cache=cache).run(
                args.images,
                title=args.title,
                kind=args.kind,
                formats=args.format,
                output_dir=args.output_dir,
                merge=merge_options,
                direction=args.direction,
                matrix_type=args.matrix_type,
                include_coordinates=args.include_coordinates,
                force_refresh=args.force_refresh,
                layout_options=args.layout,
            )
            if result.merged_image:
                offset = result.merge_offset or (0, 0)
                print(f"Merged input: {result.merged_image} (offset {offset[0]},{offset[1]})")
            if result.graph_path:
                print(f"Graph JSON: {result.graph_path}")
            _print_warnings(result.warnings)
            for path in result.output_paths.values():
                print(path)
            return 0
    except Exception as exc:  # noqa: BLE001 - CLI 顶层边界：任何异常都转成退出码 2，不吞栈外错误信息
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
