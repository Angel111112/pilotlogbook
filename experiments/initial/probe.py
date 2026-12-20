"""Offline recognition probe for ONE archival PDF. Never reads the labels."""

import argparse
import hashlib
import io
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PDF_SHA = "0c6ec03caf9ec2e5429e79be32eb0ce455fd440c07bfac038d9e7818cccfc525"


def offline(event, args):
    if event in ("socket.connect", "socket.getaddrinfo"):
        raise RuntimeError("No network during recognition")


def samples(pdf, layout):
    import pypdfium2 as pdfium
    from PIL import ImageOps

    with pdfium.PdfDocument(pdf) as doc:
        for page_id, (x, y, dx, dy, count) in layout.items():
            page = doc[int(page_id) - 1]
            bitmap = page.render(scale=3)
            inv = ImageOps.invert(bitmap.to_pil().convert("L"))
            bitmap.close()
            page.close()
            for i in range(count):
                left, bottom = round(x + i * dx), round(y + i * dy)
                box = (left, bottom - 46, left + 98, bottom - 3)
                crop = inv.crop(box)
                crop = ImageOps.autocontrast(crop, cutoff=1)
                crop = crop.point(lambda c: min(255, int(c * 1.24)))
                crop = ImageOps.expand(crop.resize((196, 86)), 10, 255)
                yield f"{page_id}.{i + 1:02}", crop


def run_tess(binary, image):
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    command = [
        binary,
        "stdin",
        "stdout",
        "-l",
        "eng",
        "--psm",
        "7",
        "-c",
        "tessedit_char_whitelist=0123456789.,:",
    ]
    result = subprocess.run(
        command, input=buf.getvalue(), capture_output=True, timeout=20, check=True
    )
    return result.stdout.decode("utf-8").strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--tesseract", default="tesseract")
    parser.add_argument("--out", type=Path, default=Path("new-predictions.json"))
    args = parser.parse_args()
    if args.out.exists():
        parser.error("Output exists; choose a different --out")
    if (
        args.pdf.stat().st_size != 25581692
        or hashlib.sha256(args.pdf.read_bytes()).hexdigest() != PDF_SHA
    ):
        parser.error("This crop template only works with the documented original PDF")
    sys.addaudithook(offline)
    from rapidocr import RapidOCR

    ocr = RapidOCR()
    layout = json.loads((ROOT / "layout.json").read_text("utf-8"))
    predicted = {"tesseract": {}, "rapidocr": {}}
    for key, image in samples(args.pdf, layout):
        predicted["tesseract"][key] = run_tess(args.tesseract, image)
        result = ocr(
            image.convert("RGB"),
            use_det=False,
            use_cls=False,
            use_rec=True,
            text_score=0.0,
        )
        predicted["rapidocr"][key] = result.txts[0] if result.txts else ""
    with args.out.open("x", encoding="utf-8") as fp:
        json.dump(predicted, fp, indent=2, ensure_ascii=False)
    print("Processed:", len(predicted["rapidocr"]), "cells per engine")


if __name__ == "__main__":
    main()
