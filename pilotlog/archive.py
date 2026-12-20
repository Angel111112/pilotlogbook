"""Offline archive scoring and a Russian transcription review workbook."""
import argparse
import hashlib
import json
import re
from io import BytesIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ("tesseract", "rapidocr")
GPTS = ("gpt-6-luna", "gpt-6-sol", "gpt-6.1-sol")


def pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"Duplicate key: {key}")
        result[key] = value
    return result


def read(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=pairs)


def mapping(value, keys=None):
    if not isinstance(value, dict) or any(
        not isinstance(k, str) or (v is not None and not isinstance(v, str))
        for k, v in value.items()
    ):
        raise ValueError("Expected string keys and string/null values")
    if keys is not None and set(value) != set(keys):
        raise ValueError("Key mismatch")
    return value


def digits(value):
    return re.sub(r"[\s.,:]", "", value)


def load():
    initial, hand = ROOT / "experiments/initial", ROOT / "experiments/handwriting"
    raw = mapping(read(initial / "reference.json"))
    ref = mapping(read(hand / "reference-separators.json"), raw)
    index = mapping(read(hand / "sample-index.json"))
    expected = {f"{i:02}" for i in range(1, len(raw) + 1)}
    if set(index) != expected or set(index.values()) != set(raw) or len(index) != len(raw):
        raise ValueError("Sample index must be a bijection")
    for key, value in raw.items():
        strict = ref[key]
        if (value is None) != (strict is None) or (
            value is not None and (
                re.fullmatch(r"[0-9]+", value) is None or digits(strict) != value
            )
        ):
            raise ValueError(f"Digit/strict reference disagreement: {key}")
    predictions = read(initial / "predictions.json")
    if not isinstance(predictions, dict) or set(predictions) != set(ENGINES):
        raise ValueError("Engine keys mismatch")
    answers = {m: mapping(predictions[m], raw) for m in ENGINES}
    for model in GPTS:
        shuffled = mapping(read(hand / f"{model}.json"), index)
        answers[model] = {index[k]: v for k, v in shuffled.items()}
    return ref, answers


def score(reference, answers):
    mapping(reference)
    scored = [k for k, v in reference.items() if v is not None]
    result = {"denominator": len(scored), "skipped": len(reference) - len(scored),
              "models": {}, "common_wrong_ids": []}
    for model, values in answers.items():
        mapping(values, reference)
        digit_errors = [k for k in scored
                        if values[k] is None or digits(values[k]) != digits(reference[k])]
        exact_errors = [k for k in scored if values[k] != reference[k]]
        result["models"][model] = {
            "digit": len(scored) - len(digit_errors),
            "literal_exact": len(scored) - len(exact_errors),
            "digit_error_ids": digit_errors, "literal_error_ids": exact_errors}
    if all(m in answers for m in GPTS):
        for key in scored:
            values = [answers[m][key] for m in GPTS]
            if (values[0] and values[0].strip() and len(set(values)) == 1
                    and digits(values[0]) != digits(reference[key])):
                result["common_wrong_ids"].append(key)
    return result


def literal(cell, value):
    cell.value = value
    if isinstance(value, str):
        cell.data_type = "s"


def context_box(geometry, row):
    """Box in the original scale=3 raster; row is one-based, not a score rank."""
    x, y, dx, dy, count = geometry
    if not 1 <= row <= count:
        raise ValueError("Row outside crop layout")
    left, bottom = round(x + (row - 1) * dx), round(y + (row - 1) * dy)
    # The recognition crop ends at bottom-3. Retain the lower rule and strokes,
    # plus lateral context, without thresholding, inversion or OCR corrections.
    return left - 20, bottom - 60, left + 118, bottom + 18


def context_samples(pdf, layout):
    """Unprocessed original pixels, identified using the recognition geometry."""
    import pypdfium2 as pdfium

    result = {}
    with pdfium.PdfDocument(pdf) as doc:
        for page_id, geometry in layout.items():
            page = doc[int(page_id) - 1]
            try:
                bitmap = page.render(scale=3)
                try:
                    original = bitmap.to_pil().copy()
                finally:
                    bitmap.close()
            finally:
                page.close()
            try:
                for row in range(1, geometry[4] + 1):
                    result[f"{page_id}.{row:02}"] = original.crop(context_box(geometry, row))
            finally:
                original.close()
    return result


