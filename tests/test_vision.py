import itertools
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from pilotlog.vision import detect_grid, extract, iter_images, make_reader


def ruled(xs, ys):
    image = Image.new("RGB", (xs[-1] + 20, ys[-1] + 20), "white")
    draw = ImageDraw.Draw(image)
    for x in xs:
        draw.line((x, ys[0], x, ys[-1]), fill="black", width=2)
    for y in ys:
        draw.line((xs[0], y, xs[-1], y), fill="black", width=2)
    return image


def test_grid():
    xs = [10, 70, 130, 190]
    ys = [10, 50, 90, 130, 170]
    actual_x, actual_y = detect_grid(ruled(xs, ys))
    assert len(actual_x) == len(xs)
    assert len(actual_y) == len(ys)
    assert all(abs(a - b) <= 1 for a, b in zip(actual_x, xs))
    assert all(abs(a - b) <= 1 for a, b in zip(actual_y, ys))
    with pytest.raises(ValueError, match="grid"):
        detect_grid(Image.new("RGB", (200, 200), "white"))


def test_extract_rows_blank_and_punctuation():
    xs, ys = [10, 100, 190], [10, 50, 90, 130]
    image = ruled(xs, ys)
    draw = ImageDraw.Draw(image)
    draw.text((20, 62), "1.0", fill="black")
    draw.text((110, 102), "1.0", fill="black")
    calls = []

    def reader(crop):
        assert crop.mode == "RGB"
        assert crop.getextrema()[0][0] < 255
        calls.append(crop)
        return "1.0", 0.9

    page = extract(
        image,
        {
            "fields": ["tail", "total"],
            "header_rows": 1,
            "total_rows": 1,
            "grid": {"x": xs, "y": ys},
        },
        reader,
    )
    assert page["size"] == list(image.size)
    assert len(calls) == 2
    assert [
        (c["row"], c["field"], c["kind"], c["raw"], c["confidence"])
        for c in page["cells"]
    ] == [
        (1, "tail", "flight", "1.0", 0.9),
        (1, "total", "flight", "", 1.0),
        (2, "total", "page_total", "1.0", 0.9),
    ]
    assert page["cells"][0]["bbox"] == [10, 50, 100, 90]


def test_extract_without_totals_and_reader_validation():
    image = Image.new("RGB", (100, 60), "white")
    ImageDraw.Draw(image).text((5, 5), "12", fill="black")
    layout = {
        "fields": ["extra"],
        "header_rows": 0,
        "total_rows": 0,
        "grid": {"x": [0, 100], "y": [0, 60]},
    }
    page = extract(image, layout, lambda crop: ("12", 0.7))
    assert page["cells"][0]["field"] == "extra"
    assert page["cells"][0]["row"] == 1
    with pytest.raises(ValueError, match="confidence"):
        extract(image, layout, lambda crop: ("12", float("nan")))
    with pytest.raises(ValueError, match="boundaries"):
        extract(image, {**layout, "grid": {"x": [0, 101], "y": [0, 60]}},
                lambda crop: ("", 1.0))


def test_images_and_exif(tmp_path):
    path = tmp_path / "rotated.jpg"
    image = Image.new("RGB", (30, 20), "white")
    exif = Image.Exif()
    exif[274] = 6
    image.save(path, exif=exif)
    pages = list(iter_images(path))
    assert pages[0][0] == 1
    assert pages[0][1].mode == "RGB"
    assert pages[0][1].size == (20, 30)
    assert list(iter_images(path, [])) == []
    with pytest.raises(ValueError, match="page"):
        list(iter_images(path, [2]))


def test_limits_and_invalid_input(tmp_path):
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not an image")
    with pytest.raises(ValueError):
        list(iter_images(bad))
    large = tmp_path / "large.png"
    with large.open("wb") as stream:
        stream.truncate(25 * 1024 * 1024 + 1)
    with pytest.raises(ValueError, match="25 MiB"):
        list(iter_images(large))


def test_pdf_scale_and_selection(tmp_path):
    pdfium = pytest.importorskip("pypdfium2")
    path = tmp_path / "sample.pdf"
    doc = pdfium.PdfDocument.new()
    try:
        page = doc.new_page(100, 80)
        page.close()
        doc.save(str(path))
    finally:
        doc.close()
    pages = list(iter_images(path, [1]))
    assert len(pages) == 1
    assert pages[0][1].size == (300, 240)
    assert pages[0][1].mode == "RGB"


FIXTURES = Path(__file__).resolve().parents[1] / "kit" / "fixtures"


def test_real_p02_grid():
    path = FIXTURES / "p02.png"
    if not path.exists():
        pytest.skip("kit/fixtures/p02.png is not installed")
    image = next(iter_images(path))[1]
    xs, ys = detect_grid(image)
    assert len(xs) == 9
    assert len(ys) == 15


@pytest.mark.parametrize("name", ["p02.png", "p01.png", "p03.png"])
def test_real_fixture_recognition(name):
    path = FIXTURES / name
    if not path.exists():
        pytest.skip(f"{name} is not installed")
    image = next(iter_images(path))[1]
    xs, ys = detect_grid(image)
    reader = make_reader()
    recognized = []
    # Pixel boundaries only; no fixture-specific semantic layout or labels.
    for top, bottom in itertools.pairwise(ys):
        for left, right in itertools.pairwise(xs):
            if right - left <= 6 or bottom - top <= 6:
                continue
            crop = image.crop((left + 2, top + 2, right - 2, bottom - 2))
            raw, confidence = reader(crop)
            assert isinstance(raw, str)
            assert 0.0 <= confidence <= 1.0
            if raw.strip():
                recognized.append(raw)
    assert recognized
