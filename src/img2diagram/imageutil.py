"""Raster helpers shared by screenshot merging and vision-model upload."""

from __future__ import annotations

from pathlib import Path

from PIL import Image

__all__ = [
    "DEFAULT_RASTER_MAX_BYTES",
    "DEFAULT_RASTER_MAX_PIXELS",
    "flatten_to_rgb",
    "preflight_raster",
]

# Canonical per-file raster budget shared by the vision upload path and
# screenshot merging, so raising a cap on one side cannot silently leave the
# other behind (the two used to keep independent copies of the same numbers).
DEFAULT_RASTER_MAX_BYTES = 50 * 1024 * 1024
DEFAULT_RASTER_MAX_PIXELS = 40_000_000


def flatten_to_rgb(image: Image.Image) -> Image.Image:
    """Return an RGB copy, compositing any transparency onto white.

    ``image.convert("RGB")`` paints transparent pixels black, which turns a
    transparent diagram export (black strokes on alpha) into black on black.
    """
    if image.mode == "RGB":
        return image.copy()
    rgba = image.convert("RGBA")
    backdrop = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    return Image.alpha_composite(backdrop, rgba).convert("RGB")


def preflight_raster(path: Path, *, max_bytes: int, max_pixels: int) -> int:
    """Validate a readable raster image and return its pixel count.

    Shared by the vision upload path and screenshot merging, which used to keep
    two near-identical private copies with their own limit constants: raising the
    cap on one side silently left the other behind. Both must reject an empty,
    oversized or undecodable file before a paid call or a large buffer.
    """
    if not path.is_file():
        raise FileNotFoundError(f"Input image does not exist: {path}")
    size = path.stat().st_size
    if size == 0:
        raise ValueError(f"Input image is empty: {path}")
    if size > max_bytes:
        raise ValueError(f"Input image exceeds the {max_bytes // (1024 * 1024)} MiB per-file limit: {path}")
    try:
        with Image.open(path) as image:
            pixels = image.width * image.height
            # Header-only Image.open() lets truncated files pass; verify() here
            # keeps bad input in the InputError/400 preflight contract.
            image.verify()
    except (OSError, SyntaxError, IndexError, ValueError, Image.DecompressionBombError) as exc:
        raise ValueError(f"Input is not a supported readable raster image: {path}") from exc
    if pixels > max_pixels:
        raise ValueError(f"Input image exceeds the {max_pixels} pixel budget: {path}")
    return pixels
