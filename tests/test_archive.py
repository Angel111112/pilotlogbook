import json

import pytest

from pilotlog import archive as a


def put(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture
def dataset(tmp_path, monkeypatch):
    monkeypatch.setattr(a, "ROOT", tmp_path)
    base = tmp_path / "experiments"
    put(base / "initial/reference.json", {"1.01": "030", "1.02": None})
    put(base / "initial/predictions.json",
        {m: {"1.01": "030", "1.02": None} for m in a.ENGINES})
    put(base / "handwriting/reference-separators.json",
        {"1.01": ".030", "1.02": None})
    put(base / "handwriting/sample-index.json", {"01": "1.01", "02": "1.02"})
    for model in a.GPTS:
        put(base / f"handwriting/{model}.json", {"01": ".030", "02": None})
    return base


def test_score_null_zeros_and_literal():
    ref = {"1.01": ".030", "1.02": None, "1.03": "25"}
    answers = {
        "rapidocr": {"1.01": " 0,30 ", "1.02": "=1", "1.03": None},
        **{m: {"1.01": "30", "1.02": None, "1.03": "26"} for m in a.GPTS},
    }
    result = a.score(ref, answers)
    assert (result["denominator"], result["skipped"]) == (2, 1)
    assert result["models"]["rapidocr"]["digit"] == 1
    assert result["models"]["rapidocr"]["literal_exact"] == 0
    assert result["models"]["rapidocr"]["digit_error_ids"] == ["1.03"]
    assert result["common_wrong_ids"] == ["1.01", "1.03"]
    with pytest.raises(ValueError):
        a.score(ref, {"bad": {"1.01": "030"}})


def test_load_internal_ids(dataset):
    ref, answers = a.load()
    assert ref["1.01"] == ".030"
    assert answers[a.GPTS[0]] == {"1.01": ".030", "1.02": None}


@pytest.mark.parametrize("case", ["keys", "bijection", "duplicate", "type", "digits"])
def test_invalid_dataset(dataset, case):
    path = dataset / "handwriting/sample-index.json"
    if case == "keys":
        put(dataset / "handwriting/gpt-6-luna.json", {"01": ".030"})
    elif case == "bijection":
        put(path, {"01": "1.01", "02": "1.01"})
    elif case == "duplicate":
        path.write_text('{"01":"1.01","01":"1.02"}', encoding="utf-8")
    elif case == "type":
        put(dataset / "initial/reference.json", {"1.01": 30, "1.02": None})
    else:
        put(dataset / "initial/reference.json", {"1.01": "30", "1.02": None})
    with pytest.raises(ValueError):
        a.load()


def test_actual_files():
    ref, answers = a.load()
    assert len(ref) == 55
    assert set(answers) == set(a.ENGINES + a.GPTS)
    assert a.score(ref, answers)["denominator"] == sum(v is not None for v in ref.values())


def test_wrong_pdf(tmp_path):
    pdf = tmp_path / "wrong.pdf"
    pdf.write_bytes(b"not the public PDF")
    output = tmp_path / "review.xlsx"
    with pytest.raises(ValueError, match="SHA"):
        a.workbook(pdf, output)
    assert not output.exists()


def test_real_workbook(tmp_path):
    """Exercise the saved XLSX, its pixels and source on the public PDF."""
    import hashlib
    from io import BytesIO
    from zipfile import ZipFile

    from openpyxl import load_workbook
    from PIL import Image

    from experiments.initial.probe import PDF_SHA, samples
    from pilotlog.public import local_base

    pdf = local_base() / "samples/johnson.pdf"
    if not pdf.exists():
        pytest.skip("Public PDF is not installed locally")
    assert hashlib.sha256(pdf.read_bytes()).hexdigest() == PDF_SHA
    reference, answers = a.load()
    before = a.score(reference, answers)
    out = tmp_path / "review.xlsx"
    a.workbook(pdf, out)
    book = load_workbook(out)
    assert book.sheetnames == ["Слепая разметка", "Итоги", "REVIEW"]
    assert book.active.title == "Слепая разметка"
    blind, review = book.worksheets[0], book["REVIEW"]
    keys = sorted(reference, key=lambda k: tuple(map(int, k.split("."))))
    assert len(keys) == 55
    layout = a.read(a.ROOT / "experiments/initial/layout.json")
    original_crops = dict(samples(pdf, layout))
    context_crops = a.context_samples(pdf, layout)
    for sheet in (blind, review):
        assert sheet.max_row == 56
        assert [sheet.cell(row, 1).value for row in range(2, 57)] == keys
        assert sheet.auto_filter.ref is None
        assert sheet.protection.sheet and sheet.protection.sort
        assert sheet.protection.insertRows and sheet.protection.deleteRows
        assert sheet.protection.objects
        assert sheet.freeze_panes == "C2"
    assert blind.max_column == 4
    assert len(blind._images) == 55
    assert len(review._images) == 110
    for row, key in enumerate(keys, 2):
        for col in (3, 4):
            cell = blind.cell(row, col)
            assert cell.value is None
            assert cell.number_format == "@"
            assert not cell.protection.locked
        assert blind.cell(row, 1).protection.locked
        assert review.cell(row, 9).value == reference[key]
        assert review.cell(row, 3).number_format == "@"
        assert not review.cell(row, 3).protection.locked
        for col, model in enumerate(("rapidocr",) + a.GPTS, 5):
            assert review.cell(row, col).value == answers[model][key]
        assert key in review.cell(row, 10).comment.text
        for picture, expected in (
            (blind._images[row - 2], original_crops[key]),
            (review._images[2 * (row - 2)], original_crops[key]),
            (review._images[2 * (row - 2) + 1], context_crops[key]),
        ):
            anchor = picture.anchor
            assert anchor.editAs == "twoCell"
            assert anchor._from.row == row - 1 == anchor.to.row
            assert anchor._from.col == anchor.to.col
            with Image.open(BytesIO(picture.ref.getvalue())) as actual:
                assert actual.size == expected.size
                assert actual.convert("RGB").tobytes() == expected.convert("RGB").tobytes()
    validation, = blind.data_validations.dataValidation
    assert validation.type == "list" and validation.errorStyle == "stop"
    assert validation.formula1 == '"разборчиво,сомнение,пусто"'
    assert str(validation.sqref) == "D2:D56"
    assert validation.allowBlank and validation.showErrorMessage
    with ZipFile(out) as package:
        assert package.testzip() is None
        assert len([n for n in package.namelist() if n.startswith("xl/media/")]) == 165
        assert not any("externalLink" in name for name in package.namelist())
    assert a.score(*a.load()) == before
    with pytest.raises(FileExistsError):
        a.workbook(pdf, out)
    # Text-formatted editable cells preserve punctuation and leading zeroes.
    for row, value in enumerate(("0030", ".030", "30.12"), 2):
        a.literal(blind.cell(row, 3), value)
    edited = tmp_path / "entered.xlsx"
    book.save(edited)
    reopened = load_workbook(edited)
    for row, value in enumerate(("0030", ".030", "30.12"), 2):
        cell = reopened.worksheets[0].cell(row, 3)
        assert (cell.value, cell.data_type, cell.number_format) == (value, "s", "@")
    reopened.close()
    book.close()


def test_output_outside_onedrive(tmp_path):
    output = tmp_path / "OneDrive - Example" / "review.xlsx"
    with pytest.raises(ValueError, match="outside OneDrive"):
        a.workbook(tmp_path / "missing.pdf", output)
    assert not output.exists()


def test_context_geometry(monkeypatch):
    """Raw crop includes the old crop AND the lower boundary, keyed by row."""
    import pypdfium2 as pdfium
    from PIL import Image

    page_image = Image.new("RGB", (200, 300))
    page_image.putpixel((52, 200), (1, 2, 3))

    class Bitmap:
        def to_pil(self):
            return page_image

        def close(self):
            pass

    class Page:
        def render(self, scale):
            assert scale == 3
            return Bitmap()

        def close(self):
            pass

    class Document:
        def __init__(self, path):
            assert path == "public.pdf"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def __getitem__(self, page):
            assert page == 29
            return Page()

    monkeypatch.setattr(pdfium, "PdfDocument", Document)
    layout = {"30": [50, 100, 2, 100, 2]}
    crops = a.context_samples("public.pdf", layout)
    assert set(crops) == {"30.01", "30.02"}
    box = a.context_box(layout["30"], 2)
    assert box == (32, 140, 170, 218)
    assert crops["30.02"].getpixel((52 - box[0], 200 - box[1])) == (1, 2, 3)
    assert crops["30.02"].tobytes() == page_image.crop(box).tobytes()


def test_actual_metric_regression():
    result = a.score(*a.load())
    assert (result["denominator"], result["skipped"]) == (48, 7)
    assert {m: (s["digit"], s["literal_exact"]) for m, s in result["models"].items()} == {
        "tesseract": (5, 1), "rapidocr": (43, 35),
        "gpt-6-luna": (45, 43), "gpt-6-sol": (46, 45), "gpt-6.1-sol": (44, 43),
    }
    assert result["common_wrong_ids"] == ["30.12"]


def test_literal_cell():
    from openpyxl import Workbook

    cell = Workbook().active.cell(1, 1)
    a.literal(cell, "=1+1")
    assert cell.value == "=1+1"
    assert cell.data_type == "s"
