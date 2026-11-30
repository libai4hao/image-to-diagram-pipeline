"""Raster helpers shared by screenshot merging and vision-model upload."""

from __future__ import annotations

from PIL import Image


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
