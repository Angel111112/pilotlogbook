import argparse
import hashlib
import importlib
import itertools
import json
import os
import sys
import uuid
from pathlib import Path

EXTENSIONS = {".jpg", ".jpeg", ".png", ".pdf"}
ROOT = Path(__file__).resolve().parent.parent


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _input(path):
    from .fixtures import NAMES, direct_path, validate

    path = Path(path).expanduser().absolute()
    fixtures = ROOT.absolute() / "kit" / "fixtures"
    resolved = path.resolve()
    if (path == fixtures or path.parent == fixtures
            or resolved == fixtures.resolve() or resolved.parent == fixtures.resolve()):
        direct_path(path)
        if path != fixtures and (path.parent != fixtures or path.name not in NAMES):
            raise ValueError("Fixture path is not a bundled example")
        validate(ROOT)
        return path
    return _local(path)


def _block_network():
    import socket

    def denied(*args, **kwargs):
        raise OSError("Network access is disabled in this CLI")

    socket.socket.connect = denied
    socket.socket.connect_ex = denied
    socket.socket.sendto = denied
    socket.create_connection = denied
    socket.getaddrinfo = denied


def _local(path):
    path = Path(path).expanduser().resolve()
    if any(part.casefold().startswith("onedrive") for part in path.parts):
        raise ValueError("OneDrive paths are not permitted")
    for key, value in os.environ.items():
        if key.casefold().startswith("onedrive") and value:
            root = Path(value).expanduser().resolve()
            if path == root or root in path.parents:
                raise ValueError("OneDrive paths are not permitted")
    return path


def _pages(text):
    try:
        values = [int(value) for value in text.split(",")]
    except ValueError:
        raise argparse.ArgumentTypeError("Use comma-separated positive page numbers")
    if not values or any(n < 1 for n in values) or len(values) != len(set(values)):
        raise argparse.ArgumentTypeError("Page numbers must be positive and unique")
    if len(values) > 100:
        raise argparse.ArgumentTypeError("At most 100 pages may be selected")
    return sorted(values)


def _layout(path):
    with Path(path).expanduser().resolve().open(encoding="utf-8") as stream:
        data = json.load(stream)
    if not isinstance(data, dict):
        raise TypeError("Layout must be a JSON object")
    required = {"grid", "fields", "header_rows", "total_rows",
                "date_format", "time_format"}
    if not required <= data.keys():
        raise ValueError("Layout is missing required keys")
    fields = data["fields"]
    if (not isinstance(fields, list) or not fields
            or any(not isinstance(f, str) or not f.strip() for f in fields)
            or len(fields) != len(set(fields))):
        raise ValueError("fields must contain unique nonempty strings")
    for key in ("header_rows", "total_rows"):
        if type(data[key]) is not int or data[key] < 0:
            raise ValueError(f"{key} must be a nonnegative integer")
    if data["date_format"] not in ("ymd", "mdy", "dmy"):
        raise ValueError("Invalid date_format")
    if data["time_format"] not in ("decimal", "hm", "hm_dot", "unknown"):
        raise ValueError("Invalid time_format")
    expected = data.get("flight_rows")
    if "flight_rows" in data and (type(expected) is not int or expected < 1):
        raise ValueError("flight_rows must be a positive integer")
    if data["total_rows"] not in (0, 1):
        raise ValueError("total_rows must be 0 or 1")
    grid = data["grid"]
    if grid != "auto":
        if not isinstance(grid, dict) or set(grid) != {"x", "y"}:
            raise ValueError("grid must be auto or an x/y object")
        for axis in ("x", "y"):
            values = grid[axis]
            if (not isinstance(values, list) or len(values) < 2
                    or any(type(v) is not int or v < 0 for v in values)
                    or any(a >= b for a, b in itertools.pairwise(values))):
                raise ValueError("Grid coordinates must be increasing pixel integers")
        if len(grid["x"]) != len(fields) + 1:
            raise ValueError("Grid x coordinates must bound every field")
        if len(grid["y"]) - 1 <= data["header_rows"] + data["total_rows"]:
            raise ValueError("Grid must include data rows")
        rows = len(grid["y"]) - 1 - data["header_rows"] - data["total_rows"]
        if expected is not None and rows != expected:
            raise ValueError("Grid flight row count does not match layout")
        if rows * len(fields) + data["total_rows"] > 600:
            raise ValueError("Grid exceeds 600 cells per page")
    return data


