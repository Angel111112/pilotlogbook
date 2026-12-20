"""Manifest and redirection regressions without privileged symlink creation."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from pilotlog import __main__ as cli
from pilotlog import fixtures


def test_real_manifest_has_exactly_24_pinned_images():
    assert len(fixtures.NAMES) == len(fixtures.SHA256) == 24
    assert fixtures.validate(cli.ROOT) == cli.ROOT / "kit" / "fixtures"


@pytest.mark.parametrize("component", ["file", "directory", "ancestor"])
def test_fixture_reparse_points_are_refused(monkeypatch, component):
    path = cli.ROOT / "kit" / "fixtures" / "p01.png"
    target = {"file": path, "directory": path.parent, "ancestor": path.parent.parent}[component]
    original = Path.lstat

    def redirected(self, *args, **kwargs):
        info = original(self, *args, **kwargs)
        if self == target:
            return SimpleNamespace(st_mode=info.st_mode, st_file_attributes=0x400)
        return info

    monkeypatch.setattr(Path, "lstat", redirected)
    with pytest.raises(ValueError, match="links|reparse"):
        cli._sources(path)


def test_fixture_parent_traversal_is_refused():
    with pytest.raises(ValueError):
        cli._sources(cli.ROOT / "kit" / "fixtures" / ".." / "fixtures" / "p01.png")
