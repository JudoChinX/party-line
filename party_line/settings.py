"""Named settings of the unit: list them, read them and write them in the live settings block.

Writing pokes the unit's memory, so the settings are only touched on a firmware whose block layout has been
measured: before anything is read or written the unit's `struct` reply must equal a known layout's, exactly.
Every name and value is resolved and encoded before the port is opened.

Auto Load DV1 is read, never written, by `dv1()`: one word of the same block, on the one firmware it was measured on.
"""

from __future__ import annotations

import re
from typing import Optional

from party_line import api
from party_line import catalog
from party_line import commands
from party_line import firmware
from party_line import port
from party_line import session

APPLY_REPLY_S = 2.0
DV1 = 'dv1'
LIST = 'set list'
READ = 'set get'
WRITE = 'set'

_ACKNOWLEDGED = re.compile(r'poke ok ([0-9]{1,9})(?=\s) @ ([0-9]{1,9})(?=\s|$)')
_NOT_A_VALUE = 'unreadable'
# Auto Load DV1 is a 32-bit little-endian word of the live block, 1 for On and 0 for Off, measured on firmware 1.99.26.
# It is a row of its own, not of `catalog.SETTINGS`, so that no name reaches it and `set` cannot write it.
_DV1_ROW = catalog.Setting('advanced.hdmi_receiver.mister_dv1.auto_load', 0x1EAC, 'i32')
_DV1_STATES = {b'\x01\x00\x00\x00': 'On', b'\x00\x00\x00\x00': 'Off'}


class _Unacknowledged(session.SessionError):
    """The unit's reply to a poke says it wrote other bytes than were sent."""


def _apply(link: session.Session) -> Optional[session.RefusedError]:
    """Tell the unit to apply its block.

    Firmware 1.99.26 answers `apply full ok`, but older firmware printed other lines, so the reply is not checked
    and silence is not a failure: the read-back is the check. Its first line is waited for as long as a capture command's, so that a
    late line cannot land in the next `peek`.

    Returns:
        None, or the unit's refusal.
    """
    try:
        link.send(commands.BY_NAME['apply'], first=APPLY_REPLY_S)
    except session.NoReplyError:
        pass
    except session.RefusedError as error:
        return error
    return None


def _checked(rows: list[catalog.Setting], layout: firmware.Layout) -> None:
    """Refuse a setting that does not lie wholly below the first offset a poke may not reach.

    The catalog's own test makes this unreachable for every known layout; it is checked again here because a
    poke past the limit is the one thing that must never be sent.

    Raises:
        commands.ValidationError: If a setting reaches past the layout's poke limit.
    """
    for row in rows:
        if row.offset + catalog.width(row) > layout.poke_limit:
            raise commands.ValidationError(f'{row.name} is past the poke limit {layout.poke_limit}')


def _declined(error: Exception) -> bool:
    """Whether the unit explicitly refused a poke with a `Bad Command` line, so that nothing was written."""
    return isinstance(error, session.RefusedError) and any(line.startswith('Bad Command') for line in error.lines)


def _encoded(pairs: list[tuple[str, str]]) -> tuple[list[catalog.Setting], list[bytes]]:
    """The settings and the bytes to store in each, resolved and encoded before anything is sent.

    Raises:
        commands.ValidationError: If there are none, a name fits no setting or more than one, a setting is named
            twice, or a value does not fit its setting.
    """
    rows: list[catalog.Setting] = []
    stored: list[bytes] = []
    for name, value in pairs:
        row = catalog.lookup(name)
        if row in rows:
            raise commands.ValidationError(f'{row.name} is named twice')
        rows.append(row)
        stored.append(catalog.encode(row, value))
    if not rows:
        raise commands.ValidationError('no setting is named')
    return rows, stored


def _layout(link: session.Session) -> Optional[firmware.Layout]:
    """The known layout the unit's `struct` reply and firmware equal, or None."""
    reply = link.send(commands.BY_NAME['struct'])
    return next((found for found in (firmware.layout_for(link.firmware, line) for line in reply.lines) if found), None)


def _lines(rows: list[catalog.Setting], values: list[Optional[str]]) -> list[str]:
    """The `name = value` lines for the settings; a value that could not be read is said to be unreadable."""
    return [f'{row.name} = {_NOT_A_VALUE if value is None else value}' for row, value in zip(rows, values)]


