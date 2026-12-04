"""Shared fixtures: every test sees an empty fake machine unless it asks for the unit."""

from __future__ import annotations

from pathlib import Path
from typing import Iterator

import pytest

from party_line import port
from tests.fake_rt4k import FakeRT4K


@pytest.fixture(autouse=True)
def _isolated_port(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point the port module at empty directories under tmp_path, never at the real /dev, /sys or /tmp."""
    (tmp_path / 'dev').mkdir()
    (tmp_path / 'sys-tty').mkdir()
    monkeypatch.setattr(port, 'DEV', str(tmp_path / 'dev'))
    monkeypatch.setattr(port, 'SYS_TTY', str(tmp_path / 'sys-tty'))
    monkeypatch.setattr(port, 'LOCK', str(tmp_path / 'rt4k-serial.lock'))


@pytest.fixture(name='rt4k')
def _rt4k() -> Iterator[FakeRT4K]:
    """A started fake RT4K, attached as the renamed node, found by port.find_tty()."""
    fake = FakeRT4K()
    try:
        fake.attach(port.DEV, port.SYS_TTY)
        fake.start()
        yield fake
    finally:
        fake.stop()
