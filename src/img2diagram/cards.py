"""Single source of truth for what goes inside a mindmap card.

Layout measures card heights from these lines and Canvas renders the same
lines (with Markdown escaping). Keeping one builder means a folded subtree, a
"备注：" child note or a card's own description can never be counted in layout
but rendered differently — the class of bug behind the hybrid root height fix.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .model import Node

HEADING = "heading"
ITEM = "item"
NOTE = "note"
DESCRIPTION = "description"


@dataclass(frozen=True)
class CardLine:
    kind: str
    depth: int
    text: str


def card_lines(
    node: Node | Mapping[str, Any],
    children: Mapping[str, Sequence[Node]],
    *,
    mode: str = "branch",
    independent_ids: set[str] | frozenset[str] = frozenset(),
) -> list[CardLine]:
    """Build the card content for a mindmap node.

    ``mode`` selects the card granularity:
    - ``title``: heading only (the root card in tree layouts);
    - ``node``: heading plus the node's own description;
    - ``branch``: heading, the whole descendant subtree, own description;
    - ``hybrid``: like ``branch``, but skips subtrees rooted at independent
      nodes (they have cards of their own).
    """
    lines = [CardLine(HEADING, 0, str(node["label"]))]
    if mode == "title":
        return lines
    if mode in {"branch", "hybrid"}:
        stop_ids: set[str] | frozenset[str] = independent_ids if mode == "hybrid" else frozenset()
        stack: list[tuple[Node, int]] = [
            (child, 0) for child in reversed(children[node["id"]]) if child["id"] not in stop_ids
        ]
        while stack:
            child, depth = stack.pop()
            lines.append(CardLine(ITEM, depth, str(child["label"])))
            if child.get("description"):
                lines.append(CardLine(NOTE, depth + 1, str(child["description"])))
            for grandchild in reversed(children[child["id"]]):
                if grandchild["id"] not in stop_ids:
                    stack.append((grandchild, depth + 1))
    if node.get("description"):
        lines.append(CardLine(DESCRIPTION, 0, str(node["description"])))
    return lines


def measure_text(lines: Sequence[CardLine]) -> str:
    """Plain-text body handed to ``TextMeasurer.card_size`` (heading excluded)."""
    parts: list[str] = []
    for line in lines[1:]:
        if line.kind == ITEM:
            parts.append("  " * line.depth + line.text)
        elif line.kind == NOTE:
            parts.append("  " * line.depth + "备注：" + line.text)
        elif line.kind == DESCRIPTION:
            parts.append(line.text)
    return "\n".join(parts)


def markdown_lines(lines: Sequence[CardLine], escape: Callable[..., str]) -> list[str]:
    """Render the same card lines as Canvas Markdown (``escape`` escapes text)."""
    rendered: list[str] = []
    for line in lines:
        if line.kind == HEADING:
            rendered.append(f"# {escape(line.text)}")
        elif line.kind == ITEM:
            rendered.append("  " * line.depth + f"- {escape(line.text, single_line=True)}")
        elif line.kind == NOTE:
            rendered.append("  " * line.depth + f"  - 备注：{escape(line.text, single_line=True)}")
        elif line.kind == DESCRIPTION:
            rendered.extend(["", escape(line.text)])
    return rendered