def _peek(link: session.Session, row: catalog.Setting) -> Optional[bytes]:
    """The stored bytes of a setting, or None if the unit's reply is not exactly those bytes at that offset."""
    reply = link.send(commands.BY_NAME['peek'], offset=row.offset, length=catalog.width(row))
    found = commands.parse_peek(reply.lines)
    ok = bool(found) and found['offset'] == row.offset and len(found['data']) == catalog.width(row)
    return found['data'] if ok else None


def _poke(link: session.Session, row: catalog.Setting, data: bytes) -> tuple[bool, Optional[Exception]]:
    """Poke one setting.

    Returns:
        Whether the setting may be in the block now, and what is wrong with the poke, if anything is. Only an
        explicit `Bad Command` shows that nothing was written: silence, an unexpected reply or a port that fails
        part way leave it uncertain.
    """
    try:
        reply = link.send(commands.BY_NAME['poke'], offset=row.offset, data=data.hex())
    except (session.SessionError, port.PortError, OSError) as error:
        return not _declined(error), error
    # Firmware 1.99.8 and 1.99.26 answered `poke ok <count> @ <offset>`; a bare `poke ok` or any other ending is
    # still accepted and only that form is checked against what was sent.
    said = next((found for found in map(_ACKNOWLEDGED.match, reply.lines) if found), None)
    wrong = said is not None and (int(said.group(1)), int(said.group(2))) != (len(data), row.offset)
    return False, _Unacknowledged(
        f'the unit acknowledged the poke of {row.name} as {said.group(0)!r}'
    ) if wrong else None


def _poked(
    link: session.Session, rows: list[catalog.Setting], stored: list[bytes]
) -> tuple[int, bool, Optional[Exception]]:
    """Poke each setting in turn, stopping at the first the unit does not take.

    Returns:
        How many settings may be in the block, whether the last of them is only possibly there, and what stopped
        the rest, if anything.
    """
    for done, (row, data) in enumerate(zip(rows, stored)):
        uncertain, error = _poke(link, row, data)
        if error is not None:
            return done + (uncertain or isinstance(error, _Unacknowledged)), uncertain, error
    return len(rows), False, None


def _refused(name: str, error: commands.ValidationError) -> api.Result:
    """The Result for a name or value that is not safe to send; nothing was opened."""
    return api.Result(name, False, error={'code': api.INVALID_ARGUMENT, 'message': str(error)})


def _resolve(names: list[str]) -> list[catalog.Setting]:
    """The settings the names stand for, each once, in the order first named.

    Raises:
        commands.ValidationError: If there are none or a name fits no setting or more than one.
    """
    rows: list[catalog.Setting] = []
    for name in names:
        row = catalog.lookup(name)
        if row not in rows:
            rows.append(row)
    if not rows:
        raise commands.ValidationError('no setting is named')
    return rows


def _shown(rows: list[catalog.Setting], values: list[Optional[str]]) -> dict[str, Optional[str]]:
    """The settings' names to the values they were found to have."""
    return {row.name: value for row, value in zip(rows, values)}


def _stranded(link: session.Session, rows: list[catalog.Setting], uncertain: bool, error: Exception) -> api.Result:
    """The Result for a write that stopped after some pokes: the failure, and what those pokes left in the block.

    Nothing is applied, but the pokes are in the block and the next `apply` would apply them, so the settings are
    read back and named, even when the read-back fails too. The last one is only said to have maybe been written
    if the unit did not say whether it took it.

    Args:
        link: The open session.
        rows: The settings that may be in the block.
        uncertain: Whether the last of them is only possibly there.
        error: What stopped the write.

    Raises:
        Exception: The failure itself, when no setting may have been poked before it.
    """
    if not rows:
        raise error
    values: list[Optional[str]] = []
    for row in rows:
        try:
            stored = _peek(link, row)
        except (session.SessionError, port.PortError, OSError):
            stored = None
        values.append(None if stored is None else catalog.decode(row, stored))
    result = api.failure(WRITE, error)
    code = api.VERIFY if isinstance(error, _Unacknowledged) else (result.error or {})['code']
    sure = rows[:-1] if uncertain else rows
    said = f'{error}'
    if sure:
        said += f'; written but not applied: {", ".join(row.name for row in sure)}'
    if uncertain:
        said += f'; may have been written, and not applied: {rows[-1].name}'
    result.data = {'settings': _shown(rows, values)}
    result.raw = [*result.raw, *_lines(rows, values)]
    result.error = {'code': code, 'message': said}
    return result


