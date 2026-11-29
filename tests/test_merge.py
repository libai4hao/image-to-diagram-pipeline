from pathlib import Path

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
