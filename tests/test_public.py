import hashlib
import json
import socket
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

from pilotlog import public


def response():
    return {f"{i:02}": None for i in range(1, 56)}


def test_default_prepares_without_cli(monkeypatch, capsys, tmp_path):
    prepare = Mock(return_value=(tmp_path, b"verified prompt"))
    monkeypatch.setattr(public, "prepare", prepare)
    run = Mock(side_effect=AssertionError("External processes are forbidden"))
    monkeypatch.setattr(subprocess, "run", run)
    public.main([])
    prepare.assert_called_once_with()
    run.assert_not_called()
    assert capsys.readouterr().out.strip() == str(tmp_path / "contact.png")


@pytest.mark.parametrize("change", ["missing", "extra", "type"])
def test_invalid_values(change):
    data = response()
    if change == "missing":
        del data["01"]
    elif change == "extra":
        data["56"] = None
    else:
        data["01"] = 1
    with pytest.raises(ValueError):
        public.validate(data)


def test_duplicate_keys():
    with pytest.raises(ValueError):
        public.decode('{"01":null,"01":"duplicate"}')


def test_valid_response():
    data = response()
    data["01"] = "123"
    assert public.validate(data) == data


def test_tampered_pdf_blocks_preparation(monkeypatch, tmp_path):
    pdf = tmp_path / "samples" / "johnson.pdf"
    pdf.parent.mkdir()
    pdf.write_bytes(b"tampered public PDF")
    monkeypatch.setattr(public, "local_base", lambda: tmp_path)
    with pytest.raises(ValueError, match="SHA"):
        public.main([])
    assert not (tmp_path / "jobs").exists()


def test_checked_accepts_only_matching_sha():
    data = b"verified artifact"
    assert public.checked(data, hashlib.sha256(data).hexdigest()) is data
    with pytest.raises(ValueError, match="SHA"):
        public.checked(data + b"tampered", hashlib.sha256(data).hexdigest())


@pytest.mark.parametrize("data", [None, [], "text", 1, True])
def test_response_must_be_an_object(data):
    with pytest.raises(ValueError):
        public.validate(data)


def test_malformed_json():
    with pytest.raises(ValueError):
        public.decode('{"01":')


@pytest.mark.parametrize("argv", [
    ["--send-public-sheet"],
    ["--send-public-sheet", "--model", "gpt-6-luna"],
    ["--send-public-sheet", "--model", "gpt-6-sol"],
    ["--send-public-sheet", "--model", "gpt-6.1-sol"],
    ["--send-public-sheet", "--model", "other"],
    ["--send-public-sheet=true"],
    ["--send-public"],
    ["--model", "gpt-6-luna"],
])
def test_obsolete_transport_flags_fail_before_any_action(monkeypatch, tmp_path, argv):
    prepare = Mock(side_effect=AssertionError("Must reject before preparation"))
    monkeypatch.setattr(public, "prepare", prepare)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    run = Mock(side_effect=AssertionError("Must never launch a CLI"))
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(SystemExit) as exc:
        public.main(argv)
    assert exc.value.code == 2
    prepare.assert_not_called()
    run.assert_not_called()
    assert list(tmp_path.iterdir()) == []


def test_transport_api_is_absent():
    for name in ("send", "executable", "subprocess", "shutil", "MODELS"):
        assert not hasattr(public, name), name


@pytest.fixture
def preparation_inputs(monkeypatch, tmp_path):
    """Synthetic PDF for failure-path tests; do not render it as a real PDF."""
    from experiments.initial import probe

    base = tmp_path / "local"
    pdf = base / "samples/johnson.pdf"
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(b"synthetic PDF used only before rendering")
    root = tmp_path / "artifacts"
    for relative in (
        "experiments/initial/layout.json",
        "experiments/handwriting/prompt.txt",
        "experiments/handwriting/sample-index.json",
    ):
        destination = root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes((public.ROOT / relative).read_bytes())
    monkeypatch.setattr(public, "ROOT", root)
    monkeypatch.setattr(public, "local_base", lambda: base)
    monkeypatch.setattr(public, "pdf_sha", lambda: hashlib.sha256(pdf.read_bytes()).hexdigest())
    crops = Mock(side_effect=AssertionError("Must fail before rendering"))
    monkeypatch.setattr(probe, "samples", crops)
    return base, root, crops


