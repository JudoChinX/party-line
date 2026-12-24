"""The `rt4k` command line: one subcommand for each command that may be run, over the API's one result shape."""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any
from typing import Callable
from typing import Optional

from party_line import __version__
from party_line import api
from party_line import commands
from party_line import settings
from party_line import shot
from party_line import watch
from party_line import writes

DV1_HELP = (
    "The unit's Auto Load DV1 setting, On or Off, read from its live settings. It only reads. Offered only on "
    'firmware it was measured on.'
)
EXIT_CODES = {
    api.BUSY: 2,
    api.INVALID_ARGUMENT: 2,
    api.IO: 2,
    api.NO_REPLY: 1,
    api.NOT_FOUND: 2,
    api.PROTOCOL: 1,
    api.REFUSED: 1,
    api.UNSUPPORTED: 2,
    api.VERIFY: 1,
}
FWUP_HELP = (
    "The firmware staged on the unit's card. `fwup check` says which version it is and which the unit runs, and changes "
    'nothing. `fwup go VERSION --apply` flashes it, if that is the staged version; without --apply it only says what is staged.'
)
MKDIR_HELP = "Make a folder on the unit's card. Without --apply it only says what would be done."
MODE_HELP = (
    'The input mode the unit measures, and the mode text it shows on screen when a menu page or the first page of the '
    'status overlay is up. Offered only on firmware it was measured on.'
)
MV_HELP = (
    "Move or rename on the unit's card; a file that --replace moves over is copied to the MiSTer first. Without "
    '--apply it only says what would be done.'
)
PROG = 'rt4k'
PUT_HELP = "Put a file on the unit's card; without --apply it only says what would be done."
RM_HELP = (
    "Remove a file or an empty folder from the unit's card; a file is copied to the MiSTer first. The unit refuses a "
    'folder that is not empty. Without --apply it only says what would be done.'
)
SAVE_HELP = (
    "Save all the unit's live settings as a profile, /profile/NAME; a profile that --replace writes over is copied to "
    'the MiSTer first. Without --apply it only says what would be done.'
)
SET_HELP = (
    'List, read and write named settings: `set list`, `set get NAME [NAME ...]`, `set get --all`, '
    '`set NAME VALUE [NAME VALUE ...]`.'
)
SHOT_HELP = "Capture the unit's input or output picture to its card, and with -o fetch it."
STATUS_HELP = (
    "The unit, the loaded profile, the input and the output, in one call. The unit's own counters are `counters`."
)
VMEAS_HELP = (
    "The unit's own measurement of one of its inputs: its header and, on firmware 1.99.26, the decoded timing. "
    'Offered only on firmware it was measured on.'
)
VMEAS_RATES = ('hfreq_khz', 'vfreq_hz')
VMEAS_RATE_DECIMALS = 3
WATCH_HELP = (
    "Load the profile a map names for the MiSTer's running core, now and each time the core changes, until "
    f'interrupted. It prints nothing; what it did is in the log, {watch.LOG}.'
)

# What a write prints when it was done, and what a dry run of it prints; the fields are those of its data.
_SAID = {
    'mkdir': ('{path} made', '{path} would be made'),
    'mv': ('{from} moved to {to}', '{from} would be moved to {to}'),
    'put': ('{path} written, {size} bytes', '{path} would be written, {size} bytes'),
    'rm': ('{path} removed', '{path} would be removed'),
    'save': ('the live settings are saved as {path}', 'the live settings would be saved as {path}'),
}
_UNSAFE = {code: '?' for code in (*range(0x20), *range(0x7F, 0xA0))}


def _flashed(args: argparse.Namespace) -> api.Action:
    """What `fwup check` or `fwup go` does; only the text form is told, on stderr, that a flash begins."""
    if args.action == 'check':
        return writes.fwup_check
    writes.check_flash(args.apply, args.version)
    told = None if args.json else lambda notice: print(f'{PROG}: {notice}', file=sys.stderr)
    return lambda link: writes.fwup_go(link, args.apply, told, args.version)


def _made(args: argparse.Namespace) -> api.Action:
    """What `mkdir` does."""
    commands.validate_write_path(args.path)
    return lambda link: writes.mkdir(link, args.path, args.apply)


def _moved(args: argparse.Namespace) -> api.Action:
    """What `mv` does."""
    commands.check_mv(args.source, args.target, args.replace)
    return lambda link: writes.mv(link, args.source, args.target, args.replace, args.apply)


def _put(args: argparse.Namespace) -> api.Action:
    """What `put` does; the file is read whole here, before the port is opened."""
    content = writes.read_file(args.file)
    commands.check_put(args.path, content)
    return lambda link: writes.put(link, content, args.path, args.replace, args.apply)


