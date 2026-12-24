"""Tests for staying at the transfer speed and for sending a file to the card, against the fake RT4K."""

from __future__ import annotations

from typing import Iterator

import pytest

from party_line import commands
from party_line import port
from party_line import session
from tests.fake_rt4k import FakeRT4K

GET = commands.BY_NAME['get']
OSD = commands.BY_NAME['osd']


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


def test_a_stay_inside_a_stay_changes_no_speed(rt4k: FakeRT4K, link: session.Session) -> None:
    """Transfers inside a stay share its one switch up and one switch back."""
    rt4k.files['/a.bin'] = b'abc'
    with link.transfer():
        assert link.fetch(GET, '/a.bin').content == b'abc'
        link.download(OSD)
        assert rt4k.baud == session.TRANSFER_BAUD
    assert [rt4k.lines.count(line) for line in ('baud 1000000', 'baud 2000000')] == [1, 1]
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_a_stay_that_cannot_begin_leaves_the_next_one_to_begin(rt4k: FakeRT4K, link: session.Session) -> None:
    """A switch the unit does not confirm counts as no stay."""
    rt4k.faults.confirm = False
    with pytest.raises(session.SessionError, match='did not confirm'):
        with link.transfer():
            pytest.fail('the work must not run')
    rt4k.faults.confirm = True
    with link.transfer():
        assert (rt4k.rate, link.baud) == (session.TRANSFER_BAUD,) * 2
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_a_failure_in_an_inner_stay_comes_back_once(rt4k: FakeRT4K, link: session.Session) -> None:
    """The error passes out through both, and only the outer one switches back."""
    with pytest.raises(KeyError):
        with link.transfer():
            with link.transfer():
                raise KeyError('inner')
    assert rt4k.lines.count('baud 2000000') == 1
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_a_stay_on_a_closed_port_ends_quietly(rt4k: FakeRT4K, link: session.Session) -> None:
    """A port closed inside a stay is not written to on the way out."""
    with link.transfer():
        sent = list(rt4k.lines)
        link.close()
    assert rt4k.lines == sent
    assert link.notes == []
