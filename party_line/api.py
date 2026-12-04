"""The programmatic interface: every command returns one Result.

`run` takes the port lock, finds the unit, sends one command, parses the reply and lets everything go again,
so the command line and any other program share one path. `Result.to_json` is exactly what `rt4k --json` prints.
"""

from __future__ import annotations

import json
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
LOCK_WAIT_S = 90.0
SCHEMA = 1

Action = Callable[[session.Session], 'Result']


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
        content: The bytes of a download. Not part of the JSON, which has them in `data` as base64.
        schema: The version of this shape.
    """

    command: str
    ok: bool
    data: dict[str, Any] = field(default_factory=dict)
    raw: list[str] = field(default_factory=list)
    error: Optional[dict[str, str]] = None
    warning: Optional[str] = None
    content: bytes = b''
    schema: int = SCHEMA

    def to_json(self) -> str:
        """The text `rt4k --json` prints.

        Returns:
            One JSON object on one line, with the fields schema, command, ok, data, raw and error.
        """
        return json.dumps({
            'schema': self.schema,
            'command': self.command,
            'ok': self.ok,
            'data': self.data,
            'raw': self.raw,
            'error': self.error,
        })


def _answer(
    link: session.Session, command: commands.Command, value: Optional[str], offset: int, length: Optional[int]
) -> Result:
    """Send one command and turn what comes back into its Result."""
    if command.kind in (commands.KIND_ACKED, commands.KIND_RANGED):
        if command.kind == commands.KIND_ACKED:
            reply = link.download(command)
        else:
            reply = link.fetch(command, str(value), offset, length)
        data = command.parse(reply.content, reply.ready)
    else:
        reply = link.send(command, value)
        data = command.parse(reply.lines)
    if command.echo is not None:
        data[command.echo] = value
    if command.name == 'struct':
        data['known_layout'] = any(firmware.layout_for(link.firmware, line) is not None for line in reply.lines)
    return Result(command.name, True, data, reply.lines, content=reply.content)


def _busy(name: str) -> Result:
    """The Result for a port another tool holds."""
    holder = port.lock_holder()
    who = f'process {holder}' if holder is not None else 'another tool, which has not yet said who it is'
    message = f'the RT4K is in use by {who}'
    return Result(name, False, error={'code': BUSY, 'message': message})


def _converse(action: Action) -> Result:
    """Find the unit, run the action on it and close the port, whatever happens."""
    link: Optional[session.Session] = None
    said: list[str] = []
    try:
        link, warning = session.connect()
        said = [warning] if warning else []
        result = action(link)
    finally:
        if link is not None:
            said.extend(link.notes)
            link.close()
    result.warning = '; '.join(said) or None
    return result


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
        The Result.

    Raises:
        KeyError: If the name is not a command one may run; a mistake in the program, never the unit's doing.
    """
    command = commands.BY_NAME[name]
    if command.internal:
        raise KeyError(name)
    return with_session(name, wait_s, lambda link: _answer(link, command, value, offset, length))


def with_session(name: str, wait_s: float, action: Action) -> Result:
    """Take the port lock, find the unit and run the action on it, releasing both however it ends.

    Args:
        name: The command's name, for the Result of a lock that is not given up.
        wait_s: How long to wait for another tool to finish with the port.
        action: Does the work on the open session.

    Returns:
        The action's Result, or the one for a port that stays busy.
    """
    if not port.take_lock(wait_s):
        return _busy(name)
    try:
        return _converse(action)
    finally:
        port.drop_lock()