def _removed(args: argparse.Namespace) -> api.Action:
    """What `rm` does."""
    commands.validate_write_path(args.path)
    return lambda link: writes.rm(link, args.path, args.apply)


def _stored(args: argparse.Namespace) -> api.Action:
    """What `save` does."""
    commands.validate_save_name(args.name)
    return lambda link: writes.save(link, args.name, args.replace, args.apply)


# The commands of `writes`, those that change the card and `fwup`. Each checks the arguments `_add_writes` gives it, and
# raises ValidationError before the port is opened if they cannot be used, then gives what to do on the open session.
_WRITES: dict[str, Callable[[argparse.Namespace], api.Action]] = {
    'fwup': _flashed,
    'mkdir': _made,
    'mv': _moved,
    'put': _put,
    'rm': _removed,
    'save': _stored,
}


def _emit(result: api.Result, as_json: bool, extra: bool = False) -> None:
    """Print a Result: JSON on one line, or the reply as text with an error and any warning on stderr.

    Text that came from the unit is printed with its control characters replaced; JSON escapes them itself, and a
    downloaded file is written as it is. `extra` says the command's own text option was given (`osd --cursor`,
    `shot --sdr`).
    """
    if result.warning:
        print(f'{PROG}: warning: {_safe(result.warning)}', file=sys.stderr)
    if as_json:
        print(result.to_json())
    elif result.error is not None:
        print(f'{PROG}: {result.error["code"]}: {_safe(result.error["message"])}', file=sys.stderr)
        if result.error['code'] == api.VERIFY and result.command != 'fwup go':  # its lines may hold a token
            print(_safe_lines(result.raw), file=sys.stderr)
    elif result.command in ('get', 'sget'):
        sys.stdout.buffer.write(result.content)
        sys.stdout.buffer.flush()
    elif result.command == 'shot':
        print(_safe(_shot_line(result.data, extra)))
    elif result.command == 'vmeas':
        print(_safe_lines(_vmeas_lines(result)))
    else:
        lines = _lines(result, extra)
        if lines:
            print(_safe_lines(lines))


def _add_writes(subparsers: Any) -> None:
    """Add the subcommands of _WRITES to the parser."""
    put = subparsers.add_parser('put', help=PUT_HELP, description=PUT_HELP)
    put.add_argument('file', metavar='FILE', help='the file to send')
    put.add_argument('path', metavar='PATH', help='where on the card to put it')
    put.add_argument('--replace', action='store_true', help='replace a file that is there, keeping a copy of it')
    mv = subparsers.add_parser('mv', help=MV_HELP, description=MV_HELP)
    mv.add_argument('source', metavar='FROM', help='the file or folder on the card')
    mv.add_argument('target', metavar='TO', help='its new path')
    mv.add_argument('--replace', action='store_true', help='move over a file that is there, keeping a copy of it')
    rm = subparsers.add_parser('rm', help=RM_HELP, description=RM_HELP)
    rm.add_argument('path', metavar='PATH', help='the file or empty folder to remove')
    mkdir = subparsers.add_parser('mkdir', help=MKDIR_HELP, description=MKDIR_HELP)
    mkdir.add_argument('path', metavar='PATH', help='the folder to make; its parent must be there')
    save = subparsers.add_parser('save', help=SAVE_HELP, description=SAVE_HELP)
    save.add_argument(
        'name', metavar='NAME', help='the profile, relative to /profile, ending in .rt4; its folder must be there'
    )
    save.add_argument('--replace', action='store_true', help='save over a profile that is there, keeping a copy of it')
    for parser in (put, mv, rm, mkdir, save):
        parser.add_argument('--apply', action='store_true', help='do it; without this, only say what would be done')
    fwup = subparsers.add_parser('fwup', help=FWUP_HELP, description=FWUP_HELP)
    words = fwup.add_subparsers(dest='action', metavar='ACTION', required=True)
    words.add_parser('check', help='say which firmware is staged and which the unit runs')
    go = words.add_parser('go', help='flash the staged firmware and wait for the unit to come back')
    go.add_argument(
        'version', metavar='VERSION', nargs='?', help='the staged version, as fwup check gives it; needed with --apply'
    )
    go.add_argument('--apply', action='store_true', help='do it; without this, only say what is staged')


def _cursor_lines(data: dict[str, Any]) -> list[str]:
    """What `osd --cursor` prints: each row with text after `> ` if the cursor is on it, else after two spaces."""
    return [
        f'{"> " if number == data["cursor"] else "  "}{row}' if row else '' for number, row in enumerate(data['rows'])
    ]


