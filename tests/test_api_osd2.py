"""Tests for `rt4k osd2`: the unit's second text plane, with its `on` and `osk` values."""

from __future__ import annotations

import json
import os

import pytest

from party_line import api
from party_line import cli
from party_line import port
from party_line import session
from tests import fake_rt4k
from tests.fake_rt4k import FakeRT4K

ROWS = [' Profile Loaded', ' MENU', '', '']


def _altered(monkeypatch: pytest.MonkeyPatch, old: str, new: str) -> str:
    """Give the fake the recorded plane under a ready line with one part changed, and say that line."""
    recorded = getattr(fake_rt4k, '_osd_capture')
    ready, frames = recorded('osd2')
    assert old in ready
    changed = ready.replace(old, new)
    monkeypatch.setattr(fake_rt4k, '_osd_capture', lambda _stem: (changed, frames))
    return changed


def _no_lock() -> None:
    """Assert that nobody holds the port: not this process, and not a directory left behind."""
    assert port.lock_holder() is None
    assert not os.path.exists(port.LOCK)


def _ready() -> str:
    """The recorded ready line as `raw` holds it, without the prefix."""
    ready, _ = getattr(fake_rt4k, '_osd_capture')('osd2')
    return ready[len('[COM] ') :]


@pytest.mark.parametrize('firmware', ['1.99.21', '1.99.27'])
def test_osd2_on_unmeasured_firmware_is_unsupported_and_sends_nothing_past_ver(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str], firmware: str
) -> None:
    """Any other firmware is refused after the probe: no `baud 1000000`, no other word and no frame."""
    rt4k.firmware = firmware
    assert cli.main(['osd2']) == 2
    seen = capsys.readouterr()
    assert seen.out == '' and seen.err.startswith('rt4k: unsupported: ') and firmware in seen.err
    assert [line for line in rt4k.lines if not line.startswith('baud')] == ['ver']
    assert 'baud 1000000' not in rt4k.lines
    assert rt4k.frames == []
    _no_lock()


def test_osd2_gives_what_the_unit_said(rt4k: FakeRT4K) -> None:
    """The recorded plane: `on` and `osk` as the unit wrote them, four rows, and the ready line as `raw`."""
    rt4k.firmware = '1.99.26'
    result = api.run('osd2')
    assert (result.ok, result.error) == (True, None)
    assert result.data == {'on': '0', 'osk': '0', 'rows': ROWS}
    assert result.raw == [_ready()]
    assert result.raw[0].startswith('osd2 ready on=0 osk=0 rows=4 cols=32 stride=64 cells=2048 nonce=0x')
    assert rt4k.lines.count('osd2 -a') == 1
    assert 'osd2 state' not in rt4k.lines
    assert rt4k.baud == session.RUN_BAUD
    _no_lock()


def test_osd2_prints_on_and_osk_then_the_rows(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """The text output is the two values on one line and the rows under it."""
    rt4k.firmware = '1.99.26'
    assert cli.main(['osd2']) == 0
    assert capsys.readouterr().out == '\n'.join(['on=0 osk=0', *ROWS]) + '\n'


_unusable_cases = {
    'no_on': (' on=0', ''),
    'no_osk': (' osk=0', ''),
    'no_cols': (' cols=32', ''),
    'cols_over_stride': ('cols=32', 'cols=65'),
    'a_stride_of_nought': ('stride=64', 'stride=0'),
    'rows_that_are_no_number': ('rows=4', 'rows=x'),
}


@pytest.mark.parametrize('case', _unusable_cases.values(), ids=list(_unusable_cases))
def test_osd2_without_usable_fields_is_a_protocol_error(
    rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch, case: tuple[str, str]
) -> None:
    """A transfer that arrives whole under a ready line that cannot be used fails, and the message holds the line."""
    rt4k.firmware = '1.99.26'
    changed = _altered(monkeypatch, *case)
    result = api.run('osd2')
    assert result.ok is False and result.error is not None
    assert result.error['code'] == 'protocol'
    assert changed[len('[COM] ') :] in result.error['message']
    assert result.data == {}
    _no_lock()


@pytest.mark.parametrize('name', ['on', 'osk'])
def test_osd2_text_is_cleaned(
    rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    """An escape in what the unit says of itself is `?` on the terminal and escaped in the JSON."""
    rt4k.firmware = '1.99.26'
    _altered(monkeypatch, f' {name}=0', f' {name}=0\x1b')
    assert cli.main(['osd2']) == 0
    text = capsys.readouterr().out
    assert f'{name}=0?' in text and '\x1b' not in text
    assert cli.main(['--json', 'osd2']) == 0
    printed = capsys.readouterr().out
    assert '\x1b' not in printed
    assert json.loads(printed)['data'][name] == '0\x1b'


def test_a_damaged_osd2_transfer_is_read_again(rt4k: FakeRT4K) -> None:
    """A digest that does not match costs one more `osd2 -a`, not the command."""
    rt4k.firmware = '1.99.26'
    rt4k.faults.corrupt_sha = 1
    result = api.run('osd2')
    assert result.ok is True
    assert result.data['rows'] == ROWS
    assert rt4k.lines.count('osd2 -a') == 2
