"""Tests for utils/release-notes.sh, which takes a release's notes from the changelog."""

from __future__ import annotations

import shutil
import subprocess  # nosec B404
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CHANGELOG = """# Changelog

## [Unreleased]

## [1.10.0] - 2026-02-02

### Added

- One item that is
  wrapped over
  three lines.
- A second.
  - A nested one,
    wrapped.

### Fixed

A paragraph
of two lines.

## [1.1.0] - 2026-01-01

- An older item.
"""
NOTES = """### Added

- One item that is wrapped over three lines.
- A second.
  - A nested one, wrapped.

### Fixed

A paragraph of two lines.
"""


def _notes(tmp_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run the script in a folder that holds CHANGELOG."""
    (tmp_path / 'utils').mkdir()
    script = shutil.copy(ROOT / 'utils' / 'release-notes.sh', tmp_path / 'utils')
    (tmp_path / 'CHANGELOG.md').write_text(CHANGELOG, encoding='utf-8')
    return subprocess.run(  # nosec B603 B607
        ['sh', script, *args], capture_output=True, text=True, check=False, timeout=60
    )


def test_the_notes_are_one_versions_section_with_each_item_on_one_line(tmp_path: Path) -> None:
    """A release page would show a wrapped line's end as a line break; the other versions stay out."""
    done = _notes(tmp_path, '1.10.0')
    assert (done.returncode, done.stdout, done.stderr) == (0, NOTES, '')


@pytest.mark.parametrize('version', ['Unreleased', '9.9.9', '1.1'])
def test_a_version_without_notes_is_an_error(tmp_path: Path, version: str) -> None:
    """An empty section or a version that is not there stops the release."""
    done = _notes(tmp_path, version)
    assert (done.returncode, done.stdout) == (1, '')
    assert f'no notes for {version}' in done.stderr


def test_the_version_must_be_given(tmp_path: Path) -> None:
    """Without one, the usage is printed."""
    done = _notes(tmp_path)
    assert (done.returncode, done.stdout) == (2, '')
