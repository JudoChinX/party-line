"""Tests for waking a unit that is asleep, against the fake RT4K."""

from __future__ import annotations

import os
from typing import Any
from typing import Optional

import pytest

from party_line import commands
from party_line import port
from party_line import session
from tests import fake_rt4k
from tests.fake_rt4k import FakeRT4K
from tests.test_fake_rt4k import _wait

PROBES = b'\r\nver\r' * len(session.LADDER)


def _fds() -> int:
    """How many descriptors this process has open."""
    return len(os.listdir('/proc/self/fd'))


def test_wake_on_a_unit_that_answers_is_one_pwr_on_after_the_probe(rt4k: FakeRT4K) -> None:
    """An awake unit is found as for any command, and told `pwr on` once; its `Bad Command` is the reply."""
    notes: list[str] = []
    reply = session.wake(notes)
    assert (reply.lines, notes) == (['Bad Command: pwr on'], [])
    assert rt4k.lines == ['ver', 'pwr on']
    assert rt4k.baud == session.RUN_BAUD


def test_wake_reaches_a_sleeping_unit_that_answers_nothing_to_ver(rt4k: FakeRT4K) -> None:
    """Asleep, the unit is silent to `ver` at every speed: `pwr on` is then sent once, at RUN_BAUD."""
    rt4k.sleep()
    before = _fds()
    reply = session.wake([])
    assert reply.lines == [fake_rt4k.POWER_ON]
    assert rt4k.lines == ['ver', 'pwr on']
    assert rt4k.written == PROBES + b'\r\n' + b'pwr on\r'
    assert (rt4k.baud, getattr(rt4k, '_link').asleep) == (session.RUN_BAUD, None)
    assert _fds() == before


def test_wake_waits_the_named_time_for_the_reply_of_a_sleeping_unit(
    rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The unprobed send waits WAKE_REPLY_S for its first line."""
    rt4k.sleep()
    seen = []
    real = session.Session.send

    def send(link: session.Session, command: commands.Command, value: Optional[str] = None, **kwargs: Any) -> Any:
        seen.append(kwargs.get('first'))
        return real(link, command, value, **kwargs)

    monkeypatch.setattr(session.Session, 'send', send)
    session.wake([])
    assert seen == [session.WAKE_REPLY_S] and session.WAKE_REPLY_S == 2.0


def test_wake_with_no_unit_answering_at_all_is_the_original_no_reply(rt4k: FakeRT4K) -> None:
    """Silence to `ver` and to `pwr on` is the error that `ver` alone would have given."""
    rt4k.faults.silent = True
    before = _fds()
    with pytest.raises(session.NoReplyError, match='no reply to ver at any speed'):
        session.wake([])
    assert _fds() == before
    _wait(lambda: rt4k.written.count(b'pwr on\r') == 1)
    assert rt4k.written == PROBES + b'\r\n' + b'pwr on\r'


def test_a_sleeping_unit_that_says_something_else_to_pwr_on_is_refused(rt4k: FakeRT4K) -> None:
    """Only the two replies the unit gave count as success on the unprobed path."""
    rt4k.sleep('who goes there')
    with pytest.raises(session.RefusedError) as caught:
        session.wake([])
    assert caught.value.lines == ['who goes there']


def test_wake_on_a_sleeping_unit_that_says_bad_command_is_a_success(rt4k: FakeRT4K) -> None:
    """`Bad Command: pwr on` is the other reply the unit gave, and counts."""
    rt4k.sleep('Bad Command: pwr on')
    assert session.wake([]).lines == ['Bad Command: pwr on']


def test_wake_still_refuses_firmware_it_cannot_read(rt4k: FakeRT4K) -> None:
    """A unit that answers `ver` with old firmware is not sent `pwr on`."""
    rt4k.firmware = '1.74.0'
    with pytest.raises(session.UnsupportedError):
        session.wake([])
    assert rt4k.lines == ['ver']


def test_wake_without_a_unit_says_so_and_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """No port: the port module's own error, no descriptor opened, nothing for the caller to be told."""
    opened: list[str] = []
    monkeypatch.setattr(port, 'open_tty', opened.append)
    before = _fds()
    notes: list[str] = []
    with pytest.raises(port.NotFoundError):
        session.wake(notes)
    assert (opened, notes, _fds()) == ([], [], before)


def test_only_wake_sends_to_a_unit_that_did_not_answer_ver(rt4k: FakeRT4K) -> None:
    """Any other connection to a sleeping unit ends at the probe: no `pwr on`, no other line."""
    rt4k.sleep()
    with pytest.raises(session.NoReplyError):
        session.connect()
    assert rt4k.lines == ['ver']
    assert b'pwr' not in rt4k.written