def _sources(path):
    path = _input(path)
    if path.is_file() and path.suffix.lower() in EXTENSIONS:
        return [path]
    if path.is_dir():
        files = sorted(
            (_input(p) for p in path.iterdir()
             if p.is_file() and p.suffix.lower() in EXTENSIONS),
            key=lambda p: p.name.casefold(),
        )
        if files:
            return files
    raise ValueError("Input must be an image/PDF or a flat folder containing them")


def _output(requested):
    if requested:
        path = _local(requested)
    else:
        base = os.environ.get("LOCALAPPDATA")
        if not base:
            raise ValueError("LOCALAPPDATA is required for default output")
        path = _local(Path(base) / "PilotLogbook" / "jobs" / uuid.uuid4().hex)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.mkdir()
    return path


def _write_json(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)


def _duplicates(pages):
    seen = {}
    for page in pages:
        rows = {}
        for cell in page["cells"]:
            if cell["kind"] == "flight":
                rows.setdefault(cell["row"], []).append(cell)
        for cells in rows.values():
            signature = tuple(sorted(
                (c["field"], str(c.get("value") if c.get("value") is not None
                                 else c["raw"]).strip().casefold())
                for c in cells
            ))
            if not any(value for _, value in signature):
                continue
            if signature in seen:
                prior_page, prior_cells = seen[signature]
                for owner, group in ((prior_page, prior_cells), (page, cells)):
                    if "duplicate" not in owner["flags"]:
                        owner["flags"].append("duplicate")
                    for cell in group:
                        if "duplicate" not in cell["flags"]:
                            cell["flags"].append("duplicate")
            else:
                seen[signature] = (page, cells)


def _preview(image, vision, out, number):
    from PIL import ImageDraw

    warning = None
    try:
        xs, ys = vision.detect_grid(image)
    except ValueError as exc:
        if str(exc) != "No usable ruled grid detected":
            raise
        xs, ys = [], []
        warning = str(exc)
    canvas = image.copy()
    scale = min(1.0, 1400 / max(canvas.size))
    canvas.thumbnail((1400, 1400))
    draw = ImageDraw.Draw(canvas)
    for x in xs:
        px = round(x * scale)
        draw.line((px, 0, px, canvas.height), fill="red")
        draw.text((px + 2, 2), str(x), fill="red")
    for y in ys:
        py = round(y * scale)
        draw.line((0, py, canvas.width, py), fill="blue")
        draw.text((2, py + 2), str(y), fill="blue")
    canvas.save(out / f"preview-{number:03d}.png")
    canvas.close()
    result = {"size": list(image.size),
              "grid": {"x": list(xs), "y": list(ys)} if xs and ys else None,
              "preview_scale": scale}
    if warning:
        result["warning"] = warning
    return result


