"""Renderer extension registry for downstream projects.

The registry is an instance (``RendererRegistry``) so a service can freeze a
snapshot at startup while a caller keeps registering plugins on a child copy.
Module-level ``register_renderer`` / ``get_renderer`` / ``list_renderers`` remain
as process-wide convenience wrappers over ``DEFAULT_REGISTRY``.

Plugins are deliberately small: a renderer receives the validated graph JSON
object and returns a text artifact. Entry-point plugins (group
``img2diagram.renderers``) load lazily; a failure is recorded in ``load_errors``
and only surfaces when that format is requested, leaving other formats usable.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .render_canvas import dumps_canvas
from .render_mermaid import MERMAID_CAPABILITIES, render_mermaid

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
    accepts_warnings: bool = False  # True -> render(graph, warnings=list)
    capabilities: frozenset[str] = frozenset()  # fields rendered losslessly


def _canvas_render(graph: dict[str, Any], plan: Any) -> str:
    return dumps_canvas(graph, plan)


class RendererRegistry:
    """Mutable renderer table with inheritance (``child``) and ``freeze``."""

    def __init__(self, parent: RendererRegistry | None = None) -> None:
        self._renderers: dict[str, RendererSpec] = dict(parent._renderers) if parent else {}
        self.load_errors: dict[str, str] = dict(parent.load_errors) if parent else {}
        self._frozen = False
        self._loaded = parent._loaded if parent else False

    def child(self) -> RendererRegistry:
        return RendererRegistry(parent=self)

    def freeze(self) -> RendererRegistry:
        self._frozen = True
        return self

    def _check_mutable(self) -> None:
        if self._frozen:
            raise RendererRegistrationError("registry is frozen; register on a child() copy")

    def register(
        self,
        name: str,
        renderer: Renderer,
        *,
        extension: str | None = None,
        replace: bool = False,
        builtin: bool = False,
        wants_layout: bool = False,
        accepts_warnings: bool = False,
        capabilities: frozenset[str] = frozenset(),
    ) -> None:
        self._check_mutable()
        key = name.strip().lower()
        if not key or not key.replace("-", "").replace("_", "").isalnum():
            raise RendererRegistrationError("Renderer name must be an alphanumeric slug")
        if not callable(renderer):
            raise RendererRegistrationError("renderer must be callable")
        suffix = extension or f".{key}"
        if not suffix.startswith(".") or suffix in {".", ".."} or "/" in suffix or "\\" in suffix:
            raise RendererRegistrationError("extension must be a simple suffix beginning with '.'")
        if key in self._renderers and not replace:
            raise RendererRegistrationError(f"Renderer already registered: {key}")
        for existing in self._renderers.values():
            if existing.name == key:
                continue
            if existing.extension.lower() == suffix.lower():
                raise RendererRegistrationError(f"Extension '{suffix}' is already used by renderer '{existing.name}'")
        self._renderers[key] = RendererSpec(
            key,
            suffix,
            renderer,
            builtin=builtin,
            wants_layout=wants_layout,
            accepts_warnings=accepts_warnings,
            capabilities=frozenset(capabilities),
        )

    def unregister(self, name: str) -> None:
        self._check_mutable()
        key = name.strip().lower()
        spec = self._renderers.get(key)
        if spec is None:
            return
        if spec.builtin:
            raise RendererRegistrationError(f"Cannot unregister built-in renderer: {key}")
        del self._renderers[key]

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        try:
            from importlib.metadata import entry_points
        except ImportError:  # pragma: no cover
            return
        try:
            eps = entry_points(group="img2diagram.renderers")
        except Exception:  # noqa: BLE001 - 插件发现失败不应影响内置格式
            return
        for ep in eps:
            try:
                renderer = ep.load()
                self.register(ep.name, renderer)
            except Exception as exc:  # noqa: BLE001 - 隔离单个插件失败
                self.load_errors[ep.name.strip().lower()] = str(exc)

    def load_plugins(self) -> tuple[str, ...]:
        """Discover entry-point renderers now instead of on first use.

        Call this before :meth:`freeze` when the frozen registry is meant to be
        the complete snapshot: freezing first would record every plugin as a
        load failure because registration itself is what the freeze blocks.
        """
        self._ensure_loaded()
        return tuple(sorted(self._renderers))

    def get(self, name: str) -> RendererSpec:
        self._ensure_loaded()
        key = name.strip().lower()
        if key in self._renderers:
            return self._renderers[key]
        if key in self.load_errors:
            raise RendererRegistrationError(f"Renderer '{key}' failed to load: {self.load_errors[key]}")
        raise RendererRegistrationError(f"Unknown renderer '{name}'. Available: {', '.join(sorted(self._renderers))}")

    def list(self) -> tuple[str, ...]:
        self._ensure_loaded()
        return tuple(sorted(self._renderers))


DEFAULT_REGISTRY = RendererRegistry()
# Canvas nodes are plain text cards: JSON Canvas has no shape concept, so
# ``shape`` is deliberately absent here (it is Mermaid-only) rather than
# silently reported as lossless.
DEFAULT_REGISTRY.register(
    "canvas",
    _canvas_render,
    extension=".canvas",
    builtin=True,
    wants_layout=True,
    capabilities=frozenset({"label", "description", "edge_label", "coordinates", "undirected"}),
)
DEFAULT_REGISTRY.register(
    "mermaid",
    render_mermaid,
    extension=".md",
    builtin=True,
    accepts_warnings=True,
    capabilities=MERMAID_CAPABILITIES,
)


def register_renderer(
    name: str,
    renderer: Renderer,
    *,
    extension: str | None = None,
    replace: bool = False,
) -> None:
    """Register a custom format on the process-wide registry."""
    DEFAULT_REGISTRY.register(name, renderer, extension=extension, replace=replace)


def unregister_renderer(name: str) -> None:
    DEFAULT_REGISTRY.unregister(name)


def get_renderer(name: str) -> RendererSpec:
    return DEFAULT_REGISTRY.get(name)


def list_renderers() -> tuple[str, ...]:
    return DEFAULT_REGISTRY.list()