def _dispatch(args: argparse.Namespace) -> api.Result:
    """Run the command the arguments name, other than the refusal of an output file."""
    if args.command == 'set':
        return _set(args.plan)
    other = _screenshot if args.command == 'shot' or _picture_asked(args) else _plain
    return (_write if args.command in _WRITES else other)(args)


def _exit_code(args: argparse.Namespace) -> int:
    """Run the command and flush its output, turning Ctrl-C into 130 and a reader that has gone into 1."""
    try:
        code = _finish(args)
        sys.stdout.flush()
    except KeyboardInterrupt:
        code = 130
    except BrokenPipeError:
        # What is still buffered must not fail again when the interpreter flushes it on the way out.
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, sys.stdout.fileno())
        os.close(null)
        code = 1
    return code


def _finish(args: argparse.Namespace) -> int:
    """Run what the parsed arguments ask for, print its result and give the exit code."""
    if args.command == 'watch':
        return _watch(args)
    result = _run(args)
    _emit(result, args.json, getattr(args, 'cursor', False) or getattr(args, 'sdr', False))
    return 0 if result.error is None else EXIT_CODES[result.error['code']]


def _fwup_lines(result: api.Result) -> list[str]:
    """What `fwup` prints: the version the unit runs and the one staged, or what the unit answered on after `fwup go`."""
    data = result.data
    same = data['running'] == data['staged']
    lines = [f'running {data["running"]}, staged {data["staged"]}{" (the same version)" if same else ""}']
    if data.get('applied') and same:
        lines = [
            f'the unit answers on {data["firmware"]}, which is the one it ran before, so this does not show that a '
            'flash took place'
        ]
    elif data.get('applied'):
        lines = [f'the unit came back on {data["firmware"]}']
    elif result.command == 'fwup go':
        lines.append(f'Nothing was changed. To flash it: {PROG} fwup go {data["staged"]} --apply')
    return lines


def _lines(result: api.Result, extra: bool) -> list[str]:
    """What a plain command prints: `dv1`'s state, the rows of the screen for `osd` (for `osd2`, under its `on` and `osk`), what `mode` found, else the reply."""
    own = {
        'dv1': lambda: [result.data['state']],
        'fwup check': lambda: _fwup_lines(result),
        'fwup go': lambda: _fwup_lines(result),
        'mode': lambda: _mode_lines(result.data),
        'osd': lambda: _cursor_lines(result.data) if extra else result.data['rows'],
        'osd2': lambda: [f'on={result.data["on"]} osk={result.data["osk"]}', *result.data['rows']],
        **dict.fromkeys(_WRITES, lambda: _write_lines(result)),
    }
    return own[result.command]() if result.command in own else result.raw


def _mode_lines(data: dict[str, Any]) -> list[str]:
    """What `mode` prints: the number, with its name and trim slot when it has them, then the text shown."""
    number, name = data['number'], data['name']
    head = [] if number is None else [str(number) if name is None else f'{number} {name} (trim slot {data["slot"]})']
    return [*head, *([] if data['shown'] is None else [f'shown: {data["shown"]}'])]


def _plain(args: argparse.Namespace) -> api.Result:
    """Run a command that is neither `set` nor a part of a screenshot."""
    value = getattr(args, 'value', None)
    own = {
        'dv1': lambda: settings.dv1(api.LOCK_WAIT_S),
        'mode': lambda: api.mode(api.LOCK_WAIT_S),
        'status': lambda: api.status(api.LOCK_WAIT_S),
        'vmeas': lambda: api.vmeas(args.source, api.LOCK_WAIT_S),
    }
    return own[args.command]() if args.command in own else api.run(args.command, value, wait_s=api.LOCK_WAIT_S)


def _shot_line(data: dict[str, Any], sdr: bool) -> str:
    """The one line `shot` prints: where the capture is, where it was saved, and whether it was removed.

    With `sdr`, the viewing copy after the file, or at the end that there is none because the capture is not HDR.
    """
    saved = f' -> {data["saved"]}' if data['saved'] else ''
    copy = f', SDR copy {data["sdr"]}' if sdr and data['sdr'] else ''
    removed = ' (removed from the card)' if data['removed'] else ''
    none = ' (not HDR, no SDR copy)' if sdr and data['sdr'] is None else ''
    return f'{data["path"]}{saved}{copy}{removed}{none}'


def _safe(text: str) -> str:
    """The text with each character below a space, and from DEL to 0x9F, replaced by a question mark."""
    return text.translate(_UNSAFE)


