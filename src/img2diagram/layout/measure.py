"""Text measurement for card sizing.

The default measurer is a deliberately conservative heuristic, not a font
renderer: Obsidian's font, theme and platform vary, so we estimate generously
and expose ``text_scale`` for calibration. Layout and rendering must share one
measurer instance or "what layout computed" and "what the card shows" drift.

Calibrated defaults (0.4.0): 16px font, 1.5 line height, 12px padding, heading
lines at 1.3x, a half-height blank line between heading and description, and a
1.1 safety factor. They keep every committed sample at its default box size;
genuinely long content grows the card.
"""

from __future__ import annotations

import math
import unicodedata
from typing import Protocol


class TextMeasurer(Protocol):
    def card_size(
        self, label: str, description: str = "", *, width: int, heading: bool = True
    ) -> tuple[int, int]:
        """Return (width, height) needed to show the text without overflow."""
        ...


class HeuristicMeasurer:
    """East-Asian-aware greedy wrap estimate; no font files required."""

    def __init__(
        self,
        font_px: float = 16.0,
        line_height: float = 1.5,
        padding: int = 12,
        heading_scale: float = 1.3,
        text_scale: float = 1.1,
    ) -> None:
        self.font_px = font_px
        self.line_height = line_height
        self.padding = padding
        self.heading_scale = heading_scale
        self.text_scale = text_scale

    def _char_width(self, ch: str) -> float:
        return self.font_px * (
            1.0 if unicodedata.east_asian_width(ch) in {"W", "F"} else 0.55
        )

    def _line_count(self, text: str, usable: float) -> int:
        lines = 0
        for paragraph in str(text).split("\n"):
            if not paragraph:
                lines += 1
                continue
            used = 0.0
            count = 1
            for ch in paragraph:
                w = self._char_width(ch)
                if used + w > usable and used > 0:
                    count += 1
                    used = 0.0
                used += w
            lines += count
        return max(1, lines)

    def card_size(
        self, label: str, description: str = "", *, width: int, heading: bool = True
    ) -> tuple[int, int]:
        usable = max(width - 2 * self.padding, self.font_px)
        line_px = self.font_px * self.line_height
        head_px = line_px * (self.heading_scale if heading else 1.0)
        height = self._line_count(label, usable) * head_px
        if description:
            height += line_px * 0.5  # blank line between heading and body
            height += self._line_count(description, usable) * line_px
        height = (height + 2 * self.padding) * self.text_scale
        return width, math.ceil(height)


class FontMeasurer:
    """Optional Pillow-based measurer for callers who ship a known font.

    Not the default: font files differ across machines, so the heuristic stays
    the portable baseline. Requires a readable TTF/OTF path.
    """

    def __init__(self, font_path: str, font_px: int = 16, **kwargs) -> None:
        from PIL import ImageFont

        self.font = ImageFont.truetype(font_path, font_px)
        self.font_px = float(font_px)
        self._fallback = HeuristicMeasurer(font_px=font_px, **kwargs)

    def _line_count(self, text: str, usable: float) -> int:
        lines = 0
        for paragraph in str(text).split("\n"):
            if not paragraph:
                lines += 1
                continue
            used = 0.0
            count = 1
            for ch in paragraph:
                w = self.font.getlength(ch)
                if used + w > usable and used > 0:
                    count += 1
                    used = 0.0
                used += w
            lines += count
        return max(1, lines)

    def card_size(
        self, label: str, description: str = "", *, width: int, heading: bool = True
    ) -> tuple[int, int]:
        usable = max(width - 2 * self._fallback.padding, self.font_px)
        line_px = self.font_px * self._fallback.line_height
        head_px = line_px * (self._fallback.heading_scale if heading else 1.0)
        height = self._line_count(label, usable) * head_px
        if description:
            height += line_px * 0.5
            height += self._line_count(description, usable) * line_px
        height = (height + 2 * self._fallback.padding) * self._fallback.text_scale
        return width, math.ceil(height)
