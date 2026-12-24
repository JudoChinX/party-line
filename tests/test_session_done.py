"""Tests for the line with which the unit closes an acknowledged transfer."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Callable
from typing import Iterator
from typing import Optional

import pytest

from party_line import commands
from party_line import port
from party_line import rtl1
from party_line import session
from tests.fake_rt4k import FakeRT4K
from tests.test_session import GET
from tests.test_session import MENU
from tests.test_session import OSD
from tests.test_session import _bytes
from tests.test_session import _profile
from tests.test_session import _wire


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


def _spent(clock: SimpleNamespace, work: object) -> float:
    """The virtual seconds a call takes."""
    before = clock.now[0]
    assert callable(work)
    work()
    return clock.now[0] - before


def test_a_download_waits_for_its_done_line_and_takes_it(rt4k: FakeRT4K, link: session.Session) -> None:
    """After the response frame is acknowledged the closing line is read, so nothing of the transfer is left."""
    getattr(link, '_window')('osd -a')
    assert getattr(link, '_read')(0.1) == b''
    assert rt4k.lines == ['osd -a']


def test_a_unit_that_sends_no_done_line_costs_one_wait_and_no_error(
    rt4k: FakeRT4K, link: session.Session, clock: SimpleNamespace
) -> None:
    """Absence is tolerated: the transfer succeeds, having waited DONE_S more than when the line comes."""
    with_line = _spent(clock, lambda: link.download(OSD))
    rt4k.faults.done.omit = True
    without = _spent(clock, lambda: link.download(OSD))
    assert session.DONE_S - 0.05 <= without - with_line < 2 * session.DONE_S
    assert link.notes == []


def test_every_window_of_a_ranged_read_is_closed_and_the_wait_is_not_repeated(
    rt4k: FakeRT4K, link: session.Session, clock: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Three windows without the line cost one wait, not three: once a window has ended without it, none is awaited."""
    monkeypatch.setattr(session, 'WINDOW', 5000)
    rt4k.files['/a.bin'] = _bytes(12000)
    with_line = _spent(clock, lambda: link.fetch(GET, '/a.bin'))
    rt4k.faults.done.omit = True
    without = _spent(clock, lambda: link.fetch(GET, '/a.bin'))
    assert session.DONE_S - 0.05 <= without - with_line < 2 * session.DONE_S
    assert link.fetch(GET, '/a.bin').content == rt4k.files['/a.bin']
    assert rt4k.lines.count(_wire('/a.bin', 10000, 5000)) == 3


def test_twenty_ranges_of_a_unit_that_sends_no_done_line_cost_one_wait(
    rt4k: FakeRT4K, link: session.Session, clock: SimpleNamespace
) -> None:
    """A screenshot read in hundreds of ranges must not pay the wait for each."""
    rt4k.files['/a.bin'] = _bytes(4000)
    ranges = [(number * 100, 100) for number in range(20)]
    baseline = _spent(clock, lambda: link.fetch_ranges(GET, '/a.bin', ranges))
    rt4k.faults.done.omit = True
    spent = _spent(clock, lambda: link.fetch_ranges(GET, '/a.bin', ranges))
    assert 0.8 * session.DONE_S <= spent - baseline < 2 * session.DONE_S


def test_a_done_line_that_arrives_with_the_last_frame_is_read_and_the_wait_stays_on(
    rt4k: FakeRT4K, link: session.Session, clock: SimpleNamespace
) -> None:
    """The bytes after the response frame are the start of the closing line, not noise to throw away."""
    rt4k.faults.done.joined = True
    assert _spent(clock, lambda: link.download(OSD)) < session.DONE_S
    assert getattr(link, '_closes')
    assert link.notes == []


