"""Tests for the line with which the unit closes an acknowledged transfer."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Iterator

import pytest

from party_line import port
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
    assert session.DONE_S - 0.05 <= without - with_line <= session.DONE_S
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
    assert session.DONE_S - 0.05 <= without - with_line <= session.DONE_S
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
    assert 0.8 * session.DONE_S <= spent - baseline <= session.DONE_S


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
    'osd': {'work': lambda link: link.download(OSD)},
    'one_window': {'work': lambda link: link.fetch(GET, MENU)},
    'several_windows': {'work': lambda link: link.fetch(GET, MENU, 0, 22000), 'window': 5000},
    'several_ranges': {'work': lambda link: link.fetch_ranges(GET, MENU, [(0, 3000), (9000, 3000), (20000, 100)])},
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
    assert result is not None


def test_a_window_whose_digest_failed_is_still_closed_before_it_is_asked_for_again(
    rt4k: FakeRT4K, link: session.Session
) -> None:
    """Every frame was acknowledged, so the unit prints its line; the retry is written only after it has."""
    rt4k.files[MENU] = _profile()
    rt4k.faults.done.deaf = True
    rt4k.faults.corrupt_sha = 1
    assert link.fetch(GET, MENU).content == rt4k.files[MENU]
    assert rt4k.lines.count(_wire(MENU)) == 2
    assert link.notes == []
