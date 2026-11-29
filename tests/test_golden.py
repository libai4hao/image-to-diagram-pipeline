"""Byte-identity gate: compat layout must reproduce pre-0.4 output exactly.

Golden files under tests/golden were frozen from v0.3.3. M1/M2 refactors are
only accepted while these comparisons hold; intentional M3+ changes are covered
by the invariant tests and regenerated sample artifacts instead.
"""

from pathlib import Path

import golden_cases as gc
import pytest

from img2diagram import LayoutOptions
from img2diagram.render_canvas import dumps_canvas
from img2diagram.render_mermaid import render_mermaid

GOLDEN = Path(__file__).resolve().parent / "golden"
COMPAT = LayoutOptions.compat()


@pytest.mark.parametrize("name", sorted(gc.CASES))
def test_synthetic_canvas_matches_pre04_golden(name):
    expected = (GOLDEN / f"{name}.canvas").read_text(encoding="utf-8")
    assert dumps_canvas(gc.CASES[name], options=COMPAT) == expected


@pytest.mark.parametrize("name", sorted(gc.CASES))
def test_synthetic_mermaid_matches_pre04_golden(name):
    expected = (GOLDEN / f"{name}.md").read_text(encoding="utf-8")
    assert render_mermaid(gc.CASES[name]) == expected


@pytest.mark.parametrize("sample", gc.SAMPLES)
def test_sample_canvas_compat_matches_pre04_golden(sample):
    # 与冻结的 v0.3.3 样例字节比对；仓库内 samples/outputs 已按 0.4.0 新默认再生，
    # 由 test_docs_consistency 另行校验，二者判据不同。
    graph = gc.sample_graph(sample)
    expected = (GOLDEN / f"sample_{sample}.canvas").read_text(encoding="utf-8")
    assert dumps_canvas(graph, options=COMPAT) == expected
