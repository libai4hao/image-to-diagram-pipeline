"""Command-line interface for image-to-diagram."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .batch import run_manifest
from .extract import extract_graph
from .merge import merge_pair
from .pipeline import collect_warnings
from .render_canvas import dumps_canvas
from .render_mermaid import render_mermaid
from .schema import validate_graph


def _parse_offset(raw: str) -> tuple[int, int]:
    try:
        x, y = raw.split(",", 1)
        return int(x.strip()), int(y.strip())
    except Exception as exc:
        raise argparse.ArgumentTypeError("offset must be written as X,Y") from exc


def _load_graph(path: Path) -> dict[str, Any]:
    graph = json.loads(path.read_text(encoding="utf-8"))
    return validate_graph(graph)


def _write_render(graph: dict[str, Any], fmt: str, output: Path) -> list[Path]:
    output.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    if fmt in {"canvas", "both"}:
        path = output / f"{_slug(graph.get('title', 'diagram'))}.canvas"
        path.write_text(dumps_canvas(graph), encoding="utf-8")
        written.append(path)
    if fmt in {"mermaid", "both"}:
        path = output / f"{_slug(graph.get('title', 'diagram'))}.md"
        path.write_text(render_mermaid(graph), encoding="utf-8")
        written.append(path)
    return written


def _slug(value: str) -> str:
    import re
    slug = re.sub(r"[^\w\-]+", "-", value, flags=re.UNICODE).strip("-").lower()
    return slug or "diagram"


def _report_warnings(graph: dict[str, Any]) -> None:
    for message in collect_warnings(graph):
        print(f"WARN: {message}", file=sys.stderr)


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
        "--prefer-second-from-y", type=int, default=None,
        help="Replace the overlap with image B from this source-image y downward",
    )
    merge.add_argument(
        "--clear-uncovered", action="store_true",
        help="Clear the uncovered strip below the patch start (use only if it contains no diagram content)",
    )
    merge.add_argument("--crop-bottom", type=int, default=0, help="Crop blank rows from the bottom after stitching")

    extract = sub.add_parser("extract", help="Extract a JSON graph with a vision model")
    extract.add_argument("images", nargs="+", type=Path)
    extract.add_argument("-o", "--output", required=True, type=Path)
    extract.add_argument("--title", default=None)
    extract.add_argument("--kind", choices=["auto", "mindmap", "process", "graph", "matrix"], default="auto")

    render = sub.add_parser("render", help="Render an edited graph.json")
    render.add_argument("graph", type=Path)
    render.add_argument("--format", choices=["canvas", "mermaid", "both"], default="both")
    render.add_argument("--output-dir", type=Path, default=Path("output"))

    batch = sub.add_parser("batch", help="Run a JSON manifest for existing workflows")
    batch.add_argument("manifest", type=Path)
    batch.add_argument("--continue-on-error", action="store_true")
    batch.add_argument("--report", type=Path, default=None,
                       help="Write a JSON result report (default: beside manifest)")

    serve = sub.add_parser("serve", help="Start the optional HTTP API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--reload", action="store_true")

    run = sub.add_parser("run", help="End-to-end extract and render")
    run.add_argument("images", nargs="+", type=Path)
    run.add_argument("--output-dir", type=Path, default=Path("build"))
    run.add_argument("--title", default=None)
    run.add_argument("--kind", choices=["auto", "mindmap", "process", "graph", "matrix"], default="auto")
    run.add_argument("--format", choices=["canvas", "mermaid", "both"], default="both")
    align = run.add_mutually_exclusive_group()
    align.add_argument("--offset", type=_parse_offset, default=None,
                       help="For two overlapping images, place image 2 at X,Y relative to image 1")
    align.add_argument("--auto-stitch", action="store_true",
                       help="Try to align exactly two images using optional OpenCV")
    run.add_argument("--prefer-second-from-y", type=int, default=None)
    run.add_argument("--clear-uncovered", action="store_true")
    run.add_argument("--crop-bottom", type=int, default=0)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "merge":
            offset = None if args.auto else args.offset
            dx, dy = merge_pair(
                args.image_a, args.image_b, args.output,
                offset=offset,
                prefer_second_from_y=args.prefer_second_from_y,
                clear_uncovered=args.clear_uncovered,
                crop_bottom=args.crop_bottom,
            )
            print(f"Merged: {args.output} (image B offset: {dx},{dy})")
            return 0

        if args.command == "extract":
            graph = extract_graph(args.images, title=args.title, kind=args.kind)
            validate_graph(graph)
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(graph, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"Graph JSON: {args.output}")
            _report_warnings(graph)
            return 0

        if args.command == "render":
            graph = _load_graph(args.graph)
            _report_warnings(graph)
            for path in _write_render(graph, args.format, args.output_dir):
                print(path)
            return 0

        if args.command == "batch":
            report = run_manifest(args.manifest, continue_on_error=args.continue_on_error)
            report_path = args.report or (args.manifest.parent / "batch-report.json")
            report_path.parent.mkdir(parents=True, exist_ok=True)
            report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(json.dumps({k: report[k] for k in ("total", "succeeded", "failed", "skipped")}, ensure_ascii=False))
            print(f"Batch report: {report_path}")
            return 0 if report["failed"] == 0 else 2

        if args.command == "serve":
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
            image_paths = list(args.images)
            if args.offset is not None or args.auto_stitch:
                if len(image_paths) != 2:
                    raise ValueError("--offset/--auto-stitch currently expects exactly two images")
                merged_path = args.output_dir / "merged-input.png"
                dx, dy = merge_pair(
                    image_paths[0], image_paths[1], merged_path,
                    offset=args.offset,
                    prefer_second_from_y=args.prefer_second_from_y,
                    clear_uncovered=args.clear_uncovered,
                    crop_bottom=args.crop_bottom,
                )
                print(f"Merged input: {merged_path} (offset {dx},{dy})")
                image_paths = [merged_path]
            graph = extract_graph(image_paths, title=args.title, kind=args.kind)
            validate_graph(graph)
            args.output_dir.mkdir(parents=True, exist_ok=True)
            graph_path = args.output_dir / "graph.json"
            graph_path.write_text(json.dumps(graph, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"Graph JSON: {graph_path}")
            _report_warnings(graph)
            for path in _write_render(graph, args.format, args.output_dir):
                print(path)
            return 0
    except Exception as exc:  # noqa: BLE001 - CLI 顶层边界：任何异常都转成退出码 2，不吞栈外错误信息
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
