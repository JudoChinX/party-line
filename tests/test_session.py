"""Tests for the session, against the fake RT4K."""

from __future__ import annotations

import os
import time
from typing import Iterator

import pytest

from party_line import commands
from party_line import port
from party_line import session
from tests.fake_rt4k import FakeRT4K

SNAP = commands.BY_NAME['snap-status']
VER = commands.BY_NAME['ver']


@pytest.fixture(name='sleeps', autouse=True)
def _sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Every wait the session asks for is recorded and costs no time."""
    waited: list[float] = []
    monkeypatch.setattr(session, '_sleep', waited.append)
    return waited


@pytest.fixture(name='link')
def _link(rt4k: FakeRT4K) -> Iterator[session.Session]:
    """A session on the fake's tty, opened the way the package opens it."""
    assert rt4k.running
    path, _ = port.find_tty()
    assert path is not None
    fd = port.open_tty(path)
    port.set_baud(fd, 2000000)
    opened = session.Session(fd)
    yield opened
    opened.close()


def _faster(monkeypatch: pytest.MonkeyPatch, factor: int) -> None:
    """Make every deadline the session keeps pass factor times as fast as the wall clock, waits included."""
    read = getattr(session.Session, '_read')
    monkeypatch.setattr(session, '_now', lambda: time.monotonic() * factor)
    monkeypatch.setattr(session.Session, '_read', lambda self, timeout: read(self, timeout / factor))


def test_the_prefix_the_return_and_the_trailing_spaces_are_stripped(rt4k: FakeRT4K, link: session.Session) -> None:
    """Parsers see the text, nothing around it."""
    rt4k.replies['snap'] = ['[COM] one  \r', '[MCU] two', 'three', '[COM] ']
    assert link.exchange(SNAP) == ['one', 'two', 'three']
    assert rt4k.written == b'snap\r'


def test_until_ends_the_reply_at_the_line_it_accepts(rt4k: FakeRT4K, link: session.Session) -> None:
    """Lines after the accepted one are not part of the reply."""
    rt4k.replies['snap'] = ['[COM] a', '[COM] b', '[COM] c']
    assert link.exchange(SNAP, until=lambda text: text == 'b') == ['a', 'b']


def test_a_unit_that_says_nothing_gives_an_empty_reply(
    rt4k: FakeRT4K, link: session.Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Silence is not an error here; the caller decides what it means."""
    rt4k.silent = True
    _faster(monkeypatch, 100)
    assert link.exchange(VER) == []


def test_a_reply_is_paced_before_the_next_command(sleeps: list[float], link: session.Session) -> None:
    """The unit gets a breath after every reply."""
    link.exchange(VER, until=lambda text: text.startswith('Build'))
    assert sleeps == [session.PACING_S]


def test_a_command_that_fails_validation_sends_nothing(rt4k: FakeRT4K, link: session.Session) -> None:
    """The allowlist's checks run before the tty is touched."""
    with pytest.raises(commands.ValidationError):
        link.exchange(commands.BY_NAME['ls'], '/a/../b')
    assert rt4k.written == b''


def test_a_babbling_unit_is_cut_off_by_the_line_cap(rt4k: FakeRT4K, link: session.Session) -> None:
    """More than MAX_REPLY_LINES lines is an error, not a hang."""
    rt4k.babble = True
    with pytest.raises(session.SessionError, match='lines'):
        link.exchange(VER)


def test_a_babbling_unit_is_cut_off_by_the_clock(
    rt4k: FakeRT4K, link: session.Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A reply that never goes quiet ends at MAX_REPLY_S."""
    rt4k.babble = True
    monkeypatch.setattr(session, 'MAX_REPLY_LINES', 10**9)
    _faster(monkeypatch, 100)
    with pytest.raises(session.SessionError, match='did not end'):
        link.exchange(VER)


def test_a_line_that_is_far_too_long_is_an_error(rt4k: FakeRT4K, link: session.Session) -> None:
    """A line longer than the unit ever sends is refused, whether or not it ends."""
    rt4k.replies['snap'] = ['x' * 5000]
    with pytest.raises(session.SessionError, match='longer'):
        link.exchange(SNAP)


def test_close_releases_the_port_once(rt4k: FakeRT4K) -> None:
    """Closing twice is harmless and leaves no descriptor open."""
    before = len(os.listdir('/proc/self/fd'))
    path, _ = port.find_tty()
    assert path is not None and rt4k.running
    opened = session.Session(port.open_tty(path))
    assert len(os.listdir('/proc/self/fd')) == before + 1
    opened.close()
    opened.close()
    assert len(os.listdir('/proc/self/fd')) == before