def _unsupported(name: str, link: session.Session) -> api.Result:
    """The Result for a unit whose settings block is not laid out as any measured firmware's."""
    return api.Result(
        name,
        False,
        error={'code': api.UNSUPPORTED, 'message': f'unsupported firmware layout: firmware {link.firmware!r}'},
    )


def _read_back(
    link: session.Session, rows: list[catalog.Setting]
) -> tuple[list[Optional[bytes]], list[tuple[str, Exception]]]:
    """Peek every setting after the apply: what each holds, and which could not be read and why."""
    found: list[Optional[bytes]] = []
    failed: list[tuple[str, Exception]] = []
    for row in rows:
        try:
            found.append(_peek(link, row))
        except (session.SessionError, port.PortError, OSError) as error:
            found.append(None)
            failed.append((row.name, error))
    return found, failed


def _verified(link: session.Session, rows: list[catalog.Setting], stored: list[bytes]) -> api.Result:
    """Read every setting back after the apply; the Result is a failure if any is not what was written.

    A setting that cannot be read back fails the Result with the code of what went wrong, and the message says
    the block was applied.
    """
    found, failed = _read_back(link, rows)
    values = [None if data is None else catalog.decode(row, data) for row, data in zip(rows, found)]
    wrong = [row.name for row, data, wanted in zip(rows, found, stored) if data != wanted]
    lines = _lines(rows, values)
    error = {'code': api.VERIFY, 'message': f'the unit did not keep: {", ".join(wrong)}'} if wrong else None
    if failed:
        said = api.failure(WRITE, failed[0][1])
        names = ', '.join(name for name, _ in failed)
        unread = {name for name, _ in failed}
        changed = [name for name in wrong if name not in unread]
        message = f'applied; could not read back: {failed[0][1]}; not read: {names}'
        error = {
            'code': (said.error or {})['code'],
            'message': message + (f'; did not keep: {", ".join(changed)}' if changed else ''),
        }
        lines = [*said.raw, *lines]
    return api.Result(WRITE, error is None, {'settings': _shown(rows, values)}, lines, error)


def _written(link: session.Session, rows: list[catalog.Setting], stored: list[bytes]) -> api.Result:
    """Poke every setting, apply them and verify them; or say what was left in the block, unapplied."""
    done, uncertain, failed = _poked(link, rows, stored)
    if failed is None:
        failed, done = _apply(link), len(rows)
    return _stranded(link, rows[:done], uncertain, failed) if failed is not None else _verified(link, rows, stored)


def listing() -> api.Result:
    """Describe every setting the package knows; the unit is not touched.

    Returns:
        A Result whose `data` is {'settings': {name: {'values': [label, ...] or None for a number, 'minimum',
        'maximum' and 'step' as numbers or None for a choice, 'unit': str, 'desc': str, 'writable': bool}}}; `raw` has one
        line for each setting. A number whose range the menu is not known to limit is read-only: `writable` is
        false, and its minimum, maximum and step are null unless its description states them.
    """
    data = {}
    raw = []
    for row in catalog.SETTINGS:
        labels = catalog.choices(row)
        bounds = catalog.limits(row)
        low, high, step = bounds if bounds is not None else (None, None, None)
        data[row.name] = {
            'values': labels,
            'minimum': low,
            'maximum': high,
            'step': step,
            'unit': row.unit,
            'desc': row.desc,
            'writable': catalog.writable(row),
        }
        unit = f' {row.unit}' if row.unit else ''
        known = [
            f'{word} {number:g}{unit}'
            for word, number in (('minimum', low), ('maximum', high), ('step', step))
            if number is not None
        ]
        what = (
            ' | '.join(labels)
            if labels is not None
            else (
                f'{low:g} to {high:g}, step {step:g}{unit}'
                if catalog.writable(row)
                else ', '.join(['range not known', *known])
            )
        )
        only = '' if catalog.writable(row) else '  (read-only)'
        raw.append(f'{row.name}  [{what}]  {row.desc}{only}')
    return api.Result(LIST, True, {'settings': data}, raw)