def workbook(pdf, out):
    from experiments.initial.probe import PDF_SHA, samples

    pdf, out = Path(pdf), Path(out)
    resolved_out = out.resolve()
    if str(resolved_out).startswith(("\\\\", "//")) or any(
        part.casefold().startswith("onedrive") for part in resolved_out.parts
    ):
        raise ValueError("Output must be local and outside OneDrive")
    if out.exists():
        raise FileExistsError(out)
    if hashlib.sha256(pdf.read_bytes()).hexdigest().lower() != PDF_SHA.lower():
        raise ValueError("PDF SHA mismatch")
    reference, answers = load()
    report = score(reference, answers)
    layout = read(ROOT / "experiments/initial/layout.json")
    crops = samples(pdf, layout)
    if not isinstance(crops, dict):
        crops = dict(crops)
    if set(crops) != set(reference):
        raise ValueError("Crop keys mismatch")
    expanded = context_samples(pdf, layout)
    if set(expanded) != set(reference):
        raise ValueError("Context crop keys mismatch")
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.drawing.image import Image
    from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, TwoCellAnchor
    from openpyxl.styles import Alignment, Font, PatternFill, Protection
    from openpyxl.utils import get_column_letter
    from openpyxl.utils.units import pixels_to_EMU
    from openpyxl.worksheet.datavalidation import DataValidation

    book = Workbook()
    blind = book.active
    blind.title = "Слепая разметка"
    summary = book.create_sheet("Итоги")
    review = book.create_sheet("REVIEW")
    blind.append(["Page.Row", "Фрагмент", "Моя транскрипция (текст)", "Статус"])
    notes = [
        ["Проверка рукописи", "только сверка, не часы"],
        ["Авторов", 1],
        ["Оценено", report["denominator"]], ["Пропущено", report["skipped"]],
        ["Ограничения", "Один автор; фиксированный публичный PDF; без оценки трудозатрат."],
        ["Метод", "Цифры: игнорируются пробелы и .,:; точное совпадение: без нормализации."],
        ["Согласие GPT", "Одинаковые непустые ответы; уверенность не измеряется."],
        ["Правила", "Нет простой конвертации в часы и оценок частичного зачёта."],
        ["Пропуски", "Пустые ответы ошибочны на оценённых строках; эталон предварительный."],
        ["Общие ошибки GPT", ", ".join(report["common_wrong_ids"])],
        ["Слепой ввод", ("Сначала заполните первый лист, не открывая REVIEW и итоги. "
         "Текст вводится буквально; статусы: разборчиво / сомнение / пусто. "
         "Пустая ячейка статуса означает: ещё не размечено.")],
        ["Порядок", ("Страница и строка оригинала; сортировка и изменение структуры "
         "запрещены защитой листа, чтобы картинки не расходились с ключами. "
         "Не снимайте защиту. Только поля ручного ввода редактируются.")],
        ["Контекст REVIEW", ("Справа — расширенные исходные пиксели без обработки, "
         "включая нижнюю границу. Геометрия каждого ключа — в примечании. "
         "Автоисправления и пересчёта по ручному вводу нет.")],
        ["PDF SHA-256", PDF_SHA],
        ["Модель", "Совпадения цифр", "Точные совпадения"],
    ]
    notes += [[m, v["digit"], v["literal_exact"]] for m, v in report["models"].items()]
    for row in notes:
        summary.append(row)
    models = ("rapidocr",) + GPTS
    review.append(["Page.Row", "Фрагмент", "Моя транскрипция", "Метки",
                   "RapidOCR", *GPTS, "Предварительный эталон", "Оригинал: расширенный фрагмент"])
    common = set(report["common_wrong_ids"])

    def flags(key):
        values = [answers[m][key] for m in models]
        wrong = reference[key] is not None and any(v != reference[key] for v in values)
        tags = ["неуверенно"] if reference[key] is None or any(not v for v in values) else []
        if len(set(values)) > 1:
            tags.append("конфликт чтений")
        if key in common:
            tags.append("общая ошибка GPT")
        if wrong:
            tags.append("расхождение с эталоном")
        return (0 if wrong else 1 if reference[key] is None else 2), "; ".join(tags)

    streams = []

    def add_picture(sheet, crop, row, col, width=216, height=106):
        stream = BytesIO()
        streams.append(stream)
        if hasattr(crop, "save"):
            crop.save(stream, format="PNG")
        elif isinstance(crop, bytes):
            stream.write(crop)
        else:
            raise ValueError("Expected PIL crop or encoded image bytes")
        stream.seek(0)
        picture = Image(stream)
        factor = min(width / picture.width, height / picture.height)
        picture.width, picture.height = picture.width * factor, picture.height * factor
        # Both endpoints lie INSIDE the same cell. Protection also prevents
        # manual sorting: floating Excel pictures are not sortable cell values.
        picture.anchor = TwoCellAnchor(
            editAs="twoCell",
            _from=AnchorMarker(col=col - 1, row=row - 1,
                               colOff=pixels_to_EMU(4), rowOff=pixels_to_EMU(4)),
            to=AnchorMarker(col=col - 1, row=row - 1,
                            colOff=pixels_to_EMU(4 + picture.width),
                            rowOff=pixels_to_EMU(4 + picture.height)),
        )
        sheet.add_image(picture)

    for key in sorted(reference, key=lambda k: tuple(map(int, k.split(".")))):
        blind.append([key, None, None, None])
        review.append([key, None, None, flags(key)[1],
                       *[answers[m][key] for m in models], reference[key], None])
        row = review.max_row
        add_picture(blind, crops[key], row, 2)
        add_picture(review, crops[key], row, 2)
        add_picture(review, expanded[key], row, 10, 276, 156)
        page, source_row = key.split(".")
        review.cell(row, 10).comment = Comment(
            f"{key}; PDF page={page}; row={int(source_row)}; scale=3; "
            f"box (left, top, right, bottom)={context_box(layout[page], int(source_row))}; "
            "original pixels, no processing. Coordinates start at top-left.", "Source geometry")
        blind.row_dimensions[row].height = 86
        review.row_dimensions[row].height = 124
    status = DataValidation(type="list", formula1='"разборчиво,сомнение,пусто"',
                            allow_blank=True, showErrorMessage=True, errorStyle="stop")
    status.errorTitle = "Выберите статус"
    status.error = "Допустимо: разборчиво, сомнение, пусто."
    blind.add_data_validation(status)
    status.add(f"D2:D{blind.max_row}")
    for sheet in book:
        sheet.freeze_panes = "A2" if sheet == summary else "C2"
        sheet.row_dimensions[1].height = 36
        for row in sheet:
            for cell in row:
                literal(cell, cell.value)
                cell.alignment = Alignment(vertical="center", wrap_text=True)
                cell.font = Font(name="Calibri", size=11, color="243447")
                if cell.row == 1:
                    cell.fill = PatternFill("solid", fgColor="17384D")
                    cell.font = Font(name="Calibri", bold=True, color="FFFFFF")
                elif cell.row % 2 == 0:
                    cell.fill = PatternFill("solid", fgColor="EDF4F7")
                if sheet != summary:
                    cell.number_format = "@"
                    editable = cell.row > 1 and (
                        cell.column == 3 or (sheet == blind and cell.column == 4))
                    if editable:
                        cell.protection = Protection(locked=False)
                        cell.fill = PatternFill("solid", fgColor="FFF2CC")
        for col in range(1, sheet.max_column + 1):
            sheet.column_dimensions[get_column_letter(col)].width = 23
        if sheet != summary:
            sheet.column_dimensions["A"].width = 13
            sheet.column_dimensions["B"].width = 33
            sheet.column_dimensions["C"].width = 28
            # No autofilter/table: these invite sorting floating images separately.
            sheet.protection.sheet = True
            sheet.protection.sort = True
            sheet.protection.autoFilter = True
            sheet.protection.objects = True
            sheet.protection.insertRows = True
            sheet.protection.deleteRows = True
            sheet.protection.insertColumns = True
            sheet.protection.deleteColumns = True
    summary.column_dimensions["A"].width = 26
    summary.column_dimensions["B"].width = 86
    summary.column_dimensions["C"].width = 25
    for row in range(2, summary.max_row + 1):
        summary.row_dimensions[row].height = 48 if row <= 15 else 25
    review.column_dimensions["D"].width = 34
    review.column_dimensions["J"].width = 42
    try:
        with out.open("xb") as target:
            book.save(target)
    finally:
        book.close()
        for stream in streams:
            stream.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if (args.pdf is None) != (args.out is None):
        parser.error("--pdf and --out are required together")
    reference, answers = load()
    print(json.dumps(score(reference, answers), ensure_ascii=False, indent=2))
    if args.pdf is not None:
        workbook(args.pdf, args.out)


if __name__ == "__main__":
    main()
