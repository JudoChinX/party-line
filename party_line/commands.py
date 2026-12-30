"""The complete set of commands party_line can send to the RT4K.

COMMANDS is the only way for a command to put a word on the wire: the
session's wire format and the test that only these words reach the tty are
derived from it, and so are the subcommands of the commands that are one row
each. A command made of several rows is a function of its own that sends only
rows of this table. The rows that `writes` sends, which change the card, go
through its gate and no other way.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any
from typing import Callable
from typing import Optional

from party_line import firmware

DATA_FIELD = 'data'
DIGEST_FIELD = 'digest'
KIND_ACKED = 'acked'
KIND_LISTING = 'listing'
KIND_RANGED = 'ranged'
KIND_TEXT = 'text'
KIND_UPLOAD = 'upload'
LISTING_ENTRY = 'ent '
LISTING_TRUNCATED = 'ls truncated'
MAX_COUNTERS = 64
MAX_DATA_BYTES = 64
MAX_FIELD_NUMBER = 0x4000000
# The unit drops a longer command line without a word (measured on firmware 1.99.26); the `\r` is not counted.
MAX_LINE_LENGTH = 255
MAX_NUMBER_DIGITS = 9
MAX_OSD_ROWS = 256
MAX_PATH_LENGTH = 200
MAX_PEEK_ROWS = 64
MAX_VMEAS_BYTES = 4096
MAX_VMEAS_CHUNK = 256
NUMBER_FIELDS = frozenset(['length', 'offset', 'size'])
PROFILE_DIR = '/profile/'
PROFILE_SUFFIX = '.rt4'
REMOTE_KEYS = frozenset(
    ['adc', 'aud', 'back', 'buffer', 'col', 'diag', 'down', 'gain', 'genlock', 'input', 'left', 'menu', 'ok']
    + ['output', 'pause', 'phase', 'prof', 'pwr', 'res1080p', 'res1440p', 'res480p', 'res4k', 'right', 'safe']
    + ['scaler', 'sfx', 'stat', 'up']
    + [f'aux{number}' for number in (1, 2, 3, 4, 7, 8)]
    + [f'prof{number}' for number in range(1, 13)]
    + [f'res{number}' for number in range(1, 5)]
)
SCREENSHOT_DIR = '/screenshots/'
SCREENSHOT_SUFFIX = '.png'
SESSION_WORDS = frozenset(['baud'])
TARGET_FIELD = 'target'
# The rows `writes` sends without `apply`, as they only read.
UNGATED: frozenset[str] = frozenset(['fwup-check'])
# The rows of which no line ends the reply: it is read until the unit goes quiet, so that it can be judged whole.
WHOLE_REPLY = frozenset(['fwup-go'])
WOKEN = 'Power On Requested'

Data = dict[str, Any]
Parser = Callable[..., Data]

_BUILD = re.compile(r'Build tag: (\S+)')
# The first colour byte of the row the menu's cursor is on. Exact: the status lines' 0x55 holds this bit too.
_CURSOR_COLOUR = 0x40
_FIELD = re.compile(r'(?<!\w)(\w+)=(\S+)')
_FOOTER_MODE = re.compile(r'v[0-9]+(?:\.[0-9]+)+, Mode: (\S.*)')
_HEX_DATA = re.compile(r'(?:[0-9a-f]{2}){1,%d}' % MAX_DATA_BYTES)
_HEX_DIGEST = re.compile(r'[0-9a-f]{64}')
# What each field that is not a number must look like.
_HEX_FIELDS = {DATA_FIELD: _HEX_DATA, DIGEST_FIELD: _HEX_DIGEST}
# A reply to `status` without one of these lost bytes, or is not the unit's counters.
_LOSS_COUNTERS = frozenset(['oerr', 'ring_drop', 'queue_drop', 'linedrop'])
_OVERLAY_MODE = re.compile(r'Detected Mode: +(\S.*)')
_PATH_FIELD = re.compile(r'\b(file|nm)=(.*\S)')
_PEEK_ROW = re.compile(r'peek ([0-9a-fA-F]{5}) ((?:[0-9a-fA-F]{2})+)')
_PRINTABLE_CELLS = range(32, 127)
_PRINTABLE_PATH = re.compile(r'[\x20-\x7e]{1,%d}' % MAX_PATH_LENGTH)
_REMOTE = re.compile(r'Serial Remote: (\S+)')
_SEPARATORS = re.compile(r'[/\\]')
_SNAP_SLOTS = frozenset(['1', '2'])
_SNAP_STATUS = re.compile(r'snap state (\S+) row (\S+) lost (\S+)')
_SNAP_TAKEN = 'snap: '
_TOKEN = re.compile(r'[0-9a-fA-F]{1,16}')
_VERSION = re.compile(r'(.+?), FW Version: (\S+)')
_VMEAS_ROW = re.compile(r'vmeas ([0-9a-fA-F]{5}) ((?:[0-9a-fA-F]{2})+)')
_VMEAS_SOURCES = frozenset(['0', '1', '2', '3'])


class ValidationError(ValueError):
    """An argument that must never reach the RT4K."""


def _check_field(name: str, field: Any, rule: Optional[Callable[[str], None]]) -> Any:
    """Return a named wire field if it is safe to format into the wire text.

    A `target` is a second path, held to `rule`, the row's rule for its first.
    """
    if name in NUMBER_FIELDS:
        if not isinstance(field, int) or isinstance(field, bool) or not 0 <= field <= MAX_FIELD_NUMBER:
            raise ValidationError(f'{name} must be an integer from 0 to {MAX_FIELD_NUMBER}: {field!r}')
    elif name == TARGET_FIELD and rule is not None and isinstance(field, str):
        rule(field)
    elif name not in _HEX_FIELDS or not isinstance(field, str) or not _HEX_FIELDS[name].fullmatch(field):
        raise ValidationError(f'{name} is not a field the wire text can take, or its value is unsafe: {field!r}')
    return field


def _check_path(path: str) -> None:
    """Reject anything but short printable ASCII without a '..' segment (either separator)."""
    if not _PRINTABLE_PATH.fullmatch(path):
        raise ValidationError(f'path must be 1-{MAX_PATH_LENGTH} printable ASCII characters: {path!r}')
    if '..' in _SEPARATORS.split(path):
        raise ValidationError(f'path may not contain a ".." segment: {path!r}')


def _decimals(**values: str) -> Data:
    """The values that `parse_number` takes; a garbled one is left out."""
    numbers = {key: parse_number(value) for key, value in values.items()}
    return {key: number for key, number in numbers.items() if number is not None}


def _fields(line: str) -> Data:
    """The key=value pairs in one reply line; a trailing 'file' or 'nm' path keeps its spaces."""
    fields: Data = dict(_FIELD.findall(line))
    fields.update(_PATH_FIELD.findall(line))
    return fields


def _joined(lines: list[str], pattern: re.Pattern[str]) -> Data:
    """Join reply rows of the form '<word> <5 hex digits> <hex bytes>' that each continue the last, or give nothing.

    Nothing when there are no rows, more than MAX_PEEK_ROWS, a line that is not a row, or a row whose address does
    not continue the last.
    """
    rows = [pattern.fullmatch(line) for line in lines]
    chunks = [(int(row.group(1), 16), bytes.fromhex(row.group(2))) for row in rows if row]
    valid = 0 < len(lines) <= MAX_PEEK_ROWS and len(chunks) == len(lines)
    start = chunks[0][0] if valid else 0
    data = b''
    contiguous = True
    for address, chunk in chunks:
        contiguous = contiguous and address == start + len(data)
        data += chunk
    return {'offset': start, 'data': data} if valid and contiguous else {}


def _number(fields: dict[str, str], key: str) -> int:
    """A ready-line field as a number, or 0 when the firmware left it out or garbled it."""
    return parse_number(fields.get(key, '')) or 0


def _osd_rows(data: bytes, rows: int, width: int, stride: int) -> list[str]:
    """The text rows of a plane of character cells: cut by stride, trimmed to width, then of trailing spaces.

    NUL is a space and any other unprintable cell a dot. There are none when width is not from 1 to stride, and
    never more rows than the data holds or MAX_OSD_ROWS.
    """
    count = min(rows, MAX_OSD_ROWS, (len(data) + stride - 1) // stride) if 0 < width <= stride else 0
    text = []
    for row in range(count):
        cells = data[row * stride : row * stride + width]
        line = ''.join(chr(cell) if cell in _PRINTABLE_CELLS else ('.' if cell else ' ') for cell in cells)
        text.append(line.rstrip())
    return text


def parse_counters(lines: list[str]) -> Data:
    """Every key=value pair of a `status` reply, with the loaded profile's name whole.

    Args:
        lines: Reply lines, prefixes stripped.

    Returns:
        Keys to string values, `profile` being the rest of its line, spaces and all. Only what follows `status ` on a
        line is read, so a line without the word `status` gives nothing. An empty dict without all of oerr, ring_drop,
        queue_drop and linedrop, or with more than MAX_COUNTERS keys.
    """
    data: Data = {}
    for line in lines:
        fields, found, profile = line.partition('status ')[2].partition('profile=')
        data.update(_FIELD.findall(fields))
        if found:
            data['profile'] = profile
    usable = _LOSS_COUNTERS <= data.keys() and len(data) <= MAX_COUNTERS
    return data if usable else {}


def parse_fields(lines: list[str]) -> Data:
    """Every key=value pair in a reply, as the firmware sent it.

    Args:
        lines: Reply lines, prefixes stripped.

    Returns:
        Keys to string values, e.g. {'loaded': '1', 'dir': '/profile', 'file': 'DV1/MENU.rt4'}.
    """
    data: Data = {}
    for line in lines:
        data.update(_fields(line))
    return data


def parse_file(data: bytes, _ready: dict[str, str]) -> Data:
    """Describe a downloaded file.

    Args:
        data: The file's bytes, already checked against the firmware's SHA-256.
        _ready: The ready line's fields; unused.

    Returns:
        size and sha256 (hex). The bytes themselves stay on the Result; base64 is made only for JSON.
    """
    return {'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


def parse_fwup(lines: list[str]) -> Data:
    """Parse 'fwup ok version=<version> token=<hex>', the reply to `fwup check`.

    Args:
        lines: Reply lines, prefixes stripped.

    Returns:
        version and token, as text, from the `fwup ok` line; an empty dict without that line, a version that reads as
        one and a token of 1 to 16 hex digits.
    """
    fields = _fields(next((line for line in lines if line.startswith('fwup ok ')), ''))
    version, token = fields.get('version', ''), fields.get('token', '')
    usable = firmware.parse_version(version) is not None and _TOKEN.fullmatch(token) is not None
    return {'version': version, 'token': token} if usable else {}


def parse_input(lines: list[str]) -> Data:
    """Parse 'input=0 HDMI ic=2 model=0'.

    Args:
        lines: Reply lines, prefixes stripped.

    Returns:
        The key=value fields, plus the bare words as 'name' when there are any.
    """
    data = parse_fields(lines)
    words = [word for line in lines for word in line.split() if '=' not in word]
    if words:
        data['name'] = ' '.join(words)
    return data


def parse_listing(lines: list[str]) -> Data:
    """Parse the 'ent ...' lines of an ls reply.

    Args:
        lines: Reply lines, ending with 'ls end <n>'.

    Returns:
        entries (a dict of fields per entry), count, and truncated: whether the
        firmware said it stopped at its 512-entry limit.
    """
    entries = [_fields(line) for line in lines if line.startswith(LISTING_ENTRY)]
    truncated = any(line.startswith(LISTING_TRUNCATED) for line in lines)
    return {'entries': entries, 'count': len(entries), 'truncated': truncated}


def parse_nothing(_lines: list[str]) -> Data:
    """Parse a reply that carries no fields.

    Args:
        _lines: Reply lines; unused.

    Returns:
        An empty dict.
    """
    return {}


def parse_number(text: str) -> Optional[int]:
    """Read a plain decimal number.

    Args:
        text: The number as the unit wrote it or the user typed it.

    Returns:
        The number, or None unless the text is 1 to MAX_NUMBER_DIGITS ASCII digits.
    """
    return int(text) if text.isascii() and text.isdecimal() and len(text) <= MAX_NUMBER_DIGITS else None


def parse_osd(data: bytes, ready: dict[str, str]) -> Data:
    """Turn an osd download (character cells, then colours) into text rows.

    Args:
        data: The downloaded cells and colours.
        ready: The ready line's fields: rows, width, stride and cells, where the colours start.

    Returns:
        rows: one string per row, cut by stride and trimmed to width. NUL is a
        space and any other unprintable cell a dot. Without a usable width and
        stride, or with rows wider than their stride, there are no rows, and
        never more rows than the data holds or MAX_OSD_ROWS.
        cursor: the index in rows of the first row whose first colour byte is
        _CURSOR_COLOUR. None when no row has it, or when cells is not rows
        times stride, which leaves the colours unplaced.
    """
    rows, width, stride, colours = (_number(ready, key) for key in ('rows', 'width', 'stride', 'cells'))
    text = _osd_rows(data, rows, width, stride)
    cursor = -1
    if text and colours == rows * stride:
        cursor = data[colours : colours + len(text) * stride : stride].find(_CURSOR_COLOUR)
    return {'rows': text, 'cursor': None if cursor < 0 else cursor}


def parse_osd2(data: bytes, ready: dict[str, str]) -> Data:
    """Turn an osd2 download, the unit's second text plane, into its two values and text rows.

    Args:
        data: The downloaded cells and colours; only the cells are used.
        ready: The ready line's fields: on, osk, rows, cols and stride.

    Returns:
        on and osk, as the unit wrote them, and rows, cut as `parse_osd` cuts them, with cols for the width. An
        empty dict without an on and an osk, at least one row, and cols from 1 to stride.
    """
    on, osk = ready.get('on', ''), ready.get('osk', '')
    rows, cols, stride = (_number(ready, key) for key in ('rows', 'cols', 'stride'))
    usable = bool(on and osk and rows and 0 < cols <= stride)
    return {'on': on, 'osk': osk, 'rows': _osd_rows(data, rows, cols, stride)} if usable else {}


def parse_peek(lines: list[str]) -> Data:
    """Join the rows of a peek reply, 'peek <5 hex digits> <hex bytes>' each.

    Args:
        lines: Reply lines, prefixes kept.

    Returns:
        offset (the first row's address) and data (every row's bytes), or an
        empty dict when there are no rows, more than MAX_PEEK_ROWS, a line
        that is not a row, or a row whose address does not continue the last.
    """
    return _joined(lines, _PEEK_ROW)


def parse_remote(lines: list[str]) -> Data:
    """Parse 'Serial Remote: <key>'.

    Args:
        lines: Reply lines, prefixes stripped.

    Returns:
        key, the button the firmware says it pressed.
    """
    data: Data = {}
    for line in lines:
        match = _REMOTE.match(line)
        if match:
            data['key'] = match.group(1)
    return data


def parse_sget(data: bytes, ready: dict[str, str]) -> Data:
    """Describe the live settings block.

    Args:
        data: The block's bytes, already checked against the firmware's SHA-256 and against the size its ready line gave.
        ready: The ready line's fields; its `ver` is the block's layout version.

    Returns:
        size, ver (as the unit wrote it, empty if the line had none) and sha256 (hex). The bytes themselves stay on
        the Result, as a file's do.
    """
    return {'size': len(data), 'ver': ready.get('ver', ''), 'sha256': hashlib.sha256(data).hexdigest()}


def parse_shown_mode(rows: list[str]) -> Data:
    """Find the input mode the unit shows on screen, in the rows of an osd download.

    The rows are looked at from the bottom, and the first that is wholly the footer of a menu page,
    `v<version>, Mode: <text>`, or the status overlay's `Detected Mode:  <text>`, is taken. A row that only holds
    `Mode:` (a value such as ` . Scaling Mode:`) is neither. The text is kept whole, so a core, a size or a number
    in parentheses stays text and is never read as anything else.

    Args:
        rows: The text rows `parse_osd` gave.

    Returns:
        shown (the text after `Mode:`) and row (the row it came from), or an empty dict when no row is one of the two.
    """
    for row in reversed(rows):
        found = _FOOTER_MODE.fullmatch(row) or _OVERLAY_MODE.fullmatch(row)
        if found:
            return {'shown': found.group(1), 'row': row}
    return {}


def parse_snap_status(lines: list[str]) -> Data:
    """Parse 'snap state 0 row 0 lost 0'.

    Args:
        lines: Reply lines, prefixes kept.

    Returns:
        state, row and lost as numbers; a field that is missing or not a plain
        decimal number is left out rather than read as 0.
    """
    data: Data = {}
    for line in lines:
        match = _SNAP_STATUS.match(line)
        if match:
            data.update(_decimals(state=match.group(1), row=match.group(2), lost=match.group(3)))
    return data


def parse_snap_take(lines: list[str]) -> Data:
    """Parse 'snap: snap 0.png 1920x1080'.

    Args:
        lines: Reply lines, prefixes kept.

    Returns:
        file (which may hold spaces), width and height; a size that is not
        plain decimal numbers is left out, and a line without a size gives nothing.
    """
    data: Data = {}
    for line in lines:
        name, _, size = line[len(_SNAP_TAKEN) :].rpartition(' ')
        width, cross, height = size.partition('x')
        if line.startswith(_SNAP_TAKEN) and name and cross:
            data = {'file': name, **_decimals(width=width, height=height)}
    return data


def parse_timing(data: bytes, layout: firmware.VmeasLayout) -> Data:
    """Decode the input timing in a `vmeas` block.

    Args:
        data: The block's bytes.
        layout: Where the fields are, measured on the block's firmware.

    Returns:
        htotal, hactive, hfront, hsync, hback, vactive, vtotal and pixel_clock_khz as numbers, then hfreq_khz
        (pixel clock over htotal) and vfreq_hz (pixel clock over htotal times vtotal), each None when its divisor
        is 0, as it is on a source with nothing on it. The mode number is not a timing field.
    """

    def field(offset: int, width: int) -> int:
        return int.from_bytes(data[offset : offset + width], 'little')

    timing = {
        name: field(getattr(layout, name), 2)
        for name in ('htotal', 'hactive', 'hfront', 'hsync', 'hback', 'vactive', 'vtotal')
    }
    clock = field(layout.pixel_clock, 4)
    pixels = timing['htotal'] * timing['vtotal']
    return {
        **timing,
        'pixel_clock_khz': clock,
        'hfreq_khz': clock / timing['htotal'] if timing['htotal'] else None,
        'vfreq_hz': clock * 1000 / pixels if pixels else None,
    }


def parse_ver(lines: list[str]) -> Data:
    """Parse 'RT4KPRO, FW Version: 1.86.0' and 'Build tag: b0817c'.

    Args:
        lines: Reply lines, prefixes stripped.

    Returns:
        model, firmware and build, each only when its line arrived.
    """
    data: Data = {}
    for line in lines:
        version, build = _VERSION.match(line), _BUILD.match(line)
        if version:
            data.update(model=version.group(1), firmware=version.group(2))
        if build:
            data['build'] = build.group(1)
    return data


def parse_vmeas_chunk(lines: list[str]) -> Data:
    """Join the rows of a vmeas reply, 'vmeas <5 hex digits> <hex bytes>' each.

    Args:
        lines: Reply lines, prefixes stripped.

    Returns:
        offset (the first row's address) and data (every row's bytes), or an empty dict for anything else: no rows,
        more than MAX_PEEK_ROWS, `vmeas: bad range`, `vmeas: usage`, a garbled row or one whose address does not
        continue the last.
    """
    return _joined(lines, _VMEAS_ROW)


def parse_wake(lines: list[str]) -> Data:
    """Parse the reply to `pwr on`.

    Args:
        lines: Reply lines, prefixes stripped.

    Returns:
        woken: whether the unit said `Power On Requested`, which it does only when it was asleep; an awake unit
        answers `Bad Command: pwr on`.
    """
    return {'woken': WOKEN in lines}


def validate_card_path(path: str) -> None:
    """Accept an absolute path on the RT4K's card, without spaces.

    Args:
        path: The path as typed, e.g. '/profile/DV1/SNES.rt4'.

    Raises:
        ValidationError: If the path is unsafe to put on the wire.
    """
    _check_path(path)
    if not path.startswith('/'):
        raise ValidationError(f'card paths start with "/": {path!r}')
    if ' ' in path:
        raise ValidationError(f'card paths may not contain spaces: {path!r}')


def validate_profile_path(path: str) -> None:
    """Accept a profile path relative to /profile, ending in .rt4.

    Args:
        path: The path as typed, e.g. 'DV1/MENU.rt4'. Spaces are allowed.

    Raises:
        ValidationError: If the path is unsafe to put on the wire.
    """
    _check_path(path)
    if path.startswith('/'):
        raise ValidationError(f'profile paths are relative to /profile: {path!r}')
    if not path.lower().endswith(PROFILE_SUFFIX):
        raise ValidationError(f'profile paths end in {PROFILE_SUFFIX}: {path!r}')


def validate_readable_path(path: str) -> None:
    """Accept a path the RT4K may be asked to read: one that may be written, a card path or a screenshot.

    Args:
        path: The path as typed, e.g. '/profile/DV1/SNES.rt4' or '/screenshots/snap 0.png'.

    Raises:
        ValidationError: If the path is none of them. One without a space is reported by the card-path rule, one with
            a space under the screenshot folder by the screenshot rule, and any other with one by the write rule.
    """
    try:
        validate_write_path(path)
    except ValidationError:
        if ' ' not in path:
            validate_card_path(path)
        elif path.startswith(SCREENSHOT_DIR):
            validate_screenshot_path(path)
        else:
            raise


def validate_remote_key(key: str) -> None:
    """Accept only a documented remote-control button name.

    Args:
        key: The button, e.g. 'menu'.

    Raises:
        ValidationError: If the key is not a documented button.
    """
    if key not in REMOTE_KEYS:
        raise ValidationError(f'unknown remote key: {key!r}')


def validate_save_name(name: str) -> None:
    """Accept a name the unit may save its live settings under: a profile path that can also be written.

    Args:
        name: The name as typed, relative to /profile, e.g. 'DV1/SNES.rt4'.

    Raises:
        ValidationError: If it is not a profile path, starts with "-", or /profile/<name> breaks the rule for a path
            that is written, which `stat` and the kept copy need.
    """
    validate_profile_path(name)
    if name.startswith('-'):
        raise ValidationError(f'a name to save may not start with "-": {name!r}')
    validate_write_path(PROFILE_DIR + name)


def validate_screenshot_path(path: str) -> None:
    """Accept only '/screenshots/<name>.png', a flat visible name that may hold spaces.

    Args:
        path: The path as typed, e.g. '/screenshots/snap 0.png'.

    Raises:
        ValidationError: If the path is unsafe to put on the wire.
    """
    _check_path(path)
    name = path[len(SCREENSHOT_DIR) : -len(SCREENSHOT_SUFFIX)]
    if not path.startswith(SCREENSHOT_DIR) or not path.lower().endswith(SCREENSHOT_SUFFIX):
        raise ValidationError(f'screenshot paths are {SCREENSHOT_DIR}<name>{SCREENSHOT_SUFFIX}: {path!r}')
    if not name or name.startswith('.') or '..' in name or _SEPARATORS.search(name):
        raise ValidationError(f'screenshot names are flat and may not start with ".": {path!r}')


def validate_snap_slot(slot: str) -> None:
    """Accept only the capture slot 1 or 2.

    Args:
        slot: The slot as typed.

    Raises:
        ValidationError: If the slot is anything else.
    """
    if slot not in _SNAP_SLOTS:
        raise ValidationError(f'snap slot must be 1 or 2: {slot!r}')


def validate_token(token: str) -> None:
    """Accept a token `fwup check` may have given: 1 to 16 hex digits.

    Args:
        token: The token.

    Raises:
        ValidationError: If it is anything else.
    """
    if not _TOKEN.fullmatch(token):
        raise ValidationError(f'a fwup token is 1 to 16 hex digits: {token!r}')


def validate_vmeas_source(source: str) -> None:
    """Accept only a measurement source the unit has: 0, 1, 2 or 3.

    Args:
        source: The source as typed.

    Raises:
        ValidationError: If it is anything else.
    """
    if source not in _VMEAS_SOURCES:
        raise ValidationError(f'vmeas source must be 0, 1, 2 or 3: {source!r}')


def validate_write_path(path: str) -> None:
    """Accept an absolute path on the RT4K's card that may be written, with spaces inside its names.

    Args:
        path: The path as typed, e.g. '/profile/My Profiles/SNES.rt4'.

    Raises:
        ValidationError: If the path is the root or relative, or holds what could split the line or name something
            else: "|", a backslash, "..", an empty name, or a space at either end of a name.
    """
    _check_path(path)
    root, *names = path.split('/')
    if root or not all(name and name == name.strip(' ') for name in names) or '|' in path or '\\' in path:
        raise ValidationError(
            f'a path to write starts with "/" and has no "|", backslash, empty name or space at either end of a name: '
            f'{path!r}'
        )


def _as_fat_reads(path: str) -> str:
    """A path without `.` segments and the dots and spaces that end a name, in lower case.

    FAT drivers drop those, so two spellings may name one thing; what the unit does with them was not measured.
    """
    names = (name.rstrip(' .') for name in path.split('/'))
    return ''.join(f'/{name}' for name in names if name).lower()


def check_mv(source: str, target: str, replace: bool) -> None:
    """Check the line that would move a name on the card, without sending it.

    Args:
        source: The name to move.
        target: Its new path.
        replace: Whether the line could be `mv -f`, which is three characters longer.

    Raises:
        ValidationError: If a path or the length of the line is not safe to send, or the target is the source or lies
            below it, compared as `_as_fat_reads` gives them: a folder moved below itself may be lost.
    """
    validate_write_path(source)
    validate_write_path(target)
    if f'{_as_fat_reads(target)}/'.startswith(f'{_as_fat_reads(source)}/'):
        raise ValidationError(f'a name cannot be moved onto itself or below itself: {source!r} to {target!r}')
    BY_NAME['card-mv-force' if replace else 'card-mv'].render(source, target=target)


def check_put(path: str, content: bytes) -> None:
    """Check the line that would put a file on the card, without sending it.

    Args:
        path: Where on the card.
        content: The whole file.

    Raises:
        ValidationError: If the path, the size or the length of the line is not safe to send.
    """
    BY_NAME['card-put'].render(path, size=len(content), digest=hashlib.sha256(content).hexdigest())


@dataclass(frozen=True)
class Command:
    """One row of the allowlist.

    Attributes:
        name: The CLI subcommand.
        wire: What is sent, with '{}' where the argument goes.
        kind: KIND_TEXT, KIND_LISTING, KIND_ACKED (one acknowledged download), KIND_RANGED
            (a file read window by window) or KIND_UPLOAD (a file sent to the card).
        help: One line for --help.
        parse: Turns the reply into a result's data: reply lines for text and
            listing rows, (bytes, ready-line fields) for downloads. Pure.
        arg: The argument's metavar, or None when the command takes none.
        validate: Checks the argument; required when arg is set.
        expect: A reply line must start with this, or the RT4K refused.
        echo: The data key that repeats the argument back, for replies that don't.
        bad_command_ok: True when 'Bad Command: ...' is the expected success reply.
        internal: True for a row only the package itself sends: it has no CLI subcommand.
    """

    name: str
    wire: str
    kind: str
    help: str
    parse: Parser
    arg: Optional[str] = None
    validate: Optional[Callable[[str], None]] = None
    expect: Optional[str] = None
    echo: Optional[str] = None
    bad_command_ok: bool = False
    internal: bool = False

    def render(self, value: Optional[str] = None, **fields: Any) -> str:
        """Build the exact text sent to the RT4K, validating the argument and fields first.

        Args:
            value: The argument, or None for commands that take none.
            **fields: Named parts of the wire text: offset, length and size (ints in
                0..0x4000000), data (2-128 lower-case hex characters), digest (64 of them) and target (a second
                path, held to the row's own path rule).

        Returns:
            The wire text, without the trailing carriage return.

        Raises:
            ValidationError: If the argument or a field is missing, unexpected or unsafe, or the line is over
                MAX_LINE_LENGTH characters.
        """
        if self.arg is None:
            if value is not None:
                raise ValidationError(f'{self.name} takes no argument')
        else:
            if value is None or self.validate is None:
                raise ValidationError(f'{self.name} needs {self.arg}')
            self.validate(value)
        checked = {name: _check_field(name, field, self.validate) for name, field in fields.items()}
        try:
            wire = self.wire.format(value, **checked)
        except KeyError as error:
            raise ValidationError(f'{self.name} needs the field {error}') from None
        if len(wire) > MAX_LINE_LENGTH:
            raise ValidationError(
                f'the line for {self.name} is {len(wire)} characters; the unit takes {MAX_LINE_LENGTH} at most'
            )
        return wire


COMMANDS = (
    Command('ver', 'ver', KIND_TEXT, 'Firmware version and build tag.', parse_ver),
    Command('profile', 'prof get', KIND_TEXT, 'The profile currently loaded.', parse_fields),
    Command('input', 'input', KIND_TEXT, 'The selected input.', parse_input),
    Command('output', 'output', KIND_TEXT, 'The selected output.', parse_fields),
    Command('osd', 'osd -a', KIND_ACKED, 'The on-screen menu, as text.', parse_osd),
    Command(
        'osd2',
        'osd2 -a',
        KIND_ACKED,
        "The unit's second text plane, with its on and osk values (firmware 1.99.26, 1.99.34 and 1.99.37).",
        parse_osd2,
    ),
    Command(
        'ls',
        'ls {}',
        KIND_LISTING,
        'List a folder on the card (earlier firmware stopped at 512 entries).',
        parse_listing,
        'DIR',
        validate_card_path,
    ),
    Command(
        'stat',
        'stat {}',
        KIND_TEXT,
        'Size and time of a file on the card.',
        parse_fields,
        'PATH',
        validate_readable_path,
    ),
    Command(
        'get',
        'get -a -o {offset} -l {length} -- {}',
        KIND_RANGED,
        'Copy a file from the card to stdout.',
        parse_file,
        'PATH',
        validate_readable_path,
    ),
    Command(
        'sget',
        'sget -a',
        KIND_ACKED,
        "Copy the unit's live settings block to stdout (firmware 1.99.26, 1.99.34 and 1.99.37).",
        parse_sget,
    ),
    Command('struct', 'struct', KIND_TEXT, "The layout of the unit's settings block.", parse_fields),
    Command(
        'counters',
        'status',
        KIND_TEXT,
        "The unit's own counters: lost bytes, uptime, loop times (reading restarts the loop_* figures). "
        'The unit, the loaded profile, the input and the output are `status`.',
        parse_counters,
    ),
    Command(
        'remote',
        'remote {}',
        KIND_TEXT,
        'Press one remote button (pwr = sleep).',
        parse_remote,
        'KEY',
        validate_remote_key,
    ),
    Command(
        'load',
        'prof load {}',
        KIND_TEXT,
        'Load a profile, relative to /profile.',
        parse_nothing,
        'PROFILE',
        validate_profile_path,
        expect='prof load ok',
        echo='profile',
    ),
    Command(
        'wake',
        'pwr on',
        KIND_TEXT,
        'Wake the unit from sleep, even when it answers nothing; it then loads its start-up profile.',
        parse_wake,
        bad_command_ok=True,
    ),
    Command(
        'peek',
        'peek 0x{offset:x} {length}',
        KIND_TEXT,
        "Read the unit's settings block.",
        parse_peek,
        internal=True,
    ),
    Command(
        'poke',
        'poke 0x{offset:x} {data}',
        KIND_TEXT,
        "Write the unit's settings block.",
        parse_nothing,
        expect='poke ok',
        internal=True,
    ),
    Command('apply', 'apply full', KIND_TEXT, 'Apply the settings block.', parse_nothing, internal=True),
    Command('snap-status', 'snap', KIND_TEXT, 'The state of a capture.', parse_snap_status, internal=True),
    Command(
        'snap-take',
        'snap {}',
        KIND_TEXT,
        'Start a capture into slot 1 or 2.',
        parse_snap_take,
        'SLOT',
        validate_snap_slot,
        expect=_SNAP_TAKEN,
        internal=True,
    ),
    Command(
        'rm',
        'rm {}',
        KIND_TEXT,
        'Delete a screenshot from the card.',
        parse_nothing,
        'PATH',
        validate_screenshot_path,
        expect='rm ok',
        internal=True,
    ),
    Command(
        'vmeas-info',
        'vmeas -s {}',
        KIND_TEXT,
        "The header of the unit's measurement of an input.",
        parse_fields,
        'SOURCE',
        validate_vmeas_source,
        internal=True,
    ),
    Command(
        'vmeas-chunk',
        'vmeas -s {} {offset} {length}',
        KIND_TEXT,
        "Read part of the unit's measurement of an input.",
        parse_vmeas_chunk,
        'SOURCE',
        validate_vmeas_source,
        internal=True,
    ),
    Command(
        'card-put',
        'put {size} {digest} {}',
        KIND_UPLOAD,
        'Put a file on the card.',
        parse_nothing,
        'PATH',
        validate_write_path,
        internal=True,
    ),
    Command(
        'card-mv',
        'mv {}|{target}',
        KIND_TEXT,
        'Move or rename on the card.',
        parse_nothing,
        'FROM',
        validate_write_path,
        expect='mv ok',
        internal=True,
    ),
    Command(
        'card-mv-force',
        'mv -f {}|{target}',
        KIND_TEXT,
        'Move or rename on the card, over a file that is there.',
        parse_nothing,
        'FROM',
        validate_write_path,
        expect='mv ok',
        internal=True,
    ),
    Command(
        'card-rm',
        'rm {}',
        KIND_TEXT,
        'Delete a file or an empty folder from the card.',
        parse_nothing,
        'PATH',
        validate_write_path,
        expect='rm ok',
        internal=True,
    ),
    Command(
        'card-mkdir',
        'mkdir {}',
        KIND_TEXT,
        'Make a folder on the card.',
        parse_nothing,
        'PATH',
        validate_write_path,
        expect='mkdir ok',
        internal=True,
    ),
    Command(
        'prof-save',
        'prof save {}',
        KIND_TEXT,
        "Save the unit's live settings as a profile.",
        parse_nothing,
        'NAME',
        validate_save_name,
        expect='prof save ok',
        internal=True,
    ),
    Command(
        'fwup-check',
        'fwup check',
        KIND_TEXT,
        'Say which firmware is staged.',
        parse_fwup,
        expect='fwup ok',
        internal=True,
    ),
    Command(
        'fwup-go',
        'fwup go {}',
        KIND_TEXT,
        'Flash the staged firmware.',
        parse_nothing,
        'TOKEN',
        validate_token,
        internal=True,
    ),
)
BY_NAME = {command.name: command for command in COMMANDS}


def wire_words() -> frozenset[str]:
    """Every first word party_line can ever write to the tty.

    Returns:
        The first word of each command's wire text, plus the session's own.
    """
    return frozenset(command.wire.split()[0] for command in COMMANDS) | SESSION_WORDS
