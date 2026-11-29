"""Merge overlapping screenshots using a translation or optional feature matching."""

from __future__ import annotations

import math
import os
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

RATIO_TEST = 0.72
MAX_INPUT_BYTES = 50 * 1024 * 1024
MAX_INPUT_PIXELS = 40_000_000
MAX_CANVAS_PIXELS = 80_000_000


def _preflight_image(path: Path) -> None:
    if not path.is_file():
        raise FileNotFoundError(f"Input image does not exist: {path}")
    if path.stat().st_size == 0:
        raise ValueError(f"Input image is empty: {path}")
    if path.stat().st_size > MAX_INPUT_BYTES:
        raise ValueError(f"Input image exceeds the {MAX_INPUT_BYTES} byte limit: {path}")
    try:
        with Image.open(path) as image:
            pixels = image.width * image.height
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError(f"Input is not a supported readable raster image: {path}") from exc
    if pixels > MAX_INPUT_PIXELS:
        raise ValueError(f"Input image exceeds the {MAX_INPUT_PIXELS} pixel budget: {path}")


def _load_flattened(path: Path) -> Image.Image:
    """Read an image, honour its EXIF orientation and flatten transparency.

    ``Image.open`` keeps the file handle; the context manager makes sure it is
    released. Converting RGBA straight to RGB would paint transparent pixels
    black, so transparent areas are composited onto white instead.
    """
    _preflight_image(path)
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source)
        if image.mode == "RGB":
            return image.copy()
        rgba = image.convert("RGBA")
        backdrop = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        return Image.alpha_composite(backdrop, rgba).convert("RGB")


def filter_ratio_matches(pairs: Sequence[Sequence[Any]], ratio: float = RATIO_TEST) -> list[Any]:
    """Apply Lowe's ratio test, tolerating neighbour lists shorter than two.

    OpenCV returns ``[best]`` (not ``[best, second]``) when a descriptor has
    only one neighbour; unpacking that pair blindly raises ``ValueError`` on
    sparse screenshots.
    """
    good: list[Any] = []
    for pair in pairs:
        if len(pair) < 2:
            continue
        best, second = pair[0], pair[1]
        if best.distance < ratio * second.distance:
            good.append(best)
    return good