def dv1(wait_s: float = api.LOCK_WAIT_S) -> api.Result:
    """Read the unit's Auto Load DV1 setting, On or Off, from the live settings block.

    Only on firmware the read was measured on (`firmware.MEASURED_READS`) and a settings layout that is known: the
    firmware is checked before anything but the connect probe is sent, then `struct`, then one `peek` of the four
    bytes at offset 0x1eac. Nothing is written, and the menu is not driven.

    Args:
        wait_s: How long to wait for another tool to finish with the port.

    Returns:
        A Result whose `data` is {'enabled': bool, 'state': 'On' or 'Off'} and whose `raw` is the line `Auto Load
        DV1: On` or `Auto Load DV1: Off`, which the package makes. A firmware or layout that is not known is
        `unsupported`; a `peek` that is not those four bytes at that offset, or a word that is neither 0 nor 1, is
        `protocol`.
    """

    def act(link: session.Session) -> api.Result:
        api.check_measured(link, DV1)
        layout = _layout(link)
        if layout is None:
            return _unsupported(DV1, link)
        _checked([_DV1_ROW], layout)
        stored = _peek(link, _DV1_ROW)
        state = _DV1_STATES.get(stored) if stored is not None else None
        if state is None:
            raise session.SessionError(f'the unit did not give a stored 0 or 1 for Auto Load DV1: {stored!r}')
        return api.Result(DV1, True, {'enabled': state == 'On', 'state': state}, [f'Auto Load DV1: {state}'])

    return api.with_session(DV1, wait_s, act)


def read(names: list[str], wait_s: float = api.LOCK_WAIT_S) -> api.Result:
    """Read the live value of settings.

    Args:
        names: Setting names, in full or by the end of the name; each is read once.
        wait_s: How long to wait for another tool to finish with the port.

    Returns:
        A Result whose `data` is {'settings': {name: value}}, `raw` the lines `name = value`. A name or a
        layout that is not known is `invalid_argument` or `unsupported` and nothing but `ver` and `struct` is
        sent; a reply that is not the setting's bytes is `protocol`, naming the setting.
    """
    try:
        rows = _resolve(names)
    except commands.ValidationError as error:
        return _refused(READ, error)

    def act(link: session.Session) -> api.Result:
        layout = _layout(link)
        if layout is None:
            return _unsupported(READ, link)
        _checked(rows, layout)
        values = []
        for row in rows:
            stored = _peek(link, row)
            if stored is None:
                raise session.SessionError(f'the unit did not give the bytes of {row.name}')
            values.append(catalog.decode(row, stored))
        return api.Result(
            READ, True, {'settings': _shown(rows, values)}, [f'{r.name} = {v}' for r, v in zip(rows, values)]
        )

    return api.with_session(READ, wait_s, act)


def read_all(wait_s: float = api.LOCK_WAIT_S) -> api.Result:
    """Read the live value of every setting the package knows, in the catalog's order.

    It is one conversation, `struct` and then a `peek` for each setting, with the port held throughout; it is not a
    snapshot.

    Args:
        wait_s: How long to wait for another tool to finish with the port.

    Returns:
        The Result of `read` with every name of `catalog.SETTINGS`; a failure holds no settings.
    """
    return read([row.name for row in catalog.SETTINGS], wait_s)


def write(pairs: list[tuple[str, str]], wait_s: float = api.LOCK_WAIT_S) -> api.Result:
    """Set live settings and read each back.

    Every name and value is resolved and encoded first; if any does not fit, nothing is sent. Then, in one
    conversation: `struct` (the layout must be a known one), a `poke` for each pair, one `apply`, and a `peek`
    for each pair, whose bytes must be the ones written.

    Args:
        pairs: (name, value) for each setting; a name may be given in full or by the end of the name, and may
            appear once. A value is a label, in any case, or a number in the menu's units.
        wait_s: How long to wait for another tool to finish with the port.

    Returns:
        A Result whose `data` is {'settings': {name: value}} as read back, `raw` the lines `name = value`. A
        value that is not what was written is `verify_failed`, naming the settings; a setting that reads back
        as something other than a stored value has the value None in `data`. A `poke` the unit does not take
        ends the command with that failure's code and nothing is applied; if earlier pokes were made, the message
        and `data` name those settings with the values they read back as: they are in the block, unapplied. An
        `apply` the unit refuses ends the same way. A setting that cannot be read back once the block is applied
        fails the command with the code of what went wrong and a message that starts "applied; could not read
        back".
    """
    try:
        rows, stored = _encoded(pairs)
    except commands.ValidationError as error:
        return _refused(WRITE, error)

    def act(link: session.Session) -> api.Result:
        layout = _layout(link)
        if layout is None:
            return _unsupported(WRITE, link)
        _checked(rows, layout)
        return _written(link, rows, stored)

    return api.with_session(WRITE, wait_s, act)
