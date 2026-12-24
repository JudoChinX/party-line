"""The programmatic interface: every command returns one Result.

`run` takes the port lock, finds the unit, sends one command, parses the reply and lets everything go again,
so the command line and any other program share one path. `Result.to_json` is exactly what `rt4k --json` prints.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import stat
from dataclasses import dataclass
from dataclasses import field
from typing import Any
from typing import Callable
from typing import Optional

from party_line import commands
from party_line import firmware
from party_line import port
from party_line import session

BUSY = 'busy'
INVALID_ARGUMENT = 'invalid_argument'
IO = 'io'
LOCK_WAIT_S = 90.0
NO_REPLY = 'no_reply'
NOT_FOUND = 'not_found'
PROTOCOL = 'protocol'
REFUSED = 'refused'
SCHEMA = 1
UNSUPPORTED = 'unsupported'
VERIFY = 'verify_failed'

Action = Callable[[session.Session], 'Result']

# What each failure is called; a subclass comes before its parent.
_CODES = (
    (commands.ValidationError, INVALID_ARGUMENT),
    (port.NotFoundError, NOT_FOUND),
    (session.NoReplyError, NO_REPLY),
    (session.MissingError, REFUSED),
    (session.RefusedError, REFUSED),
    (session.UnsupportedError, UNSUPPORTED),
    (session.SessionError, PROTOCOL),
    (port.PortError, IO),
    (OSError, IO),
)
_FAILURES = (commands.ValidationError, port.PortError, session.SessionError, OSError)
# The rows of the table that run only on the firmware they were measured on.
_GATED = frozenset(['osd2', 'sget'])
_STATUS = ('ver', 'profile', 'input', 'output')
# The commands whose parser gives nothing for a reply it cannot use, and what such a reply did not give.
_UNUSABLE = {'counters': 'loss counters', 'osd2': 'on, osk and rows'}


@dataclass
class Result:
    """What one command did.

    Attributes:
        command: The command's name, as the command line spells it.
        ok: True only if the command did what it says.
        data: The reply parsed into fields; its keys and types are fixed per command.
        raw: The unit's reply lines, prefixes stripped; for a download, the ready line.
        error: None, or {'code': ..., 'message': ...}.
        warning: Something the caller should know that did not fail the command, such as a port that is
            not under its udev name. Not part of the JSON.
        content: The bytes of a download. Not part of `data`; the JSON has them as `data.content_base64`.
        schema: The version of this shape.
        inline: Whether the JSON carries `content`, as `data.content_base64`, made only when the JSON is. True for a
            whole download, until the caller has saved the bytes elsewhere and cleared it.
    """

    command: str
    ok: bool
    data: dict[str, Any] = field(default_factory=dict)
    raw: list[str] = field(default_factory=list)
    error: Optional[dict[str, str]] = None
    warning: Optional[str] = None
    content: bytes = b''
    schema: int = SCHEMA
    inline: bool = False

    def to_json(self) -> str:
        """The text `rt4k --json` prints.

        Returns:
            One JSON object on one line, with the fields schema, command, ok, data, raw and error. A download's
            `data` ends with `content_base64`, built here and nowhere else.
        """
        data = (
            {**self.data, 'content_base64': base64.b64encode(self.content).decode('ascii')}
            if self.inline
            else self.data
        )
        return json.dumps({
            'schema': self.schema,
            'command': self.command,
            'ok': self.ok,
            'data': data,
            'raw': self.raw,
            'error': self.error,
        })


def _answer(
    link: session.Session, command: commands.Command, value: Optional[str], offset: int, length: Optional[int]
) -> Result:
    """Send one command and turn what comes back into its Result."""
    if command.name in _GATED:
        check_measured(link, command.name)
    if command.kind in (commands.KIND_ACKED, commands.KIND_RANGED):
        if command.kind == commands.KIND_ACKED:
            reply = link.download(command, sized=command.name == 'sget')
        else:
            reply = link.fetch(command, str(value), offset, length)
        data = command.parse(reply.content, reply.ready)
    elif command.name == 'counters':
        # At 2,000,000 baud this reply was seen to lose bytes.
        with link.transfer():
            reply = link.send(command)
        data = command.parse(reply.lines)
    else:
        reply = link.send(command, value)
        data = command.parse(reply.lines)
    if command.name in _UNUSABLE and not data:
        raise session.SessionError(
            f'the unit gave no usable {_UNUSABLE[command.name]} for {command.name}: {reply.lines!r}'
        )
    if command.echo is not None:
        data[command.echo] = value
    if command.name == 'struct':
        data['known_layout'] = any(firmware.layout_for(link.firmware, line) is not None for line in reply.lines)
    return Result(command.name, True, data, reply.lines, content=reply.content, inline=command.name in ('get', 'sget'))


def _busy(name: str) -> Result:
    """The Result for a port another tool holds."""
    holder = port.lock_holder()
    who = f'process {holder}' if holder is not None else 'another tool, which has not yet said who it is'
    message = f'the RT4K is in use by {who}'
    return Result(name, False, error={'code': BUSY, 'message': message})


def _check(command: commands.Command, value: Optional[str], offset: int, length: Optional[int]) -> None:
    """Refuse an argument or range that is not safe to send, before anything is opened.

    Raises:
        commands.ValidationError: If it is not.
    """
    if command.kind != commands.KIND_RANGED:
        command.render(value)
        return
    command.render(value, offset=offset, length=session.WINDOW if length is None else length)
    if length is not None and offset + length > commands.MAX_FIELD_NUMBER:
        raise commands.ValidationError(f'the range ends past {commands.MAX_FIELD_NUMBER}: {offset} + {length}')


def _claim(name: str, wait_s: float) -> Optional[Result]:
    """Take the port lock; None once it is taken, else the failed Result: `busy` if another tool holds it."""
    try:
        taken = port.take_lock(wait_s)
    except port.PortError as error:
        return failure(name, error)
    return None if taken else _busy(name)


def _converse(name: str, action: Action) -> Result:
    """Find the unit, run the action on it and close the port, whatever happens.

    Anything the unit, the port or the arguments can cause becomes a failed Result; anything else, Ctrl-C
    included, passes through once the port is closed.
    """
    link: Optional[session.Session] = None
    said: list[str] = []
    try:
        link, warning = session.connect()
        said = [warning] if warning else []
        result = action(link)
    except _FAILURES as error:
        result = failure(name, error)
        if link is None:
            said = _port_warning()
    finally:
        if link is not None:
            said.extend(link.notes)
            try:
                link.close()
            except OSError as error:
                said.append(f'the port did not close cleanly: {error}')
    result.warning = '; '.join(said) or None
    return result


def _discard(path: str) -> None:
    """Delete a file this process made; one that is already gone is no matter."""
    try:
        os.remove(path)
    except OSError:
        pass


def _fsync_folder(path: str) -> None:
    """Make the rename of a file in this folder durable where the platform lets a folder be synced; else do nothing."""
    try:
        descriptor = os.open(os.path.dirname(path) or '.', os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    except OSError:
        pass


def _measure(link: session.Session, source: str) -> tuple[str, dict[str, str], bytes]:
    """Read the unit's measurement of one input: the header at the run speed, then the block in one stay at 1 Mbaud.

    Returns:
        The header line, its fields as the unit wrote them, and the block's bytes.

    Raises:
        session.SessionError: If the header does not give a plain size from 1 to MAX_VMEAS_BYTES for the source
            asked, or a reply to a request does not start at its offset and hold exactly its length. No block is
            requested after a header that cannot be used.
        session.RefusedError: If the unit refuses either request.
        session.NoReplyError: If the unit says nothing to either.
    """
    lines = link.send(commands.BY_NAME['vmeas-info'], source).lines
    header = next((text for text in lines if text.startswith('vmeas size=')), '')
    fields = commands.parse_fields([header])
    size = fields.get('size', '')
    usable = size.isascii() and size.isdecimal() and len(size) <= commands.MAX_NUMBER_DIGITS
    if not usable or not 0 < int(size) <= commands.MAX_VMEAS_BYTES or fields.get('src') != source:
        raise session.SessionError(f'the unit gave no usable header for input {source}: {lines!r}')
    ranges = [
        (start, min(commands.MAX_VMEAS_CHUNK, int(size) - start))
        for start in range(0, int(size), commands.MAX_VMEAS_CHUNK)
    ]
    block = b''
    for (start, length), reply in zip(ranges, link.send_ranges(commands.BY_NAME['vmeas-chunk'], source, ranges)):
        part = commands.parse_vmeas_chunk(reply.lines)
        if part.get('offset') != start or len(part['data']) != length:
            raise session.SessionError(
                f'the unit did not give the {length} bytes asked for from {start} of input {source}: {reply.lines!r}'
            )
        block += part['data']
    return header, fields, block


def _part(path: str) -> str:
    """The name a download is written under before it is renamed to path: beside it, and this process's own."""
    return f'{path}.{os.getpid()}.part'


