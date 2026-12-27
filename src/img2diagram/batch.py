"""Manifest-based batch integration for existing build and content workflows."""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from itertools import islice
from pathlib import Path
from typing import Any

from .fsutil import write_text_atomic
from .pipeline import DiagramPipeline, load_graph, slugify

_NAME_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")
MAX_MANIFEST_BYTES = 8 * 1024 * 1024
MAX_JOBS = 10_000


def _safe_job_dir(job_id: str, index: int) -> str:
    """Turn a manifest-supplied job id into one safe path segment.

    Manifest files can come from a build step or an untrusted repository, so a
    job id like ``../../etc`` must never escape the manifest folder.
    """
    name = _NAME_UNSAFE.sub("-", job_id).strip("-._")
    return name or f"job-{index + 1}"


class BatchError(RuntimeError):
    """Raised when a batch manifest cannot be parsed or executed."""


def _job_output_dir(job: Any, index: int, job_dirs: list[str]) -> Any:
    if isinstance(job, dict):
        return job.get("output_dir", f"build/{job_dirs[index]}")
    return f"build/{job_dirs[index]}"


def _effective_workers(engine: DiagramPipeline, jobs: list[Any], job_dirs: list[str], requested: int) -> int:
    """Clamp concurrency to what is safe for this pipeline and manifest."""
    if requested < 1:
        raise BatchError("workers must be at least 1")
    # 超过上游名额的线程只会排队，排满 queue_timeout 后变成 ExtractionBusy。
    # 缓存装饰器包了一层时 limiter 在 inner 上。
    extractor = engine.extractor
    limiter = getattr(extractor, "limiter", None) or getattr(getattr(extractor, "inner", None), "limiter", None)
    if limiter is not None:
        requested = min(requested, limiter.limit)
    # 两个任务写同一个输出目录时结果取决于完成顺序，退回串行。默认目录
    # （build/<安全 id>）也要算进来：显式写 build/a 与 id=a 的默认目录是同一个。
    outputs = []
    for index, job in enumerate(jobs):
        raw = _job_output_dir(job, index, job_dirs)
        text = os.fspath(raw) if isinstance(raw, (str, os.PathLike)) else str(raw)
        outputs.append(os.path.normcase(os.path.normpath(text)))
    return 1 if len(set(outputs)) != len(outputs) else requested


