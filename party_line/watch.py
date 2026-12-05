"""The optional watcher: load an RT4K profile when the MiSTer's running core changes.

The watcher reads the core's name from a file, and when it changes and the map names a profile for it, loads that
profile through the API. It never holds the serial port: each load is one call that does not wait for another tool.
The map is read once, when the watcher starts; a change to it needs the watcher restarted.
"""

from __future__ import annotations

import configparser
import os
import time

from party_line import commands

CORENAME = '/tmp/CORENAME'
LOG = '/tmp/party-line/watch.log'
LOG_MAX = 256 * 1024
MAP = '/media/fat/party-line/dv1-map.ini'
POLL_S = 0.5

SECTION = 'cores'


def _log(line: str) -> None:
    """Append one line to the log, made if need be; a log that cannot be written is carried on without.

    Any line break in the text becomes a space, so an event is always one line.
    """
    line = ' '.join(line.splitlines())
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, 'a', encoding='utf-8') as handle:
            handle.write(f'{_stamp()} {line}\n')
    except OSError:
        pass


def _read_map(path: str) -> dict[str, str]:
    """The `[cores]` section as written, or {} (with a line in the log) if the file cannot be used."""
    parser = configparser.ConfigParser(
        delimiters=('=',), comment_prefixes=('#',), inline_comment_prefixes=('#',), interpolation=None, strict=False
    )
    parser.optionxform = str  # type: ignore[assignment,method-assign]
    try:
        with open(path, encoding='utf-8-sig') as handle:
            parser.read_file(handle)
    except (OSError, UnicodeError, configparser.Error) as error:
        # A line configparser cannot parse raises only after the rest is read, so what parsed is kept.
        if not isinstance(error, configparser.ParsingError) or isinstance(
            error, configparser.MissingSectionHeaderError
        ):
            _log(f'map: cannot read {path}: {error}')
            return {}
        _log(f'map: lines skipped: {error}')
    return dict(parser.items(SECTION)) if parser.has_section(SECTION) else {}


def _stamp() -> str:
    """The time now, ISO 8601 in UTC."""
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


def load_map(path: str) -> dict[str, str]:
    """Read the map of core names to profile paths.

    The file is an INI file with a `[cores]` section, a core's name on the left of `=` and a profile path
    relative to /profile on the right. Names keep their case, spaces and colons; `#` starts a comment, also after
    a value; a leading byte-order mark and Windows line endings are accepted. Lines that cannot be read and
    paths that are not safe profile paths are logged and left out.

    Args:
        path: The map file.

    Returns:
        Core name to profile path; {} if the file is missing or cannot be read.
    """
    mapped = {}
    for core, profile in _read_map(path).items():
        try:
            commands.validate_profile_path(profile)
        except commands.ValidationError as error:
            _log(f'map: {core}: {error}')
        else:
            mapped[core] = profile
    return mapped
