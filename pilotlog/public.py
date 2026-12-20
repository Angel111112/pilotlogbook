"""Prepare the fixed public 2004-38 PT3 contact sheet locally; never send it."""
import argparse
import hashlib
import io
import json
import os
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PNG_SHA = "0c4b5fdcc45733fdced0a200f6c10df7a02695aa54421981fb460cdec78b7419"
PROMPT_SHA = "bb4cfb76a9bf35445e4106d568ce4398865a0303a4a76dfd43297532e30a2103"
# Exact public ID-to-page.row binding, independent of JSON insertion order.
SAMPLE_KEYS = (
    "40.09", "40.02", "30.07", "30.12", "14.04", "30.10", "30.15", "40.14", "20.06", "30.04",
    "14.06", "40.12", "40.19", "40.10", "30.08", "14.03", "14.05", "30.06", "40.05", "30.14",
    "14.07", "40.16", "20.07", "20.02", "14.01", "40.01", "30.20", "20.03", "20.04", "30.17",
    "20.08", "40.08", "40.17", "20.05", "40.13", "40.11", "14.02", "30.03", "20.01", "30.19",
    "30.09", "20.09", "40.03", "30.11", "30.13", "30.18", "30.05", "30.02", "40.15", "40.07",
    "30.16", "30.01", "40.18", "40.04", "40.06",
)


def verified_index(index):
    """Validate the flat mapping and return it in fixed contact-sheet order."""
    validate(index)
    expected = {f"{i:02}": key for i, key in enumerate(SAMPLE_KEYS, 1)}
    if index != expected:
        raise ValueError("Public sample index binding mismatch")
    return expected


def validate(data: dict):
    if type(data) is not dict or set(data) != {f"{i:02}" for i in range(1, 56)}:
        raise ValueError("Expected exactly IDs 01 through 55")
    if any(v is not None and type(v) is not str for v in data.values()):
        raise ValueError("Values must be strings or null")
    return data


def pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def decode(text):
    return json.loads(text, object_pairs_hook=pairs)


def checked(data, expected):
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("Public artifact SHA mismatch")
    return data


def local_base():
    raw = os.environ.get("LOCALAPPDATA", "")
    if not raw.strip() or raw.startswith(("\\\\", "//")):
        raise ValueError("LOCALAPPDATA must be a local absolute path")
    path = Path(raw)
    if not path.is_absolute():
        raise ValueError("LOCALAPPDATA must be absolute")
    resolved = path.resolve()
    if str(resolved).startswith(("\\\\", "//")):
        raise ValueError("UNC paths are forbidden")
    if any("onedrive" in part.casefold() for part in resolved.parts):
        raise ValueError("OneDrive paths are forbidden")
    for name in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        value = os.environ.get(name)
        if value and resolved.is_relative_to(Path(value).resolve()):
            raise ValueError("OneDrive paths are forbidden")
    return resolved / "PilotLogbook"


def pdf_sha():
    from experiments.initial.probe import PDF_SHA
    return PDF_SHA


def prepare():
    base = local_base()
    pdf_path = base / "samples" / "johnson.pdf"
    checked(pdf_path.read_bytes(), pdf_sha())
    prompt = checked(
        (ROOT / "experiments/handwriting/prompt.txt").read_bytes(), PROMPT_SHA)
    from PIL import Image, ImageDraw, ImageFont, __version__

    from experiments.initial.probe import samples
    if __version__.split(".")[0] != "13":
        raise ValueError("Pillow 13 is required")
    layout = decode((ROOT / "experiments/initial/layout.json").read_bytes())
    index = decode((ROOT / "experiments/handwriting/sample-index.json").read_bytes())
    byid = verified_index(index)
    crops = dict(samples(pdf_path, layout))
    if set(crops) != set(byid.values()):
        raise ValueError("Crop keys mismatch")
    sheet = Image.new("RGB", (5 * 288, 11 * 124), "#edf1f6")
    dr = ImageDraw.Draw(sheet)
    font = ImageFont.truetype("C:/Windows/Fonts/consolab.ttf", 22)
    for i, (idx, k) in enumerate(byid.items()):
        c = crops[k]
        x = (i % 5) * 288
        y = (i // 5) * 124
        sheet.paste(c, (x + 52, y + 9))
        dr.text((x + 10, y + 47), idx, fill="#0143a2", font=font)
    buffer = io.BytesIO()
    sheet.save(buffer, format="PNG")
    png = checked(buffer.getvalue(), PNG_SHA)
    jobs = base / "jobs"
    jobs.mkdir(parents=True, exist_ok=True)
    if jobs.resolve().parent != base.resolve():
        raise ValueError("Jobs directory must remain local")
    folder = Path(tempfile.mkdtemp(prefix="public-", dir=jobs))
    (folder / "contact.png").write_bytes(png)
    return folder, prompt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.parse_args(argv)
    folder, _prompt = prepare()
    print(folder / "contact.png")


if __name__ == "__main__":
    main()
