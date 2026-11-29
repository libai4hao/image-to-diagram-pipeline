from pathlib import Path

import pytest
from PIL import Image, ImageDraw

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


def _textured_png(path: Path, size=(640, 480)) -> Path:
    """确定性随机方块：ORB 特征足够独特，比率检验不会因重复纹理失效。"""
    import random

    rng = random.Random(20261130)
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    for _ in range(220):
        left = rng.randrange(0, size[0] - 20)
        top = rng.randrange(0, size[1] - 20)
        right = left + rng.randrange(10, 90)
        bottom = top + rng.randrange(10, 90)
        draw.rectangle(
            [left, top, min(right, size[0]), min(bottom, size[1])],
            fill=(rng.randrange(256), rng.randrange(256), rng.randrange(256)),
            outline="black",
        )
    image.save(path)
    return path


def test_estimate_translation_handles_non_ascii_paths(tmp_path):
    """Windows 上 cv2.imread 读不了中文路径，必须走 np.fromfile + imdecode。"""
    pytest.importorskip("cv2")
    from img2diagram.merge import estimate_translation

    first = _textured_png(tmp_path / "架构图-第一张.png")
    second = tmp_path / "架构图-第二张.png"
    second.write_bytes(first.read_bytes())

    assert estimate_translation(first, second) == (0, 0)


def test_estimate_translation_reads_real_non_ascii_screenshots(tmp_path):
    """真实样例就是中文文件名，回归时直接跑一遍。"""
    pytest.importorskip("cv2")
    from img2diagram.merge import estimate_translation

    inputs = ROOT / "samples/linux-roadmap/inputs"
    dx, dy = estimate_translation(inputs / "Linux学习路线1.PNG", inputs / "Linux学习路线2.PNG")
    # 人工测量值为 (52, 207)：ORB 允许几像素误差，但不能是「读不到文件」
    assert abs(dx - 52) <= 8
    assert abs(dy - 207) <= 8