def _reviews(pages, sources, vision, out):
    from PIL import Image, ImageDraw

    number = 0
    reviewed = []
    for page, (source, source_page, digest) in zip(pages, sources):
        flagged = [c for c in page["cells"] if c["flags"]]
        if page["flags"] and not flagged:
            flagged = page["cells"]
        if not flagged:
            continue
        if _sha256(source) != digest:
            raise ValueError("Source changed before review")
        iterator = vision.iter_images(source, page_numbers=[source_page])
        try:
            for _, image in iterator:
                try:
                    if _sha256(source) != digest:
                        raise ValueError("Source changed during review")
                    for cell in flagged:
                        number += 1
                        crop = image.crop(tuple(cell["bbox"]))
                        canvas = Image.new("RGB", (max(300, crop.width),
                                                  crop.height + 30), "white")
                        canvas.paste(crop, (0, 30))
                        ImageDraw.Draw(canvas).text(
                            (4, 6), f"{number}: page {page['page']} row {cell['row']}",
                            fill="black",
                        )
                        filename = f"review-{number:03d}.png"
                        canvas.save(out / filename)
                        cell["review_filename"] = filename
                        reviewed.append(cell)
                        crop.close()
                        canvas.close()
                finally:
                    image.close()
                break
        finally:
            close = getattr(iterator, "close", None)
            if close:
                close()
    if number == 1:
        (out / "review-001.png").rename(out / "review.png")
        reviewed[0]["review_filename"] = "review.png"
    elif number == 0:
        canvas = Image.new("RGB", (360, 50), "white")
        ImageDraw.Draw(canvas).text((8, 15), "No flagged fields.", fill="black")
        canvas.save(out / "review.png")
        canvas.close()


def main(argv=None):
    parser = argparse.ArgumentParser(prog="pilotlog")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("ingest", "preview"):
        command = commands.add_parser(name)
        command.add_argument("input")
        command.add_argument("--pages", type=_pages)
        if name == "ingest":
            command.add_argument("--layout", required=True)
            command.add_argument("--out")
    args = parser.parse_args(argv)
    try:
        files = _sources(args.input)
        snapshots = [(source, _sha256(source)) for source in files]
        layout = _layout(args.layout) if args.command == "ingest" else None
        out = _output(getattr(args, "out", None))
        _block_network()
        vision = importlib.import_module("pilotlog.vision")
        if layout:
            core = importlib.import_module("pilotlog.core")
            sheet = importlib.import_module("pilotlog.sheet")
            reader = vision.make_reader()
        pages, references, found = [], [], set()
        ordinal = 0
        for source, digest in snapshots:
            if _sha256(source) != digest:
                raise ValueError("Source changed before extraction")
            iterator = vision.iter_images(source, page_numbers=None)
            try:
                for source_page, image in iterator:
                    ordinal += 1
                    try:
                        if _sha256(source) != digest:
                            raise ValueError("Source changed during extraction")
                        if args.pages and ordinal not in args.pages:
                            continue
                        if len(pages) == 100:
                            raise ValueError("Limit is 100 pages")
                        found.add(ordinal)
                        if layout:
                            grid = layout["grid"]
                            if isinstance(grid, dict) and (
                                grid["x"][-1] > image.width
                                or grid["y"][-1] > image.height
                            ):
                                raise ValueError("Grid exceeds image dimensions")
                            page = core.analyze(vision.extract(image, layout, reader),
                                                layout["date_format"], layout["time_format"])
                        else:
                            page = _preview(image, vision, out, ordinal)
                        page["page"] = ordinal
                        page["input_filename"] = source.name
                        page["source_page"] = source_page
                        page["sha256"] = digest
                        pages.append(page)
                        references.append((source, source_page, digest))
                    finally:
                        image.close()
                    if args.pages and ordinal >= max(args.pages):
                        break
            finally:
                close = getattr(iterator, "close", None)
                if close:
                    close()
            if args.pages and ordinal >= max(args.pages):
                break
        if not pages or (args.pages and found != set(args.pages)):
            raise ValueError("Requested pages are unavailable")
        if layout:
            _duplicates(pages)
            _reviews(pages, references, vision, out)
            sheet.write_draft(pages, out / "draft.xlsx")
            _write_json(out / "draft.json", {"status": "DRAFT", "layout": layout, "pages": pages})
        else:
            _write_json(out / "preview.json", {"pages": pages})
        print(str(out))
        return 0
    except (ValueError, TypeError, OSError, RuntimeError, ImportError) as error:
        print(f"pilotlog: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