def _port_warning() -> list[str]:
    """What is worth saying about the port after a connection failed, which has no session to carry it."""
    warning = port.find_tty()[1]
    return [warning] if warning else []


def _said(error: Exception) -> list[str]:
    """The lines the unit said that led to a failure: its refusal, or its report that a file is missing."""
    if isinstance(error, session.MissingError):
        return list(error.lines) or [str(error)]
    return list(error.lines) if isinstance(error, session.RefusedError) else []


def _wake(name: str, wait_s: float) -> Result:
    """Take the port lock and send `pwr on`, with the unit found first or, if it is asleep, not; release the lock."""
    refused = _claim(name, wait_s)
    if refused is not None:
        return refused
    said: list[str] = []
    try:
        reply = session.wake(said)
        result = Result(name, True, commands.BY_NAME[name].parse(reply.lines), reply.lines)
    except _FAILURES as error:
        result = failure(name, error)
    finally:
        port.drop_lock()
    result.warning = '; '.join(said) or None
    return result


def failure(name: str, error: Exception) -> Result:
    """The Result for a failure: its code, its message, and what the unit said, if it said anything.

    Args:
        name: The command's name.
        error: What went wrong: a validation, port, session or OS error.

    Returns:
        A failed Result carrying the code the error maps to.
    """
    code = next(code for kind, code in _CODES if isinstance(error, kind))
    raw = _said(error)
    data = commands.parse_fields(raw) if code == REFUSED else {}
    return Result(name, False, data, raw, {'code': code, 'message': str(error)})