def test_other_lines_before_the_done_line_are_skipped(
    rt4k: FakeRT4K, link: session.Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reader looks for `<verb> done` among a few lines, and what comes before it is dropped."""
    frames = getattr(session.Session, '_frames')

    def noisy(self: session.Session, nonce: int) -> bytes:
        data = frames(self, nonce)
        getattr(rt4k, '_send')(b'[COM] one\n[COM] two\n[COM] osd done\n')
        return data

    rt4k.faults.done.omit = True
    monkeypatch.setattr(session.Session, '_frames', noisy)
    getattr(link, '_window')('osd -a')
    assert getattr(link, '_read')(0.1) == b''


def test_only_a_handful_of_lines_are_read_for_the_done_line(
    rt4k: FakeRT4K, link: session.Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A unit that keeps talking cannot hold the transfer: after MAX_DONE_LINES lines the reader stops."""
    frames = getattr(session.Session, '_frames')
    flood = ''.join(f'[COM] noise {number}\n' for number in range(session.MAX_DONE_LINES))

    def noisy(self: session.Session, nonce: int) -> bytes:
        data = frames(self, nonce)
        getattr(rt4k, '_send')((flood + '[COM] osd done\n').encode('latin-1'))
        return data

    rt4k.faults.done.omit = True
    monkeypatch.setattr(session.Session, '_frames', noisy)
    getattr(link, '_window')('osd -a')
    assert getattr(link, '_buffer')[getattr(link, '_pos') :] == b'[COM] osd done\n'


_deaf_cases = {
    'osd': {
        'work': lambda link: link.download(OSD).content,
        'want': lambda unit: b''.join(f.payload for f in unit.osd[1] if f.kind == rtl1.TYPE_DATA),
    },
    'one_window': {'work': lambda link: link.fetch(GET, MENU).content, 'want': lambda unit: unit.files[MENU]},
    'several_windows': {
        'work': lambda link: link.fetch(GET, MENU, 0, 22000).content,
        'window': 5000,
        'want': lambda unit: unit.files[MENU][:22000],
    },
    'several_ranges': {
        'work': lambda link: link.fetch_ranges(GET, MENU, [(0, 3000), (9000, 3000), (20000, 100)]).parts,
        'want': lambda unit: [unit.files[MENU][a:b] for a, b in ((0, 3000), (9000, 12000), (20000, 20100))],
    },
}


@pytest.mark.parametrize('fault', ['deaf', 'omit'])
@pytest.mark.parametrize('case', _deaf_cases.values(), ids=_deaf_cases.keys())
def test_a_transfer_succeeds_with_a_unit_that_is_deaf_until_its_done_line_or_never_sends_it(
    rt4k: FakeRT4K, link: session.Session, case: dict, fault: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No command is written before the line is read, so none is lost, and the speed note stays empty."""
    monkeypatch.setattr(session, 'WINDOW', case.get('window', session.WINDOW))
    rt4k.files[MENU] = _profile()
    setattr(rt4k.faults.done, fault, True)
    result = case['work'](link)
    assert link.notes == []
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2
    assert result == case['want'](rt4k)


def test_a_window_whose_digest_failed_is_still_closed_before_it_is_asked_for_again(
    rt4k: FakeRT4K, link: session.Session
) -> None:
    """Every frame was acknowledged, so the unit prints its line; the retry is written only after it has."""
    rt4k.files[MENU] = _profile()
    rt4k.faults.corrupt_sha = 1
    assert link.fetch(GET, MENU).content == rt4k.files[MENU]
    assert rt4k.lines.count(_wire(MENU)) == 2
    assert link.notes == []


def _scripted(clock: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Replace what the port delivers with chunks that arrive at set times: (seconds after the last, bytes)."""

    def script(*chunks: tuple[float, bytes]) -> None:
        queue = list(chunks)

        def read(_self: session.Session, timeout: float) -> bytes:
            data = b''
            if queue and queue[0][0] <= timeout:
                delay, data = queue.pop(0)
                clock.now[0] += delay
            else:
                clock.now[0] += max(0.0, timeout)
            return data

        monkeypatch.setattr(session.Session, '_read', read)

    return script


_SWITCHING = b"[COM] baud switching to 1000000 -- send 'baud ok' within 5000 ms\n"
_CONFIRMED = b'[COM] baud confirmed 1000000\n'


def test_a_done_line_ahead_of_a_slow_speed_reply_is_not_the_reply(
    link: session.Session, clock: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The line the unit printed late does not use up the wait for the answer to `baud`."""
    _scripted(clock, monkeypatch)((0.0, b'[COM] osd done\n'), (0.5, _SWITCHING), (0.0, _CONFIRMED))
    getattr(link, '_negotiate')(session.TRANSFER_BAUD)
    assert link.baud == session.TRANSFER_BAUD


def test_a_done_line_ahead_of_a_slow_ready_line_is_not_the_reply(
    link: session.Session, clock: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ready line that follows a stray done line is the reply."""
    ready = b'[COM] get ready off=0 len=5 total=5 nonce=0x5B16\n'
    _scripted(clock, monkeypatch)((0.0, b'[COM] get done\n'), (1.0, ready))
    line, fields = getattr(link, '_ready')('get -a -o 0 -l 5 -- /a.bin')
    assert line == 'get ready off=0 len=5 total=5 nonce=0x5B16'
    assert fields['nonce'] == '0x5B16'


def test_a_late_osd2_done_line_is_not_the_reply(
    link: session.Session, clock: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The unit closes `osd2 -a` with `osd done`; one that arrives late is dropped: no refusal, and not the reply."""
    script = _scripted(clock, monkeypatch)
    script((0.0, b'[COM] osd done\n'))
    with pytest.raises(session.NoReplyError):
        getattr(link, '_ready')('osd2 -a')
    ready = b'[COM] osd2 ready on=0 osk=0 rows=4 cols=32 stride=64 cells=2048 nonce=0x5B16\n'
    script((0.0, b'[COM] osd done\n'), (1.0, ready))
    line, fields = getattr(link, '_ready')('osd2 -a')
    assert line == 'osd2 ready on=0 osk=0 rows=4 cols=32 stride=64 cells=2048 nonce=0x5B16'
    assert fields['nonce'] == '0x5B16'


def test_a_lone_done_line_is_no_reply_not_a_refusal(
    link: session.Session, clock: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A transfer command answered with nothing but a stray done line has had no answer."""
    _scripted(clock, monkeypatch)((0.0, b'[COM] get done\n'))
    with pytest.raises(session.NoReplyError):
        getattr(link, '_ready')('get -a -o 0 -l 5 -- /a.bin')


_not_strays = {
    'a_capital': b'[COM] Get done\n',
    'two_words_before': b'[COM] get it done\n',
    'words_after': b'[COM] get done now\n',
    'a_number': b'[COM] get2 done\n',
    'a_refusal': b'[COM] Bad Command: get done\n',
}


@pytest.mark.parametrize('line', _not_strays.values(), ids=_not_strays.keys())
def test_only_the_exact_shape_of_a_done_line_is_skipped(
    link: session.Session, clock: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, line: bytes
) -> None:
    """Anything else that is not a ready line is still a refusal of the transfer command."""
    _scripted(clock, monkeypatch)((0.0, line))
    with pytest.raises(session.RefusedError):
        getattr(link, '_ready')('get -a -o 0 -l 5 -- /a.bin')


def test_a_refusal_after_a_done_line_is_still_a_refusal(
    link: session.Session, clock: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stray line is dropped and the refusal behind it is reported."""
    _scripted(clock, monkeypatch)((0.0, b'[COM] get done\n[COM] Bad Command: get\n'))
    with pytest.raises(session.RefusedError) as caught:
        getattr(link, '_ready')('get -a -o 0 -l 5 -- /a.bin')
    assert caught.value.lines == ['Bad Command: get']


def test_a_refused_speed_is_refused_after_a_done_line(
    link: session.Session, clock: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A unit that answers `baud` with a refusal behind a done line is not taken to have switched."""
    _scripted(clock, monkeypatch)((0.0, b'[COM] osd done\n[COM] Bad Command: baud 1000000\n'))
    with pytest.raises(session.SessionError, match='would not switch'):
        getattr(link, '_negotiate')(session.TRANSFER_BAUD)
    assert link.baud == session.RUN_BAUD


def test_a_text_command_keeps_every_line_even_one_shaped_like_a_done_line(
    rt4k: FakeRT4K, link: session.Session
) -> None:
    """Only the readers that follow a transfer skip the line; a reply of a text command is kept whole."""
    rt4k.replies['snap'] = ['[COM] snap state 0 row 0 lost 0', '[COM] get done']
    assert link.send(commands.BY_NAME['snap-status']).lines == ['snap state 0 row 0 lost 0', 'get done']


def test_stray_lines_count_towards_the_reply_line_cap(
    link: session.Session, clock: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A unit that answers a transfer command with endless done lines is cut off like any babbler."""
    flood = b'[COM] get done\n' * (session.MAX_REPLY_LINES + 1)
    _scripted(clock, monkeypatch)((0.0, flood))
    with pytest.raises(session.SessionError, match='lines'):
        getattr(link, '_ready')('get -a -o 0 -l 5 -- /a.bin')


SGET = commands.Command('sget', 'sget -a', commands.KIND_ACKED, '', commands.parse_file)


def test_an_sget_closed_by_get_done_keeps_the_closing_wait_on(
    rt4k: FakeRT4K, link: session.Session, clock: SimpleNamespace
) -> None:
    """Firmware 1.99.26 closes `sget -a` with `get done`: it is read, so the second download costs no wait."""
    rt4k.block = bytearray(_bytes(300))
    first = _spent(clock, lambda: link.download(SGET))
    assert getattr(link, '_closes')
    second = _spent(clock, lambda: link.download(SGET))
    assert getattr(link, '_closes')
    assert max(first, second) < session.DONE_S
    assert link.notes == []


def test_an_sget_closed_by_sget_done_is_read_too(rt4k: FakeRT4K, link: session.Session, clock: SimpleNamespace) -> None:
    """A unit that closed it with `sget done`, by its own name, is also taken."""
    rt4k.block = bytearray(_bytes(300))
    rt4k.faults.done.word = 'sget'
    assert _spent(clock, lambda: link.download(SGET)) < session.DONE_S
    assert getattr(link, '_closes')
    assert _spent(clock, lambda: link.download(SGET)) < session.DONE_S


OSD2 = commands.Command('osd2', 'osd2 -a', commands.KIND_ACKED, '', commands.parse_file)
_osd2_closings = {'as_the_unit_does': None, 'by_its_own_name': 'osd2'}


@pytest.mark.parametrize('word', _osd2_closings.values(), ids=list(_osd2_closings))
def test_an_osd2_closed_by_either_line_keeps_the_closing_wait_on(
    rt4k: FakeRT4K, link: session.Session, clock: SimpleNamespace, word: Optional[str]
) -> None:
    """Firmware 1.99.26 closes `osd2 -a` with `osd done`, and `osd2 done` is taken too: neither costs a wait."""
    rt4k.faults.done.word = word
    for _ in range(2):
        assert _spent(clock, lambda: link.download(OSD2)) < session.DONE_S
        assert getattr(link, '_closes')
    assert link.notes == []
