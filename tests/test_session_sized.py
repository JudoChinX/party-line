"""Tests for a download held to the size its ready line gives."""

from __future__ import annotations

from typing import Iterator

import pytest

from party_line import commands
from party_line import port
from party_line import rtl1
from party_line import session
from tests.fake_rt4k import FakeRT4K
from tests.test_session import OSD
from tests.test_session import _aborts
from tests.test_session import _bytes

SGET = commands.Command('sget', 'sget -a', commands.KIND_ACKED, '', commands.parse_file)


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


def _acks(rt4k: FakeRT4K) -> list[rtl1.Frame]:
    """The acknowledgement frames the fake has seen."""
    return [frame for frame in rt4k.frames if frame.kind == rtl1.TYPE_ACK]


def test_a_sized_download_gives_the_block_when_its_size_agrees(rt4k: FakeRT4K, link: session.Session) -> None:
    """The ready line's size is the data's length: the bytes come back whole."""
    rt4k.block = bytearray(_bytes(5000))
    got = link.download(SGET, sized=True)
    assert got.content == bytes(rt4k.block)
    assert got.ready['size'] == '5000'


def test_a_sized_download_over_a_window_is_aborted_before_any_data(rt4k: FakeRT4K, link: session.Session) -> None:
    """A block bigger than WINDOW is refused on its ready line: one abort frame and no acknowledgement."""
    rt4k.block = bytearray(session.WINDOW + 1)
    with pytest.raises(session.RefusedError, match='size'):
        link.download(SGET, sized=True)
    assert len(_aborts(rt4k)) == 1
    assert _acks(rt4k) == []


_over = {
    'nine_digits': 'size=999999999 ver=109',
    'ten_digits': 'size=1234567890 ver=109',
    'eleven_digits': 'size=99999999999 ver=109',
}


@pytest.mark.parametrize('fields', _over.values(), ids=_over.keys())
def test_a_sized_download_of_a_size_with_too_many_digits_is_refused_as_too_big(
    rt4k: FakeRT4K, link: session.Session, fields: str
) -> None:
    """A size past the package's digits is over the window like any other, and is aborted with no data taken."""
    rt4k.replies['sget -a'] = [f'[COM] sget ready {fields} nonce=0x1234']
    with pytest.raises(session.RefusedError, match='size'):
        link.download(SGET, sized=True)
    assert len(_aborts(rt4k)) == 1
    assert _acks(rt4k) == []


_unusable = {
    'missing': 'ver=109',
    'letters': 'size=x ver=109',
    'signed': 'size=-5 ver=109',
}


@pytest.mark.parametrize('fields', _unusable.values(), ids=_unusable.keys())
def test_a_sized_download_without_a_usable_size_is_an_error(rt4k: FakeRT4K, link: session.Session, fields: str) -> None:
    """A ready line with no usable size is refused before any data is taken."""
    rt4k.replies['sget -a'] = [f'[COM] sget ready {fields} nonce=0x1234']
    with pytest.raises(session.SessionError, match='size'):
        link.download(SGET, sized=True)
    assert len(_aborts(rt4k)) == 1
    assert _acks(rt4k) == []


@pytest.mark.parametrize('claimed', [12, 14], ids=['one_less', 'one_more'])
def test_a_sized_download_of_another_length_than_its_ready_line_is_an_error(
    rt4k: FakeRT4K, link: session.Session, claimed: int
) -> None:
    """Data that does not add up to the size the ready line gave is not a block."""
    rt4k.block = bytearray(_bytes(13))
    rt4k.faults.claim_total = claimed
    with pytest.raises(session.SessionError, match=f'{claimed}'):
        link.download(SGET, sized=True)


def test_an_unsized_download_ignores_size(rt4k: FakeRT4K, link: session.Session) -> None:
    """A ready line with a huge `size=` means nothing to a download that was not asked to read one."""
    ready, frames = rt4k.osd
    rt4k.osd = (f'{ready} size=999999999999', frames)
    got = link.download(OSD)
    assert got.content == b''.join(frame.payload for frame in frames if frame.kind == rtl1.TYPE_DATA)
    assert got.ready['size'] == '999999999999'
    assert _aborts(rt4k) == []