def check_measured(link: session.Session, name: str) -> None:
    """Refuse a command that was measured only on certain firmware, when the unit's is not one of them.

    Args:
        link: The open session, which has asked the unit its firmware.
        name: The command, for the message.

    Raises:
        session.UnsupportedError: If the unit's firmware is not one of `firmware.MEASURED_READS`; it is
            `unsupported` for the caller, and nothing has been sent past the connect probe.
    """
    if not firmware.supports_measured_reads(link.firmware):
        raise session.UnsupportedError(
            f'{name} was measured only on firmware {", ".join(firmware.MEASURED_READS)}, not {link.firmware!r}'
        )


def check_output(path: str) -> None:
    """Refuse an output file that could not be written, before the unit is asked for anything.

    Args:
        path: Where the download is to end up.

    Raises:
        commands.ValidationError: If the path is empty or a folder, its folder is not there or cannot be
            written to, it exists and is not a regular file (a device, a FIFO or a symlink is never replaced),
            or the name the download would be written under first is already taken.
    """
    folder = os.path.dirname(path) or '.'
    if not path or os.path.isdir(path):
        raise commands.ValidationError(f'not a file to write: {path!r}')
    if os.path.lexists(path) and not stat.S_ISREG(os.lstat(path).st_mode):
        raise commands.ValidationError(f'not a regular file, so it will not be replaced: {path}')
    if not os.path.isdir(folder) or not os.access(folder, os.W_OK):
        raise commands.ValidationError(f'the folder is not there or cannot be written to: {folder}')
    if os.path.lexists(_part(path)):
        raise commands.ValidationError(f'{_part(path)} is in the way; move it first')


