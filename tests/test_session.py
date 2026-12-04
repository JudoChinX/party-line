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
    opened.baud = session.RUN_BAUD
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
    assert link.send(SNAP).lines == ['one', 'two', 'three']
    assert rt4k.written == b'snap\r'


def test_a_refusal_ends_the_reply_at_once(rt4k: FakeRT4K, link: session.Session) -> None:
    """Lines after a `Bad Command` are not waited for or kept."""
    rt4k.replies['snap'] = ['[COM] Bad Command: snap', '[COM] c']
    with pytest.raises(session.RefusedError) as caught:
        link.send(SNAP)
    assert caught.value.lines == ['Bad Command: snap']


def test_an_echoed_abort_frame_is_not_a_refusal(rt4k: FakeRT4K, link: session.Session) -> None:
    """The unit echoes a frame it did not want as a bad command; that is about the last transfer, not this command."""
    rt4k.replies['snap'] = ['[COM] Bad Command: \xa5Z\x01\x02', '[COM] snap state 0 row 0 lost 0']
    assert link.send(SNAP).lines == ['snap state 0 row 0 lost 0']


def test_a_unit_that_says_nothing_is_no_reply(
    rt4k: FakeRT4K, link: session.Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Silence to a command is its own error."""
    rt4k.silent = True
    _faster(monkeypatch, 100)
    with pytest.raises(session.NoReplyError):
        link.send(VER)


def test_a_reply_is_paced_before_the_next_command(sleeps: list[float], link: session.Session) -> None:
    """The unit gets a breath after every reply."""
    link.send(VER)
    assert sleeps == [session.PACING_S]


def test_a_command_that_fails_validation_sends_nothing(rt4k: FakeRT4K, link: session.Session) -> None:
    """The allowlist's checks run before the tty is touched."""
    with pytest.raises(commands.ValidationError):
        link.send(commands.BY_NAME['stat'], '/a/../b')
    assert rt4k.written == b''


def test_a_command_that_is_not_text_is_not_sent_as_text(rt4k: FakeRT4K, link: session.Session) -> None:
    """Downloads have their own methods; send refuses them before the tty is touched."""
    with pytest.raises(ValueError, match='not a text or listing command'):
        link.send(commands.BY_NAME['osd'])
    assert rt4k.written == b''


def test_a_babbling_unit_is_cut_off_by_the_line_cap(rt4k: FakeRT4K, link: session.Session) -> None:
    """More than MAX_REPLY_LINES lines is an error, not a hang."""
    rt4k.babble = True
    with pytest.raises(session.SessionError, match='lines'):
        link.send(VER)


def test_a_babbling_unit_is_cut_off_by_the_clock(
    rt4k: FakeRT4K, link: session.Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A reply that never goes quiet ends at MAX_REPLY_S."""
    rt4k.babble = True
    monkeypatch.setattr(session, 'MAX_REPLY_LINES', 10**9)
    monkeypatch.setattr(session, 'MAX_REPLY_S', 0.2)
    with pytest.raises(session.SessionError, match='did not end'):
        link.send(VER)


def test_a_line_that_is_far_too_long_is_an_error(rt4k: FakeRT4K, link: session.Session) -> None:
    """A line longer than the unit ever sends is refused, whether or not it ends."""
    rt4k.replies['snap'] = ['x' * 5000]
    with pytest.raises(session.SessionError, match='longer'):
        link.send(SNAP)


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


_send_cases = {
    'ver': {'name': 'ver', 'value': None, 'wire': 'ver'},
    'profile': {'name': 'profile', 'value': None, 'wire': 'prof get'},
    'input': {'name': 'input', 'value': None, 'wire': 'input'},
    'output': {'name': 'output', 'value': None, 'wire': 'output'},
    'struct': {'name': 'struct', 'value': None, 'wire': 'struct'},
    'stat': {'name': 'stat', 'value': '/profile/DV1/MENU.rt4', 'wire': 'stat /profile/DV1/MENU.rt4'},
    'stat_spaced': {'name': 'stat', 'value': '/screenshots/snap 0.png', 'wire': 'stat /screenshots/snap 0.png'},
    'load': {
        'name': 'load',
        'value': 'DV1/MENU.rt4',
        'wire': 'prof load DV1/MENU.rt4',
        'reply': ['[COM] prof load ok DV1/MENU.rt4'],
    },
    'remote': {'name': 'remote', 'value': 'menu', 'wire': 'remote menu', 'reply': ['[COM] Serial Remote: menu']},
    'wake': {'name': 'wake', 'value': None, 'wire': 'pwr on'},
}


@pytest.mark.parametrize('case', _send_cases.values(), ids=_send_cases.keys())
def test_each_text_command_gets_the_reply_the_unit_gave(rt4k: FakeRT4K, link: session.Session, case: dict) -> None:
    """The wire text goes out as the row renders it, and the reply comes back parsed from the unit's own lines."""
    if 'reply' in case:
        rt4k.replies[case['wire']] = case['reply']
    command = commands.BY_NAME[case['name']]
    reply = link.send(command, case['value'])
    assert rt4k.lines == [case['wire']]
    assert reply.lines
    assert reply.content == b''
    assert command.parse(reply.lines) is not None


def test_wake_succeeds_on_the_bad_command_the_unit_answers_with(link: session.Session) -> None:
    """The sleeping unit answers `Bad Command: pwr on`; for that command it is the success reply."""
    assert link.send(commands.BY_NAME['wake']).lines == ['Bad Command: pwr on']


def test_other_commands_that_get_a_bad_command_are_refused(link: session.Session) -> None:
    """A unit that does not know `prof load` says so, and the lines come with the error."""
    with pytest.raises(session.RefusedError) as caught:
        link.send(commands.BY_NAME['load'], 'DV1/MENU.rt4')
    assert caught.value.lines == ['Bad Command: prof load DV1/MENU.rt4']


def test_a_reply_that_lacks_what_the_command_expects_is_refused(rt4k: FakeRT4K, link: session.Session) -> None:
    """`prof load` is only done when the unit says `prof load ok`."""
    rt4k.replies['prof load DV1/MENU.rt4'] = ['[COM] prof load err=2']
    with pytest.raises(session.RefusedError, match='refused load'):
        link.send(commands.BY_NAME['load'], 'DV1/MENU.rt4')


def test_a_file_that_is_not_there_is_missing(rt4k: FakeRT4K, link: session.Session) -> None:
    """`stat err=2 NOSUCH` is MissingError, not a refusal."""
    rt4k.replies['stat /gone.bin'] = ['[COM] stat err=2 NOSUCH']
    with pytest.raises(session.MissingError, match='NOSUCH'):
        link.send(commands.BY_NAME['stat'], '/gone.bin')


def test_a_transfer_runs_at_transfer_speed_and_comes_back(rt4k: FakeRT4K, link: session.Session) -> None:
    """Both ends are at 1 M inside the bracket and at 2 M after it, each switch confirmed."""
    inside = link.transfer(lambda: (rt4k.baud, rt4k.rate, link.baud))
    assert inside == (session.TRANSFER_BAUD,) * 3
    assert (rt4k.baud, rt4k.rate, link.baud) == (session.RUN_BAUD,) * 3
    assert rt4k.lines == ['baud 1000000', 'baud ok', 'baud 2000000', 'baud ok']
    assert not link.notes


def test_the_speed_comes_back_when_the_work_fails(rt4k: FakeRT4K, link: session.Session) -> None:
    """The work's own error passes through and the line is at run speed again."""

    def fail() -> None:
        raise KeyError('boom')

    with pytest.raises(KeyError):
        link.transfer(fail)
    assert (rt4k.baud, rt4k.rate, link.baud) == (session.RUN_BAUD,) * 3


def test_a_failed_return_is_noted_and_does_not_replace_the_result(rt4k: FakeRT4K, link: session.Session) -> None:
    """The unit that will not confirm the climb stays at 1 M; the caller still gets the work's result."""

    def work() -> str:
        rt4k.confirm = False
        return 'done'

    assert link.transfer(work) == 'done'
    assert len(link.notes) == 1
    assert 'did not confirm 2000000' in link.notes[0]
    assert (rt4k.baud, rt4k.rate, link.baud) == (session.TRANSFER_BAUD,) * 3


def test_a_failed_return_does_not_hide_the_works_error(rt4k: FakeRT4K, link: session.Session) -> None:
    """When both fail the caller sees the work's error."""

    def work() -> None:
        rt4k.confirm = False
        raise KeyError('first')

    with pytest.raises(KeyError, match='first'):
        link.transfer(work)
    assert len(link.notes) == 1


def test_an_unconfirmed_switch_reverts_after_the_units_window_and_raises(
    rt4k: FakeRT4K, link: session.Session, sleeps: list[float]
) -> None:
    """The unit takes its old speed back after its 5 s window; the session waits that out and does too."""
    rt4k.confirm = False
    with pytest.raises(session.SessionError, match='did not confirm 1000000'):
        link.transfer(lambda: pytest.fail('the work must not run'))
    assert session.BAUD_REVERT_S in sleeps
    assert session.BAUD_REVERT_S > 5.0
    assert (rt4k.baud, rt4k.rate, link.baud) == (session.RUN_BAUD,) * 3


def test_a_unit_that_will_not_switch_is_an_error_and_the_speed_is_unchanged(
    rt4k: FakeRT4K, link: session.Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No `baud switching` line: nothing was changed and nothing is reverted."""
    rt4k.silent = True
    _faster(monkeypatch, 100)
    with pytest.raises(session.SessionError, match='would not switch'):
        link.transfer(lambda: pytest.fail('the work must not run'))
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


LS = commands.BY_NAME['ls']


def _quiet(rt4k: FakeRT4K, wire: str) -> list[str]:
    """The captured reply to a wire line without the baud handshake lines the capture happened to include."""
    return [line for line in rt4k.replies[wire] if 'baud' not in line]


def test_a_listing_is_read_at_transfer_speed(rt4k: FakeRT4K, link: session.Session) -> None:
    """The captured root listing has 53 entries, none cut off, and the line is back at 2 M afterwards."""
    rt4k.replies['ls /'] = _quiet(rt4k, 'ls /')
    reply = link.send(LS, '/')
    parsed = LS.parse(reply.lines)
    assert (parsed['count'], parsed['truncated']) == (53, False)
    assert reply.lines[-1] == 'ls end 53'
    assert rt4k.lines == ['baud 1000000', 'baud ok', 'ls /', 'baud 2000000', 'baud ok']
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_a_listing_the_unit_cut_short_says_so(rt4k: FakeRT4K, link: session.Session) -> None:
    """The unit's `ls truncated` line, added before `ls end`, is kept and reported."""
    lines = _quiet(rt4k, 'ls /')
    rt4k.replies['ls /'] = [*lines[:-1], '[COM] ls truncated 512', lines[-1]]
    parsed = LS.parse(link.send(LS, '/').lines)
    assert (parsed['count'], parsed['truncated']) == (53, True)


def test_a_listing_the_unit_refuses_is_refused(rt4k: FakeRT4K, link: session.Session) -> None:
    """`ls err` and `Bad Command` both refuse, with the line the unit sent."""
    rt4k.replies['ls /gone'] = ['[COM] ls err=2 NOSUCH']
    with pytest.raises(session.RefusedError) as caught:
        link.send(LS, '/gone')
    assert caught.value.lines == ['ls err=2 NOSUCH']
    with pytest.raises(session.RefusedError) as caught:
        link.send(LS, '/other')
    assert caught.value.lines == ['Bad Command: ls /other']
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_a_listing_that_never_ends_is_an_error(
    rt4k: FakeRT4K, link: session.Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Entries with no `ls end` are not a whole listing."""
    monkeypatch.setattr(session, '_LISTING_FIRST_S', 0.3)
    monkeypatch.setattr(session, '_LISTING_IDLE_S', 0.3)
    rt4k.replies['ls /half'] = ['[COM] ent t=F sz=1 mt=1 nm=a']
    with pytest.raises(session.SessionError, match='ls end'):
        link.send(LS, '/half')
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_a_listing_with_no_reply_is_no_reply(
    rt4k: FakeRT4K, link: session.Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Silence at the transfer speed is NoReplyError, and the line comes back."""
    monkeypatch.setattr(session, '_LISTING_FIRST_S', 0.2)
    rt4k.replies['ls /quiet'] = []
    with pytest.raises(session.NoReplyError):
        link.send(LS, '/quiet')
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2
