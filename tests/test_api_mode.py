"""Tests for `rt4k mode`: the input mode from the unit's measurement, and the mode text it shows on screen."""

from __future__ import annotations

import os
from typing import Any

import pytest

from party_line import api
from party_line import cli
from party_line import port
from party_line import session
from tests import fake_rt4k
from tests.fake_rt4k import FakeRT4K

HEADER = 'vmeas size=224 src=0 active addr=0xA000571C live=1 ver=109'
BLOCK_WIRE = 'vmeas -s 0 0 224'
# What the package sends after the probe, with the menu closed: the header, the block at the transfer speed, the
# screen at the transfer speed, and the run speed again.
WIRE = [
    'vmeas -s 0',
    'baud 1000000',
    'baud ok',
    BLOCK_WIRE,
    'baud 2000000',
    'baud ok',
    'baud 1000000',
    'baud ok',
    'osd -a',
    'baud 2000000',
    'baud ok',
]


def _no_lock() -> None:
    """Assert that nobody holds the port: not this process, and not a directory left behind."""
    assert port.lock_holder() is None
    assert not os.path.exists(port.LOCK)


def _code(result: api.Result) -> str:
    """The error code of a failed Result."""
    assert result.ok is False and result.error is not None
    return result.error['code']


def _measured(rt4k: FakeRT4K, screen: str = '') -> None:
    """A unit on the firmware the reads were measured on, with a recorded screen if one is named."""
    rt4k.firmware = '1.99.26'
    if screen:
        rt4k.osd = getattr(fake_rt4k, '_osd_capture')(screen)


def _ready(rt4k: FakeRT4K) -> str:
    """The osd ready line as `raw` holds it, without the prefix."""
    return rt4k.osd[0][len('[COM] ') :]


def test_mode_on_unmeasured_firmware_is_unsupported_and_sends_nothing_past_ver(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]
) -> None:
    """Firmware 1.99.21 is refused after the probe: no `baud 1000000`, no other word and no frame."""
    assert cli.main(['mode']) == 2
    seen = capsys.readouterr()
    assert seen.out == '' and seen.err.startswith('rt4k: unsupported: ') and '1.99.21' in seen.err
    assert [line for line in rt4k.lines if not line.startswith('baud')] == ['ver']
    assert 'baud 1000000' not in rt4k.lines
    assert rt4k.frames == []
    _no_lock()


def test_mode_with_the_menu_closed_gives_the_number_slot_and_name(rt4k: FakeRT4K) -> None:
    """The number is read from the measurement, so nothing is asked of the menu and no key is sent."""
    _measured(rt4k)
    result = api.mode()
    assert (result.ok, result.error) == (True, None)
    assert result.data == {'number': 113, 'slot': 3, 'name': 'HDMI. 1080p', 'shown': None}
    assert result.raw == [HEADER, _ready(rt4k)]
    assert rt4k.lines[0] == 'ver' and rt4k.lines[1:] == WIRE
    assert not [line for line in rt4k.lines if line.startswith('remote')]
    assert rt4k.baud == session.RUN_BAUD
    _no_lock()


_cores = {
    'snes': {'stem': 'vmeas-snes-s0-0-224', 'expected': (120, 10, 'MiSTer 240p')},
    'psx': {'stem': 'vmeas-psx-s0-0-224', 'expected': (121, 11, 'MiSTer 480i')},
    'ao486': {'stem': 'vmeas-ao486-s0-0-224', 'expected': (124, 14, 'MiSTer Gen.')},
}


@pytest.mark.parametrize('case', _cores.values(), ids=list(_cores))
def test_mode_of_each_measured_core(rt4k: FakeRT4K, case: dict[str, Any]) -> None:
    """Each core's recorded block gives its own number, and the slot and name of that number."""
    _measured(rt4k)
    rt4k.replies[BLOCK_WIRE] = getattr(fake_rt4k, '_capture')(case['stem'], 0)
    result = api.mode()
    assert result.ok
    assert (result.data['number'], result.data['slot'], result.data['name']) == case['expected']
    assert result.data['shown'] is None
    _no_lock()


def test_mode_with_the_menu_open_also_gives_what_it_shows(rt4k: FakeRT4K) -> None:
    """With a menu page up, the footer's text is given beside the number, and the footer row ends `raw`."""
    _measured(rt4k, 'osd-menu-open')
    result = api.mode()
    assert result.ok
    assert result.data == {'number': 113, 'slot': 3, 'name': 'HDMI. 1080p', 'shown': 'HDMI. 1080p'}
    assert result.raw == [HEADER, _ready(rt4k), 'v1.99.26, Mode: HDMI. 1080p']
    _no_lock()