def mode(wait_s: float = LOCK_WAIT_S) -> Result:
    """Read the input mode the unit measures, and the mode text it happens to show on screen.

    Only on firmware the read was measured on (`firmware.MEASURED_READS`); any other is `unsupported`, and nothing is
    sent after the connect probe. The number is a byte of the unit's measurement of the input in use, read as
    `vmeas` reads it, so the menu need not be open; no key is sent and the menu is never opened. The screen is read
    after it, as `osd` reads it, for the text a menu page or the first page of the status overlay shows, which is
    `None` when neither is up.

    Args:
        wait_s: How long to wait for another tool to finish with the port.

    Returns:
        A Result whose data has `number` (the mode number, or None where the layout of the measurement is not
        known), `slot` and `name` (the Input Crop trim slot and the name, only for the numbers in
        `firmware.MODE_NAMES`, else None) and `shown` (the text the screen shows, or None). When the number and the
        text disagree both are given as read, and the Result is ok. Its raw is the measurement's header line, the
        screen's ready line and the row the text came from. A screen that cannot be read, or whose ready line gives no
        usable layout of rows (a closed menu still has its rows), fails the whole command as `protocol`.
    """

    def act(link: session.Session) -> Result:
        check_measured(link, 'mode')
        header, fields, block = _measure(link, '0')
        layout = firmware.vmeas_layout_for(link.firmware, len(block), fields.get('ver', ''))
        number = None if layout is None else block[layout.mode]
        slot = None if number is None else firmware.mode_slot(number)
        reply = link.download(commands.BY_NAME['osd'])
        rows = commands.parse_osd(reply.content, reply.ready)['rows']
        if not rows:
            raise session.SessionError(f"the unit's screen could not be laid out in rows: {reply.lines!r}")
        shown = commands.parse_shown_mode(rows)
        data = {
            'number': number,
            'slot': slot,
            'name': None if number is None else firmware.MODE_NAMES.get(number),
            'shown': shown.get('shown'),
        }
        return Result('mode', True, data, [header, *reply.lines, *([shown['row']] if shown else [])])

    return with_session('mode', wait_s, act)


def run(
    name: str,
    value: Optional[str] = None,
    wait_s: float = LOCK_WAIT_S,
    offset: int = 0,
    length: Optional[int] = None,
) -> Result:
    """Run one command and say what it did.

    Args:
        name: A command's name from the allowlist, other than the internal ones.
        value: The command's argument, if it takes one.
        wait_s: How long to wait for another tool to finish with the port.
        offset: Where a file read starts; only `get` uses it.
        length: How many bytes a file read returns at most, None for the whole file; only `get` uses it.

    Returns:
        The Result: its `error` has the code of whatever went wrong. An argument that is not safe to send is
        `invalid_argument` before the lock or the port is touched.

    Raises:
        KeyError: If the name is not a command one may run; a mistake in the program, never the unit's doing.
    """
    command = commands.BY_NAME[name]
    if command.internal:
        raise KeyError(name)
    try:
        _check(command, value, offset, length)
    except commands.ValidationError as error:
        return failure(name, error)
    return (
        _wake(name, wait_s)
        if name == 'wake'
        else with_session(name, wait_s, lambda link: _answer(link, command, value, offset, length))
    )


