"""Manifest-based batch integration for existing build and content workflows."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .pipeline import DiagramPipeline, load_graph


class BatchError(RuntimeError):
    """Raised when a batch manifest cannot be parsed or executed."""


def run_manifest(
    manifest_path: str | Path,
    *,
    pipeline: DiagramPipeline | None = None,
    continue_on_error: bool = False,
) -> dict[str, Any]:
    """Run jobs declared in a JSON manifest.

    Each job may provide either ``graph`` (render-only) or ``images``
    (extract + render). Relative paths are resolved from the manifest folder.
    """
    manifest_file = Path(manifest_path).resolve()
    try:
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BatchError(f"Cannot read manifest '{manifest_file}': {exc}") from exc
    if not isinstance(manifest, dict) or not isinstance(manifest.get("jobs"), list):
        raise BatchError("Manifest must be an object containing a jobs array")
    if manifest.get("manifest_version", 1) != 1:
        raise BatchError(f"Unsupported manifest_version: {manifest.get('manifest_version')!r}")

    engine = pipeline or DiagramPipeline()
    results: list[dict[str, Any]] = []
    for index, job in enumerate(manifest["jobs"]):
        job_id = str(job.get("id", f"job-{index + 1}")) if isinstance(job, dict) else f"job-{index + 1}"
        try:
            if not isinstance(job, dict):
                raise BatchError("Job must be a JSON object")
            output_dir = _resolve(manifest_file.parent, job.get("output_dir", f"build/{job_id}"))
            formats = job.get("formats", ["canvas", "mermaid"])
            if "graph" in job:
                graph_path = _resolve(manifest_file.parent, job["graph"])
                graph = load_graph(graph_path)
                result = engine.render(
                    graph,
                    formats=formats,
                    output_dir=output_dir,
                    basename=job.get("basename"),
                )
                saved_graph = output_dir / "graph.json"
                saved_graph.parent.mkdir(parents=True, exist_ok=True)
                saved_graph.write_text(
                    json.dumps(graph, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                )
                result.graph_path = str(saved_graph.resolve())
            elif "images" in job:
                images = [_resolve(manifest_file.parent, item) for item in job["images"]]
                merge_options = job.get("merge")
                result = engine.run(
                    images,
                    title=job.get("title"),
                    kind=job.get("kind", "auto"),
                    formats=formats,
                    output_dir=output_dir,
                    basename=job.get("basename"),
                    merge=merge_options,
                )
            else:
                raise BatchError("Job must define either graph or images")
            graph = result.graph
            results.append({
                "id": job_id,
                "status": "success",
                "title": graph.get("title"),
                "kind": graph.get("kind"),
                "output_paths": result.output_paths,
                "graph_path": result.graph_path,
                "merged_image": result.merged_image,
                "warnings": result.warnings,
            })
        except Exception as exc:  # noqa: BLE001 - 单个 job 失败要记进报告并继续跑下一个任务
            results.append({"id": job_id, "status": "error", "error": str(exc)})
            if not continue_on_error:
                break

    return {
        "manifest": str(manifest_file),
        "total": len(manifest["jobs"]),
        "succeeded": sum(item["status"] == "success" for item in results),
        "failed": sum(item["status"] == "error" for item in results),
        "skipped": len(manifest["jobs"]) - len(results),
        "results": results,
    }


def _resolve(base: Path, value: str | Path) -> Path:
    path = Path(value)
    return path if path.is_absolute() else (base / path).resolve()
