"""The optional watcher: load an RT4K profile when the MiSTer's running core changes.

The watcher reads the core's name from a file, and when it changes and the map names a profile for it, loads that
profile through the API. A moment later it checks twice that the unit still has that profile, and loads it again if
not. It never holds the serial port: each load and check is one call that does not wait for another tool.
The map is read once, when the watcher starts; a change to it needs the watcher restarted.
"""

from __future__ import annotations

import configparser
import os
import time
from typing import Callable
from typing import Optional

from party_line import api
from party_line import commands

CORENAME = '/tmp/CORENAME'
CORENAME_MAX = 256
# The unit can go back to the last core's profile when a load comes within about a second of a core change. These are the
# polls after a change at which the profile is checked, at about 4 s and 12 s.
CHECK_POLLS = (8, 24)
LOG = '/tmp/party-line/watch.log'
LOG_LINE_MAX = 512
LOG_MAX = 256 * 1024
MAP = '/media/fat/party-line/dv1-map.ini'
POLL_S = 0.5

_SECTION = 'cores'
_SECTIONS_NAMED = 8


def _act(core: str, path: str) -> None:
    """Load the profile the map names for the core, and log what came of it."""
    outcome, _ = _call('load', path)
    _log(f'{core} -> {path}: {outcome}')


def _call(name: str, value: Optional[str] = None) -> tuple[str, commands.Data]:
    """Run one command that does not wait for the port: `ok` or what went wrong, and the data."""
    try:
        result = api.run(name, value, wait_s=0)
    except Exception as error:  # pylint: disable=broad-exception-caught
        return f'exception {type(error).__name__}', {}
    return ('ok' if result.error is None else result.error['code']), result.data or {}


def _check(core: str, path: str) -> None:
    """Load the core's profile again if the unit now has another one."""
    outcome, data = _call('profile')
    if outcome != 'ok':
        _log(f'{core}: not checked: {outcome}')
        return
    loaded = f'{data.get("dir")}/{data.get("file")}'
    # The card's file names do not tell upper case from lower.
    if loaded.lower() != f'/profile/{path}'.lower():
        _log(f'{core}: the unit has {loaded}')
        _act(core, path)


def _core() -> tuple[Optional[str], str]:
    """The running core's name, or None when there is none to act on, and what stopped the file being read.

    A missing or empty file is no core, not a problem: the MiSTer rewrites it on every core load. Only the first
    CORENAME_MAX characters are read, so a file that is not a core name cannot use memory.
    """
    name = trouble = ''
    try:
        with open(CORENAME, encoding='utf-8', errors='replace') as handle:
            name = handle.read(CORENAME_MAX).strip()
    except FileNotFoundError:
        pass
    except OSError as error:
        trouble = str(error)
    return name or None, trouble


def _log(line: str) -> None:
    """Append one line to the log, made if need be; a log that cannot be written is carried on without.

    Any line break in the text becomes a space, so an event is always one line, any other control character
    (below 0x20, or 0x7F) becomes `?`, so a name cannot steer a terminal that shows the log, and a line longer than
    LOG_LINE_MAX characters is cut there, ending in `\u2026`. A log that has passed LOG_MAX is emptied first; with
    the cap on each line, it never grows without bound.
    """
    line = ' '.join(line.splitlines())
    line = ''.join('?' if ord(char) < 0x20 or char == '\x7f' else char for char in line)
    if len(line) > LOG_LINE_MAX:
        line = line[: LOG_LINE_MAX - 1] + '\u2026'
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, 'a', encoding='utf-8') as handle:
            if os.fstat(handle.fileno()).st_size > LOG_MAX:
                handle.truncate(0)
            handle.write(f'{_stamp()} {line}\n')
    except OSError:
        pass