def estimate_translation(image_a: Path, image_b: Path) -> tuple[int, int]:
    """Estimate where image_b should be placed relative to image_a.

    Requires the optional OpenCV dependency. ORB + RANSAC works best when the
    screenshots share substantial, sharp text/diagram overlap at similar zoom.
    For deterministic results, prefer an explicit --offset.
    """
    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise RuntimeError(
            "Automatic alignment requires OpenCV. Install with: pip install -e .[auto-stitch], or provide --offset X,Y."
        ) from exc

    _preflight_image(image_a)
    _preflight_image(image_b)

    def read_gray(path: Path) -> Any:
        # cv2.imread 在 Windows 上按本地代码页打开文件，中文/日文等非 ASCII
        # 路径会静默返回 None；先自己读字节再 imdecode 可以绕开文件名编码。
        buffer = np.fromfile(str(path), dtype=np.uint8)
        return cv2.imdecode(buffer, cv2.IMREAD_GRAYSCALE)

    a = read_gray(image_a)
    b = read_gray(image_b)
    if a is None or b is None:
        raise ValueError("Could not decode one of the input images")

    detector = cv2.ORB_create(nfeatures=12000, scaleFactor=1.2, nlevels=8)
    key_a, desc_a = detector.detectAndCompute(a, None)
    key_b, desc_b = detector.detectAndCompute(b, None)
    if desc_a is None or desc_b is None:
        raise RuntimeError("Not enough visual features to align the screenshots")

    matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
    pairs = matcher.knnMatch(desc_b, desc_a, k=2)
    good = filter_ratio_matches(pairs)
    if len(good) < 8:
        raise RuntimeError(f"Only {len(good)} matching features found; supply a manual --offset.")

    pts_b = np.float32([key_b[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
    pts_a = np.float32([key_a[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
    matrix, inliers = cv2.estimateAffinePartial2D(
        pts_b,
        pts_a,
        method=cv2.RANSAC,
        ransacReprojThreshold=3.5,
        maxIters=5000,
        confidence=0.995,
    )
    if matrix is None or inliers is None or int(inliers.sum()) < 6:
        raise RuntimeError("Could not find a reliable screenshot alignment")

    scale = (matrix[0, 0] ** 2 + matrix[1, 0] ** 2) ** 0.5
    rotation = abs(math.degrees(math.atan2(matrix[1, 0], matrix[0, 0])))
    if not 0.95 <= scale <= 1.05 or rotation > 2.0:
        raise RuntimeError(
            f"Images appear to have different zoom/rotation (scale={scale:.3f}, "
            f"rotation={rotation:.2f}°); crop or resize them first."
        )
    return round(float(matrix[0, 2])), round(float(matrix[1, 2]))


def merge_pair(
    image_a: Path,
    image_b: Path,
    output: Path,
    offset: tuple[int, int] | None = None,
    prefer_second_from_y: int | None = None,
    background: tuple[int, int, int] | None = None,
    clear_uncovered: bool = False,
    crop_bottom: int = 0,
) -> tuple[int, int]:
    """Place image_b over image_a after translation and save the combined canvas.

    offset means: top-left of B relative to top-left of A. Positive y moves B
    down; positive x moves B right. If prefer_second_from_y is set, pixels from
    B at/under that source-image y replace A in the overlap, useful when a
    lower capture is unobstructed while the first capture has subtitles/UI.
    """
    image_a, image_b, output = Path(image_a), Path(image_b), Path(output)
    _preflight_image(image_a)
    _preflight_image(image_b)
    for source in (image_a, image_b):
        if output.resolve() == source.resolve() or (output.exists() and os.path.samefile(output, source)):
            raise ValueError("Merge output must not overwrite an input image")
    if offset is None:
        offset = estimate_translation(image_a, image_b)
    dx, dy = offset
    if not isinstance(dx, int) or isinstance(dx, bool) or not isinstance(dy, int) or isinstance(dy, bool):
        raise TypeError("offset must contain two integers")
    a = _load_flattened(image_a)
    b = _load_flattened(image_b)
    min_x, min_y = min(0, dx), min(0, dy)
    max_x, max_y = max(a.width, dx + b.width), max(a.height, dy + b.height)
    canvas_width, canvas_height = max_x - min_x, max_y - min_y
    if canvas_width <= 0 or canvas_height <= 0 or canvas_width * canvas_height > MAX_CANVAS_PIXELS:
        raise ValueError(f"Merged canvas exceeds the {MAX_CANVAS_PIXELS} pixel budget")
    # Avoid a one-pixel frame/cursor at (0, 0); sample just inside the image.
    bg = background or a.getpixel((min(10, a.width - 1), min(10, a.height - 1)))
    canvas = Image.new("RGB", (canvas_width, canvas_height), bg)
    origin_a = (-min_x, -min_y)
    origin_b = (dx - min_x, dy - min_y)
    canvas.paste(a, origin_a)

    if prefer_second_from_y is None:
        canvas.paste(b, origin_b)
    else:
        y0 = max(0, int(prefer_second_from_y))
        if y0 >= b.height:
            raise ValueError("prefer_second_from_y must be within image_b")
        target_y = origin_b[1] + y0
        if clear_uncovered:
            # Optional cleanup for captures where the first screenshot has a
            # player overlay below the second capture's clean overlap. Only
            # use this when the uncovered strip contains no diagram content.
            canvas.paste(
                Image.new("RGB", (canvas.width, max(0, canvas.height - target_y)), bg),
                (0, target_y),
            )
        patch = b.crop((0, y0, b.width, b.height))
        canvas.paste(patch, (origin_b[0], target_y))

    if crop_bottom < 0 or crop_bottom >= canvas.height:
        raise ValueError("crop_bottom must be >= 0 and smaller than the merged image height")
    if crop_bottom:
        canvas = canvas.crop((0, 0, canvas.width, canvas.height - crop_bottom))
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=output.parent, suffix=".png")
    os.close(fd)
    try:
        canvas.save(temporary, format="PNG", optimize=True)
        os.replace(temporary, output)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return dx, dy
