"""Tests for the session, against the fake RT4K."""

from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Callable
from typing import Iterator
from typing import TypeVar

import pytest

from party_line import commands
from party_line import port
from party_line import rtl1
from party_line import session
from tests import fake_rt4k
from tests.fake_rt4k import FakeRT4K

_T = TypeVar('_T')
_real_now = getattr(session, '_now')
_real_sleep = getattr(session, '_sleep')
SNAP = commands.BY_NAME['snap-status']
VER = commands.BY_NAME['ver']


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
    echo = rtl1.encode_frame(0x0102, rtl1.TYPE_ABORT, 3).decode('latin-1')
    rt4k.replies['snap'] = [f'[COM] Bad Command: {echo}', '[COM] snap state 0 row 0 lost 0']
    assert link.send(SNAP).lines == ['snap state 0 row 0 lost 0']


def test_a_unit_that_says_nothing_is_no_reply(rt4k: FakeRT4K, link: session.Session) -> None:
    """Silence to a command is its own error."""
    rt4k.faults.silent = True
    with pytest.raises(session.NoReplyError):
        link.send(VER)


def test_a_text_command_waits_as_long_as_it_is_told_for_the_first_line(
    rt4k: FakeRT4K, link: session.Session, clock: SimpleNamespace
) -> None:
    """Silence costs `first` seconds, 0.6 unless the caller asks for more."""
    rt4k.faults.silent = True
    for first, waited in ((None, session.REPLY_FIRST_S), (2.0, 2.0)):
        before = clock.now[0]
        with pytest.raises(session.NoReplyError):
            link.send(VER, **({} if first is None else {'first': first}))
        assert waited <= clock.now[0] - before < waited + 0.1


def test_the_capture_reply_ends_at_its_own_line(rt4k: FakeRT4K, link: session.Session) -> None:
    """The `snap:` line is the end of the reply, whatever follows it: no idle wait decides it."""
    rt4k.replies['snap 2'] = ['[COM] noise', '[COM] snap: snap 0.png 8x6', '[COM] after']
    assert link.send(commands.BY_NAME['snap-take'], '2').lines == ['noise', 'snap: snap 0.png 8x6']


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
    rt4k.faults.babble = True
    with pytest.raises(session.SessionError, match='lines'):
        link.send(VER)


def test_a_folder_of_more_than_1023_entries_is_a_protocol_error(rt4k: FakeRT4K, link: session.Session) -> None:
    """The reply-line cap counts the `ls end` line, so 1,023 entries list and 1,024 do not."""
    ls = commands.BY_NAME['ls']
    for count, listed in ((1023, True), (1024, False)):
        rt4k.replies['ls /big'] = [f'[COM] ent t=F sz=1 mt=1 nm=f{n}' for n in range(count)] + [f'[COM] ls end {count}']
        if listed:
            assert len(link.send(ls, '/big').lines) == count + 1
        else:
            with pytest.raises(session.SessionError, match='lines'):
                link.send(ls, '/big')