def run_manifest(
    manifest_path: str | Path,
    *,
    pipeline: DiagramPipeline | None = None,
    continue_on_error: bool = False,
    allowed_root: str | Path | None = None,
    cache: Any = None,
    workers: int = 1,
) -> dict[str, Any]:
    """Run jobs declared in a JSON manifest.

    Relative paths are resolved from the manifest folder. When ``allowed_root``
    is provided, inputs and outputs must stay within that directory. Omitting it
    preserves the legacy trusted-manifest behaviour; the CLI always supplies the
    manifest folder as its default boundary. ``cache`` is forwarded to the
    default ``DiagramPipeline`` when ``pipeline`` is not supplied (the CLI
    passes the local ``DirCache`` unless ``--no-cache``).
    """
    manifest_file = Path(manifest_path).resolve()
    root = Path(allowed_root).resolve() if allowed_root is not None else None
    try:
        with manifest_file.open("rb") as handle:
            raw = handle.read(MAX_MANIFEST_BYTES + 1)
        if len(raw) > MAX_MANIFEST_BYTES:
            raise BatchError(f"Manifest exceeds the {MAX_MANIFEST_BYTES} byte limit")
        manifest = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BatchError(f"Cannot read manifest '{manifest_file}': {exc}") from exc
    if not isinstance(manifest, dict) or not isinstance(manifest.get("jobs"), list):
        raise BatchError("Manifest must be an object containing a jobs array")
    if len(manifest["jobs"]) > MAX_JOBS:
        raise BatchError(f"Manifest exceeds the {MAX_JOBS} job limit")
    if manifest.get("manifest_version", 1) != 1:
        raise BatchError(f"Unsupported manifest_version: {manifest.get('manifest_version')!r}")

    declared = [
        str(job["id"]) if isinstance(job, dict) and "id" in job else f"job-{index + 1}"
        for index, job in enumerate(manifest["jobs"])
    ]
    duplicates = sorted(item for item, count in Counter(declared).items() if count > 1)
    if duplicates:
        raise BatchError(f"Duplicate job id(s): {', '.join(duplicates)}")
    # Distinct ids can still sanitise to one directory ("g/one" and "g-one"),
    # which would let the later job silently overwrite the earlier artifacts.
    job_dirs = [_safe_job_dir(job_id, index) for index, job_id in enumerate(declared)]
    collisions = sorted(item for item, count in Counter(job_dirs).items() if count > 1)
    if collisions:
        raise BatchError(f"Job ids map to the same output directory: {', '.join(collisions)}")

    engine = pipeline or DiagramPipeline(cache=cache)

    def run_one(index: int, job: Any) -> dict[str, Any]:
        job_id = declared[index]
        try:
            if not isinstance(job, dict):
                raise BatchError("Job must be a JSON object")
            output_dir = _resolve(
                manifest_file.parent,
                _job_output_dir(job, index, job_dirs),
                root,
            )
            formats = job.get("formats", ["canvas", "mermaid"])
            # `layout` is the same JSON object the CLI takes as --layout and HTTP
            # takes as "layout"; the pipeline validates it before rendering.
            layout_options = job.get("layout")
            if "graph" in job:
                if not isinstance(job["graph"], str):
                    raise BatchError("Job.graph must be a path string")
                basename = job.get("basename")
                graph_path = _resolve(manifest_file.parent, job["graph"], root)
                graph = load_graph(graph_path)
                result = engine.render(
                    graph,
                    formats=formats,
                    output_dir=output_dir,
                    basename=basename,
                    layout_options=layout_options,
                )
                graph_name = f"{slugify(basename)}.graph.json" if basename else "graph.json"
                saved_graph = output_dir / graph_name
                if saved_graph.exists():
                    result.warnings.append(f"产物已覆盖：{saved_graph.name}")
                write_text_atomic(saved_graph, json.dumps(graph, ensure_ascii=False, indent=2) + "\n")
                result.graph_path = str(saved_graph.resolve())
            elif "images" in job:
                if not isinstance(job["images"], list) or not job["images"]:
                    raise BatchError("Job.images must be a non-empty array")
                if any(not isinstance(item, str) for item in job["images"]):
                    raise BatchError("Job.images must contain file path strings")
                images = [_resolve(manifest_file.parent, item, root) for item in job["images"]]
                merge_options = job.get("merge")
                force_refresh = job.get("force_refresh", False)
                if not isinstance(force_refresh, bool):
                    raise BatchError("Job.force_refresh must be a boolean")
                result = engine.run(
                    images,
                    title=job.get("title"),
                    kind=job.get("kind", "auto"),
                    formats=formats,
                    output_dir=output_dir,
                    basename=job.get("basename"),
                    merge=merge_options,
                    direction=job.get("direction"),
                    matrix_type=job.get("matrix_type"),
                    force_refresh=force_refresh,
                    layout_options=layout_options,
                )
            else:
                raise BatchError("Job must define either graph or images")
            graph = result.graph
            return {
                "id": job_id,
                "status": "success",
                "title": graph.get("title"),
                "kind": graph.get("kind"),
                "output_paths": result.output_paths,
                "graph_path": result.graph_path,
                "merged_image": result.merged_image,
                "warnings": result.warnings,
            }
        except Exception as exc:  # noqa: BLE001 - 单个 job 失败要记进报告并继续跑下一个任务
            return {"id": job_id, "status": "error", "error": str(exc)}

    jobs = manifest["jobs"]
    workers = _effective_workers(engine, jobs, job_dirs, workers)
    done: dict[int, dict[str, Any]] = {}
    if workers == 1:
        for index, job in enumerate(jobs):
            done[index] = run_one(index, job)
            if done[index]["status"] == "error" and not continue_on_error:
                break
    else:
        engine.registry.list()  # 插件发现不是线程安全的，开线程前做完
        queue = iter(enumerate(jobs))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            running = {pool.submit(run_one, i, job): i for i, job in islice(queue, workers)}
            stop = False
            while running:
                finished, _ = wait(running, return_when=FIRST_COMPLETED)
                for future in finished:
                    index = running.pop(future)
                    done[index] = future.result()
                    stop = stop or (done[index]["status"] == "error" and not continue_on_error)
                if not stop:
                    # 只按空位补交：失败后不再开始新的付费任务。
                    for i, job in islice(queue, workers - len(running)):
                        running[pool.submit(run_one, i, job)] = i
    results = [done[index] for index in sorted(done)]

    return {
        "manifest": str(manifest_file),
        "total": len(manifest["jobs"]),
        "succeeded": sum(item["status"] == "success" for item in results),
        "failed": sum(item["status"] == "error" for item in results),
        "skipped": len(manifest["jobs"]) - len(results),
        "results": results,
    }


def _resolve(base: Path, value: str | Path, root: Path | None) -> Path:
    if not isinstance(value, (str, Path)):
        raise BatchError("Manifest paths must be strings")
    path = Path(value)
    resolved = path.resolve() if path.is_absolute() else (base / path).resolve()
    if root is not None:
        try:
            resolved.relative_to(root)
        except ValueError as exc:
            raise BatchError(f"Manifest path escapes allowed root '{root}': {value}") from exc
    return resolved
