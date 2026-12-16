# -*- coding: utf-8 -*-
"""nhentai.build_pdf：正式環境踩過的圖片格式都要能轉成 PDF。

對應 bot.log 的實際事故：
- 10/27：JPEG 的 EXIF 旋轉值是 0 → img2pdf「Invalid rotation (0)」
- 10/28、12/11：透明 WebP → img2pdf AlphaChannelError
以前一頁轉不了整本就失敗；現在壞頁轉白底 JPEG，真的讀不了的頁跳過。
"""
import pytest
from PIL import Image

from cogs.nhentai import build_pdf


def _page_count(pdf_path):
    data = open(pdf_path, "rb").read()
    return data.count(b"/Type /Page") - data.count(b"/Type /Pages")


@pytest.fixture
def images(tmp_path):
    def save(name, img, fmt, **kw):
        p = tmp_path / name
        img.save(p, fmt, **kw)
        return str(p)

    pal = Image.new("P", (60, 80), 1)
    pal.putpalette([255, 255, 255, 0, 128, 0] + [0] * 762)
    exif = Image.Exif()
    exif[0x0112] = 0  # Orientation = 0（規格外的值，正式環境真的遇過）
    broken = tmp_path / "00006.jpg"
    broken.write_bytes(b"not an image at all")
    return {
        "jpeg": save("00001.jpg", Image.new("RGB", (60, 80), (200, 30, 30)), "JPEG"),
        "alpha_png": save("00002.png", Image.new("RGBA", (60, 80), (0, 0, 255, 120)), "PNG"),
        "palette_transparency": save("00003.png", pal, "PNG", transparency=0),
        "rotation_0": save("00004.jpg", Image.new("RGB", (60, 80), (10, 10, 10)), "JPEG", exif=exif.tobytes()),
        "alpha_webp": save("00005.webp", Image.new("RGBA", (60, 80), (0, 200, 0, 60)), "WEBP"),
        "broken": str(broken),
    }


@pytest.mark.parametrize("kind", ["alpha_png", "palette_transparency", "rotation_0", "alpha_webp"])
def test_problem_page_still_converts(images, tmp_path, kind):
    out = tmp_path / "out.pdf"
    build_pdf([images["jpeg"], images[kind]], str(out))
    assert _page_count(out) == 2


def test_unreadable_page_is_skipped_not_fatal(images, tmp_path):
    out = tmp_path / "out.pdf"
    order = ["jpeg", "alpha_png", "palette_transparency", "rotation_0", "alpha_webp", "broken"]
    build_pdf([images[k] for k in order], str(out))
    assert _page_count(out) == 5


def test_all_pages_unreadable_raises(images, tmp_path):
    with pytest.raises(ValueError):
        build_pdf([images["broken"]], str(tmp_path / "out.pdf"))
