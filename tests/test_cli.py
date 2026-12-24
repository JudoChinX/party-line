"""Tests for the command line: its subcommands, its output and its exit codes."""

from __future__ import annotations

import argparse
import base64
import json
import os
import runpy
import sys
from pathlib import Path
from typing import Any
from typing import Callable

import pytest

from party_line import api
from party_line import catalog
from party_line import cli
from party_line import port
from party_line import rtl1
from party_line import session
from party_line import watch
from tests import fake_rt4k
from tests import pngs
from tests.fake_rt4k import FakeRT4K

MENU = '/profile/DV1/MENU.rt4'
SUBCOMMANDS = {
    'ver',
    'profile',
    'input',
    'output',
    'osd',
    'osd2',
    'ls',
    'stat',
    'get',
    'sget',
    'dv1',
    'struct',
    'counters',
    'remote',
    'load',
    'wake',
    'status',
    'set',
    'shot',
    'vmeas',
    'mode',
    'put',
    'watch',
}

EXPECTED_CODES = {
    'busy': 2,
    'invalid_argument': 2,
    'io': 2,
    'no_reply': 1,
    'not_found': 2,
    'protocol': 1,
    'refused': 1,
    'unsupported': 2,
    'verify_failed': 1,
}


def subcommands() -> set[str]:
    """The names the parser takes as commands."""
    parser = cli.build_parser()
    actions = [action for action in getattr(parser, '_actions') if isinstance(action, argparse.Action)]
    return {name for action in actions if getattr(action, 'choices', None) for name in action.choices}


def _hold_lock() -> None:
    """Make the lock look held by this process's parent."""
    os.mkdir(port.LOCK)
    with open(os.path.join(port.LOCK, 'pid'), 'w', encoding='ascii') as handle:
        handle.write(str(os.getppid()))


def _reply(wire: str, lines: list[str]) -> Callable[[FakeRT4K], None]:
    """A setup that changes what the unit answers to one line."""

    def setup(rt4k: FakeRT4K) -> None:
        rt4k.replies[wire] = lines

    return setup


def _fault(name: str) -> Callable[[FakeRT4K], None]:
    """A setup that turns one of the fake's faults on."""

    def setup(rt4k: FakeRT4K) -> None:
        setattr(rt4k.faults, name, True)

    return setup


def _firmware(rt4k: FakeRT4K) -> None:
    """A unit whose firmware is too old to read."""
    rt4k.firmware = '1.98.0'


def _nothing(_rt4k: FakeRT4K) -> None:
    """A unit as it is."""


def test_the_subcommands_are_the_commands_that_may_be_run_and_status() -> None:
    """Internal rows have no subcommand; the others have one each."""
    assert subcommands() == SUBCOMMANDS


def test_the_exit_codes_cover_every_error_code() -> None:
    """Every code the API can give has an exit status, 1 for what the unit said and 2 for what the caller did."""
    assert EXPECTED_CODES == cli.EXIT_CODES


_exit_cases: dict[str, dict[str, Any]] = {
    'unplugged': {'setup': _fault('eio'), 'args': ['ver'], 'code': 'io'},
    'silent': {'setup': _fault('silent'), 'args': ['ver'], 'code': 'no_reply'},
    'old_firmware': {'setup': _firmware, 'args': ['ver'], 'code': 'unsupported'},
    'babbling': {'setup': _fault('babble'), 'args': ['ver'], 'code': 'protocol'},
    'refused': {'setup': _reply('input', ['[COM] Bad Command: input']), 'args': ['input'], 'code': 'refused'},
    'missing_file': {'setup': _nothing, 'args': ['get', '/gone'], 'code': 'refused'},
    'bad_argument': {'setup': _nothing, 'args': ['stat', '/a/../b'], 'code': 'invalid_argument'},
}


@pytest.mark.parametrize('case', _exit_cases.values(), ids=list(_exit_cases))
def test_a_failure_exits_with_its_code_and_says_so_on_stderr(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str], case: dict[str, Any]
) -> None:
    """The text is `rt4k: <code>: <message>` on stderr, nothing on stdout, and the status is the table's."""
    case['setup'](rt4k)
    assert cli.main(case['args']) == EXPECTED_CODES[case['code']]
    seen = capsys.readouterr()
    assert seen.out == ''
    assert seen.err.startswith(f'rt4k: {case["code"]}: ')
    assert port.lock_holder() is None


def test_no_unit_is_exit_2(capsys: pytest.CaptureFixture[str]) -> None:
    """Without a port the command says the unit is not plugged in."""
    assert cli.main(['ver']) == 2
    assert capsys.readouterr().err.startswith('rt4k: not_found: ')


def test_a_busy_port_is_exit_2(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another tool's lock is reported once the CLI's wait is over, which the test makes zero."""
    monkeypatch.setattr(api, 'LOCK_WAIT_S', 0.0)
    _hold_lock()
    assert cli.main(['ver']) == 2
    assert capsys.readouterr().err.startswith('rt4k: busy: ')
    assert rt4k.written == b''


@pytest.mark.parametrize('args', [['stat', '/a/../b'], ['remote', 'rm -rf /'], ['load', 'x'], ['get', '/a/../b']])
def test_a_refused_argument_never_opens_the_port(rt4k: FakeRT4K, args: list[str]) -> None:
    """The argument is checked before the lock, so nothing is sent."""
    assert cli.main(args) == 2
    assert rt4k.written == b''


_usage_cases = {
    'no_command': [],
    'an_unknown_command': ['nothing'],
    'an_internal_command': ['peek'],
    'a_missing_argument': ['ls'],
    'an_extra_argument': ['ver', 'x'],
    'an_unknown_flag': ['--nope', 'ver'],
}


@pytest.mark.parametrize('args', _usage_cases.values(), ids=list(_usage_cases))
def test_a_usage_error_is_exit_2_and_sends_nothing(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str], args: list[str]
) -> None:
    """The parser's own refusal is turned into the status, with its usage on stderr."""
    assert cli.main(args) == 2
    assert 'usage: rt4k' in capsys.readouterr().err
    assert rt4k.written == b''


def test_help_is_exit_0(capsys: pytest.CaptureFixture[str]) -> None:
    """--help lists the subcommands."""
    assert cli.main(['--help']) == 0
    assert 'status' in capsys.readouterr().out


def test_control_characters_from_the_unit_never_reach_the_terminal(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]
) -> None:
    """In text mode every character below a space and from DEL to 0x9F in a reply is a question mark."""
    rt4k.replies['input'] = ['[COM] input=0 HDMI\x1b[2J ic=2 model=0\x9b\x7f']
    assert cli.main(['input']) == 0
    assert capsys.readouterr().out == 'input=0 HDMI?[2J ic=2 model=0??\n'
    rt4k.replies['ls /'] = ['[COM] ent t=F sz=1 mt=1 nm=a\x1b]0;x\x07b', '[COM] ls end 1']
    assert cli.main(['ls', '/']) == 0
    assert capsys.readouterr().out == 'ent t=F sz=1 mt=1 nm=a?]0;x?b\nls end 1\n'


