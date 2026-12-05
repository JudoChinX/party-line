"""Tests for reading several ranges of a file in one stay at the transfer speed."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Iterator

import pytest

from party_line import commands
from party_line import port
from party_line import rtl1
from party_line import session
from tests.fake_rt4k import FakeRT4K
from tests.test_session import GET
from tests.test_session import MENU
from tests.test_session import _aborts
from tests.test_session import _gets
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


def test_several_ranges_are_read_in_one_stay_at_the_transfer_speed(rt4k: FakeRT4K, link: session.Session) -> None:
    """Three separate ranges, in the order given: one switch up and one back, and a read for each."""
    rt4k.files['/a.bin'] = bytes(range(256)) * 4
    got = link.fetch_ranges(GET, '/a.bin', [(500, 10), (0, 5), (900, 40)])
    assert got.parts == [rt4k.files['/a.bin'][500:510], rt4k.files['/a.bin'][:5], rt4k.files['/a.bin'][900:940]]
    assert got.total == '1024'
    assert _gets(rt4k) == [_wire('/a.bin', 500, 10), _wire('/a.bin', 0, 5), _wire('/a.bin', 900, 40)]
    assert [line for line in rt4k.lines if line.startswith('baud')] == [
        'baud 1000000',
        'baud ok',
        'baud 2000000',
        'baud ok',
    ]
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_a_range_longer_than_a_window_is_read_in_windows_inside_the_stay(
    rt4k: FakeRT4K, link: session.Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each range keeps `fetch`'s window size."""
    monkeypatch.setattr(session, 'WINDOW', 100)
    rt4k.files['/a.bin'] = bytes(range(256)) * 2
    got = link.fetch_ranges(GET, '/a.bin', [(10, 250), (400, 20)])
    assert got.parts == [rt4k.files['/a.bin'][10:260], rt4k.files['/a.bin'][400:420]]
    assert len(_gets(rt4k)) == 4 and len([line for line in rt4k.lines if line.startswith('baud')]) == 4


def test_a_stalled_range_is_retried_inside_the_same_stay(
    rt4k: FakeRT4K, link: session.Session, clock: SimpleNamespace
) -> None:
    """The window is aborted and asked for again; the speed is still switched only once each way."""
    rt4k.files[MENU] = _profile()
    rt4k.faults.stall_after = 5
    got = link.fetch_ranges(GET, MENU, [(0, 12000), (12000, 10000)])
    assert got.parts == [rt4k.files[MENU][:12000], rt4k.files[MENU][12000:22000]]
    clock.settle()
    assert len(_aborts(rt4k)) == 1 and len(_gets(rt4k)) == 3
    assert [line for line in rt4k.lines if line.startswith('baud')] == [
        'baud 1000000',
        'baud ok',
        'baud 2000000',
        'baud ok',
    ]