def save(path: str, content: bytes) -> None:
    """Write a file so that a failure leaves the old one as it was and no partial one behind.

    The bytes go to `<path>.<pid>.part` in the same folder, which must not exist, and that is flushed to the disk
    and then renamed over the path once it is whole; the folder is then synced too where the platform allows,
    so that a power cut cannot leave neither the old file nor the new.

    Args:
        path: Where the file is to end up.
        content: Its bytes.

    Raises:
        OSError: If the file cannot be written or renamed, or the temporary name is taken.
    """
    part = _part(path)
    descriptor = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    try:
        with os.fdopen(descriptor, 'wb') as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(part, path)
        _fsync_folder(path)
    except BaseException:
        _discard(part)
        raise


def status(wait_s: float = LOCK_WAIT_S) -> Result:
    """Ask the unit what it is and what it is doing, in one conversation.

    Args:
        wait_s: How long to wait for another tool to finish with the port.

    Returns:
        A Result whose data holds the data of `ver`, `profile`, `input` and `output` under those names, and
        whose raw is their reply lines in that order.
    """

    def act(link: session.Session) -> Result:
        asked = {name: _answer(link, commands.BY_NAME[name], None, 0, None) for name in _STATUS}
        return Result(
            'status',
            True,
            {name: said.data for name, said in asked.items()},
            [line for said in asked.values() for line in said.raw],
        )

    return with_session('status', wait_s, act)


def with_session(name: str, wait_s: float, action: Action) -> Result:
    """Take the port lock, find the unit and run the action on it, releasing both however it ends.

    Args:
        name: The command's name, for the Result of a lock that is not given up.
        wait_s: How long to wait for another tool to finish with the port.
        action: Does the work on the open session.

    Returns:
        The action's Result, or a failed one: `busy` for a port that stays in use, and for whatever the unit, the
        port or the action's own arguments cause, the code of that failure. Ctrl-C and other interrupts pass
        through, with the lock released and the port closed.
    """
    refused = _claim(name, wait_s)
    if refused is not None:
        return refused
    try:
        return _converse(name, action)
    finally:
        port.drop_lock()


def vmeas(source: str = '0', wait_s: float = LOCK_WAIT_S) -> Result:
    """Read the unit's own measurement of one of its inputs, with its timing decoded where the layout is known.

    Only on firmware the read was measured on (`firmware.MEASURED_READS`); any other is `unsupported`, and nothing is
    sent after the connect probe. The header is read at the run speed and the block in one stay at 1,000,000 baud,
    in requests of at most 256 bytes.

    Args:
        source: The input: 0 (the one in use), 1, 2 or 3.
        wait_s: How long to wait for another tool to finish with the port.

    Returns:
        A Result whose data has `size` (a number), `src`, `live`, `ver` and `addr` (the header's, as text),
        `sha256`, `raw_base64` and `timing`: the decoded timing where `firmware.VMEAS_LAYOUTS` has a row for this
        firmware, block size and layout version, else None. Its raw is the header line. A source that is not 0 to 3
        is `invalid_argument` before the lock is taken.
    """
    try:
        commands.validate_vmeas_source(source)
    except commands.ValidationError as error:
        return failure('vmeas', error)

    def act(link: session.Session) -> Result:
        check_measured(link, 'vmeas')
        header, fields, block = _measure(link, source)
        layout = firmware.vmeas_layout_for(link.firmware, len(block), fields.get('ver', ''))
        data = {
            'size': len(block),
            **{key: fields.get(key, '') for key in ('src', 'live', 'ver', 'addr')},
            'sha256': hashlib.sha256(block).hexdigest(),
            'raw_base64': base64.b64encode(block).decode('ascii'),
            'timing': None if layout is None else commands.parse_timing(block, layout),
        }
        return Result('vmeas', True, data, [header])

    return with_session('vmeas', wait_s, act)
