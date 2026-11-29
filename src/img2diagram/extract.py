"""Vision-model extraction through an OpenAI-compatible Chat Completions API."""

from __future__ import annotations

import base64
import json
import mimetypes
import os
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError

try:
    import requests
except ModuleNotFoundError:  # 只做 canvas/mermaid 导出时不必安装 requests
    requests = None

REQUESTS_AVAILABLE = requests is not None


SYSTEM_PROMPT = """You convert diagrams in images into faithful structured graphs.
Do not invent missing labels or silently correct the source. Preserve the
source language, hierarchy, sequence, branch relationships, and visible labels.
When several screenshots overlap, merge them mentally, deduplicate repeated
content, and use the clearest occurrence of each label. If a word is uncertain,
mark it in `uncertain` rather than guessing. Return JSON only, without Markdown
fences. Use the schema described by the user prompt.
"""


def _image_data_url(path: Path) -> str:
    if not path.is_file():
        raise FileNotFoundError(f"Input image does not exist: {path}")
    size = path.stat().st_size
    if size == 0:
        raise ValueError(f"Input image is empty: {path}")
    if size > 50 * 1024 * 1024:
        raise ValueError(f"Input image exceeds the 50 MiB per-file limit: {path}")
    try:
        with Image.open(path) as image:
            image_format = image.format
            image.verify()
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError(f"Input is not a supported readable raster image: {path}") from exc
    # Trust the decoded raster format over the file extension: a PNG renamed to
    # .jpg must not be advertised to the model as image/jpeg.
    mime = Image.MIME.get(image_format or "") or mimetypes.guess_type(path.name)[0] or "image/png"
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def extract_graph(
    images: Iterable[Path],
    title: str | None = None,
    kind: str = "auto",
    base_url: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
    timeout: float = 300.0,
    verify_tls: bool = True,
) -> dict[str, Any]:
    """Extract a graph using any OpenAI-compatible multimodal endpoint.

    Environment variables: OPENAI_BASE_URL, OPENAI_API_KEY, OPENAI_MODEL.
    Compatible local endpoints (for example, Ollama's OpenAI-compatible API)
    can be supplied through OPENAI_BASE_URL.
    """
    base_url = (base_url or os.getenv("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
    api_key = api_key or os.getenv("OPENAI_API_KEY") or "ollama"
    model = model or os.getenv("OPENAI_MODEL")
    if not model:
        raise RuntimeError("Set OPENAI_MODEL before running image extraction")

    paths = [Path(p) for p in images]
    if not paths:
        raise ValueError("At least one image is required")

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
                "items": ["exact visible list item text, without inferred corrections"]
            }
        ],
        "root": "root node id (mindmap only)",
        "direction": "LR | RL | TB | BT (process/graph only)",
        "nodes": [
            {
                "id": "stable_snake_case_id",
                "label": "exact visible text",
                "parent": "parent id (mindmap only; root has null)",
                "order": 0,
                "description": "optional source note",
                "color": "optional Obsidian Canvas color 1-6",
                "x": "optional approximate Canvas x coordinate in pixels",
                "y": "optional approximate Canvas y coordinate in pixels",
                "width": "optional approximate node width in pixels",
                "height": "optional approximate node height in pixels",
            }
        ],
        "edges": [
            {"from": "source node id", "to": "target node id", "label": "optional edge label"}
        ],
        "uncertain": ["text or relationship that cannot be read confidently"],
    }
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
        "When node positions are visible and can be estimated, include x/y/width/height "
        "as approximate pixel coordinates using the original image canvas as reference. "
        "Return exactly this JSON shape (optional fields may be omitted):\n"
        + json.dumps(schema, ensure_ascii=False, indent=2)
    )
    content: list[dict[str, Any]] = [{"type": "text", "text": instruction}]
    for path in paths:
        content.append({"type": "image_url", "image_url": {"url": _image_data_url(path)}})

    if requests is None:
        raise RuntimeError(
            "Vision extraction requires the 'requests' package: "
            "pip install 'image-to-diagram-pipeline[extract]'"
        )
    response = requests.post(
        f"{base_url}/chat/completions",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={
            "model": model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": content},
            ],
            "response_format": {"type": "json_object"},
        },
        timeout=timeout,
        verify=verify_tls,
    )
    response.raise_for_status()
    payload = response.json()
    text = payload["choices"][0]["message"]["content"]
    try:
        graph = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Vision model did not return valid JSON: {text[:800]}") from exc
    return graph
