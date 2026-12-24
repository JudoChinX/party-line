"""Shared fixtures: every test sees an empty fake machine unless it asks for the unit."""

from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace
from typing import Iterator

import pytest

from party_line import port
from party_line import session
from party_line import shot
from party_line import writes
from tests.fake_rt4k import FakeRT4K

CEILING_S = 5.0


@pytest.fixture(autouse=True)
def _isolated_port(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point the port module at empty directories under tmp_path, never at the real /dev, /sys or /tmp."""
    (tmp_path / 'dev').mkdir()
    (tmp_path / 'sys-tty').mkdir()
    monkeypatch.setattr(port, 'DEV', str(tmp_path / 'dev'))
    monkeypatch.setattr(port, 'SYS_TTY', str(tmp_path / 'sys-tty'))
    monkeypatch.setattr(port, 'LOCK', str(tmp_path / 'rt4k-serial.lock'))


@pytest.fixture(autouse=True)
def _isolated_copies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the copies of replaced files under tmp_path, never on the real card."""
    monkeypatch.setattr(writes, 'KEPT', str(tmp_path / 'replaced'))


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


@pytest.fixture(name='sleeps', autouse=True)
def _sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Every wait the session asks for is recorded and costs no time."""
    waited: list[float] = []
    monkeypatch.setattr(session, '_sleep', waited.append)
    return waited


@pytest.fixture(name='clock', autouse=True)
def _clock(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, _isolated_port: None, sleeps: list[float]
) -> SimpleNamespace:
    """Run the session on virtual time, which passes only when the fake unit has nothing more to say.

    A wait that ends because the unit answered costs what the answer costs; a wait that would end in silence
    ends at once, by the clock moving on by the whole wait. So deadlines and stalls are decided by what the unit
    does, never by how fast the machine is.
    """
    now = [0.0]

    def wait(seconds: float) -> None:
        sleeps.append(seconds)
        now[0] += seconds

    monkeypatch.setattr(shot, '_now', lambda: now[0])
    monkeypatch.setattr(shot, '_sleep', wait)
    monkeypatch.setattr(writes, '_now', lambda: now[0])
    monkeypatch.setattr(writes, '_sleep', wait)
    if 'rt4k' not in request.fixturenames:
        return SimpleNamespace(now=now, settle=lambda: None)
    unit: FakeRT4K = request.getfixturevalue('rt4k')
    written = [0]
    read = getattr(session.Session, '_read')
    write = getattr(session.Session, '_write')

    def settle() -> None:
        ceiling = time.monotonic() + CEILING_S
        while not unit.idle(written[0]):
            assert time.monotonic() < ceiling, 'the fake unit never finished handling what it was sent'

    def virtual_read(link: session.Session, timeout: float) -> bytes:
        ceiling = time.monotonic() + CEILING_S
        data = read(link, 0.001)
        while not data and not unit.idle(written[0]):
            assert time.monotonic() < ceiling, 'the fake unit is busy and says nothing: its thread has probably died'
            data = read(link, 0.001)
        if not data and unit.idle(written[0]):
            unit.release()
            data = read(link, 0.01)
        now[0] += 0.005 if data else max(0.0, timeout)
        return data

    def counted_write(link: session.Session, data: bytes) -> None:
        written[0] += len(data)
        write(link, data)

    monkeypatch.setattr(session, '_now', lambda: now[0])
    monkeypatch.setattr(session.Session, '_read', virtual_read)
    monkeypatch.setattr(session.Session, '_write', counted_write)
    return SimpleNamespace(now=now, settle=settle)
