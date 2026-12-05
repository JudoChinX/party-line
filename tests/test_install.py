"""Tests for the MiSTer-side scripts: the rt4k wrapper and the installer, run in real shells."""

from __future__ import annotations

import shutil
import subprocess  # nosec B404
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SHELLS = {'sh': ['sh'], 'dash': ['dash'], 'busybox': ['busybox', 'sh']}


@pytest.fixture(name='shell', params=sorted(SHELLS))
def _shell(request: pytest.FixtureRequest) -> list[str]:
    """The shell to run a script with; one that is not installed is skipped."""
    argv = SHELLS[request.param]
    if shutil.which(argv[0]) is None:
        pytest.skip(f'{argv[0]} is not installed')
    return argv


def test_wrapper_runs_the_package(shell: list[str], tmp_path: Path) -> None:
    """The wrapper, run by its absolute path, starts the package; `set list` needs no unit."""
    shutil.copytree(ROOT / 'party_line', tmp_path / 'party_line', ignore=shutil.ignore_patterns('__pycache__'))
    done = subprocess.run(  # nosec B603
        [*shell, str(ROOT / 'mister' / 'rt4k'), 'set', 'list'],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert 'advanced.crt_effects.tube.shape' in done.stdout
    assert not list(tmp_path.rglob('__pycache__'))


def test_wrapper_is_the_documented_script() -> None:
    """The wrapper is exactly the two lines the installer promises."""
    text = (ROOT / 'mister' / 'rt4k').read_text(encoding='utf-8')
    assert text == (
        '#!/bin/sh\nPYTHONPATH=/media/fat/party-line PYTHONDONTWRITEBYTECODE=1 exec python3 -m party_line "$@"\n'
    )
    assert (ROOT / 'mister' / 'rt4k').stat().st_mode & 0o111 == 0o111
