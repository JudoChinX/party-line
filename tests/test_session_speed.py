"""Tests for sending a run of text requests in one stay at the transfer speed."""

from __future__ import annotations

import dataclasses
from typing import Iterator

import pytest

from party_line import commands
from party_line import port
from party_line import session
from tests.fake_rt4k import FakeRT4K

CHUNK = commands.BY_NAME['vmeas-chunk']
INVENTED_ROW = '[COM] vmeas 000E0 ' + '00' * 32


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


def test_text_requests_are_sent_in_one_stay_at_the_transfer_speed(rt4k: FakeRT4K, link: session.Session) -> None:
    """Two requests, in order, between one switch up and one back."""
    rt4k.replies['vmeas -s 0 224 32'] = [INVENTED_ROW]
    replies = link.send_ranges(CHUNK, '0', [(0, 224), (224, 32)])
    assert [commands.parse_vmeas_chunk(reply.lines)['offset'] for reply in replies] == [0, 224]
    assert len(commands.parse_vmeas_chunk(replies[0].lines)['data']) == 224
    assert rt4k.lines == ['baud 1000000', 'baud ok', 'vmeas -s 0 0 224', 'vmeas -s 0 224 32', 'baud 2000000', 'baud ok']
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_a_refused_text_request_ends_the_stay_at_the_run_speed(rt4k: FakeRT4K, link: session.Session) -> None:
    """The first refusal passes through, the second request is never sent, and the line goes back."""
    rt4k.replies['vmeas -s 0 0 224'] = ['[COM] Bad Command: vmeas']
    rt4k.replies['vmeas -s 0 224 32'] = [INVENTED_ROW]
    with pytest.raises(session.RefusedError):
        link.send_ranges(CHUNK, '0', [(0, 224), (224, 32)])
    assert 'vmeas -s 0 224 32' not in rt4k.lines
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


_unsafe_cases = {
    'a_negative_length': {'value': '0', 'ranges': [(0, 224), (0, -1)]},
    'a_bad_source': {'value': '4', 'ranges': [(0, 224)]},
}


@pytest.mark.parametrize('case', _unsafe_cases.values(), ids=list(_unsafe_cases))
def test_a_text_request_that_is_not_safe_sends_nothing(rt4k: FakeRT4K, link: session.Session, case: dict) -> None:
    """Every request is checked before the speed is changed, so one that is refused leaves nothing sent."""
    with pytest.raises(commands.ValidationError):
        link.send_ranges(CHUNK, case['value'], case['ranges'])
    assert rt4k.lines == []


def test_an_empty_range_list_sends_nothing(rt4k: FakeRT4K, link: session.Session) -> None:
    """No ranges is no stay, but the source is still checked."""
    assert link.send_ranges(CHUNK, '0', []) == []
    assert rt4k.lines == []
    with pytest.raises(commands.ValidationError):
        link.send_ranges(CHUNK, '4', [])


def test_more_text_requests_than_max_ranges_send_nothing(
    rt4k: FakeRT4K, link: session.Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The count is bounded before anything is sent."""
    monkeypatch.setattr(session, 'MAX_RANGES', 1)
    with pytest.raises(commands.ValidationError):
        link.send_ranges(CHUNK, '0', [(0, 224), (224, 32)])
    assert rt4k.lines == []


_unsuitable_cases = {
    'a_download': {'name': 'osd', 'value': None},
    'a_text_row_with_no_range': {'name': 'ver', 'value': None},
    'a_text_row_with_an_argument_only': {'name': 'stat', 'value': '/a'},
}


@pytest.mark.parametrize('case', _unsuitable_cases.values(), ids=list(_unsuitable_cases))
def test_only_text_commands_that_take_a_range_run_in_a_stay(rt4k: FakeRT4K, link: session.Session, case: dict) -> None:
    """A download is not a text request, and a text row whose wire holds no offset and length would be sent as it is."""
    with pytest.raises(ValueError, match=case['name']):
        link.send_ranges(commands.BY_NAME[case['name']], case['value'], [(0, 0), (5, 5)])
    assert rt4k.lines == []


def test_an_escaped_brace_is_not_a_field_of_the_wire_text(rt4k: FakeRT4K, link: session.Session) -> None:
    """`str.format` prints `{{offset}}` literally, so a wire text with it holds no offset field and is refused."""
    escaped = dataclasses.replace(CHUNK, wire='vmeas -s {{offset}} {length}')
    with pytest.raises(ValueError, match='offset and a length'):
        link.send_ranges(escaped, '0', [(0, 224)])
    assert rt4k.lines == []


def test_a_range_that_ends_past_the_largest_number_sends_nothing(rt4k: FakeRT4K, link: session.Session) -> None:
    """The offset and length together are bounded as a ranged read's are, before anything is sent."""
    with pytest.raises(commands.ValidationError):
        link.send_ranges(CHUNK, '0', [(0, 224), (commands.MAX_FIELD_NUMBER, 1)])
    assert rt4k.lines == []
