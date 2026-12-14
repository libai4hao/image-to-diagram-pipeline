"""Review round 4: merge option validation rejects bad manifests before any paid call."""

from pathlib import Path

import pytest
from PIL import Image

from img2diagram.pipeline import DiagramPipeline, InputError, PipelineConfig


@pytest.fixture
def two_pngs(tmp_path: Path) -> list[Path]:
    first = tmp_path / "a.png"
    second = tmp_path / "b.png"
    for path in (first, second):
        Image.new("RGB", (8, 8), "white").save(path, format="PNG")
    return [first, second]


@pytest.fixture
def extract_stub(monkeypatch: pytest.MonkeyPatch) -> tuple[list[int], dict]:
    """Intercept the paid call: (call markers, mutable stub return value)."""
    calls: list[int] = []
    state: dict = {"graph": {}}
    monkeypatch.setattr(
        "img2diagram.pipeline.extract_graph",
        lambda *a, **k: calls.append(1) or state["graph"],
    )
    return calls, state


def test_unknown_merge_option_is_rejected_before_the_paid_call(
    two_pngs: list[Path], extract_stub: tuple[list[int], dict], tmp_path: Path
):
    calls, _ = extract_stub
    with pytest.raises(InputError, match=r"Unknown merge option.*nope"):
        DiagramPipeline(PipelineConfig(model="m")).run(
            two_pngs,
            merge={"offset": (0, 0), "nope": 1},
            output_dir=tmp_path / "out",
        )

    assert calls == []


def test_merge_options_must_be_a_mapping(two_pngs: list[Path], extract_stub: tuple[list[int], dict], tmp_path: Path):
    calls, _ = extract_stub
    with pytest.raises(InputError, match="must be a mapping"):
        DiagramPipeline(PipelineConfig(model="m")).run(
            two_pngs,
            merge="offset",
            output_dir=tmp_path / "out",
        )

    assert calls == []


def test_known_merge_options_still_pass_validation(
    two_pngs: list[Path], extract_stub: tuple[list[int], dict], tmp_path: Path
):
    calls, state = extract_stub
    state["graph"] = {
        "schema_version": "1.0",
        "title": "t",
        "kind": "graph",
        "nodes": [{"id": "a", "label": "A"}],
        "edges": [],
    }

    result = DiagramPipeline(PipelineConfig(model="m")).run(
        two_pngs,
        merge={"offset": (0, 0)},
        output_dir=tmp_path / "out",
    )

    assert calls == [1]
    assert result.merged_image is not None
