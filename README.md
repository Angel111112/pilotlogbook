# PilotLogbook

Turn a ruled pilot logbook page into an Excel draft you can check against the original.
PilotLogbook reads JPEG, PNG and PDF files locally, compares flight times with the printed
page total, and saves an image crop for each field it flags. No API key is required.

> **Experimental.** Check every flight against the original. The tool can miss rows without
> warning. Its output is a draft, not an official flight record.

## Why review matters

On the synthetic page `p02`, flight row 4, field `total`, OCR read `1.1` as `7.7`
with a score of `0.95933`. In decimal hours, that adds **6h36m**.
The page-total check sent this cell to Review; it did not correct the reading.
The difference is for that one cell. The total check alone cannot tell you which entry is wrong.

![Synthetic OCR error and its review entry](docs/review.png)

## Install on Windows x64

Install 64-bit Python 3.12 and Git. Open PowerShell in a folder outside OneDrive.
You can also download the ZIP, extract it, and skip the first two commands:

```powershell
git clone https://github.com/Angel111112/pilotlogbook.git
cd pilotlogbook
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Installation needs access to the package index. Recognition runs locally using
RapidOCR and ONNX Runtime. OCR requires a PP-OCRv6 recognition ONNX model inside
the installed `rapidocr` package. If it is missing, recognition stops rather than
downloading a model automatically. Preview does not load the OCR reader.

## Try the synthetic example

```powershell
.\.venv\Scripts\python.exe -m pilotlog preview kit/fixtures/p02.png --pages 1
.\.venv\Scripts\python.exe -m pilotlog ingest kit/fixtures/p02.png --layout layouts/example-1.json
```

Each command prints a new folder under `%LOCALAPPDATA%\PilotLogbook\jobs\<id>\`.
Preview writes `preview-001.png` and `preview.json`; it checks the grid, not the text.
Ingest writes `draft.xlsx`, `draft.json` and PNG crops for flagged fields.
Open `draft.xlsx` from the second run. In **Review**, find row 4, field `total`.
Compare the raw text with the PNG named in the last column (`review-009.png` in our run).
**Reconciliation** shows the sum and the printed total. The JSON keeps original readings,
coordinates, and parsed durations in seconds. Edits to the workbook do not update the JSON.

Keep the 24 bundled images in `kit/fixtures/` unchanged. The demo checks the entire set
against a built-in list of file hashes before reading it. Put your own pages elsewhere.

## Use your own pages

Keep source pages and reports outside the repository and cloud-synced folders.
Process different logbooks separately; the CLI rejects OneDrive paths.
Run `preview` first and inspect the first and last table rows and every column.
In a small test on seven real images, the automatic grid misplaced row boundaries on
all seven without issuing a warning. Stop if the lines cross handwriting or combine flights.

The JSON files in `layouts/` describe the synthetic formats, not arbitrary logbooks.
A layout defines fields, grid boundaries, header/total rows, dates and time notation.
Start with a copy of [example 1](layouts/example-1.json). Put the fields in left-to-right
order. If the grid is wrong, replace `"auto"` with an object containing `x` and `y` arrays
of increasing pixel boundaries, including both outer edges. There must be one more
boundary than columns or rows respectively. Use the original image scale, not the thumbnail.
Time formats are `decimal` (fractions of an hour), `hm` (hours:minutes) and
`hm_dot` (hours.minutes). Do not guess the units or reuse a layout blindly.
For example, `1.30` is 78 minutes in `decimal` and 90 minutes in `hm_dot`.
Check separate hour/minute columns and carry-forward totals manually.

```powershell
.\.venv\Scripts\python.exe -m pilotlog preview "$env:LOCALAPPDATA\PilotLogbook\inbox\page.jpg"
.\.venv\Scripts\python.exe -m pilotlog ingest "$env:LOCALAPPDATA\PilotLogbook\inbox\page.jpg" --layout "$env:LOCALAPPDATA\PilotLogbook\my-layout.json"
```

Check every reading against the original, including rows whose totals agree.
Two mistakes can cancel out. Flags request review; they do not prove an error.
Use only data you are entitled to process, and restrict access to originals and
reports: JSON metadata, workbook entries and image crops can expose personal data.

## Benchmark and tests

One recorded run on 24 synthetic pages across three formats produced 240/288
entirely correct rows and 1,961/2,040 correct nonempty cells. This does not measure handwriting accuracy.
To rerun the synthetic benchmark after the example, choose a new output filename:

```powershell
.\.venv\Scripts\python.exe -m pilotlog.synthetic --out "$env:LOCALAPPDATA\PilotLogbook\synthetic.json"
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -q -rs tests experiments/initial
```

Two tests skip automatically when the archival PDF is absent. The suite uses Windows
`LOCALAPPDATA` and the Consolas Bold font for a contact sheet. No real scans are included.

The `experiments/` directory contains optional research code, numeric readings and crop
coordinates. Rebuilding the `pilotlog.public` and `pilotlog.archive` sheets needs a specific
external PDF. `pilotlog.transfer` and `experiments.transfer.clock_check` need matching JPGs.
The Tesseract baselines need a separate Tesseract installation with English data.
None of those external files or programs are needed for the synthetic demo.

## Issues and license

Please use synthetic reproductions in issues. Do not upload real logbooks,
identifying page crops or reports containing personal data.
The code is available under the [MIT license](LICENSE). Third-party libraries, models
and external source documents retain their own licenses.