def _parsed(path: str) -> Optional[configparser.ConfigParser]:
    """The map file parsed, or None, with the reason in the log, if it cannot be read at all."""
    # No section can be written as '\n', so `[DEFAULT]` is an ordinary section, which is ignored, not inherited.
    parser = configparser.ConfigParser(
        default_section='\n',
        delimiters=('=',),
        comment_prefixes=('#',),
        inline_comment_prefixes=('#',),
        interpolation=None,
        empty_lines_in_values=False,
        strict=False,
    )
    parser.optionxform = str  # type: ignore[assignment,method-assign]
    unreadable = ''
    try:
        with open(path, encoding='utf-8-sig') as handle:
            parser.read_file(handle)
    except configparser.ParsingError as error:
        # A line configparser cannot parse raises only after the rest is read, so what parsed is kept; one that
        # comes before any section header raises at once, and nothing is.
        if isinstance(error, configparser.MissingSectionHeaderError):
            unreadable = str(error)
        else:
            count = len(error.errors)
            _log(f'map: {count} line{"" if count == 1 else "s"} skipped, first at line {error.errors[0][0]}')
    except (OSError, UnicodeError, configparser.Error) as error:
        unreadable = str(error)
    if unreadable:
        _log(f'map: cannot read {path}: {unreadable}')
        return None
    return parser


def _read_map(path: str) -> Optional[dict[str, str]]:
    """The `[cores]` section as written, or None, with the reason in the log, if the file cannot be used."""
    parser = _parsed(path)
    if parser is not None and not parser.has_section(_SECTION):
        found = ', '.join(f'[{name}]' for name in parser.sections()[:_SECTIONS_NAMED])
        more = ', ...' if len(parser.sections()) > _SECTIONS_NAMED else ''
        _log(f'map: no [{_SECTION}] section in {path} (found: {found or "none"}{more})')
        return None
    return None if parser is None else dict(parser.items(_SECTION))


def _stamp() -> str:
    """The time now, ISO 8601 in UTC."""
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


def load_map(path: str) -> dict[str, str]:
    """Read the map of core names to profile paths.

    The file is an INI file with a `[cores]` section, a core's name on the left of `=` and a profile path
    relative to /profile on the right. Names keep their case, spaces and colons; `#` starts a comment, also after
    a value, so a path with ` #` in it cannot be mapped; a leading byte-order mark and Windows line endings are
    accepted. An indented line continues the value above it, as in any INI file, unless a blank line comes
    between. Only keys written under `[cores]` count; `[DEFAULT]` is ignored. Lines that cannot be read and
    paths that are not safe profile paths are logged and left out.

    Args:
        path: The map file.

    Returns:
        Core name to profile path; {} if the file is missing, cannot be read or holds no usable entry, each said in the
        log.
    """
    entries = _read_map(path)
    mapped = {}
    for core, profile in (entries or {}).items():
        try:
            commands.validate_profile_path(profile)
        except commands.ValidationError as error:
            _log(f'map: {core}: {error}')
        else:
            mapped[core] = profile
    if entries is not None and not mapped:
        _log(f'map: no usable entries in {path}')
    return mapped


def run(once: bool = False, sleep: Callable[[float], None] = time.sleep) -> int:
    """Load the mapped profile for the running core now, and again each time the core changes.

    The map is read once, at the start; a change to it needs the watcher restarted. A change is a change in the
    core file's content with its surrounding space stripped, so a rewrite of the same name is not one, and
    neither is a pause in which the file is missing or empty. Each load is one call to the API that does not
    wait for another tool to leave the port; if the port is in use the load is logged as `busy`. While the same core
    runs, the loaded profile is checked at the polls CHECK_POLLS names, and loaded again if it is not the mapped one:
    the unit can undo an early load, and a load that failed gets another try. After that nothing is done until the core
    next changes. Every failure is logged, and none ends the loop; only an interrupt does.

    Args:
        once: Act on the current core and return, instead of watching; nothing is checked afterwards.
        sleep: Called with POLL_S between looks at the core file; a test passes one that scripts the file.

    Returns:
        0, when `once` is set; otherwise it does not return.
    """
    mapped = load_map(MAP)
    seen = None
    polls = 0
    problem = ''
    while True:
        core, trouble = _core()
        if trouble and trouble != problem:
            _log(f'corename: {trouble}')
        problem = trouble
        if core is not None and core != seen:
            seen = core
            polls = 0
            if core in mapped:
                _act(core, mapped[core])
        elif core in mapped and polls in CHECK_POLLS:
            _check(core, mapped[core])
        if once:
            return 0
        polls += 1
        sleep(POLL_S)