def _safe_lines(lines: list[str]) -> str:
    """The lines, each made safe, joined by the line break the command line adds itself."""
    return '\n'.join(_safe(line) for line in lines)


def _screenshot(args: argparse.Namespace) -> api.Result:
    """Take a screenshot, or read part or a scaled copy of one, as the arguments ask."""
    try:
        rows = None if args.rows is None else shot.parse_rows(args.rows)
    except commands.ValidationError as error:
        return api.failure(args.command, error)
    step = 1 if args.step is None else args.step
    return (
        shot.take(args.source, args.output, rows, step, args.rm, api.LOCK_WAIT_S, args.sdr)
        if args.command == 'shot'
        else shot.get(args.value, rows, step, api.LOCK_WAIT_S)
    )


def _picture_asked(args: argparse.Namespace) -> bool:
    """Whether the arguments ask for part of a screenshot or a scaled copy of one."""
    return args.command == 'get' and (args.rows is not None or args.step is not None)


def _plan(parser: argparse.ArgumentParser, words: list[str], every: bool) -> tuple[str, list[str]]:
    """What the words after `set` ask for: ('list', []), ('get', names), ('all', []) or ('set', [name, value, ...]).

    Raises:
        SystemExit: Through the parser's error, for `--all` with anything but `get` and no names, `list` with words
            after it, `get` without a name, or a name without its value.
    """
    action = words[0] if words[0] in ('get', 'list') else 'set'
    rest = words[1:] if action != 'set' else words
    if every and (action != 'get' or rest):
        parser.error('--all goes with set get and no names')
    if action == 'list' and rest:
        parser.error('set list takes no names')
    if action == 'get' and not rest and not every:
        parser.error('set get needs a setting name')
    if action == 'set' and len(rest) % 2:
        parser.error('set takes NAME VALUE pairs; one name has no value')
    return 'all' if every else action, rest


def _refused(args: argparse.Namespace, output: Optional[str]) -> Optional[api.Result]:
    """The Result for an output file that cannot be written, or for part of a picture asked for with no file for it.

    Found before the port is opened; None when there is nothing to refuse.
    """
    name = args.command
    try:
        if output is not None:
            api.check_output(output)
        elif _picture_asked(args):
            raise commands.ValidationError('--rows and --step need -o FILE')
    except commands.ValidationError as error:
        return api.Result(name, False, error={'code': api.INVALID_ARGUMENT, 'message': str(error)})
    return None


def _run(args: argparse.Namespace) -> api.Result:
    """Run what the arguments ask for, and save a download to the file they name, if they name one."""
    output = getattr(args, 'output', None)
    result = _refused(args, output) or _dispatch(args)
    return _saved(result, output) if output is not None and result.ok and result.command in ('get', 'sget') else result


def _set(plan: tuple[str, list[str]]) -> api.Result:
    """Run what `set` asks for."""
    action, words = plan
    calls = {
        'all': lambda: settings.read_all(api.LOCK_WAIT_S),
        'get': lambda: settings.read(words, api.LOCK_WAIT_S),
        'list': settings.listing,
        'set': lambda: settings.write(list(zip(words[::2], words[1::2])), api.LOCK_WAIT_S),
    }
    return calls[action]()


def _saved(result: api.Result, output: str) -> api.Result:
    """Write a download to its file; a Result that says so if that fails, else the same without its bytes."""
    try:
        api.save(output, result.content)
    except OSError as error:
        failed = {'code': api.IO, 'message': f'cannot write {output}: {error}'}
        return api.Result(result.command, False, raw=result.raw, error=failed, warning=result.warning)
    result.content = b''
    result.inline = False
    return result


def _vmeas_pair(key: str, value: Optional[float]) -> str:
    """One `key=value` of the timing line: `null` for a rate that is not known, a rate to three decimals."""
    shown = 'null' if value is None else round(value, VMEAS_RATE_DECIMALS) if key in VMEAS_RATES else value
    return f'{key}={shown}'


def _vmeas_lines(result: api.Result) -> list[str]:
    """What `vmeas` prints: the header line, then the timing as key=value pairs when it was decoded."""
    timing = result.data['timing']
    shown = [] if timing is None else [' '.join(_vmeas_pair(key, value) for key, value in timing.items())]
    return [*result.raw, *shown]


def _watch(args: argparse.Namespace) -> int:
    """Run the watcher, which ends only when interrupted, or after one pass with --once."""
    try:
        return watch.run(args.once)
    except KeyboardInterrupt:
        return 0


