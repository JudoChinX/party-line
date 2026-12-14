"""Tests for the programmatic interface: one Result for every command, and what becomes of every failure."""

from __future__ import annotations

import base64
import json
import os
import stat
from pathlib import Path
from typing import Any
from typing import Callable

import pytest

from party_line import api
from party_line import cli
from party_line import commands
from party_line import port
from party_line import rtl1
from party_line import session
from tests import fake_rt4k
from tests.fake_rt4k import FakeRT4K

MENU = '/profile/DV1/MENU.rt4'
STRUCT = '[COM] struct size=22876 poke_limit=22504 pad0=9696 ver=109'


def _hold_lock(pid: int) -> None:
    """Make the lock look held by the process with this pid, or by one that has not yet said who it is."""
    os.mkdir(port.LOCK)
    if pid:
        with open(os.path.join(port.LOCK, 'pid'), 'w', encoding='ascii') as handle:
            handle.write(str(pid))


def _quiet(rt4k: FakeRT4K, wire: str) -> list[str]:
    """The captured reply to a wire line without the baud handshake lines the capture happened to include."""
    return [line for line in rt4k.replies[wire] if 'baud' not in line]


_data_cases: dict[str, dict[str, Any]] = {
    'ver': {'args': ['ver'], 'types': {'model': str, 'firmware': str, 'build': str}},
    'profile': {'args': ['profile'], 'types': {'loaded': str, 'dir': str, 'file': str}},
    'input': {'args': ['input'], 'types': {'input': str, 'name': str, 'ic': str, 'model': str}},
    'output': {'args': ['output'], 'types': {'sel': str, 'live': str, 'model': str}},
    'ls': {'args': ['ls', '/'], 'types': {'entries': list, 'count': int, 'truncated': bool}},
    'stat': {'args': ['stat', MENU], 'types': {'t': str, 'sz': str, 'mt': str, 'at': str, 'nm': str}},
    'struct': {
        'args': ['struct'],
        'types': {'size': str, 'poke_limit': str, 'pad0': str, 'ver': str, 'known_layout': bool},
    },
    'remote': {'args': ['remote', 'menu'], 'types': {'key': str}},
    'load': {'args': ['load', 'DV1/MENU.rt4'], 'types': {'profile': str}},
    'wake': {'args': ['wake'], 'types': {'woken': bool}},
    'osd': {'args': ['osd'], 'types': {'rows': list}},
    'get': {'args': ['get', MENU], 'types': {'size': int, 'sha256': str}},
}


@pytest.mark.parametrize(
    'args, types', [(case['args'], case['types']) for case in _data_cases.values()], ids=list(_data_cases)
)
def test_every_command_gives_data_of_its_documented_types(
    rt4k: FakeRT4K, args: list[str], types: dict[str, type]
) -> None:
    """The keys of `data` and the JSON type of each value are fixed per command, and the lock is gone afterwards."""
    rt4k.replies['ls /'] = _quiet(rt4k, 'ls /')
    rt4k.replies['remote menu'] = ['[COM] Serial Remote: menu']
    rt4k.replies['prof load DV1/MENU.rt4'] = ['[COM] prof load ok']
    rt4k.replies['pwr on'] = ['[COM] Bad Command: pwr on']
    rt4k.files[MENU] = b'profile bytes'
    result = api.run(*args)
    assert (result.ok, result.error) == (True, None)
    assert {key: type(value) for key, value in result.data.items()} == types
    shown = json.loads(result.to_json())['data']
    shown.pop('content_base64', None)
    assert shown == result.data
    assert port.lock_holder() is None
    assert not os.path.exists(port.LOCK)


def test_wake_reaches_a_sleeping_unit_and_says_so(rt4k: FakeRT4K) -> None:
    """A unit that answers nothing to `ver` is sent one `pwr on`, and `woken` is true."""
    rt4k.sleep()
    result = api.run('wake')
    assert (result.ok, result.data, result.raw, result.error) == (True, {'woken': True}, [fake_rt4k.POWER_ON], None)
    assert rt4k.lines == ['ver', 'pwr on']
    _no_lock()


