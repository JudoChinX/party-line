"""Tests for the session, against the fake RT4K."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Callable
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
    monkeypatch.setattr(session, 'MAX_REPLY_S', 0.2)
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


def _wait(condition: Callable[[], bool]) -> None:
    """Wait for the fake's responder thread to have seen something."""
    deadline = time.monotonic() + 5.0
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.005)
    assert condition()


def _fds() -> int:
    """How many descriptors this process has open."""
    return len(os.listdir('/proc/self/fd'))


def test_connect_finds_a_unit_at_run_speed(rt4k: FakeRT4K) -> None:
    """The ladder stops at the first rung that answers; model and firmware come from `ver`."""
    link, warning = session.connect()
    try:
        assert warning is None
        assert (link.model, link.firmware, link.baud) == ('RT4KPRO', '1.99.21', session.RUN_BAUD)
        assert rt4k.lines == ['ver']
        assert rt4k.baud == session.RUN_BAUD
    finally:
        link.close()


def test_connect_passes_the_ports_warning_on(rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch) -> None:
    """The warning find_tty gives is returned, not swallowed."""
    path, _ = port.find_tty()
    assert rt4k.running
    monkeypatch.setattr(port, 'find_tty', lambda: (path, 'careful'))
    link, warning = session.connect()
    link.close()
    assert warning == 'careful'


def test_connect_without_a_unit_says_so(tmp_path: Path) -> None:
    """No port, no descriptor, and the port module's own error."""
    before = _fds()
    with pytest.raises(port.NotFoundError):
        session.connect()
    assert _fds() == before
    assert tmp_path.exists()


def test_a_unit_left_at_transfer_speed_is_brought_back(rt4k: FakeRT4K) -> None:
    """After a dead transfer the unit is at 1 M: connect finds it there and negotiates 2 M."""
    rt4k.rate = session.TRANSFER_BAUD
    link, _ = session.connect()
    try:
        assert link.baud == session.RUN_BAUD
        assert rt4k.rate == rt4k.baud == session.RUN_BAUD
        assert 'baud 2000000' in rt4k.lines
        assert rt4k.lines[-1] == 'baud ok'
    finally:
        link.close()


def test_a_unit_that_answers_at_no_speed_is_no_reply(rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every rung is tried, then NoReplyError, and the descriptor is closed."""
    rt4k.silent = True
    _faster(monkeypatch, 100)
    before = _fds()
    with pytest.raises(session.NoReplyError):
        session.connect()
    assert _fds() == before
    _wait(lambda: rt4k.written.count(b'ver\r') == len(session.LADDER))


_unsupported_cases = {
    'too_old': {'firmware': '1.74.0'},
    'just_below': {'firmware': '1.74.99'},
    'garbled_digit': {'firmware': '1.9\xb2'},
    'not_a_version': {'firmware': 'beta'},
}


@pytest.mark.parametrize('case', _unsupported_cases.values(), ids=_unsupported_cases.keys())
def test_firmware_that_cannot_be_read_is_unsupported(rt4k: FakeRT4K, case: dict) -> None:
    """Too old or unparseable firmware is refused, with the descriptor closed and the speed left alone."""
    rt4k.firmware = case['firmware']
    before = _fds()
    with pytest.raises(session.UnsupportedError):
        session.connect()
    assert _fds() == before
    assert rt4k.lines == ['ver']


def test_a_unit_that_will_not_switch_back_is_an_error_and_closed(rt4k: FakeRT4K) -> None:
    """If the climb to 2 M is refused, connect fails and closes the port."""
    rt4k.rate = session.TRANSFER_BAUD
    rt4k.confirm = False
    before = _fds()
    with pytest.raises(session.SessionError, match='did not confirm'):
        session.connect()
    assert _fds() == before


def test_a_port_that_refuses_a_speed_is_closed(rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch) -> None:
    """Whatever start raises, the descriptor does not leak."""
    assert rt4k.running

    def refuse(_fd: int, _rate: int) -> None:
        raise port.PortError('no')

    monkeypatch.setattr(port, 'set_baud', refuse)
    before = _fds()
    with pytest.raises(port.PortError):
        session.connect()
    assert _fds() == before