def _write(args: argparse.Namespace) -> api.Result:
    """Run a command of `writes`; arguments that cannot be used are refused before the lock or the port is touched."""
    name = f'fwup {args.action}' if args.command == 'fwup' else args.command
    try:
        action = _WRITES[args.command](args)
    except commands.ValidationError as error:
        return api.failure(name, error)
    return api.with_session(name, api.LOCK_WAIT_S, action)


def _write_lines(result: api.Result) -> list[str]:
    """What a write prints: what was written and where the old file is kept, or what would be, and that nothing was."""
    data = result.data
    done, would = (said.format_map(data) for said in _SAID[result.command])
    if data['applied']:
        kept = [f'the old file is kept in {data["kept"]}'] if data.get('kept') else []
        lines = [done, *kept]
    else:
        replacing = ', replacing the file there' if data.get('replaced') else ''
        lines = [f'{would}{replacing}', 'Nothing was changed. Add --apply to do it.']
    return lines


def build_parser() -> argparse.ArgumentParser:
    """The argument parser: a subcommand for every command that may be run, and `status`.

    Returns:
        The parser `main` uses.
    """
    parser = argparse.ArgumentParser(prog=PROG, description='Control a RetroTINK 4K over its USB serial port.')
    parser.add_argument('--json', action='store_true', help='print the result as one line of JSON')
    parser.add_argument('--version', action='version', version=f'{PROG} {__version__}')
    subparsers = parser.add_subparsers(dest='command', metavar='COMMAND', required=True)
    for command in commands.COMMANDS:
        if not command.internal:
            sub = subparsers.add_parser(command.name, help=command.help, description=command.help)
            if command.arg is not None:
                sub.add_argument('value', metavar=command.arg)
            if command.kind == commands.KIND_RANGED or command.name == 'sget':
                what = 'block' if command.name == 'sget' else 'file'
                sub.add_argument('-o', '--output', metavar='FILE', help=f'write the {what} here, not to stdout')
            if command.name == 'osd':
                sub.add_argument('--cursor', action='store_true', help="mark the row the menu's cursor is on")
            if command.name == 'get':
                sub.add_argument('--rows', metavar='A:B', help='of a screenshot, only rows A up to B (with -o)')
                sub.add_argument('--step', type=int, metavar='N', help='of a screenshot, scaled down by N (with -o)')
    _add_writes(subparsers)
    subparsers.add_parser('status', help=STATUS_HELP, description=STATUS_HELP)
    subparsers.add_parser('mode', help=MODE_HELP, description=MODE_HELP)
    subparsers.add_parser('dv1', help=DV1_HELP, description=DV1_HELP)
    sub = subparsers.add_parser('shot', help=SHOT_HELP, description=SHOT_HELP)
    sub.add_argument('source', choices=['input', 'output'], help='the picture to capture')
    sub.add_argument('-o', '--output', metavar='FILE', help='fetch the picture and write it here')
    sub.add_argument('--rows', metavar='A:B', help='with -o, only rows A up to B')
    sub.add_argument('--step', type=int, metavar='N', help='with -o, scale the picture down by N')
    sub.add_argument(
        '--rm',
        action='store_true',
        help='with -o, delete the capture from the card once it is saved',
    )
    sub.add_argument(
        '--sdr',
        action='store_true',
        help='with -o, also save a copy of an HDR capture for ordinary screens, for looking at, not for measuring',
    )
    sub = subparsers.add_parser('vmeas', help=VMEAS_HELP, description=VMEAS_HELP)
    sub.add_argument(
        '--source',
        default='0',
        metavar='N',
        help='the input measured: 0 (the one in use, the default), 1, 2 or 3',
    )
    sub = subparsers.add_parser('set', help=SET_HELP, description=SET_HELP)
    sub.add_argument('words', metavar='WORD', nargs='+')
    sub.add_argument('--all', action='store_true', help='with get, every setting (13 s or more, with the port held)')
    sub = subparsers.add_parser('watch', help=WATCH_HELP, description=WATCH_HELP)
    sub.add_argument('--once', action='store_true', help='act on the current core and exit')
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    """Run one command and print its result.

    Args:
        argv: The arguments after the program name; None takes them from the process.

    Returns:
        0 on success (for `watch`, also when interrupted), else the exit code for the failure's error code
        (EXIT_CODES); 2 for arguments argparse rejects; 130 when interrupted; 1 when whatever reads the output
        has gone away.
    """
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        if args.command == 'set':
            args.plan = _plan(parser, args.words, args.all)
    except SystemExit as stop:
        return stop.code if isinstance(stop.code, int) else 2
    return _exit_code(args)
