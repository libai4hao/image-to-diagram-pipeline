"""Renderer extension registry for downstream projects.

Plugins are deliberately small: a renderer receives the validated graph JSON
object and returns a text artifact. Register custom output formats at process
startup, before calling ``render_graph``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .render_canvas import dumps_canvas
from .render_mermaid import render_mermaid

Renderer = Callable[[dict[str, Any]], str]


class RendererRegistrationError(ValueError):
    """Raised when a renderer is registered with invalid or conflicting data."""


@dataclass(frozen=True)
class RendererSpec:
    name: str
    extension: str
    render: Callable
    builtin: bool = False
    wants_layout: bool = False  # True -> render(graph, layout)


def _canvas_render(graph: dict[str, Any], plan: Any) -> str:
    return dumps_canvas(graph, plan)


_RENDERERS: dict[str, RendererSpec] = {
    "canvas": RendererSpec("canvas", ".canvas", _canvas_render, builtin=True, wants_layout=True),
    "mermaid": RendererSpec("mermaid", ".md", render_mermaid, builtin=True),
}


def register_renderer(
    name: str,
    renderer: Renderer,
    *,
    extension: str | None = None,
    replace: bool = False,
) -> None:
    """Register a custom format, e.g. ``drawio`` or a project's own format.

    The callback must accept a validated graph dictionary and return text.
    The extension must include a leading dot. Built-ins cannot be replaced
    unless ``replace=True`` is explicitly supplied.
    """
    key = name.strip().lower()
    if not key or not key.replace("-", "").replace("_", "").isalnum():
        raise RendererRegistrationError("Renderer name must be an alphanumeric slug")
    if not callable(renderer):
        raise RendererRegistrationError("renderer must be callable")
    suffix = extension or f".{key}"
    if not suffix.startswith(".") or suffix in {".", ".."} or "/" in suffix or "\\" in suffix:
        raise RendererRegistrationError("extension must be a simple suffix beginning with '.'")
    if key in _RENDERERS and not replace:
        raise RendererRegistrationError(f"Renderer already registered: {key}")
    for existing in _RENDERERS.values():
        if existing.name == key:
            continue
        if existing.extension.lower() == suffix.lower():
            raise RendererRegistrationError(
                f"Extension '{suffix}' is already used by renderer '{existing.name}'"
            )
    _RENDERERS[key] = RendererSpec(key, suffix, renderer, builtin=False)


def unregister_renderer(name: str) -> None:
    """Remove a custom renderer. Built-in renderers are protected."""
    key = name.strip().lower()
    spec = _RENDERERS.get(key)
    if spec is None:
        return
    if spec.builtin:
        raise RendererRegistrationError(f"Cannot unregister built-in renderer: {key}")
    del _RENDERERS[key]


def get_renderer(name: str) -> RendererSpec:
    try:
        return _RENDERERS[name.strip().lower()]
    except KeyError as exc:
        raise RendererRegistrationError(
            f"Unknown renderer '{name}'. Available: {', '.join(sorted(_RENDERERS))}"
        ) from exc


def list_renderers() -> tuple[str, ...]:
    return tuple(sorted(_RENDERERS))