def test_a_failing_range_ends_the_read_and_the_run_speed_is_back(rt4k: FakeRT4K, link: session.Session) -> None:
    """A window that fails four times fails the whole read, and the line is at RUN_BAUD again."""
    rt4k.files['/a.bin'] = b'abc' * 100
    rt4k.faults.corrupt_sha = 4
    with pytest.raises(session.SessionError, match='failed 4 times'):
        link.fetch_ranges(GET, '/a.bin', [(0, 10), (10, 10)])
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_a_file_that_is_not_there_is_missing_for_ranges_too(rt4k: FakeRT4K, link: session.Session) -> None:
    """`cannot open` is MissingError, with the run speed back."""
    with pytest.raises(session.MissingError):
        link.fetch_ranges(GET, '/nope.bin', [(0, 10)])
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_ranges_that_disagree_about_the_files_size_are_an_error(
    rt4k: FakeRT4K, link: session.Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The size the unit reports must be one number across the ranges."""
    rt4k.files['/a.bin'] = b'abc' * 100
    real = link.fetch_ranges
    sizes = iter(['300', '301'])
    ranged = getattr(session.Session, '_ranged')

    def varying(self: session.Session, *args: object) -> tuple[dict[str, str], bytes]:
        _, data = ranged(self, *args)
        return {'total': next(sizes)}, data

    monkeypatch.setattr(session.Session, '_ranged', varying)
    with pytest.raises(session.SessionError, match='different sizes'):
        real(GET, '/a.bin', [(0, 10), (10, 10)])
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_an_empty_or_zero_length_read_does_not_touch_the_port(rt4k: FakeRT4K, link: session.Session) -> None:
    """Nothing to read means nothing sent; a zero-length range among others is an empty part."""
    assert link.fetch_ranges(GET, '/a.bin', []) == session.Ranged([], '')
    assert link.fetch_ranges(GET, '/a.bin', [(5, 0)]) == session.Ranged([b''], '')
    assert rt4k.written == b''
    rt4k.files['/a.bin'] = b'abcdef'
    got = link.fetch_ranges(GET, '/a.bin', [(0, 0), (2, 2)])
    assert got.parts == [b'', b'cd']


def test_a_bad_range_among_good_ones_sends_nothing(rt4k: FakeRT4K, link: session.Session) -> None:
    """Every range, the path and the command are checked before the speed is touched."""
    top = commands.MAX_FIELD_NUMBER
    for ranges in ([(0, 10), (-1, 5)], [(0, 10), (top - 1, 2)], [(0, top + 1)]):
        with pytest.raises(commands.ValidationError):
            link.fetch_ranges(GET, '/a.bin', ranges)
    with pytest.raises(commands.ValidationError):
        link.fetch_ranges(GET, '/a/../b', [(0, 1)])
    with pytest.raises(ValueError, match='not a ranged read'):
        link.fetch_ranges(commands.BY_NAME['stat'], '/a', [(0, 1)])
    assert rt4k.written == b''


def test_a_unit_that_serves_one_byte_windows_fails_the_read(
    rt4k: FakeRT4K, link: session.Session, clock: SimpleNamespace
) -> None:
    """Windows of 1 byte are a failed attempt, tried 4 times and then given up on, with the run speed back."""
    rt4k.files['/a.bin'] = bytes(range(256)) * 20
    rt4k.faults.window_size = 1
    with pytest.raises(session.SessionError, match='failed 4 times: .*shorter than'):
        link.fetch_ranges(GET, '/a.bin', [(0, 5000)])
    clock.settle()
    assert len(_gets(rt4k)) == session.WINDOW_ATTEMPTS
    assert _aborts(rt4k) == []
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_a_whole_file_read_of_one_byte_windows_fails_too(rt4k: FakeRT4K, link: session.Session) -> None:
    """The same bound holds for a read with no length, which would otherwise run 67 million windows."""
    rt4k.files['/a.bin'] = b'abc' * 1000
    rt4k.faults.window_size = 1
    with pytest.raises(session.SessionError, match='failed 4 times'):
        link.fetch(GET, '/a.bin')
    assert len(_gets(rt4k)) == session.WINDOW_ATTEMPTS
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_a_unit_that_serves_4096_byte_windows_is_read_whole(rt4k: FakeRT4K, link: session.Session) -> None:
    """A cap below the window size but above one frame still works; only the last window may be short."""
    rt4k.files['/a.bin'] = bytes(range(256)) * 40
    rt4k.faults.window_size = 4096
    got = link.fetch(GET, '/a.bin')
    assert got.content == rt4k.files['/a.bin']
    assert len(_gets(rt4k)) == 3


def test_a_range_never_takes_more_windows_than_its_length_needs(
    link: session.Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A unit that keeps growing the size it reports cannot keep a read going: the windows are counted."""
    sizes = iter(range(10000, 10**6, 1000))

    def window(
        _self: session.Session, _wire: str, check: object = None, screen: object = None
    ) -> tuple[str, dict[str, str], bytes]:
        assert check is not None and screen is not None
        return '', {'total': str(next(sizes)), 'off': '0'}, b'x' * rtl1.MAX_PAYLOAD

    monkeypatch.setattr(session.Session, '_window', window)
    ranged = getattr(session.Session, '_ranged')
    with pytest.raises(session.SessionError, match='more windows than'):
        ranged(link, GET, '/a.bin', 0, None)