def test_wake_on_an_awake_unit_is_a_success_that_woke_nothing(rt4k: FakeRT4K) -> None:
    """`Bad Command: pwr on` is the awake unit's reply: success, and `woken` is false."""
    result = api.run('wake')
    assert (result.ok, result.data, result.raw) == (True, {'woken': False}, ['Bad Command: pwr on'])
    assert rt4k.lines == ['ver', 'pwr on']
    _no_lock()


def test_wake_with_no_unit_answering_is_no_reply_and_the_ports_warning_survives(
    rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Silence to `ver` and to `pwr on` is `no_reply`; the lock is released and the descriptor closed."""
    path, _ = port.find_tty()
    rt4k.faults.silent = True
    monkeypatch.setattr(port, 'find_tty', lambda: (path, 'the udev rule is not active'))
    before = _fds()
    result = api.run('wake')
    assert _code(result) == api.NO_REPLY
    assert result.warning == 'the udev rule is not active'
    assert _fds() == before
    _no_lock()


def test_wake_without_a_port_is_not_found(monkeypatch: pytest.MonkeyPatch) -> None:
    """No unit plugged in: the port module's error, and no lock left."""
    monkeypatch.setattr(port, 'find_tty', lambda: (None, None))
    result = api.run('wake')
    assert (_code(result), result.warning) == (api.NOT_FOUND, None)
    _no_lock()


def test_wake_while_another_tool_holds_the_port_is_busy() -> None:
    """The lock is taken like any command's, and not waited for past `wait_s`."""
    _hold_lock(0)
    result = api.run('wake', wait_s=0.0)
    assert _code(result) == api.BUSY
    assert os.path.isdir(port.LOCK)


def test_wake_keeps_a_port_that_will_not_close_cleanly_as_a_warning(
    rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The unit has been told to wake; a close that fails afterwards does not undo that."""
    assert rt4k.running
    real = session.Session.close

    def close(self: session.Session) -> None:
        real(self)
        raise OSError('Input/output error')

    monkeypatch.setattr(session.Session, 'close', close)
    result = api.run('wake')
    assert result.ok and result.warning == 'the port did not close cleanly: Input/output error'


def test_wake_that_fails_keeps_the_close_failure_as_a_warning_too(
    rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A silent unit is `no_reply`, and a port that then will not close says so beside it."""
    rt4k.faults.silent = True
    real = session.Session.close

    def close(self: session.Session) -> None:
        real(self)
        raise OSError('Input/output error')

    monkeypatch.setattr(session.Session, 'close', close)
    result = api.run('wake')
    assert _code(result) == api.NO_REPLY
    assert result.warning == 'the port did not close cleanly: Input/output error'
    _no_lock()


def test_to_json_is_one_line_of_the_documented_fields_in_order(rt4k: FakeRT4K) -> None:
    """The JSON holds schema, command, ok, data, raw and error, and not the Python-only warning or content."""
    rt4k.files[MENU] = b'abc'
    result = api.run('get', MENU)
    text = result.to_json()
    assert '\n' not in text
    parsed = json.loads(text)
    assert list(parsed) == ['schema', 'command', 'ok', 'data', 'raw', 'error']
    assert (parsed['schema'], parsed['command'], parsed['ok'], parsed['error']) == (api.SCHEMA, 'get', True, None)
    assert parsed['data']['size'] == 3
    assert result.content == b'abc'
    assert list(parsed['data']) == ['size', 'sha256', 'content_base64']
    assert parsed['data']['content_base64'] == 'YWJj' and 'content_base64' not in result.data
    assert 'warning' not in parsed


def test_a_listing_keeps_the_end_line_in_raw(rt4k: FakeRT4K) -> None:
    """The reply lines are what the unit said, prefixes stripped."""
    rt4k.replies['ls /'] = _quiet(rt4k, 'ls /')
    result = api.run('ls', '/')
    assert result.raw[-1] == 'ls end 53'
    assert result.data['count'] == 53


def test_a_profile_load_repeats_the_argument_back(rt4k: FakeRT4K) -> None:
    """The unit's reply does not name the profile, so the Result does."""
    rt4k.replies['prof load DV1/MENU.rt4'] = ['[COM] prof load ok']
    result = api.run('load', 'DV1/MENU.rt4')
    assert (result.data, result.raw) == ({'profile': 'DV1/MENU.rt4'}, ['prof load ok'])


def test_a_read_takes_a_range(rt4k: FakeRT4K) -> None:
    """Offset and length reach the unit's read, and the size is that of the part."""
    rt4k.files[MENU] = bytes(range(100))
    result = api.run('get', MENU, offset=10, length=5)
    assert result.content == bytes(range(10, 15))
    assert result.data['size'] == 5
    assert any(line.startswith('get -a -o 10 -l 5 ') for line in rt4k.lines)


def test_the_screen_comes_back_as_rows(rt4k: FakeRT4K) -> None:
    """The recorded menu is text rows, and the ready line is the raw reply."""
    result = api.run('osd')
    assert result.data['rows'] and all(isinstance(row, str) for row in result.data['rows'])
    assert len(result.raw) == 1 and result.raw[0].startswith('osd ready ')
    assert rt4k.lines


_struct_cases = {
    'the_measured_layout': {'line': STRUCT, 'known': True},
    'another_padding': {'line': STRUCT.replace('pad0=9696', 'pad0=9692'), 'known': False},
}


@pytest.mark.parametrize('case', _struct_cases.values(), ids=list(_struct_cases))
def test_struct_says_whether_the_line_is_a_known_layout(rt4k: FakeRT4K, case: dict[str, Any]) -> None:
    """`known_layout` is whether this firmware and this exact line are a measured row."""
    rt4k.replies['struct'] = [case['line']]
    result = api.run('struct')
    assert result.data['known_layout'] is case['known']
    assert result.raw == [case['line'][len('[COM] ') :]]


@pytest.mark.parametrize(
    'name', ['nothing', 'peek', 'poke', 'apply', 'snap-status', 'snap-take', 'rm', 'vmeas-info', 'vmeas-chunk']
)
def test_a_name_that_is_not_a_command_is_a_programmer_error(name: str) -> None:
    """The one thing `run` raises: a name that argv and the unit can never produce."""
    with pytest.raises(KeyError):
        api.run(name)
    assert port.lock_holder() is None


_busy_cases = {
    'a_live_holder': {'pid': os.getppid(), 'says': f'process {os.getppid()}'},
    'a_holder_that_has_not_said_who': {'pid': 0, 'says': 'another tool'},
}


@pytest.mark.parametrize('case', _busy_cases.values(), ids=list(_busy_cases))
def test_a_port_in_use_is_busy_and_is_left_alone(rt4k: FakeRT4K, case: dict[str, Any]) -> None:
    """The lock is not waited for past wait_s, nothing is sent, and the holder's lock is not touched."""
    _hold_lock(case['pid'])
    result = api.run('ver', wait_s=0)
    assert (result.ok, result.error is not None and result.error['code']) == (False, api.BUSY)
    assert result.error is not None and case['says'] in result.error['message']
    assert rt4k.written == b''
    assert os.path.isdir(port.LOCK)


def test_the_ports_warning_is_kept_out_of_the_json(rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch) -> None:
    """A port found under its kernel name is worth saying, and is not part of the contract."""
    path, _ = port.find_tty()
    assert rt4k.running
    monkeypatch.setattr(port, 'find_tty', lambda: (path, 'the udev rule is not active'))
    result = api.run('ver')
    assert result.warning == 'the udev rule is not active'
    assert 'udev' not in result.to_json()


def test_the_sessions_notes_join_the_warning(rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch) -> None:
    """What went wrong without failing the call, such as a failed climb back to run speed, reaches the caller."""
    path, _ = port.find_tty()
    assert rt4k.running
    monkeypatch.setattr(port, 'find_tty', lambda: (path, 'kernel name'))

    def act(link: session.Session) -> api.Result:
        link.notes.append('could not return to 2000000 baud')
        return api.Result('custom', True)

    result = api.with_session('custom', 0, act)
    assert result.warning == 'kernel name; could not return to 2000000 baud'
    assert port.lock_holder() is None


def test_the_ports_warning_survives_a_failed_connection(rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch) -> None:
    """A unit on its kernel name that then says nothing: the warning is the likely cause and must reach the caller."""
    path, _ = port.find_tty()
    rt4k.faults.silent = True
    monkeypatch.setattr(port, 'find_tty', lambda: (path, 'the udev rule is not active'))
    result = api.run('ver')
    assert _code(result) == api.NO_REPLY
    assert result.warning == 'the udev rule is not active'
    _no_lock()


def test_a_missing_port_has_no_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing found means nothing to warn about."""
    monkeypatch.setattr(port, 'find_tty', lambda: (None, None))
    result = api.run('ver')
    assert _code(result) == api.NOT_FOUND
    assert result.warning is None


def test_a_port_that_will_not_close_cleanly_is_a_note_and_the_result_stands(
    rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unplugged unit can fail the close; the answer already in hand is kept, with a warning."""
    assert rt4k.running
    real = session.Session.close

    def close(self: session.Session) -> None:
        real(self)
        raise OSError('Input/output error')

    monkeypatch.setattr(session.Session, 'close', close)
    result = api.run('ver')
    assert result.ok is True and result.data['model']
    assert result.warning == 'the port did not close cleanly: Input/output error'
    _no_lock()


def test_a_session_without_a_warning_has_none(rt4k: FakeRT4K) -> None:
    """No warning and no notes leave the field unset."""
    assert rt4k.running
    assert api.with_session('custom', 0, lambda _link: api.Result('custom', True)).warning is None


def _fds() -> int:
    """How many descriptors this process has open."""
    return len(os.listdir('/proc/self/fd'))


def _no_lock() -> None:
    """Assert that nobody holds the port: not this process, and not a directory left behind."""
    assert port.lock_holder() is None
    assert not os.path.exists(port.LOCK)


def _code(result: api.Result) -> str:
    """The error code of a failed Result."""
    assert result.ok is False and result.error is not None
    return result.error['code']


def _fault(name: str) -> Callable[[FakeRT4K], None]:
    """A setup that turns one of the fake's faults on."""

    def setup(rt4k: FakeRT4K) -> None:
        setattr(rt4k.faults, name, True)

    return setup


def _corrupt(rt4k: FakeRT4K) -> None:
    """Make every attempt at a download end in a digest that does not match."""
    rt4k.faults.corrupt_sha = session.WINDOW_ATTEMPTS


def _firmware(version: str) -> Callable[[FakeRT4K], None]:
    """A setup that makes the unit report this firmware."""

    def setup(rt4k: FakeRT4K) -> None:
        rt4k.firmware = version

    return setup


def _reply(wire: str, lines: list[str]) -> Callable[[FakeRT4K], None]:
    """A setup that changes what the unit answers to one line."""

    def setup(rt4k: FakeRT4K) -> None:
        rt4k.replies[wire] = lines

    return setup


_failure_cases: dict[str, dict[str, Any]] = {
    'unplugged': {'setup': _fault('eio'), 'args': ['ver'], 'code': api.IO, 'unplugged': 1},
    'silent': {'setup': _fault('silent'), 'args': ['ver'], 'code': api.NO_REPLY},
    'old_firmware': {'setup': _firmware('1.74.0'), 'args': ['ver'], 'code': api.UNSUPPORTED},
    'babbling': {'setup': _fault('babble'), 'args': ['ver'], 'code': api.PROTOCOL},
    'refused': {
        'setup': _reply('remote menu', ['[COM] Bad Command: remote menu']),
        'args': ['remote', 'menu'],
        'code': api.REFUSED,
    },
    'missing': {
        'setup': _reply('stat /gone', ['[COM] stat err=2 NOSUCH']),
        'args': ['stat', '/gone'],
        'code': api.REFUSED,
    },
    'missing_download': {'setup': lambda rt4k: None, 'args': ['get', '/gone'], 'code': api.REFUSED},
    'unplugged_in_a_download': {'setup': _fault('eio'), 'args': ['get', MENU], 'code': api.IO, 'unplugged': 1},
    'corrupt_download': {'setup': _corrupt, 'args': ['osd'], 'code': api.PROTOCOL},
}


@pytest.mark.parametrize('case', _failure_cases.values(), ids=list(_failure_cases))
def test_every_failure_is_a_result_and_leaves_nothing_behind(rt4k: FakeRT4K, case: dict[str, Any]) -> None:
    """The unit's faults give their own code, no traceback, no lock, and no descriptor left open.

    An unplugged unit also closes the fake's own end of the pty, which is the one descriptor fewer.
    """
    case['setup'](rt4k)
    before = _fds()
    result = api.run(*case['args'])
    assert _code(result) == case['code']
    assert result.error is not None and result.error['message']
    assert json.loads(result.to_json())['error']['code'] == case['code']
    _no_lock()
    assert _fds() == before - case.get('unplugged', 0)


def test_a_refusal_keeps_what_the_unit_said(rt4k: FakeRT4K) -> None:
    """The reply's lines are `raw` and its key=value fields are `data`."""
    rt4k.replies['remote menu'] = ['[COM] Bad Command: key=menu']
    result = api.run('remote', 'menu')
    assert (_code(result), result.raw, result.data) == (api.REFUSED, ['Bad Command: key=menu'], {'key': 'menu'})


def test_a_missing_file_keeps_the_units_words(rt4k: FakeRT4K) -> None:
    """The unit's `NOSUCH` is a refusal whose fields are in `data`."""
    rt4k.replies['stat /gone'] = ['[COM] stat err=2 NOSUCH']
    result = api.run('stat', '/gone')
    assert (_code(result), result.raw, result.data) == (api.REFUSED, ['stat err=2 NOSUCH'], {'err': '2'})


def test_a_refused_transfer_has_no_fields(rt4k: FakeRT4K) -> None:
    """A read the unit cannot open says so in words and has nothing to put in `data`."""
    result = api.run('get', '/gone')
    assert (_code(result), result.data) == (api.REFUSED, {})
    assert result.raw == ['get err: cannot open /gone'] and rt4k.files == {}


def test_no_unit_is_not_found() -> None:
    """With no RT4K port at all the result says so, and nothing is held."""
    result = api.run('ver')
    assert (_code(result), result.error is not None and 'not plugged in' in result.error['message']) == (
        api.NOT_FOUND,
        True,
    )
    _no_lock()


def test_a_line_that_refuses_a_speed_is_io(rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch) -> None:
    """The port module's own error is an io failure, and the descriptor is closed."""
    assert rt4k.running
    before = _fds()

    def refuse(_fd: int, rate: int) -> None:
        raise port.PortError(f'cannot set {rate} baud')

    monkeypatch.setattr(port, 'set_baud', refuse)
    assert _code(api.run('ver')) == api.IO
    assert _fds() == before
    _no_lock()


_invalid_cases = {
    'a_path_that_climbs': {'args': ['stat', '/a/../b'], 'kwargs': {}},
    'a_key_that_is_not_one': {'args': ['remote', 'rm -rf'], 'kwargs': {}},
    'an_argument_for_a_command_without': {'args': ['ver', 'x'], 'kwargs': {}},
    'a_missing_argument': {'args': ['load'], 'kwargs': {}},
    'a_negative_offset': {'args': ['get', MENU], 'kwargs': {'offset': -1}},
    'a_range_past_the_end': {'args': ['get', MENU], 'kwargs': {'offset': 0x4000000, 'length': 1}},
    'a_length_that_is_not_a_number': {'args': ['get', MENU], 'kwargs': {'length': 'x'}},
}


@pytest.mark.parametrize('case', _invalid_cases.values(), ids=list(_invalid_cases))
def test_an_argument_that_is_not_safe_never_touches_the_lock_or_the_port(
    rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch, case: dict[str, Any]
) -> None:
    """The check comes before the lock: nothing is taken, nothing is opened, nothing is sent."""

    def taken(_wait_s: float) -> bool:
        raise AssertionError('the lock was taken for an invalid argument')

    monkeypatch.setattr(port, 'take_lock', taken)
    result = api.run(*case['args'], **case['kwargs'])
    assert _code(result) == api.INVALID_ARGUMENT
    assert rt4k.written == b''


def test_a_lock_that_cannot_be_built_is_an_io_failure_not_a_busy_port(
    rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unwritable folder for the lock is not another tool holding the port."""

    def unstageable(_wait_s: float) -> bool:
        raise port.PortError('the lock could not be created: no space left')

    monkeypatch.setattr(port, 'take_lock', unstageable)
    result = api.run('ver')
    assert _code(result) == api.IO
    assert 'could not be created' in str(result.error)
    assert rt4k.written == b''


def test_an_argument_the_session_finds_unsafe_is_invalid_too(rt4k: FakeRT4K) -> None:
    """A ValidationError raised under the lock is the same code, and the lock goes."""
    assert rt4k.running

    def act(_link: session.Session) -> api.Result:
        raise commands.ValidationError('not safe')

    assert _code(api.with_session('custom', 0, act)) == api.INVALID_ARGUMENT
    _no_lock()


def test_ctrl_c_passes_through_and_the_lock_goes(rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch) -> None:
    """KeyboardInterrupt is not an error to report: it propagates, with the port closed and the lock released."""
    assert rt4k.running
    before = _fds()

    def interrupted(*_args: object, **_kwargs: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(session.Session, 'send', interrupted)
    with pytest.raises(KeyboardInterrupt):
        api.run('ver')
    _no_lock()
    assert _fds() == before


def test_ctrl_c_in_a_download_aborts_it_and_the_next_run_finds_the_unit(
    rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Interrupted after the first frame is acknowledged: an abort frame is sent, the lock goes, and a later run works."""
    write = getattr(session.Session, '_write')
    acked = []

    def interrupting(link: session.Session, data: bytes) -> None:
        if data[:2] == rtl1.MAGIC and not acked:
            acked.append(data)
            raise KeyboardInterrupt
        write(link, data)

    monkeypatch.setattr(session.Session, '_write', interrupting)
    with pytest.raises(KeyboardInterrupt):
        api.run('osd')
    monkeypatch.setattr(session.Session, '_write', write)
    _no_lock()
    assert [frame.kind for frame in rt4k.frames] == [rtl1.TYPE_ABORT]
    assert api.run('ver').ok is True
    assert rt4k.rate == session.RUN_BAUD
    _no_lock()


def test_status_asks_four_things_in_one_session(rt4k: FakeRT4K) -> None:
    """`ver`, `profile`, `input` and `output` are one conversation, keyed by those names."""
    result = api.status()
    assert (result.command, result.ok, result.error) == ('status', True, None)
    assert list(result.data) == ['ver', 'profile', 'input', 'output']
    assert result.data['ver']['firmware'] == '1.99.21'
    assert result.data['profile']['file'] == 'DV1/MENU.rt4'
    assert result.data['input']['input'] == '0'
    assert result.data['output']['sel'] == '0'
    assert result.raw[:2] == ['RT4KPRO, FW Version: 1.99.21', 'Build tag: b1123h']
    assert len(result.raw) == 5
    assert rt4k.lines == ['ver', 'ver', 'prof get', 'input', 'output']
    assert json.loads(result.to_json())['data'] == result.data
    _no_lock()


def test_status_fails_as_one_result(rt4k: FakeRT4K) -> None:
    """A refusal part-way is the status's refusal, with the lock released."""
    rt4k.replies['input'] = ['[COM] Bad Command: input']
    result = api.status()
    assert (result.command, _code(result), result.raw) == ('status', api.REFUSED, ['Bad Command: input'])
    _no_lock()


def test_status_of_a_port_in_use_is_busy(rt4k: FakeRT4K) -> None:
    """The wait is the caller's."""
    _hold_lock(os.getppid())
    assert _code(api.status(wait_s=0)) == api.BUSY
    assert rt4k.written == b''


@pytest.fixture(name='folder')
def _folder(tmp_path: Path) -> Path:
    """An empty folder to write output into."""
    path = tmp_path / 'files'
    path.mkdir()
    return path


def _part_files(folder: Path) -> list[str]:
    """What is left in a folder that is a temporary file."""
    return sorted(name for name in os.listdir(folder) if name.endswith('.part'))


def test_save_writes_the_file_and_leaves_no_temporary_one(folder: Path) -> None:
    """A new file is its content, and the temporary name is gone."""
    target = folder / 'out.bin'
    api.save(str(target), b'abc')
    assert target.read_bytes() == b'abc'
    assert os.listdir(folder) == ['out.bin']


def test_save_syncs_the_file_before_it_is_renamed_and_the_folder_after(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bytes are on the disk before the name changes, so a power cut loses the new file or keeps it whole."""
    events: list[str] = []
    real_fsync, real_replace = os.fsync, os.replace

    def fsync(descriptor: int) -> None:
        events.append('fsync')
        real_fsync(descriptor)

    def replace(source: str, target: str) -> None:
        events.append('replace')
        real_replace(source, target)

    monkeypatch.setattr(os, 'fsync', fsync)
    monkeypatch.setattr(os, 'replace', replace)
    api.save(str(folder / 'out.bin'), b'data')
    assert events == ['fsync', 'replace', 'fsync']


def test_a_folder_that_cannot_be_synced_is_no_failure(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Some platforms refuse to sync a folder; the file is saved all the same."""
    real_open = os.open

    def refuse_folders(path: str, flags: int, *rest: int) -> int:
        if flags == os.O_RDONLY:
            raise OSError('not here')
        return real_open(path, flags, *rest)

    monkeypatch.setattr(os, 'open', refuse_folders)
    api.save(str(folder / 'out.bin'), b'data')
    assert (folder / 'out.bin').read_bytes() == b'data'


def test_a_file_that_cannot_be_synced_is_not_renamed_into_place(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed sync is a failed save: the old file stays and no temporary one is left."""
    target = folder / 'out.bin'
    target.write_bytes(b'old')

    def broken(_fd: int) -> None:
        raise OSError('io error')

    monkeypatch.setattr(os, 'fsync', broken)
    with pytest.raises(OSError, match='io error'):
        api.save(str(target), b'new')
    assert target.read_bytes() == b'old' and os.listdir(folder) == ['out.bin']


def test_save_replaces_an_existing_file(folder: Path) -> None:
    """A good transfer replaces the old file whole."""
    target = folder / 'out.bin'
    target.write_bytes(b'old and longer')
    api.save(str(target), b'new')
    assert target.read_bytes() == b'new'
    assert _part_files(folder) == []


def test_save_writes_beside_the_target_under_the_processs_own_name(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The temporary file is `<path>.<pid>.part` in the same folder, so the rename cannot cross a device."""
    seen = []
    replace = os.replace

    def watching(source: str, target: str) -> None:
        seen.append((source, target))
        replace(source, target)

    monkeypatch.setattr(os, 'replace', watching)
    api.save(str(folder / 'out.bin'), b'abc')
    assert seen == [(str(folder / f'out.bin.{os.getpid()}.part'), str(folder / 'out.bin'))]


_save_failures = {
    'the_rename_fails': OSError('no space left'),
    'ctrl_c_before_the_rename': KeyboardInterrupt(),
}


@pytest.mark.parametrize('failure', _save_failures.values(), ids=list(_save_failures))
def test_a_save_that_fails_leaves_the_old_file_and_no_temporary_one(
    folder: Path, monkeypatch: pytest.MonkeyPatch, failure: BaseException
) -> None:
    """Whatever stops the save, the target is byte-identical and the temporary file is removed."""
    target = folder / 'out.bin'
    target.write_bytes(b'precious')

    def broken(_source: str, _target: str) -> None:
        raise failure

    monkeypatch.setattr(os, 'replace', broken)
    with pytest.raises(type(failure)):
        api.save(str(target), b'new')
    assert target.read_bytes() == b'precious'
    assert os.listdir(folder) == ['out.bin']


def test_save_never_overwrites_a_temporary_name_that_is_taken(folder: Path) -> None:
    """The temporary file is made exclusively: another file of that name is left alone, and the target too."""
    target = folder / 'out.bin'
    target.write_bytes(b'precious')
    taken = folder / f'out.bin.{os.getpid()}.part'
    taken.write_bytes(b'someone else')
    with pytest.raises(FileExistsError):
        api.save(str(target), b'new')
    assert (target.read_bytes(), taken.read_bytes()) == (b'precious', b'someone else')


def test_check_output_accepts_a_new_file_and_an_existing_one(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A writable folder is all it takes, whether or not the file is there, and a bare name is in the current folder."""
    (folder / 'old.bin').write_bytes(b'x')
    api.check_output(str(folder / 'new.bin'))
    api.check_output(str(folder / 'old.bin'))
    monkeypatch.chdir(folder)
    api.check_output('bare.bin')
    assert sorted(os.listdir(folder)) == ['old.bin']


def test_check_output_refuses_what_could_not_be_written(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A missing folder, a folder as the file, an empty name, a folder one cannot write to, a temporary name taken."""
    refused = [str(folder / 'missing' / 'out.bin'), str(folder), '']
    for path in refused:
        with pytest.raises(commands.ValidationError):
            api.check_output(path)
    (folder / f'out.bin.{os.getpid()}.part').write_bytes(b'x')
    with pytest.raises(commands.ValidationError, match='in the way'):
        api.check_output(str(folder / 'out.bin'))
    monkeypatch.setattr(os, 'access', lambda _path, _mode: False)
    with pytest.raises(commands.ValidationError, match='cannot be written'):
        api.check_output(str(folder / 'other.bin'))


def test_check_output_refuses_a_target_that_is_not_a_regular_file(folder: Path) -> None:
    """A FIFO, a symlink (even to a file) and a character device are never replaced by a download."""
    fifo = folder / 'fifo'
    os.mkfifo(fifo)
    real = folder / 'real.bin'
    real.write_bytes(b'x')
    link = folder / 'link.bin'
    link.symlink_to(real)
    for path in (str(fifo), str(link), '/dev/null'):
        with pytest.raises(commands.ValidationError, match='not a regular file'):
            api.check_output(path)
    assert stat.S_ISCHR(os.stat('/dev/null').st_mode)
    assert real.read_bytes() == b'x'


def test_a_temporary_file_that_cannot_be_removed_does_not_hide_the_failure(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The error that matters is the save's own."""

    def refuse(_path: str) -> None:
        raise OSError('read-only')

    def full(_source: str, _target: str) -> None:
        raise OSError('no space left')

    with monkeypatch.context() as patched:
        patched.setattr(os, 'replace', full)
        patched.setattr(os, 'remove', refuse)
        with pytest.raises(OSError, match='no space'):
            api.save(str(folder / 'out.bin'), b'abc')
    assert _part_files(folder) == [f'out.bin.{os.getpid()}.part']


def _sget_block(rt4k: FakeRT4K) -> bytes:
    """A short invented block on a unit of the firmware `sget` was measured on."""
    rt4k.firmware = '1.99.26'
    rt4k.block = bytearray(b'0123456789abc')
    return bytes(rt4k.block)


def test_sget_on_unmeasured_firmware_is_unsupported_and_sends_nothing_past_ver(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]
) -> None:
    """Firmware 1.99.21 is refused after the probe: nothing but `ver` and the speed lines, and no frame."""
    assert cli.main(['sget']) == 2
    seen = capsys.readouterr()
    assert seen.out == '' and seen.err.startswith('rt4k: unsupported: ') and '1.99.21' in seen.err
    assert [line for line in rt4k.lines if not line.startswith('baud')] == ['ver']
    assert rt4k.frames == []
    _no_lock()


def test_sget_gives_the_block_with_its_size_version_and_digest(rt4k: FakeRT4K) -> None:
    """The data is the size, the layout version and the digest; the bytes are the Result's content."""
    block = _sget_block(rt4k)
    result = api.run('sget')
    assert (result.ok, result.error) == (True, None)
    assert {key: type(value) for key, value in result.data.items()} == {'size': int, 'ver': str, 'sha256': str}
    assert result.data['size'] == 13 and result.data['ver'] == '109'
    assert result.content == block
    assert result.raw == [f'sget ready size=13 ver=109 nonce=0x{fake_rt4k.NONCE:04X}']
    shown = json.loads(result.to_json())['data']
    assert list(shown) == ['size', 'ver', 'sha256', 'content_base64']
    assert base64.b64decode(shown['content_base64']) == block
    _no_lock()


def test_check_measured_lets_only_the_measured_firmware_through(rt4k: FakeRT4K) -> None:
    """The check refuses a firmware the reads were not measured on, names the command and the firmware, and sends nothing."""

    def act(link: session.Session) -> api.Result:
        api.check_measured(link, 'vmeas')
        return api.Result('vmeas', True)

    refused = api.with_session('vmeas', 0.0, act)
    assert _code(refused) == api.UNSUPPORTED
    assert refused.error is not None
    assert 'vmeas' in refused.error['message'] and '1.99.21' in refused.error['message']
    assert [line for line in rt4k.lines if not line.startswith('baud')] == ['ver']
    rt4k.firmware = '1.99.26'
    assert api.with_session('vmeas', 0.0, act).ok
    _no_lock()


def test_status_and_osd_are_not_gated(rt4k: FakeRT4K) -> None:
    """Firmware 1.99.21 still gives `status` and `osd`."""
    assert rt4k.firmware == '1.99.21'
    assert api.status().ok
    assert api.run('osd').ok