def test_mode_with_the_status_overlay_gives_its_line(rt4k: FakeRT4K) -> None:
    """The overlay's `Detected Mode:` row is given whole, with the number in parentheses."""
    _measured(rt4k, 'osd-status')
    result = api.mode()
    assert result.ok and result.data['shown'] == 'HDMI. 1080p (113)'
    assert result.raw[-1] == 'Detected Mode:  HDMI. 1080p (113)'
    _no_lock()


def test_mode_reports_both_when_the_screen_and_the_number_disagree(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]
) -> None:
    """The number is live and the text is what the unit drew; both are given as read, and the command succeeds."""
    _measured(rt4k, 'osd-menu-open')
    rt4k.replies[BLOCK_WIRE] = getattr(fake_rt4k, '_capture')('vmeas-snes-s0-0-224', 0)
    result = api.mode()
    assert result.ok and result.error is None
    assert result.data == {'number': 120, 'slot': 10, 'name': 'MiSTer 240p', 'shown': 'HDMI. 1080p'}
    assert cli.main(['mode']) == 0
    assert capsys.readouterr().out.splitlines() == ['120 MiSTer 240p (trim slot 10)', 'shown: HDMI. 1080p']
    _no_lock()


def test_mode_of_an_unmeasured_number_has_no_slot_or_name(rt4k: FakeRT4K) -> None:
    """A number that is not one of the four measured is given, with no slot and no name."""
    _measured(rt4k)
    prefix = '[COM] vmeas 00000 '
    row = rt4k.replies[BLOCK_WIRE][0]
    assert row.startswith(prefix) and row[len(prefix) :][0x18 * 2 :][:2] == '71'
    rows = rt4k.replies[BLOCK_WIRE]
    rows[0] = prefix + row[len(prefix) :][: 0x18 * 2] + '7D' + row[len(prefix) :][0x18 * 2 + 2 :]
    result = api.mode()
    assert result.ok
    assert result.data == {'number': 125, 'slot': None, 'name': None, 'shown': None}
    _no_lock()


def test_mode_on_an_unmeasured_layout_has_no_number(rt4k: FakeRT4K) -> None:
    """A block of a layout version that was not measured is not read for a number, but the screen still is."""
    _measured(rt4k, 'osd-menu-open')
    rt4k.replies['vmeas -s 0'] = [f'[COM] {HEADER}'.replace('ver=109', 'ver=110')]
    result = api.mode()
    assert result.ok
    assert result.data == {'number': None, 'slot': None, 'name': None, 'shown': 'HDMI. 1080p'}
    assert result.raw[0].endswith('ver=110')
    _no_lock()


def test_mode_whose_measurement_fails_is_a_protocol_error_and_reads_no_screen(rt4k: FakeRT4K) -> None:
    """A block that is refused ends the command before `osd -a`, with the line back at the run speed."""
    _measured(rt4k)
    rt4k.replies[BLOCK_WIRE] = ['[COM] vmeas: bad range']
    result = api.mode()
    assert _code(result) == api.PROTOCOL
    assert 'osd -a' not in rt4k.lines
    assert (rt4k.baud, rt4k.lines[-2:]) == (session.RUN_BAUD, ['baud 2000000', 'baud ok'])
    _no_lock()


def test_mode_whose_screen_read_fails_fails_whole(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """A screen that cannot be read says nothing about the screen: no partial result, `shown: null` would lie."""
    _measured(rt4k)
    rt4k.faults.corrupt_sha = session.WINDOW_ATTEMPTS
    result = api.mode()
    assert _code(result) == api.PROTOCOL
    assert result.data == {}
    assert 'osd -a' in rt4k.lines and rt4k.baud == session.RUN_BAUD
    rt4k.faults.corrupt_sha = session.WINDOW_ATTEMPTS
    assert cli.main(['mode']) == 1
    assert capsys.readouterr().out == ''
    _no_lock()


_unusable_readies = {
    'width_over_stride': ('width=40', 'width=99'),
    'stride_missing': (' stride=64', ''),
    'no_rows': ('rows=32', 'rows=0'),
    'width_not_a_number': ('width=40', 'width=4x'),
}


@pytest.mark.parametrize('change', _unusable_readies.values(), ids=list(_unusable_readies))
def test_mode_whose_screen_cannot_be_laid_out_fails_whole(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str], change: tuple[str, str]
) -> None:
    """A ready line that gives no rows is not a screen with nothing on it: a closed menu still has its rows."""
    _measured(rt4k, 'osd-menu-open')
    ready, frames = rt4k.osd
    assert change[0] in ready
    rt4k.osd = (ready.replace(*change), frames)
    result = api.mode()
    assert _code(result) == api.PROTOCOL and result.data == {}
    assert result.error is not None and 'osd ready' in result.error['message']
    assert rt4k.baud == session.RUN_BAUD
    _no_lock()
    assert cli.main(['mode']) == 1
    assert capsys.readouterr().out == ''
    _no_lock()
