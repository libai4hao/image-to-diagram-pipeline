from pathlib import Path

import pytest
from PIL import Image

from img2diagram.merge import merge_pair

ROOT = Path(__file__).resolve().parents[1]


def test_two_linux_screenshots_merge_with_known_offset(tmp_path):
    inputs = ROOT / "samples/linux-roadmap/inputs"
    output = tmp_path / "merged.png"
    offset = merge_pair(
        inputs / "Linux学习路线1.PNG",
        inputs / "Linux学习路线2.PNG",
        output,
        offset=(52, 207),
        prefer_second_from_y=593,
        clear_uncovered=True,
        crop_bottom=30,
    )
    assert offset == (52, 207)
    with Image.open(output) as image:
        assert image.size == (1329, 930)
        assert image.getpixel((0, 900)) == (252, 251, 233)
        assert image.getpixel((1310, 10)) == (252, 251, 233)


def test_merge_rejects_overwriting_an_input(tmp_path):
    first = tmp_path / "first.png"
    second = tmp_path / "second.png"
    Image.new("RGB", (8, 8), "red").save(first)
    Image.new("RGB", (8, 8), "blue").save(second)
    original = first.read_bytes()

    with pytest.raises(ValueError, match="must not overwrite"):
        merge_pair(first, second, first, offset=(0, 0))

    assert first.read_bytes() == original


def test_merge_failure_preserves_existing_output_and_removes_temporary_file(tmp_path, monkeypatch):
    first = tmp_path / "first.png"
    second = tmp_path / "second.png"
    output = tmp_path / "merged.png"
    Image.new("RGB", (8, 8), "red").save(first)
    Image.new("RGB", (8, 8), "blue").save(second)
    output.write_bytes(b"existing-output")

    def fail_save(self, *args, **kwargs):
        raise OSError("simulated write failure")

    monkeypatch.setattr(Image.Image, "save", fail_save)
    with pytest.raises(OSError, match="simulated write failure"):
        merge_pair(first, second, output, offset=(0, 0))

    assert output.read_bytes() == b"existing-output"
    assert set(tmp_path.glob("*.png")) == {first, second, output}