def test_control_characters_in_an_error_never_reach_the_terminal(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]
) -> None:
    """The message of a refusal carries what the unit said, cleaned the same way."""
    rt4k.replies['input'] = ['[COM] Bad Command: \x1b[31minput']
    assert cli.main(['input']) == EXPECTED_CODES['refused']
    assert capsys.readouterr().err == 'rt4k: refused: the unit refused input: Bad Command: ?[31minput\n'


def test_json_keeps_what_the_unit_said_and_escapes_it(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """`--json` is not filtered: JSON itself escapes the control characters."""
    rt4k.replies['input'] = ['[COM] input=0 HDMI\x1b ic=2 model=0']
    assert cli.main(['--json', 'input']) == 0
    out = capsys.readouterr().out
    assert '\\u001b' in out and '\x1b' not in out
    assert json.loads(out)['raw'] == ['input=0 HDMI\x1b ic=2 model=0']


_emitted = {
    'the_rows_of_the_screen': (
        api.Result('osd', True, {'rows': ['a\x1bb']}, ['ready']),
        'a?b\n',
        '',
    ),
    'the_lines_of_a_failed_write': (
        api.Result('set', False, raw=['x\x1b=1'], error={'code': 'verify_failed', 'message': 'no\x07'}),
        '',
        'rt4k: verify_failed: no?\nx?=1\n',
    ),
    'the_shot_line': (
        api.Result('shot', True, {'path': '/s/a\x1bb.png', 'saved': 'o\x1b.png', 'removed': False}),
        '/s/a?b.png -> o?.png\n',
        '',
    ),
    'the_vmeas_header': (
        api.Result('vmeas', True, {'timing': None}, ['vmeas size=1\x1b src=0']),
        'vmeas size=1? src=0\n',
        '',
    ),
    'the_mode_lines': (
        api.Result('mode', True, {'number': 7, 'slot': None, 'name': None, 'shown': 'A\x1bB'}),
        '7\nshown: A?B\n',
        '',
    ),
    'a_warning': (api.Result('ver', True, raw=['ok'], warning='port \x1bx'), 'ok\n', 'rt4k: warning: port ?x\n'),
}


@pytest.mark.parametrize('case', _emitted.values(), ids=list(_emitted))
def test_everything_the_command_line_prints_in_text_mode_is_cleaned(
    capsys: pytest.CaptureFixture[str], case: tuple[api.Result, str, str]
) -> None:
    """Rows, error lines, the capture's path and warnings are cleaned like replies."""
    result, out, err = case
    getattr(cli, '_emit')(result, False)
    seen = capsys.readouterr()
    assert (seen.out, seen.err) == (out, err)


def test_a_text_reply_prints_its_lines(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """Text mode is the unit's own words, prefix stripped."""
    assert rt4k.running
    assert cli.main(['ver']) == 0
    seen = capsys.readouterr()
    assert seen.out == 'RT4KPRO, FW Version: 1.99.21\nBuild tag: b1123h\n'
    assert seen.err == ''


def test_the_screen_prints_as_rows(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """`osd` prints the rows of text, not the ready line."""
    assert rt4k.running
    assert cli.main(['osd']) == 0
    seen = capsys.readouterr().out
    assert 'ready' not in seen and len(seen.splitlines()) > 1


def _printed(capsys: pytest.CaptureFixture[str], argv: list[str]) -> str:
    """What a command that succeeds prints."""
    assert cli.main(argv) == 0
    return capsys.readouterr().out


def test_osd_cursor_marks_one_row_and_keeps_the_rest_aligned(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]
) -> None:
    """`--cursor` puts `> ` before the cursor's row and two spaces before every other row that is not blank."""
    rt4k.osd = getattr(fake_rt4k, '_osd_capture')('osd-menu-open')
    plain = _printed(capsys, ['osd']).splitlines()
    marked = _printed(capsys, ['osd', '--cursor']).splitlines()
    chosen = [line for line in marked if line.startswith('> ')]
    assert len(chosen) == 1 and 'Manage Profiles' in chosen[0]
    assert all(line.startswith('  ') for line in marked if line and line != chosen[0])
    assert '' in marked and [not line for line in marked] == [not row for row in plain]
    assert [line[2:] for line in marked] == plain


def test_osd_cursor_with_the_menu_closed_marks_nothing(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """With no cursor on the screen the command succeeds and no line is marked."""
    assert rt4k.running
    marked = _printed(capsys, ['osd', '--cursor']).splitlines()
    assert any(marked) and not any(line.startswith('>') for line in marked)


def test_osd_cursor_changes_nothing_in_json(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """The flag is for the text output alone."""
    rt4k.osd = getattr(fake_rt4k, '_osd_capture')('osd-menu-open')
    assert _printed(capsys, ['--json', 'osd', '--cursor']) == _printed(capsys, ['--json', 'osd'])


def test_a_reply_of_nothing_but_a_prefix_is_no_reply_and_prints_nothing(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]
) -> None:
    """An empty reply is not an empty line: the command fails with exit 1 and nothing on stdout."""
    rt4k.replies['output'] = ['[COM] ']
    assert cli.main(['output']) == 1
    assert capsys.readouterr().out == ''


def test_status_prints_the_four_replies(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """One conversation, five lines."""
    assert rt4k.running
    assert cli.main(['status']) == 0
    assert capsys.readouterr().out.splitlines()[-3:] == [
        'prof loaded=1 dir=/profile file=DV1/MENU.rt4',
        'input=0 HDMI ic=2 model=0',
        'output sel=0 live=0 model=0',
    ]


def test_json_is_the_results_one_line(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """`--json` prints exactly `Result.to_json`, for a success."""
    assert rt4k.running
    assert cli.main(['--json', 'profile']) == 0
    seen = capsys.readouterr()
    parsed = json.loads(seen.out)
    assert seen.out.count('\n') == 1 and seen.err == ''
    assert (parsed['command'], parsed['ok'], parsed['data']['file']) == ('profile', True, 'DV1/MENU.rt4')


def test_json_of_a_failure_is_on_stdout_with_the_exit_code(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """The error is in the JSON, not on stderr."""
    rt4k.faults.silent = True
    assert cli.main(['--json', 'ver']) == 1
    seen = capsys.readouterr()
    assert json.loads(seen.out)['error']['code'] == 'no_reply' and seen.err == ''


def test_a_file_goes_to_stdout_as_it_is(rt4k: FakeRT4K, capsysbinary: pytest.CaptureFixture[bytes]) -> None:
    """Without -o the bytes are written raw; nothing else is."""
    rt4k.files[MENU] = bytes(range(256)) * 3
    assert cli.main(['get', MENU]) == 0
    assert capsysbinary.readouterr().out == bytes(range(256)) * 3


def test_sget_writes_the_block_raw_to_stdout(rt4k: FakeRT4K, capsysbinary: pytest.CaptureFixture[bytes]) -> None:
    """Without -o the block's bytes are written as they are, with nothing else."""
    rt4k.firmware = '1.99.26'
    rt4k.block = bytearray(bytes(range(256)) * 2)
    assert cli.main(['sget']) == 0
    assert capsysbinary.readouterr().out == bytes(range(256)) * 2


_over_the_window = {
    'one_over': ['[COM] sget ready size=262145 ver=109 nonce=0x1234'],
    'ten_digits': ['[COM] sget ready size=1234567890 ver=109 nonce=0x1234'],
}


@pytest.mark.parametrize('ready', _over_the_window.values(), ids=_over_the_window.keys())
def test_sget_of_a_block_over_the_window_is_refused(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str], ready: list[str]
) -> None:
    """A size the package will not take is `refused`, exit 1, however many digits it has."""
    rt4k.firmware = '1.99.26'
    rt4k.replies['sget -a'] = ready
    assert cli.main(['sget']) == 1
    seen = capsys.readouterr()
    assert seen.out == '' and seen.err.splitlines()[-1].startswith('rt4k: refused: ')


def test_a_file_in_json_is_base64(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """With --json the content is in `data`, as `parse_file` gives it."""
    rt4k.files[MENU] = b'hello'
    assert cli.main(['--json', 'get', MENU]) == 0
    data = json.loads(capsys.readouterr().out)['data']
    assert (base64.b64decode(data['content_base64']), data['size']) == (b'hello', 5)


def test_the_bytes_are_encoded_only_for_the_json_that_carries_them(
    rt4k: FakeRT4K, folder: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Saving with -o, or writing raw to stdout, never builds the base64 text; `--json` without -o builds it once."""
    built: list[int] = []
    real = base64.b64encode

    def spy(data: bytes) -> bytes:
        built.append(len(data))
        return real(data)

    monkeypatch.setattr(base64, 'b64encode', spy)
    rt4k.files[MENU] = b'hello'
    assert cli.main(['get', MENU, '-o', str(folder / 'out.bin')]) == 0
    assert cli.main(['--json', 'get', MENU, '-o', str(folder / 'again.bin')]) == 0
    assert cli.main(['get', MENU]) == 0
    assert not built
    capsys.readouterr()
    assert cli.main(['--json', 'get', MENU]) == 0
    assert built == [5]
    assert json.loads(capsys.readouterr().out)['data']['content_base64'] == 'aGVsbG8='


def test_a_warning_goes_to_stderr(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The port's warning is said once, apart from the reply."""
    path, _ = port.find_tty()
    assert rt4k.running
    monkeypatch.setattr(port, 'find_tty', lambda: (path, 'the udev rule is not active'))
    assert cli.main(['ver']) == 0
    seen = capsys.readouterr()
    assert seen.err == 'rt4k: warning: the udev rule is not active\n'
    assert seen.out.startswith('RT4KPRO')


def test_main_without_arguments_reads_the_process_arguments(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """None means sys.argv."""
    assert rt4k.running
    monkeypatch.setattr(sys, 'argv', ['rt4k', 'input'])
    assert cli.main() == 0
    assert capsys.readouterr().out == 'input=0 HDMI ic=2 model=0\n'


def test_python_dash_m_runs_the_command_line(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The package is runnable, and exits with the command's status."""
    monkeypatch.setattr(sys, 'argv', ['party_line', 'ver'])
    with pytest.raises(SystemExit) as stopped:
        runpy.run_module('party_line', run_name='__main__')
    assert stopped.value.code == 2
    assert 'not_found' in capsys.readouterr().err


@pytest.fixture(name='folder')
def _folder(tmp_path: Path) -> Path:
    """An empty folder to write output into."""
    path = tmp_path / 'files'
    path.mkdir()
    return path


def _out(folder: Path, content: bytes = b'precious') -> str:
    """An output file that already holds something."""
    target = folder / 'out.bin'
    target.write_bytes(content)
    return str(target)


def test_get_writes_the_file_and_prints_nothing(
    rt4k: FakeRT4K, folder: Path, capsysbinary: pytest.CaptureFixture[bytes]
) -> None:
    """With -o the bytes go to the file, replacing what was there, and not to stdout."""
    rt4k.files[MENU] = bytes(range(200)) * 5
    target = _out(folder)
    assert cli.main(['get', MENU, '-o', target]) == 0
    seen = capsysbinary.readouterr()
    assert (seen.out, seen.err) == (b'', b'')
    assert Path(target).read_bytes() == bytes(range(200)) * 5
    assert os.listdir(folder) == ['out.bin']


def test_get_to_a_file_in_json_has_the_size_but_not_the_bytes(
    rt4k: FakeRT4K, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The file is the content; the JSON says what it was."""
    rt4k.files[MENU] = b'hello'
    target = str(folder / 'out.bin')
    assert cli.main(['--json', 'get', MENU, '--output', target]) == 0
    data = json.loads(capsys.readouterr().out)['data']
    assert (data['size'], 'content_base64' in data) == (5, False)
    assert Path(target).read_bytes() == b'hello'


def test_get_into_a_missing_folder_never_opens_the_port(
    rt4k: FakeRT4K, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The folder is checked before the unit is asked for anything."""
    rt4k.files[MENU] = b'hello'
    assert cli.main(['get', MENU, '-o', str(folder / 'no' / 'out.bin')]) == 2
    assert capsys.readouterr().err.startswith('rt4k: invalid_argument: ')
    assert rt4k.written == b''


def test_get_with_the_temporary_name_taken_never_opens_the_port(rt4k: FakeRT4K, folder: Path) -> None:
    """A file already in the temporary file's place is refused, and left as it is."""
    target = _out(folder)
    taken = Path(f'{target}.{os.getpid()}.part')
    taken.write_bytes(b'someone else')
    assert cli.main(['get', MENU, '-o', target]) == 2
    assert (rt4k.written, taken.read_bytes(), Path(target).read_bytes()) == (b'', b'someone else', b'precious')


def test_sget_o_writes_the_block_and_prints_nothing(
    rt4k: FakeRT4K, folder: Path, capsysbinary: pytest.CaptureFixture[bytes]
) -> None:
    """With -o the block goes to the file, replacing what was there, and not to stdout."""
    rt4k.firmware = '1.99.26'
    rt4k.block = bytearray(bytes(range(200)) * 5)
    target = _out(folder)
    assert cli.main(['sget', '-o', target]) == 0
    seen = capsysbinary.readouterr()
    assert (seen.out, seen.err) == (b'', b'')
    assert Path(target).read_bytes() == bytes(range(200)) * 5
    assert os.listdir(folder) == ['out.bin']


def test_sget_to_a_file_in_json_has_the_size_but_not_the_bytes(
    rt4k: FakeRT4K, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The file is the block; the JSON says what it was."""
    rt4k.firmware = '1.99.26'
    rt4k.block = bytearray(b'hello')
    assert cli.main(['--json', 'sget', '-o', str(folder / 'out.bin')]) == 0
    data = json.loads(capsys.readouterr().out)['data']
    assert (data['size'], data['ver'], 'content_base64' in data) == (5, '109', False)


def _symlink(folder: Path) -> str:
    """A name that is a link to a file, which is never replaced."""
    (folder / 'real.bin').write_bytes(b'precious')
    (folder / 'link.bin').symlink_to(folder / 'real.bin')
    return str(folder / 'link.bin')


def _fifo(folder: Path) -> str:
    """A name that is a FIFO."""
    os.mkfifo(folder / 'pipe.bin')
    return str(folder / 'pipe.bin')


def _directory(folder: Path) -> str:
    """A name that is a folder."""
    return str(folder)


def _taken(folder: Path) -> str:
    """A name whose temporary file is already there."""
    target = _out(folder)
    Path(f'{target}.{os.getpid()}.part').write_bytes(b'someone else')
    return target


def _missing_folder(folder: Path) -> str:
    """A name in a folder that is not there."""
    return str(folder / 'no' / 'out.bin')


_unwritable = {
    'a_symlink': _symlink,
    'a_fifo': _fifo,
    'a_folder': _directory,
    'a_temporary_name_taken': _taken,
    'a_missing_folder': _missing_folder,
}


@pytest.mark.parametrize('place', _unwritable.values(), ids=list(_unwritable))
def test_sget_o_that_cannot_be_written_sends_nothing(
    rt4k: FakeRT4K, folder: Path, capsys: pytest.CaptureFixture[str], place: Callable[[Path], str]
) -> None:
    """The file is checked before the unit is asked for anything, on the firmware that would answer."""
    rt4k.firmware = '1.99.26'
    assert cli.main(['sget', '-o', place(folder)]) == 2
    assert capsys.readouterr().err.startswith('rt4k: invalid_argument: ')
    assert rt4k.written == b''


def test_a_failed_sget_leaves_the_old_file_and_no_part(rt4k: FakeRT4K, folder: Path) -> None:
    """A digest that is wrong on every attempt: exit 1, the old file as it was, nothing else in the folder."""
    rt4k.firmware = '1.99.26'
    rt4k.block = bytearray(b'x' * 5000)
    rt4k.faults.corrupt_sha = session.WINDOW_ATTEMPTS
    target = _out(folder)
    assert cli.main(['sget', '-o', target]) == 1
    assert Path(target).read_bytes() == b'precious'
    assert os.listdir(folder) == ['out.bin']


_failed_transfers = {
    'a_file_that_is_not_there': {'setup': _nothing, 'path': '/gone', 'code': 1},
    'a_transfer_that_never_checks_out': {
        'setup': lambda rt4k: setattr(rt4k.faults, 'corrupt_sha', 4),
        'path': MENU,
        'code': 1,
    },
    'a_unit_that_goes_away': {'setup': _fault('eio'), 'path': MENU, 'code': 2},
}


@pytest.mark.parametrize('case', _failed_transfers.values(), ids=list(_failed_transfers))
def test_a_failed_transfer_leaves_the_old_file_and_no_partial_one(
    rt4k: FakeRT4K, folder: Path, case: dict[str, Any]
) -> None:
    """The target is byte-identical afterwards and nothing else is in the folder."""
    rt4k.files[MENU] = b'x' * 5000
    case['setup'](rt4k)
    target = _out(folder)
    assert cli.main(['get', case['path'], '-o', target]) == case['code']
    assert Path(target).read_bytes() == b'precious'
    assert os.listdir(folder) == ['out.bin']


def test_a_save_that_fails_is_io_and_leaves_the_old_file(
    rt4k: FakeRT4K, folder: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The transfer worked and the disk did not: exit 2, the old file, no temporary file."""
    rt4k.files[MENU] = b'hello'
    target = _out(folder)

    def full(_source: str, _target: str) -> None:
        raise OSError('no space left on device')

    monkeypatch.setattr(os, 'replace', full)
    assert cli.main(['get', MENU, '-o', target]) == 2
    assert capsys.readouterr().err.startswith('rt4k: io: cannot write ')
    assert Path(target).read_bytes() == b'precious'
    assert os.listdir(folder) == ['out.bin']


def test_a_save_that_fails_keeps_the_warning_and_the_reply_of_the_result(folder: Path) -> None:
    """What the unit said and what the port warned of are still true when only the disk failed."""
    saved = getattr(cli, '_saved')
    result = api.Result('get', True, raw=['ready'], warning='the udev rule is not active', content=b'x')
    failed = saved(result, str(folder / 'missing' / 'out.bin'))
    assert (failed.ok, failed.raw, failed.warning) == (False, ['ready'], 'the udev rule is not active')
    assert failed.error is not None and failed.error['code'] == api.IO


def test_ctrl_c_ends_any_command_with_130_and_no_traceback(rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch) -> None:
    """The unit's lock and port are released by the API on the way out; the command line only exits."""
    assert rt4k.running

    def interrupted(*_args: Any, **_kwargs: Any) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(api, 'run', interrupted)
    assert cli.main(['ver']) == 130


def test_ctrl_c_in_watch_is_still_a_clean_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    """The watcher runs until interrupted, so its interrupt is not a failure."""

    def interrupted(_once: bool) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr(watch, 'run', interrupted)
    assert cli.main(['watch']) == 0


def test_a_closed_pipe_ends_the_command_quietly_with_1(rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch) -> None:
    """`rt4k get X | head -c 100`: the reader leaves, the output goes to the null device, and there is no traceback."""
    assert rt4k.running
    reader, writer = os.pipe()
    os.close(reader)
    stdout = os.fdopen(writer, 'w')
    monkeypatch.setattr(sys, 'stdout', stdout)
    assert cli.main(['ver']) == 1
    assert os.fstat(writer).st_rdev == os.stat(os.devnull).st_rdev
    stdout.close()


def test_only_the_downloads_take_an_output_file(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """`get` and `sget` have something to save; other commands have nothing."""
    assert cli.main(['ver', '-o', 'x']) == 2
    assert 'usage: rt4k' in capsys.readouterr().err
    assert rt4k.written == b''


BEZEL = 'advanced.crt_effects.bezel.style'


def _no_unit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make taking the lock or finding the unit fail the test, even if the lock were released again."""

    def forbidden(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError('the unit or its lock was touched')

    monkeypatch.setattr(port, 'take_lock', forbidden)
    monkeypatch.setattr(session, 'connect', forbidden)


def test_set_list_needs_no_unit_and_prints_a_line_for_each_setting(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """No port, no lock: the catalog is the answer."""
    _no_unit(monkeypatch)
    assert cli.main(['set', 'list']) == 0
    seen = capsys.readouterr()
    lines = seen.out.splitlines()
    assert len(lines) == len(catalog.SETTINGS) and seen.err == ''
    assert lines[0].startswith('advanced.hdmi_receiver.mister_dv1.auto_decimate  [Infoframe | Measure | Off]  Advanced')
    assert not os.path.exists(port.LOCK)


def test_set_list_in_json_is_the_catalog(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """The JSON has each setting's values, range, step, unit and description."""
    _no_unit(monkeypatch)
    assert cli.main(['--json', 'set', 'list']) == 0
    parsed = json.loads(capsys.readouterr().out)
    assert (parsed['command'], parsed['ok']) == ('set list', True)
    entry = parsed['data']['settings'][BEZEL]
    assert set(entry) == {'values', 'minimum', 'maximum', 'step', 'unit', 'desc', 'writable'}


def test_set_get_prints_name_equals_value(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """One `name = value` line for each setting asked for."""
    row = catalog.lookup(BEZEL)
    rt4k.block[row.offset] = 6
    assert cli.main(['set', 'get', 'bezel.style', 'advanced.bfi.rolling.motion_clarity']) == 0
    assert capsys.readouterr().out == f'{BEZEL} = Slim\nadvanced.bfi.rolling.motion_clarity = 0\n'


def test_set_get_in_json_has_the_settings_by_name(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """`data` is {'settings': {name: value}}."""
    assert rt4k.running
    assert cli.main(['--json', 'set', 'get', 'bezel.style']) == 0
    parsed = json.loads(capsys.readouterr().out)
    assert (parsed['command'], parsed['data']) == ('set get', {'settings': {BEZEL: 'Off'}})


def test_set_writes_pairs_and_prints_what_it_read_back(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """Names and values alternate; the output is the read-back, and a negative number is a value, not an option."""
    row = catalog.lookup(BEZEL)
    assert cli.main(['set', 'bezel.style', 'pvm', 'bezel.zoom', '-1']) == 0
    assert capsys.readouterr().out == f'{BEZEL} = PVM\nadvanced.crt_effects.bezel.zoom = -1\n'
    assert rt4k.block[row.offset] == 5


def test_a_write_that_does_not_stick_exits_1_with_verify_failed(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]
) -> None:
    """The read-back differs: exit 1, the settings named on stderr with what the unit actually holds."""
    rt4k.faults.poke_sticks = False
    assert cli.main(['set', 'bezel.style', 'pvm']) == 1
    seen = capsys.readouterr()
    assert seen.err == f'rt4k: verify_failed: the unit did not keep: {BEZEL}\n{BEZEL} = Off\n'
    assert seen.out == ''


def test_an_unknown_layout_is_exit_2(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """Neither reading nor writing goes on past `struct` for a layout nobody measured."""
    rt4k.replies['struct'] = ['[COM] struct size=22876 poke_limit=22504 pad0=9692 ver=109']
    assert cli.main(['set', 'get', 'bezel.style']) == 2
    assert capsys.readouterr().err.startswith('rt4k: unsupported: unsupported firmware layout')
    assert cli.main(['set', 'bezel.style', 'pvm']) == 2
    assert not any(rt4k.block)


_set_usage = {
    'nothing': ['set'],
    'get_without_a_name': ['set', 'get'],
    'list_with_a_name': ['set', 'list', 'bezel.style'],
    'a_name_without_its_value': ['set', 'bezel.style'],
    'an_odd_number_of_words': ['set', 'bezel.style', 'pvm', 'bezel.zoom'],
    'all_alone': ['set', '--all'],
}


@pytest.mark.parametrize('args', _set_usage.values(), ids=list(_set_usage))
def test_set_given_an_incomplete_command_is_a_usage_error_and_sends_nothing(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str], args: list[str]
) -> None:
    """The parser's refusal: exit 2, usage on stderr, the port untouched."""
    assert cli.main(args) == 2
    assert 'usage: rt4k' in capsys.readouterr().err
    assert rt4k.written == b''


def test_set_get_all_prints_every_setting(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """One line `name = value` for each setting of the catalog."""
    assert cli.main(['set', 'get', '--all']) == 0
    lines = capsys.readouterr().out.splitlines()
    assert [line.split(' = ')[0] for line in lines] == [row.name for row in catalog.SETTINGS]
    assert len(lines) == 59
    assert sum(line.startswith('peek ') for line in rt4k.lines) == 59


_all_not_alone = {
    'get_with_a_name_and_all': ['set', 'get', 'bezel.style', '--all'],
    'list_with_all': ['set', 'list', '--all'],
    'a_write_with_all': ['set', 'bezel.style', 'pvm', '--all'],
}


@pytest.mark.parametrize('args', _all_not_alone.values(), ids=list(_all_not_alone))
def test_set_all_with_anything_but_get_alone_is_a_usage_error(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str], args: list[str]
) -> None:
    """`--all` goes with `set get` and nothing else: exit 2, and the port untouched."""
    assert cli.main(args) == 2
    assert '--all goes with set get and no names' in capsys.readouterr().err
    assert rt4k.written == b''


_set_refused = {
    'an_unknown_name': ['set', 'nonsense', '1'],
    'an_ambiguous_name': ['set', 'advanced', '1'],
    'an_invalid_second_value': ['set', 'bezel.style', 'pvm', 'bezel.zoom', 'abc'],
    'a_value_out_of_range': ['set', 'bezel.zoom', '99999'],
    'an_unknown_name_to_read': ['set', 'get', 'nonsense'],
    'a_number_with_no_known_range': ['set', 'mister_240p.left_trim', '55'],
}


@pytest.mark.parametrize('args', _set_refused.values(), ids=list(_set_refused))
def test_set_given_a_name_or_value_that_does_not_fit_is_exit_2_and_sends_nothing(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str], args: list[str]
) -> None:
    """The error names the candidates or the allowed values, and the port is never opened."""
    assert cli.main(args) == 2
    assert capsys.readouterr().err.startswith('rt4k: invalid_argument: ')
    assert rt4k.written == b''


def test_set_help_says_its_forms(capsys: pytest.CaptureFixture[str]) -> None:
    """`set --help` shows the forms, and the main help lists the subcommand."""
    assert cli.main(['set', '--help']) == 0
    out = ' '.join(capsys.readouterr().out.split())
    assert 'set get NAME' in out and 'set get --all' in out


CARD = '/screenshots/snap 0.png'


def _capture(rt4k: FakeRT4K, width: int = 8, height: int = 12) -> list[bytes]:
    """Put a stored screenshot on the fake's card and return its rows."""
    rows = pngs.pixels(width, height)
    rt4k.files[CARD] = pngs.stored_png(rows)
    return rows


def test_get_with_rows_writes_that_band_as_a_picture(
    rt4k: FakeRT4K, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`--rows A:B` with -o saves a PNG of those rows, and says nothing."""
    rows = _capture(rt4k)
    target = folder / 'band.png'
    assert cli.main(['get', CARD, '-o', str(target), '--rows', '3:7']) == 0
    assert pngs.decoded(target.read_bytes()) == (8, rows[3:7], False)
    assert capsys.readouterr().out == ''
    assert os.listdir(folder) == ['band.png']


def test_get_with_a_step_writes_a_scaled_copy(rt4k: FakeRT4K, folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """`--step N` with -o saves the averaged picture; --json has the size and not the bytes."""
    _capture(rt4k)
    target = folder / 'small.png'
    assert cli.main(['--json', 'get', CARD, '-o', str(target), '--step', '4']) == 0
    data = json.loads(capsys.readouterr().out)['data']
    assert pngs.decoded(target.read_bytes())[0] == 2
    assert data == {'path': CARD, 'size': target.stat().st_size}


def test_get_of_a_screenshot_without_rows_or_step_is_the_plain_download(rt4k: FakeRT4K, folder: Path) -> None:
    """Neither option: the file as the unit stores it."""
    _capture(rt4k)
    target = folder / 'whole.png'
    assert cli.main(['get', CARD, '-o', str(target)]) == 0
    assert target.read_bytes() == rt4k.files[CARD]


_picture_refusals = {
    'rows_without_a_file': ['get', CARD, '--rows', '1:2'],
    'a_step_without_a_file': ['get', CARD, '--step', '2'],
    'rows_of_something_that_is_not_a_screenshot': ['get', MENU, '--rows', '1:2', '-o', 'OUT'],
    'a_step_of_something_that_is_not_a_screenshot': ['get', MENU, '--step', '1', '-o', 'OUT'],
    'rows_that_are_not_numbers': ['get', CARD, '--rows', 'a:b', '-o', 'OUT'],
    'rows_reversed': ['get', CARD, '--rows', '9:2', '-o', 'OUT'],
    'a_step_of_zero': ['get', CARD, '--step', '0', '-o', 'OUT'],
    'a_step_over_the_limit': ['get', CARD, '--step', '17', '-o', 'OUT'],
}


@pytest.mark.parametrize('args', _picture_refusals.values(), ids=list(_picture_refusals))
def test_a_picture_asked_for_wrongly_is_exit_2_and_sends_nothing(
    rt4k: FakeRT4K, folder: Path, capsys: pytest.CaptureFixture[str], args: list[str]
) -> None:
    """Rows and a step are for a screenshot written to a file; anything else is refused before the port is opened."""
    target = str(folder / 'out.png')
    assert cli.main([target if word == 'OUT' else word for word in args]) == 2
    assert capsys.readouterr().err.startswith('rt4k: invalid_argument: ')
    assert rt4k.written == b'' and os.listdir(folder) == []


def test_rows_past_the_picture_are_exit_2_and_leave_no_file(rt4k: FakeRT4K, folder: Path) -> None:
    """The height is known only from the unit; the refusal comes after the header and writes nothing."""
    _capture(rt4k)
    assert cli.main(['get', CARD, '-o', str(folder / 'out.png'), '--rows', '0:13']) == 2
    assert os.listdir(folder) == []


def test_shot_prints_where_the_capture_is(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """Without a file the capture stays on the card and its path is the output."""
    assert cli.main(['shot', 'output']) == 0
    seen = capsys.readouterr()
    assert (seen.out, seen.err) == ('/screenshots/snap 0.png\n', '')
    assert [line for line in rt4k.lines if line.startswith('snap ')] == ['snap 2']


def test_shot_with_a_file_writes_the_picture_and_says_so(
    rt4k: FakeRT4K, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The file holds the capture, and the output names both."""
    target = folder / 'in.png'
    assert cli.main(['shot', 'input', '-o', str(target)]) == 0
    assert capsys.readouterr().out == f'/screenshots/snap 0.png -> {target}\n'
    assert target.read_bytes() == rt4k.files['/screenshots/snap 0.png']
    assert os.listdir(folder) == ['in.png']


def test_shot_with_rows_and_a_step_writes_a_smaller_picture(rt4k: FakeRT4K, folder: Path) -> None:
    """--rows and --step are the picture's, as for `get`."""
    rt4k.faults.snap.size = (8, 12)
    target = folder / 'small.png'
    assert cli.main(['shot', 'output', '-o', str(target), '--rows', '0:8', '--step', '4']) == 0
    assert pngs.decoded(target.read_bytes())[0] == 2


def test_shot_in_json_has_the_data(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """The JSON is the Result's."""
    assert rt4k.running
    assert cli.main(['--json', 'shot', 'output']) == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed['command'] == 'shot' and parsed['data']['path'] == '/screenshots/snap 0.png'
    assert parsed['data']['saved'] is None and parsed['data']['removed'] is False


_shot_refusals = {
    'rows_without_a_file': ['shot', 'output', '--rows', '1:2'],
    'a_step_without_a_file': ['shot', 'output', '--step', '2'],
    'a_missing_folder': ['shot', 'output', '-o', 'NO/out.png'],
    'rows_that_are_not_numbers': ['shot', 'output', '-o', 'OUT', '--rows', 'x'],
    'a_step_over_the_limit': ['shot', 'output', '-o', 'OUT', '--step', '99'],
    'a_copy_without_a_file': ['shot', 'output', '--sdr'],
}


@pytest.mark.parametrize('args', _shot_refusals.values(), ids=list(_shot_refusals))
def test_a_shot_asked_for_wrongly_is_exit_2_and_sends_nothing(
    rt4k: FakeRT4K, folder: Path, capsys: pytest.CaptureFixture[str], args: list[str]
) -> None:
    """Checked before the port is opened, so no capture is started."""
    words = [word.replace('NO', str(folder / 'no')).replace('OUT', str(folder / 'out.png')) for word in args]
    assert cli.main(words) == 2
    assert capsys.readouterr().err.startswith('rt4k: invalid_argument: ')
    assert rt4k.written == b'' and os.listdir(folder) == []


def test_shot_of_something_else_is_a_usage_error(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """Only the input and the output can be captured."""
    assert cli.main(['shot', 'menu']) == 2
    assert 'usage: rt4k' in capsys.readouterr().err and rt4k.written == b''


def test_a_unit_that_is_already_capturing_is_exit_1(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """A refusal is exit 1 with the unit's state in the message."""
    rt4k.faults.snap.busy = True
    assert cli.main(['shot', 'output']) == 1
    assert capsys.readouterr().err.startswith('rt4k: refused: a capture is already running')


def test_shot_rm_saves_the_picture_and_removes_the_capture(
    rt4k: FakeRT4K, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The line says where the capture was, where it went and that it is gone from the card."""
    target = folder / 'in.png'
    assert cli.main(['shot', 'input', '-o', str(target), '--rm']) == 0
    assert capsys.readouterr().out == f'/screenshots/snap 0.png -> {target} (removed from the card)\n'
    assert target.exists() and rt4k.files == {}


@pytest.mark.parametrize('rm', [True, False], ids=['removed', 'kept'])
def test_shot_sdr_says_where_the_copy_is(
    rt4k: FakeRT4K, folder: Path, capsys: pytest.CaptureFixture[str], rm: bool
) -> None:
    """The copy is named after the picture, before what became of the capture."""
    rt4k.faults.snap.hdr = True
    target = folder / 'in.png'
    assert cli.main(['shot', 'input', '-o', str(target), '--sdr', *(['--rm'] if rm else [])]) == 0
    removed = ' (removed from the card)' if rm else ''
    line = f'/screenshots/snap 0.png -> {target}, SDR copy {folder / "in-sdr.png"}{removed}\n'
    assert capsys.readouterr().out == line


@pytest.mark.parametrize('rm', [True, False], ids=['removed', 'kept'])
def test_shot_sdr_of_a_capture_that_is_not_hdr_says_so(
    rt4k: FakeRT4K, folder: Path, capsys: pytest.CaptureFixture[str], rm: bool
) -> None:
    """No copy, exit 0, and the line ends by saying why."""
    assert rt4k.running
    target = folder / 'in.png'
    assert cli.main(['shot', 'input', '-o', str(target), '--sdr', *(['--rm'] if rm else [])]) == 0
    removed = ' (removed from the card)' if rm else ''
    assert capsys.readouterr().out == f'/screenshots/snap 0.png -> {target}{removed} (not HDR, no SDR copy)\n'
    assert os.listdir(folder) == ['in.png']


def test_shot_rm_without_a_file_is_exit_2_and_sends_nothing(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """Deleting what was not fetched is refused before the port is opened."""
    assert cli.main(['shot', 'output', '--rm']) == 2
    assert capsys.readouterr().err.startswith('rt4k: invalid_argument: ')
    assert rt4k.written == b''


def test_shot_rm_keeps_the_capture_when_the_fetch_fails(rt4k: FakeRT4K, folder: Path) -> None:
    """A failed fetch is exit 1, no file, no `rm`, and the capture still on the card."""
    rt4k.faults.claim_total = 7
    assert cli.main(['shot', 'output', '-o', str(folder / 'x.png'), '--rm']) == 1
    assert os.listdir(folder) == [] and '/screenshots/snap 0.png' in rt4k.files
    assert not [line for line in rt4k.lines if line.startswith('rm')]


def test_the_output_option_of_each_download_says_what_it_writes(capsys: pytest.CaptureFixture[str]) -> None:
    """`sget -o` writes the block and `get -o` the file."""
    for name, what in (('sget', 'block'), ('get', 'file')):
        assert cli.main([name, '--help']) == 0
        assert f'write the {what} here' in ' '.join(capsys.readouterr().out.split())


@pytest.mark.parametrize('source', ['4', 'x', '01'])
def test_vmeas_with_a_bad_source_is_exit_2_and_sends_nothing(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str], source: str
) -> None:
    """The source is checked before the port is opened, and it is `invalid_argument`, not a usage error."""
    assert cli.main(['vmeas', '--source', source]) == 2
    assert capsys.readouterr().err.startswith('rt4k: invalid_argument: ')
    assert rt4k.lines == []


def test_vmeas_prints_the_header_and_the_timing(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """The header line, then the timing as key=value pairs; a frequency that is not known is `null`."""
    rt4k.firmware = '1.99.26'
    assert cli.main(['vmeas']) == 0
    assert capsys.readouterr().out.splitlines() == [
        'vmeas size=224 src=0 active addr=0xA000571C live=1 ver=109',
        'htotal=2200 hactive=1920 hfront=88 hsync=44 hback=148 vactive=1080 vtotal=1125 pixel_clock_khz=148500'
        ' hfreq_khz=67.5 vfreq_hz=60.0',
    ]
    assert cli.main(['vmeas', '--source', '3']) == 0
    assert capsys.readouterr().out.splitlines()[1] == (
        'htotal=0 hactive=0 hfront=0 hsync=0 hback=0 vactive=0 vtotal=0 pixel_clock_khz=0 hfreq_khz=null vfreq_hz=null'
    )


def test_vmeas_of_a_layout_that_is_not_decoded_prints_only_the_header(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]
) -> None:
    """With no timing to print, the header line is all there is."""
    rt4k.firmware = '1.99.26'
    rt4k.replies['vmeas -s 0'] = ['[COM] vmeas size=224 src=0 active addr=0xA000571C live=1 ver=110']
    assert cli.main(['vmeas']) == 0
    assert capsys.readouterr().out == 'vmeas size=224 src=0 active addr=0xA000571C live=1 ver=110\n'


def test_vmeas_prints_the_rates_to_three_decimals_and_the_json_keeps_them_whole(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]
) -> None:
    """A rate the clock gives that is not a round number is shown to 0.001 in text, and as it is in JSON."""
    rt4k.firmware = '1.99.26'
    rt4k.replies['vmeas -s 0 0 224'] = getattr(fake_rt4k, '_capture')('vmeas-snes-s0-0-224', 0)
    assert cli.main(['vmeas']) == 0
    assert capsys.readouterr().out.splitlines()[1] == (
        'htotal=2728 hactive=2528 hfront=1 hsync=184 hback=15 vactive=254 vtotal=262 pixel_clock_khz=42954'
        ' hfreq_khz=15.746 vfreq_hz=60.098'
    )
    assert cli.main(['--json', 'vmeas']) == 0
    timing = json.loads(capsys.readouterr().out)['data']['timing']
    assert timing['hfreq_khz'] == 42954 / 2728 and len(repr(timing['hfreq_khz'])) > len('15.746')


def test_mode_prints_the_mode_and_what_the_screen_shows(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """The mode on a line, then the text the screen shows when it shows one; nothing at all when there is neither."""
    rt4k.firmware = '1.99.26'
    assert cli.main(['mode']) == 0
    assert capsys.readouterr().out == '113 HDMI. 1080p (trim slot 3)\n'
    rt4k.osd = getattr(fake_rt4k, '_osd_capture')('osd-menu-open')
    assert cli.main(['mode']) == 0
    assert capsys.readouterr().out.splitlines() == ['113 HDMI. 1080p (trim slot 3)', 'shown: HDMI. 1080p']
    first = rt4k.replies['vmeas -s 0 0 224'][0]
    rt4k.replies['vmeas -s 0 0 224'][0] = (
        first[: len('[COM] vmeas 00000 ') + 0x18 * 2] + '7D' + first[len('[COM] vmeas 00000 ') + 0x18 * 2 + 2 :]
    )
    assert cli.main(['mode']) == 0
    assert capsys.readouterr().out.splitlines() == ['125', 'shown: HDMI. 1080p']
    rt4k.replies['vmeas -s 0'] = ['[COM] vmeas size=224 src=0 active addr=0xA000571C live=1 ver=110']
    rt4k.osd = getattr(fake_rt4k, '_osd_capture')('osd-acked-1M')
    assert cli.main(['mode']) == 0
    assert capsys.readouterr().out == ''


def test_dv1_prints_on_or_off(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """The state is the only line printed, and the JSON has it with the line the package made."""
    rt4k.firmware = '1.99.26'
    rt4k.block[0x1EAC] = 1
    assert cli.main(['dv1']) == 0
    assert capsys.readouterr().out == 'On\n'
    assert cli.main(['--json', 'dv1']) == 0
    sent = json.loads(capsys.readouterr().out)
    assert (sent['data'], sent['raw']) == ({'enabled': True, 'state': 'On'}, ['Auto Load DV1: On'])
    rt4k.block[0x1EAC] = 0
    assert cli.main(['dv1']) == 0
    assert capsys.readouterr().out == 'Off\n'


def test_dv1_on_unmeasured_firmware_exits_2(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """Firmware 1.99.21 is `unsupported`: the error names it, and nothing but the probe was sent."""
    assert cli.main(['dv1']) == 2
    seen = capsys.readouterr()
    assert seen.out == '' and seen.err.startswith('rt4k: unsupported: ') and '1.99.21' in seen.err
    assert [line for line in rt4k.lines if not line.startswith('baud')] == ['ver']
    assert 'baud 1000000' not in rt4k.lines
    assert rt4k.frames == []


_put_texts = {
    'a_new_file': {'there': False, 'flags': [], 'said': ['/s/a.bin would be written, 3 bytes']},
    'a_file_to_replace': {
        'there': True,
        'flags': ['--replace'],
        'said': ['/s/a.bin would be written, 3 bytes, replacing the file there'],
    },
}


@pytest.mark.parametrize('case', _put_texts.values(), ids=list(_put_texts))
def test_put_says_what_it_did_and_what_it_would_do(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str], tmp_path: Path, case: dict[str, Any]
) -> None:
    """A dry run says what would be written and that nothing was; with --apply it says what was and where the old is."""
    source = tmp_path / 'new'
    source.write_bytes(b'new')
    rt4k.files['/s/'] = b''
    if case['there']:
        rt4k.files['/s/a.bin'] = b'old'
    args = ['put', str(source), '/s/a.bin', *case['flags']]
    assert cli.main(args) == 0
    assert capsys.readouterr().out.splitlines() == [*case['said'], 'Nothing was changed. Add --apply to do it.']
    assert cli.main([*args, '--apply']) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == '/s/a.bin written, 3 bytes'
    kept = [str(path) for path in (tmp_path / 'replaced').glob('*/s/a.bin')]
    assert lines[1:] == [f'the old file is kept in {path}' for path in kept]
    assert len(kept) == case['there']


def test_ctrl_c_in_a_replace_leaves_everything_in_order(
    rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Exit 130, the old file kept whole, the lock free and the unit ready for the next command."""
    source = tmp_path / 'new'
    source.write_bytes(bytes(10000))
    rt4k.files['/a.bin'] = b'old' * 100
    write = getattr(session.Session, '_write')

    def interrupted(link: session.Session, data: bytes) -> None:
        if data[6:7] == bytes([rtl1.TYPE_DATA]):
            raise KeyboardInterrupt
        write(link, data)

    # The fake cannot press Ctrl-C, so the first data frame's write raises it.
    monkeypatch.setattr(session.Session, '_write', interrupted)
    assert cli.main(['put', str(source), '/a.bin', '--replace', '--apply']) == 130
    assert [path.read_bytes() for path in (tmp_path / 'replaced').glob('*/a.bin')] == [b'old' * 100]
    assert port.lock_holder() is None
    assert rt4k.files['/a.bin'] == b'old' * 100
    assert [frame.kind for frame in rt4k.frames][-1] == rtl1.TYPE_ABORT