def test_prepare_checks_prompt_before_rendering(preparation_inputs):
    base, root, crops = preparation_inputs
    (root / "experiments/handwriting/prompt.txt").write_bytes(b"altered prompt")
    with pytest.raises(ValueError, match="SHA"):
        public.prepare()
    crops.assert_not_called()
    assert not (base / "jobs").exists()


def test_prepare_checks_exact_index_before_rendering(preparation_inputs):
    base, root, crops = preparation_inputs
    path = root / "experiments/handwriting/sample-index.json"
    index = public.decode(path.read_bytes())
    index["04"], index["05"] = index["05"], index["04"]
    path.write_text(json.dumps(index), encoding="utf-8")
    with pytest.raises(ValueError, match="binding"):
        public.prepare()
    crops.assert_not_called()
    assert not (base / "jobs").exists()


@pytest.mark.parametrize("change", ["missing", "extra"])
def test_prepare_checks_crop_keys(preparation_inputs, change):
    from PIL import Image

    base, root, crops = preparation_inputs
    index = public.decode((root / "experiments/handwriting/sample-index.json").read_bytes())
    images = dict.fromkeys(index.values(), Image.new("RGB", (216, 106), "white"))
    if change == "missing":
        images.pop(index["01"])
    else:
        images["99.01"] = Image.new("RGB", (216, 106), "white")
    crops.side_effect = None
    crops.return_value = images.items()
    with pytest.raises(ValueError, match="Crop keys"):
        public.prepare()
    crops.assert_called_once()
    assert not (base / "jobs").exists()


def test_prepare_checks_encoded_png_before_writing(preparation_inputs, monkeypatch):
    from PIL import Image

    base, root, crops = preparation_inputs
    index = public.decode((root / "experiments/handwriting/sample-index.json").read_bytes())
    crops.side_effect = None
    crops.return_value = dict.fromkeys(
        index.values(), Image.new("RGB", (216, 106), "white")).items()
    monkeypatch.setattr(Image.Image, "save", lambda self, stream, **kw: stream.write(b"tampered PNG"))
    with pytest.raises(ValueError, match="SHA"):
        public.prepare()
    crops.assert_called_once()
    assert not (base / "jobs").exists()


def test_real_preparation_is_local_and_sha_verified(monkeypatch, tmp_path, capsys):
    from PIL import Image

    pdf = public.local_base() / "samples/johnson.pdf"
    if not pdf.is_file():
        pytest.skip("The fixed public PDF is not installed")
    source = pdf.read_bytes()
    assert hashlib.sha256(source).hexdigest() == public.pdf_sha()
    local_pdf = tmp_path / "samples/johnson.pdf"
    local_pdf.parent.mkdir()
    local_pdf.write_bytes(source)
    monkeypatch.setattr(public, "local_base", lambda: tmp_path)
    forbidden = Mock(side_effect=AssertionError("No network or external processes"))
    for name in ("run", "Popen", "call", "check_call", "check_output"):
        monkeypatch.setattr(subprocess, name, forbidden)
    for name in ("connect", "connect_ex", "send", "sendall", "sendto"):
        monkeypatch.setattr(socket.socket, name, forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    public.main([])
    contact = Path(capsys.readouterr().out.strip())
    assert contact.parent.parent == tmp_path / "jobs"
    assert list(contact.parent.iterdir()) == [contact]
    assert hashlib.sha256(contact.read_bytes()).hexdigest() == public.PNG_SHA
    prompt = (public.ROOT / "experiments/handwriting/prompt.txt").read_bytes()
    assert hashlib.sha256(prompt).hexdigest() == public.PROMPT_SHA
    with Image.open(contact) as image:
        assert image.size == (1440, 1364)
    forbidden.assert_not_called()