def test_a_babbling_unit_is_cut_off_by_the_clock(
    rt4k: FakeRT4K, link: session.Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A reply that never goes quiet ends at MAX_REPLY_S."""
    rt4k.faults.babble = True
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


def _transfer(link: session.Session, work: Callable[[], _T]) -> _T:
    """Run work at the transfer speed, through the session's own bracket."""
    return getattr(link, '_transfer')(work)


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


def test_a_unit_that_answers_at_no_speed_is_no_reply(rt4k: FakeRT4K) -> None:
    """Every rung is tried, then NoReplyError, and the descriptor is closed."""
    rt4k.faults.silent = True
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
    rt4k.faults.confirm = False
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
    inside = _transfer(link, lambda: (rt4k.baud, rt4k.rate, link.baud))
    assert inside == (session.TRANSFER_BAUD,) * 3
    assert (rt4k.baud, rt4k.rate, link.baud) == (session.RUN_BAUD,) * 3
    assert rt4k.lines == ['baud 1000000', 'baud ok', 'baud 2000000', 'baud ok']
    assert not link.notes


def test_the_speed_comes_back_when_the_work_fails(rt4k: FakeRT4K, link: session.Session) -> None:
    """The work's own error passes through and the line is at run speed again."""

    def fail() -> None:
        raise KeyError('boom')

    with pytest.raises(KeyError):
        _transfer(link, fail)
    assert (rt4k.baud, rt4k.rate, link.baud) == (session.RUN_BAUD,) * 3


def test_a_failed_return_is_noted_and_does_not_replace_the_result(rt4k: FakeRT4K, link: session.Session) -> None:
    """The unit that will not confirm the climb stays at 1 M; the caller still gets the work's result."""

    def work() -> str:
        rt4k.faults.confirm = False
        return 'done'

    assert _transfer(link, work) == 'done'
    assert len(link.notes) == 1
    assert 'did not confirm 2000000' in link.notes[0]
    assert (rt4k.baud, rt4k.rate, link.baud) == (session.TRANSFER_BAUD,) * 3


def test_a_failed_return_does_not_hide_the_works_error(rt4k: FakeRT4K, link: session.Session) -> None:
    """When both fail the caller sees the work's error."""

    def work() -> None:
        rt4k.faults.confirm = False
        raise KeyError('first')

    with pytest.raises(KeyError, match='first'):
        _transfer(link, work)
    assert len(link.notes) == 1


def test_an_unconfirmed_switch_reverts_after_the_units_window_and_raises(
    rt4k: FakeRT4K, link: session.Session, sleeps: list[float]
) -> None:
    """The unit takes its old speed back after its 5 s window; the session waits that out and does too."""
    rt4k.faults.confirm = False
    with pytest.raises(session.SessionError, match='did not confirm 1000000'):
        _transfer(link, lambda: pytest.fail('the work must not run'))
    assert session.BAUD_REVERT_S in sleeps
    assert session.BAUD_REVERT_S > 5.0
    assert (rt4k.baud, rt4k.rate, link.baud) == (session.RUN_BAUD,) * 3


def test_a_unit_that_will_not_switch_is_an_error_and_the_speed_is_unchanged(
    rt4k: FakeRT4K, link: session.Session
) -> None:
    """No `baud switching` line: nothing was changed and nothing is reverted."""
    rt4k.faults.silent = True
    with pytest.raises(session.SessionError, match='would not switch'):
        _transfer(link, lambda: pytest.fail('the work must not run'))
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


OSD = commands.BY_NAME['osd']


def _acks(rt4k: FakeRT4K) -> list[tuple[int, int]]:
    """The (nonce, seq) of every ACK frame the fake has seen."""
    return [(frame.nonce, frame.seq) for frame in rt4k.frames if frame.kind == rtl1.TYPE_ACK]


def test_the_menu_is_downloaded_with_one_ack_per_frame(rt4k: FakeRT4K, link: session.Session) -> None:
    """`osd -a` gives 4,096 bytes in two data frames, and the response frame is acknowledged too."""
    reply = link.download(OSD)
    assert len(reply.content) == 4096
    assert reply.ready['rows'] == '32'
    assert reply.ready['stride'] == '64'
    assert reply.ready['width'] == '40'
    assert reply.lines == [rt4k.osd[0][len('[COM] ') :]]
    assert _acks(rt4k) == [(0xBFAD, 0), (0xBFAD, 1), (0xBFAD, 2)]
    assert rt4k.lines == ['baud 1000000', 'baud ok', 'osd -a', 'baud 2000000', 'baud ok']
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2
    assert commands.parse_osd(reply.content, reply.ready)['rows'][0].strip() == 'Profile Loaded'


def test_the_downloaded_bytes_are_what_the_unit_sent(rt4k: FakeRT4K, link: session.Session) -> None:
    """The content is the data frames' payloads joined, and its SHA-256 is the response frame's."""
    frames = rt4k.osd[1]
    reply = link.download(OSD)
    assert reply.content == b''.join(frame.payload for frame in frames if frame.kind == rtl1.TYPE_DATA)
    assert hashlib.sha256(reply.content).digest() == frames[-1].payload


def test_a_download_the_unit_refuses_is_refused(rt4k: FakeRT4K, link: session.Session) -> None:
    """A busy unit says so instead of sending a ready line; the speed comes back."""
    rt4k.replies['osd -a'] = ['[COM] osd err: busy']
    with pytest.raises(session.RefusedError) as caught:
        link.download(OSD)
    assert caught.value.lines == ['osd err: busy']
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_a_download_with_no_ready_line_is_no_reply(
    rt4k: FakeRT4K, link: session.Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A silent unit gives NoReplyError, not a hang."""
    rt4k.replies['osd -a'] = []
    monkeypatch.setattr(session, '_READY_S', 0.2)
    with pytest.raises(session.NoReplyError):
        link.download(OSD)
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_a_command_that_is_not_a_download_is_not_run_as_one(rt4k: FakeRT4K, link: session.Session) -> None:
    """Only acknowledged downloads go through download; nothing is sent otherwise."""
    with pytest.raises(ValueError, match='not an acknowledged download'):
        link.download(commands.BY_NAME['ver'])
    assert rt4k.written == b''


def test_a_unit_that_stops_sending_is_an_error(rt4k: FakeRT4K, link: session.Session) -> None:
    """Without the next frame the download gives up after STALL_S instead of waiting for ever."""
    rt4k.osd = (rt4k.osd[0], [rtl1.Frame(0xBFAD, rtl1.TYPE_DATA, 0, b'x' * 10, True)])
    with pytest.raises(session.SessionError, match='stopped sending'):
        link.download(OSD)


GET = commands.BY_NAME['get']
MENU = '/profile/DV1/MENU.rt4'


def _wire(path: str, offset: int = 0, length: int = session.WINDOW) -> str:
    """The line the session sends for one window of a file."""
    return f'get -a -o {offset} -l {length} -- {path}'


def _profile() -> bytes:
    """The recorded profile, put back together from the frames the unit sent."""
    recorded = (Path(__file__).parent / 'fixtures' / 'get-profile.raw').read_bytes()
    frames = rtl1.Decoder().feed(recorded[recorded.index(rtl1.MAGIC) :])
    return b''.join(frame.payload for frame in frames if frame.kind == rtl1.TYPE_DATA)


def _bytes(size: int) -> bytes:
    """Content that differs from one window to the next."""
    return bytes((index * 31 + index // 251) % 256 for index in range(size))


def _gets(rt4k: FakeRT4K) -> list[str]:
    """The `get` lines the unit was sent."""
    return [line for line in rt4k.lines if line.startswith('get ')]


def test_a_file_that_fits_one_window_is_one_window(rt4k: FakeRT4K, link: session.Session) -> None:
    """The recorded profile is 23,004 bytes: one request, and `total` comes back."""
    rt4k.files[MENU] = _profile()
    reply = link.fetch(GET, MENU)
    assert len(reply.content) == 23004
    assert reply.content == rt4k.files[MENU]
    assert reply.ready == {'total': '23004'}
    assert commands.parse_file(reply.content, reply.ready)['size'] == 23004
    assert rt4k.lines == ['baud 1000000', 'baud ok', _wire(MENU), 'baud 2000000', 'baud ok']
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_a_larger_file_is_read_in_windows(rt4k: FakeRT4K, link: session.Session) -> None:
    """600,000 bytes is three windows, each asked for at its own offset."""
    rt4k.files['/big.bin'] = _bytes(600000)
    reply = link.fetch(GET, '/big.bin')
    assert reply.content == rt4k.files['/big.bin']
    assert reply.ready == {'total': '600000'}
    assert _gets(rt4k) == [_wire('/big.bin', offset) for offset in (0, 262144, 524288)]


def test_a_file_of_whole_windows_costs_no_extra_request(rt4k: FakeRT4K, link: session.Session) -> None:
    """Two exact windows are two requests, not three."""
    rt4k.files['/even.bin'] = _bytes(2 * session.WINDOW)
    assert link.fetch(GET, '/even.bin').content == rt4k.files['/even.bin']
    assert _gets(rt4k) == [_wire('/even.bin', 0), _wire('/even.bin', session.WINDOW)]


def test_an_empty_file_is_valid(rt4k: FakeRT4K, link: session.Session) -> None:
    """Nothing to read is one request and empty content."""
    rt4k.files['/empty.bin'] = b''
    reply = link.fetch(GET, '/empty.bin')
    assert (reply.content, reply.ready) == (b'', {'total': '0'})
    assert _gets(rt4k) == [_wire('/empty.bin')]


_slice_cases = {
    'inside_one_window': {'offset': 300000, 'length': 1000, 'wires': [(300000, 1000)]},
    'across_windows': {'offset': 100, 'length': 300000, 'wires': [(100, 262144), (262244, 37856)]},
    'past_the_end': {'offset': 599000, 'length': 5000, 'wires': [(599000, 5000)]},
    'from_the_offset_to_the_end': {'offset': 400000, 'length': None, 'wires': [(400000, 262144)]},
}


@pytest.mark.parametrize('case', _slice_cases.values(), ids=_slice_cases.keys())
def test_a_slice_asks_only_for_what_it_needs(rt4k: FakeRT4K, link: session.Session, case: dict) -> None:
    """Offset and length bound the windows and the bytes returned."""
    rt4k.files['/big.bin'] = _bytes(600000)
    reply = link.fetch(GET, '/big.bin', case['offset'], case['length'])
    end = len(rt4k.files['/big.bin']) if case['length'] is None else case['offset'] + case['length']
    assert reply.content == rt4k.files['/big.bin'][case['offset'] : end]
    assert _gets(rt4k) == [_wire('/big.bin', offset, length) for offset, length in case['wires']]


def test_a_screenshot_path_with_a_space_goes_out_as_it_is(rt4k: FakeRT4K, link: session.Session) -> None:
    """The one place a path may hold a space; the unit takes the rest of the line."""
    rt4k.files['/screenshots/snap 0.png'] = b'png'
    assert link.fetch(GET, '/screenshots/snap 0.png').content == b'png'
    assert _gets(rt4k) == [_wire('/screenshots/snap 0.png')]


def test_a_file_the_unit_cannot_open_is_missing(rt4k: FakeRT4K, link: session.Session) -> None:
    """`get err: cannot open` is MissingError, and the line is back at run speed."""
    with pytest.raises(session.MissingError, match='cannot open /nope.bin'):
        link.fetch(GET, '/nope.bin')
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_a_bad_path_or_range_is_refused_before_anything_is_sent(rt4k: FakeRT4K, link: session.Session) -> None:
    """Validation runs first, for the path and for the numbers."""
    with pytest.raises(commands.ValidationError):
        link.fetch(GET, '/a/../b')
    with pytest.raises(commands.ValidationError):
        link.fetch(GET, '/a', offset=-1)
    with pytest.raises(ValueError, match='not a ranged read'):
        link.fetch(commands.BY_NAME['stat'], '/a')
    assert rt4k.written == b''


def test_a_window_that_is_not_the_one_asked_for_is_an_error(rt4k: FakeRT4K, link: session.Session) -> None:
    """A ready line at another offset does not get stitched into the file."""
    rt4k.files['/a.bin'] = b'abc'
    rt4k.faults.window_offset = 1
    with pytest.raises(session.SessionError, match='not the one asked for'):
        link.fetch(GET, '/a.bin')


def test_a_window_that_comes_back_empty_before_the_end_is_an_error(rt4k: FakeRT4K, link: session.Session) -> None:
    """A unit that says the file is longer than it sends does not keep the loop spinning."""
    rt4k.files['/a.bin'] = b''
    rt4k.faults.claim_total = 100
    with pytest.raises(session.SessionError, match='came back empty'):
        link.fetch(GET, '/a.bin')


def test_a_short_window_before_the_end_is_an_error(rt4k: FakeRT4K, link: session.Session) -> None:
    """A unit that says the file is longer than it sends, a little at a time, is refused at the first short window."""
    rt4k.files['/a.bin'] = b'abc' * 10
    rt4k.faults.claim_total = 100
    with pytest.raises(session.SessionError, match='shorter than 2048 bytes'):
        link.fetch(GET, '/a.bin')


def test_a_total_that_is_not_a_number_is_an_error(
    rt4k: FakeRT4K, link: session.Session, clock: SimpleNamespace
) -> None:
    """The size comes from the unit and is read as a plain decimal or not at all."""
    rt4k.files['/a.bin'] = b'abc'
    rt4k.faults.claim_total = -1
    with pytest.raises(session.SessionError, match='no usable total'):
        link.fetch(GET, '/a.bin')
    clock.settle()
    assert len(_aborts(rt4k)) == 1


def _aborts(rt4k: FakeRT4K) -> list[rtl1.Frame]:
    """The abort frames the fake has seen."""
    return [frame for frame in rt4k.frames if frame.kind == rtl1.TYPE_ABORT]


def test_a_stalled_window_is_aborted_once_and_asked_for_again(
    rt4k: FakeRT4K, link: session.Session, clock: SimpleNamespace
) -> None:
    """The unit stops after 5 frames: one abort frame (nonce and next sequence), then the whole window again."""
    rt4k.files[MENU] = _profile()
    rt4k.faults.stall_after = 5
    reply = link.fetch(GET, MENU)
    assert reply.content == rt4k.files[MENU]
    clock.settle()
    assert [(frame.nonce, frame.seq) for frame in _aborts(rt4k)] == [(0x5B16, 5)]
    assert _gets(rt4k) == [_wire(MENU)] * 2
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_the_units_echo_of_the_abort_does_not_refuse_the_retry(
    rt4k: FakeRT4K, link: session.Session, monkeypatch: pytest.MonkeyPatch, clock: SimpleNamespace
) -> None:
    """The unit answers the abort frame with `Bad Command: <frame>`; with no time to drain it, the retry reads it."""
    monkeypatch.setattr(session, '_ABORT_DRAIN_S', 0.0)
    rt4k.files[MENU] = _profile()
    rt4k.faults.stall_after = 3
    assert link.fetch(GET, MENU).content == rt4k.files[MENU]
    clock.settle()
    assert len(_aborts(rt4k)) == 1


def test_a_wrong_digest_is_asked_for_again_without_an_abort(
    rt4k: FakeRT4K, link: session.Session, clock: SimpleNamespace
) -> None:
    """The window arrived whole, so there is nothing to abort: the data is dropped and fetched again."""
    rt4k.files[MENU] = _profile()
    rt4k.faults.corrupt_sha = 1
    assert link.fetch(GET, MENU).content == rt4k.files[MENU]
    assert _gets(rt4k) == [_wire(MENU)] * 2
    clock.settle()
    assert not _aborts(rt4k)
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_a_download_is_retried_too(rt4k: FakeRT4K, link: session.Session) -> None:
    """The menu goes through the same attempts as a file window."""
    rt4k.faults.corrupt_sha = 1
    assert len(link.download(OSD).content) == 4096
    assert rt4k.lines.count('osd -a') == 2


def test_a_window_that_keeps_failing_gives_up_after_four_attempts(rt4k: FakeRT4K, link: session.Session) -> None:
    """Four attempts in all, then SessionError; the line is back at run speed."""
    rt4k.files[MENU] = _profile()
    rt4k.faults.corrupt_sha = session.WINDOW_ATTEMPTS
    with pytest.raises(session.SessionError, match='failed 4 times'):
        link.fetch(GET, MENU)
    assert _gets(rt4k) == [_wire(MENU)] * session.WINDOW_ATTEMPTS
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_the_attempts_are_counted_for_each_window(rt4k: FakeRT4K, link: session.Session) -> None:
    """A failure in one window does not use up the next one's attempts."""
    rt4k.files['/big.bin'] = _bytes(600000)
    rt4k.faults.corrupt_sha = 3
    assert link.fetch(GET, '/big.bin').content == rt4k.files['/big.bin']
    assert len(_gets(rt4k)) == 3 + 3


def test_a_file_over_the_cap_is_refused_before_any_data(
    rt4k: FakeRT4K, link: session.Session, clock: SimpleNamespace
) -> None:
    """A total over MAX_FILE is RefusedError at the ready line: one abort, nothing acknowledged, speed restored."""
    rt4k.files['/huge.bin'] = b'abc'
    rt4k.faults.claim_total = session.MAX_FILE + 1
    with pytest.raises(session.RefusedError, match='over the'):
        link.fetch(GET, '/huge.bin')
    clock.settle()
    assert len(_aborts(rt4k)) == 1
    assert not _acks(rt4k)
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_a_file_exactly_at_the_cap_is_not_refused(
    rt4k: FakeRT4K, link: session.Session, clock: SimpleNamespace
) -> None:
    """MAX_FILE itself is allowed; the refusal starts one byte above it."""
    rt4k.files['/edge.bin'] = b'abc'
    rt4k.faults.claim_total = session.MAX_FILE
    assert link.fetch(GET, '/edge.bin', 0, 1).content == b'a'
    clock.settle()
    assert not _aborts(rt4k)


_nonce_cases = {
    'one_over_16_bits': {'text': '0x10000'},
    'very_long': {'text': '0x' + 'F' * 2000},
    'not_hex': {'text': 'xyz'},
    'missing': {'text': ''},
}


@pytest.mark.parametrize('case', _nonce_cases.values(), ids=_nonce_cases.keys())
def test_a_nonce_that_cannot_be_used_is_a_session_error(
    rt4k: FakeRT4K, link: session.Session, case: dict, clock: SimpleNamespace
) -> None:
    """Too big, not a number or absent: SessionError, never OverflowError, and the stream is let run out."""
    rt4k.files['/a.bin'] = b'abc'
    rt4k.faults.bad_nonce = case['text']
    with pytest.raises(session.SessionError, match='nonce') as caught:
        link.fetch(GET, '/a.bin')
    assert not isinstance(caught.value, OverflowError)
    clock.settle()
    assert len(_aborts(rt4k)) == 1
    assert [frame.nonce for frame in _aborts(rt4k)] == [0x5B16]
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_frames_with_another_nonce_are_refused_and_aborted(
    rt4k: FakeRT4K, link: session.Session, clock: SimpleNamespace
) -> None:
    """A valid nonce that the frames do not carry: abort at every attempt, then give up."""
    rt4k.files['/a.bin'] = b'abc'
    rt4k.faults.bad_nonce = '0x1234'
    with pytest.raises(session.SessionError, match='another transfer'):
        link.fetch(GET, '/a.bin')
    clock.settle()
    assert [frame.nonce for frame in _aborts(rt4k)] == [0x1234] * session.WINDOW_ATTEMPTS
    assert not _acks(rt4k)


def test_a_sequence_gap_is_aborted_at_the_gap(rt4k: FakeRT4K, link: session.Session, clock: SimpleNamespace) -> None:
    """The second frame says 2 where 1 is due: the first is acknowledged, the second is not, and the abort names 1."""
    rt4k.faults.seq_gap = True
    with pytest.raises(session.SessionError, match='sequence 2, wanted 1'):
        link.download(OSD)
    assert _acks(rt4k) == [(0xBFAD, 0)] * session.WINDOW_ATTEMPTS
    clock.settle()
    assert [frame.seq for frame in _aborts(rt4k)] == [1] * session.WINDOW_ATTEMPTS


def test_a_damaged_checksum_is_aborted_and_not_acknowledged(rt4k: FakeRT4K, link: session.Session) -> None:
    """A frame whose CRC is wrong is not acknowledged."""
    rt4k.faults.bad_crc = True
    with pytest.raises(session.SessionError, match='failed its checksum'):
        link.download(OSD)
    assert _acks(rt4k) == [(0xBFAD, 0)] * session.WINDOW_ATTEMPTS


def test_a_unit_that_trickles_bytes_is_cut_off_at_the_window_deadline(
    rt4k: FakeRT4K, link: session.Session, monkeypatch: pytest.MonkeyPatch, clock: SimpleNamespace
) -> None:
    """A byte every moment keeps the stall timer fresh; the window deadline ends it."""
    monkeypatch.setattr(session, 'WINDOW_MAX_S', 0.05)
    monkeypatch.setattr(session, 'STALL_S', 5.0)
    rt4k.faults.trickle = True
    with pytest.raises(session.SessionError, match='took longer than'):
        link.download(OSD)
    clock.settle()
    assert len(_aborts(rt4k)) == session.WINDOW_ATTEMPTS
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_a_unit_that_sends_more_than_a_window_is_cut_off(
    rt4k: FakeRT4K, link: session.Session, clock: SimpleNamespace
) -> None:
    """Data past WINDOW bytes in one window is a failed window, not memory without a limit."""
    rt4k.files['/big.bin'] = _bytes(session.WINDOW + 10000)
    rt4k.faults.window_size = 10**9
    with pytest.raises(session.SessionError, match='more than 262144 bytes'):
        link.fetch(GET, '/big.bin')
    clock.settle()
    assert len(_aborts(rt4k)) == session.WINDOW_ATTEMPTS


def _interrupt_after_two_acks(rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch, unconfirm: bool = False) -> None:
    """Make the next read, once two frames have been acknowledged, raise Ctrl-C, once.

    With unconfirm the unit also stops confirming speed switches from then on.
    """
    read = getattr(session.Session, '_read')
    pressed: list[bool] = []

    def interrupted(link: session.Session, timeout: float) -> bytes:
        if len(rt4k.frames) >= 2 and not pressed:
            pressed.append(True)
            rt4k.faults.confirm = not unconfirm
            raise KeyboardInterrupt
        return read(link, timeout)

    monkeypatch.setattr(session.Session, '_read', interrupted)


def test_ctrl_c_in_the_middle_of_a_window_aborts_the_transfer(
    rt4k: FakeRT4K,
    link: session.Session,
    monkeypatch: pytest.MonkeyPatch,
    clock: SimpleNamespace,
) -> None:
    """The abort frame goes out, Ctrl-C still reaches the caller, and the unit is brought back to 2 M."""
    rt4k.files[MENU] = _profile()
    _interrupt_after_two_acks(rt4k, monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        link.fetch(GET, MENU)
    clock.settle()
    assert len(_aborts(rt4k)) == 1
    assert [frame.nonce for frame in _aborts(rt4k)] == [0x5B16]
    assert _aborts(rt4k)[0].seq >= 2
    assert (rt4k.baud, rt4k.rate, link.baud) == (session.RUN_BAUD,) * 3
    assert not link.notes


def test_the_next_connect_after_an_interrupt_finds_the_unit_ready(
    rt4k: FakeRT4K, link: session.Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Even when the return to 2 M fails after Ctrl-C, the unit is left at 1 M for connect to restore."""
    rt4k.files[MENU] = _profile()
    _interrupt_after_two_acks(rt4k, monkeypatch, unconfirm=True)
    with pytest.raises(KeyboardInterrupt):
        link.fetch(GET, MENU)
    assert len(link.notes) == 1
    link.close()
    rt4k.faults.confirm = True
    again, _ = session.connect()
    try:
        assert (again.baud, rt4k.rate) == (session.RUN_BAUD,) * 2
    finally:
        again.close()


def test_a_unit_unplugged_mid_transfer_is_an_os_error_and_the_port_can_still_be_closed(
    rt4k: FakeRT4K, link: session.Session
) -> None:
    """EIO is not hidden or turned into a hang; the caller can still close the port."""
    rt4k.files[MENU] = _profile()
    rt4k.faults.eio = True
    with pytest.raises(OSError):
        link.fetch(GET, MENU)
    link.close()


def test_a_unit_unplugged_mid_command_is_an_os_error(rt4k: FakeRT4K, link: session.Session) -> None:
    """The same for a text command."""
    rt4k.faults.eio = True
    with pytest.raises(OSError):
        link.send(VER)
    link.close()


def test_no_breath_is_taken_after_a_ready_line(link: session.Session, sleeps: list[float]) -> None:
    """The unit follows a ready line at once with a frame to acknowledge, so the only pauses are the speed switches'."""
    link.download(OSD)
    assert sleeps.count(session.PACING_S) == 4


def test_a_total_too_long_to_be_a_number_of_bytes_is_a_refusal_with_an_abort(
    rt4k: FakeRT4K,
    link: session.Session,
    clock: SimpleNamespace,
) -> None:
    """Ten digits is over the cap, not a garbled number: refused, and the unit is told to stop."""
    rt4k.files['/a.bin'] = b'abc'
    rt4k.faults.claim_total = 10**10
    with pytest.raises(session.RefusedError, match='over the'):
        link.fetch(GET, '/a.bin')
    clock.settle()
    assert len(_aborts(rt4k)) == 1
    assert not _acks(rt4k)


def test_a_nonce_nobody_can_use_and_no_frame_sends_no_abort(
    rt4k: FakeRT4K, link: session.Session, clock: SimpleNamespace
) -> None:
    """With no frame to take a nonce from, the session waits out the unit's own 5 s timeout and sends nothing."""
    rt4k.files['/a.bin'] = b'abc'
    rt4k.faults.bad_nonce = '0x10000'
    rt4k.faults.stall_after = 0
    before = clock.now[0]
    with pytest.raises(session.SessionError, match='nonce'):
        link.fetch(GET, '/a.bin')
    assert getattr(session, '_SESSION_TIMEOUT_S') == 5.0
    assert clock.now[0] - before >= 5.0
    clock.settle()
    assert not _aborts(rt4k)


def test_every_offset_in_the_largest_file_can_be_named_on_the_wire() -> None:
    """A read of a file up to MAX_FILE long never needs an offset the allowlist refuses."""
    assert session.MAX_FILE <= commands.MAX_FIELD_NUMBER


def test_a_length_of_nothing_reads_nothing_and_does_not_touch_the_port(rt4k: FakeRT4K, link: session.Session) -> None:
    """Asking for no bytes is an empty reply, with no speed switch and no request."""
    reply = link.fetch(GET, '/a.bin', 0, 0)
    assert (reply.content, reply.ready) == (b'', {})
    assert rt4k.written == b''


_edge_cases = {
    'at_the_end': {'offset': 3, 'length': None},
    'past_the_end': {'offset': 10, 'length': None},
    'past_the_end_with_a_length': {'offset': 10, 'length': 5},
}


@pytest.mark.parametrize('case', _edge_cases.values(), ids=_edge_cases.keys())
def test_a_read_at_or_past_the_end_of_the_file_is_empty_with_its_total(
    rt4k: FakeRT4K, link: session.Session, case: dict
) -> None:
    """The unit answers with an empty window and the size; that is an empty read, not an error."""
    rt4k.files['/a.bin'] = b'abc'
    reply = link.fetch(GET, '/a.bin', case['offset'], case['length'])
    assert (reply.content, reply.ready) == (b'', {'total': '3'})
    assert len(_gets(rt4k)) == 1


def test_a_range_is_checked_against_the_wire_limit_before_the_port_is_touched(
    rt4k: FakeRT4K, link: session.Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The last offset the wire can name is allowed; one more byte of range is a ValidationError with nothing sent."""
    monkeypatch.setattr(session, 'WINDOW', 4)
    rt4k.files['/a.bin'] = b'abc'
    top = commands.MAX_FIELD_NUMBER
    assert link.fetch(GET, '/a.bin', top - 2, 2).content == b''
    sent = len(rt4k.written)
    for offset, length in ((top - 1, 2), (top + 1, None), (0, top + 1)):
        with pytest.raises(commands.ValidationError):
            link.fetch(GET, '/a.bin', offset, length)
    assert len(rt4k.written) == sent


_range_requests = {
    'lengths_over_the_file_cap': [(0, session.MAX_FILE), (0, 1)],
    'many_overlapping_ranges': [(0, session.MAX_FILE // 4)] * 5,
    'more_ranges_than_the_cap': [(0, 1)] * (session.MAX_RANGES + 1),
    'a_bad_path_with_no_ranges': [],
}


@pytest.mark.parametrize('ranges', _range_requests.values(), ids=_range_requests.keys())
def test_a_request_of_too_many_bytes_or_ranges_is_refused_before_the_port_is_touched(
    rt4k: FakeRT4K, link: session.Session, ranges: list
) -> None:
    """Overlapping ranges are each under the file cap, so the request is bounded as a whole; so is the path."""
    path = '/a/../b' if not ranges else '/a.bin'
    with pytest.raises(commands.ValidationError):
        link.fetch_ranges(GET, path, ranges)
    assert rt4k.written == b''


def test_ranges_that_add_up_to_exactly_the_file_cap_are_allowed(
    rt4k: FakeRT4K, link: session.Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sum is bounded by MAX_FILE inclusive, and a request with no ranges reads nothing."""
    monkeypatch.setattr(session, 'MAX_FILE', 3)
    rt4k.files['/a.bin'] = b'abc'
    assert link.fetch_ranges(GET, '/a.bin', [(0, 2), (1, 1)]).parts == [b'ab', b'b']
    assert link.fetch_ranges(GET, '/a.bin', []).parts == []


def _refuse_run_speed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the line refuse to be set to RUN_BAUD, as a port that has failed would."""
    real = port.set_baud

    def set_baud(fd: int, rate: int) -> None:
        if rate == session.RUN_BAUD:
            raise port.PortError('no')
        real(fd, rate)

    monkeypatch.setattr(port, 'set_baud', set_baud)


def test_a_line_that_refuses_the_climb_back_is_noted_and_the_result_stands(
    link: session.Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A PortError from the climb is a note, not the end of a transfer that worked."""
    _refuse_run_speed(monkeypatch)
    assert _transfer(link, lambda: 'done') == 'done'
    assert len(link.notes) == 1
    assert 'could not return' in link.notes[0]


def test_a_line_that_refuses_the_climb_back_does_not_hide_the_works_error(
    link: session.Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The error the work raised is the one the caller gets."""
    _refuse_run_speed(monkeypatch)

    def fail() -> None:
        raise KeyError('first')

    with pytest.raises(KeyError, match='first'):
        _transfer(link, fail)
    assert len(link.notes) == 1


_echo_cases = {
    'short_echo': {'frame': rtl1.encode_frame(0x0102, rtl1.TYPE_ABORT, 3), 'cut': 4},
    'full_echo': {'frame': rtl1.encode_frame(0x0102, rtl1.TYPE_ABORT, 3), 'cut': None},
    'line_feed_in_the_echo': {'frame': rtl1.encode_frame(0x5B0A, rtl1.TYPE_ABORT, 3), 'cut': None},
    'three_line_feeds_in_the_echo': {'frame': rtl1.encode_frame(0x0A0A, rtl1.TYPE_ABORT, 10), 'cut': None},
}


@pytest.mark.parametrize('case', _echo_cases.values(), ids=_echo_cases.keys())
def test_an_abort_echo_never_costs_the_next_real_line_anything(
    rt4k: FakeRT4K, link: session.Session, case: dict
) -> None:
    """Whatever length the echo has, and wherever a line feed cuts it, the reply after it comes back whole."""
    frame = case['frame'][: case['cut']]
    assert frame.count(b'\n') <= 3
    rt4k.replies['snap'] = [f'[COM] Bad Command: {frame.decode("latin-1")}', '[COM] snap state 0 row 0 lost 0']
    assert link.send(SNAP).lines == ['snap state 0 row 0 lost 0']


def test_an_echo_left_open_does_not_hide_the_next_exchange(rt4k: FakeRT4K, link: session.Session) -> None:
    """An echo with no reply after it ends with its exchange; the next one starts with nothing to drop."""
    echo = rtl1.encode_frame(0x0A0A, rtl1.TYPE_ABORT, 10).decode('latin-1')
    rt4k.replies['snap'] = [f'[COM] Bad Command: {echo}']
    with pytest.raises(session.NoReplyError):
        link.send(SNAP)
    rt4k.replies['snap'] = ['snap state 0 row 0 lost 0']
    assert link.send(SNAP).lines == ['snap state 0 row 0 lost 0']


_echo_shapes = {'full': False, 'cut_at_the_first_nul': True}


@pytest.mark.parametrize('short', _echo_shapes.values(), ids=_echo_shapes.keys())
def test_a_retry_after_an_abort_succeeds_with_either_echo(
    rt4k: FakeRT4K, link: session.Session, monkeypatch: pytest.MonkeyPatch, short: bool
) -> None:
    """End to end: with no time to drain, the retry's ready line follows the echo whatever shape it has."""
    monkeypatch.setattr(session, '_ABORT_DRAIN_S', 0.0)
    rt4k.files[MENU] = _profile()
    rt4k.faults.stall_after = 5
    rt4k.faults.short_echo = short
    assert link.fetch(GET, MENU).content == rt4k.files[MENU]


def test_a_retry_after_an_abort_whose_echo_has_a_line_feed_succeeds(
    rt4k: FakeRT4K, link: session.Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A nonce with a line feed in it splits the echo; the retry still reads its ready line."""
    monkeypatch.setattr(session, '_ABORT_DRAIN_S', 0.0)
    monkeypatch.setattr(fake_rt4k, 'NONCE', 0x5B0A)
    rt4k.files[MENU] = _profile()
    rt4k.faults.stall_after = 5
    assert link.fetch(GET, MENU).content == rt4k.files[MENU]


def _fail_the_abort_write(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    """Make writing an abort frame fail with this error."""
    write = getattr(session.Session, '_write')

    def failing(link: session.Session, data: bytes) -> None:
        if [frame.kind for frame in rtl1.Decoder().feed(data)] == [rtl1.TYPE_ABORT]:
            raise error
        write(link, data)

    monkeypatch.setattr(session.Session, '_write', failing)


_abort_failures = {'port_error': OSError('gone'), 'would_not_take_it': session.SessionError('blocked')}


@pytest.mark.parametrize('error', _abort_failures.values(), ids=_abort_failures.keys())
def test_ctrl_c_still_reaches_the_caller_when_the_abort_cannot_be_written(
    rt4k: FakeRT4K, link: session.Session, monkeypatch: pytest.MonkeyPatch, error: Exception, clock: SimpleNamespace
) -> None:
    """A failure of the abort write never replaces the interrupt."""
    rt4k.files[MENU] = _profile()
    _interrupt_after_two_acks(rt4k, monkeypatch)
    _fail_the_abort_write(monkeypatch, error)
    with pytest.raises(KeyboardInterrupt):
        link.fetch(GET, MENU)
    clock.settle()
    assert not _aborts(rt4k)


def test_the_real_sleep_waits_through_the_time_module(monkeypatch: pytest.MonkeyPatch) -> None:
    """The wait the tests replace is a plain time.sleep."""
    waited: list[float] = []
    monkeypatch.setattr(session.time, 'sleep', waited.append)
    _real_sleep(0.25)
    assert waited == [0.25]


def _stub_os(monkeypatch: pytest.MonkeyPatch, writable: bool, writes: list[int]) -> None:
    """Give the session an os that is never ready to read, and writes only after the first call is refused."""

    def write(_fd: int, data: bytes) -> int:
        if not writes:
            writes.append(0)
            raise BlockingIOError
        writes.append(len(data))
        return len(data)

    def read(_fd: int, _size: int) -> bytes:
        raise BlockingIOError

    monkeypatch.setattr(session, 'os', SimpleNamespace(read=read, write=write))
    monkeypatch.setattr(session, 'select', SimpleNamespace(select=lambda *_args: ([0], [0] if writable else [], [])))


def test_a_read_the_port_is_not_ready_for_is_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    """A read that would block, though select said ready, is no data and no error."""
    _stub_os(monkeypatch, True, [])
    assert getattr(session.Session(-1), '_read')(0.0) == b''


def test_a_write_the_port_will_not_take_yet_waits_for_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """A full buffer is waited out, and the bytes go once it drains."""
    writes: list[int] = []
    _stub_os(monkeypatch, True, writes)
    getattr(session.Session(-1), '_write')(b'abc')
    assert writes == [0, 3]


def test_a_write_the_port_never_takes_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """A buffer that never drains is a SessionError, not a hang."""
    _stub_os(monkeypatch, False, [])
    with pytest.raises(session.SessionError, match='would not take'):
        getattr(session.Session(-1), '_write')(b'abc')


def test_the_real_clock_is_the_monotonic_clock() -> None:
    """The clock the tests replace is time.monotonic."""
    before = time.monotonic()
    assert before <= _real_now() <= time.monotonic()
