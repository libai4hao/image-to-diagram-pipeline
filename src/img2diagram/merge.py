"""Merge overlapping screenshots using a translation or optional feature matching."""

from __future__ import annotations

from pathlib import Path
from typing import Optional, Tuple

from PIL import Image


def estimate_translation(image_a: Path, image_b: Path) -> Tuple[int, int]:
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
            "Automatic alignment requires OpenCV. Install with: "
            "pip install -e .[auto-stitch], or provide --offset X,Y."
        ) from exc

    a = cv2.imread(str(image_a), cv2.IMREAD_GRAYSCALE)
    b = cv2.imread(str(image_b), cv2.IMREAD_GRAYSCALE)
    if a is None or b is None:
        raise ValueError("Could not read one of the input images")

    detector = cv2.ORB_create(nfeatures=12000, scaleFactor=1.2, nlevels=8)
    key_a, desc_a = detector.detectAndCompute(a, None)
    key_b, desc_b = detector.detectAndCompute(b, None)
    if desc_a is None or desc_b is None:
        raise RuntimeError("Not enough visual features to align the screenshots")

    matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
    pairs = matcher.knnMatch(desc_b, desc_a, k=2)
    good = [m for m, n in pairs if m.distance < 0.72 * n.distance]
    if len(good) < 8:
        raise RuntimeError(
            f"Only {len(good)} matching features found; supply a manual --offset."
        )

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
    rotation = abs(float(__import__("math").degrees(__import__("math").atan2(
        matrix[1, 0], matrix[0, 0]
    ))))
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
    offset: Optional[Tuple[int, int]] = None,
    prefer_second_from_y: Optional[int] = None,
    background: Optional[Tuple[int, int, int]] = None,
    clear_uncovered: bool = False,
    crop_bottom: int = 0,
) -> Tuple[int, int]:
    """Place image_b over image_a after translation and save the combined canvas.

    offset means: top-left of B relative to top-left of A. Positive y moves B
    down; positive x moves B right. If prefer_second_from_y is set, pixels from
    B at/under that source-image y replace A in the overlap, useful when a
    lower capture is unobstructed while the first capture has subtitles/UI.
    """
    image_a, image_b, output = Path(image_a), Path(image_b), Path(output)
    if offset is None:
        offset = estimate_translation(image_a, image_b)
    dx, dy = offset
    a = Image.open(image_a).convert("RGB")
    b = Image.open(image_b).convert("RGB")
    min_x, min_y = min(0, dx), min(0, dy)
    max_x, max_y = max(a.width, dx + b.width), max(a.height, dy + b.height)
    # Avoid a one-pixel frame/cursor at (0, 0); sample just inside the image.
    bg = background or a.getpixel((min(10, a.width - 1), min(10, a.height - 1)))
    canvas = Image.new("RGB", (max_x - min_x, max_y - min_y), bg)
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
    canvas.save(output, format="PNG", optimize=True)
    return dx, dy
