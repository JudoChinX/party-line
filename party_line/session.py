"""The conversation with the RT4K: the only module that writes to its tty.

A Session holds the open port. It sends one allowlisted line at a time and reads the reply, so that nothing
the unit sends can hold the caller past a deadline.
"""

from __future__ import annotations

import os
import select
import time
from typing import Callable
from typing import Optional

from party_line import commands

MAX_REPLY_LINES = 1024
MAX_REPLY_S = 30.0
PACING_S = 0.03
REPLY_FIRST_S = 0.6
REPLY_IDLE_S = 0.18
REPLY_PREFIXES = ('[COM] ', '[MCU] ')

_MAX_LINE_BYTES = 4096
_READ_BYTES = 65536


class SessionError(RuntimeError):
    """The conversation with the unit failed."""


def _clean(raw: bytes) -> str:
    """One reply line as the parsers see it: no carriage return, no prefix, no trailing spaces."""
    text = raw.replace(b'\r', b'').decode('latin-1')
    for prefix in REPLY_PREFIXES:
        if text.startswith(prefix):
            text = text[len(prefix) :]
            break
    return text.rstrip(' ')


def _now() -> float:
    """The monotonic clock every deadline reads; replaced in tests."""
    return time.monotonic()


def _sleep(seconds: float) -> None:
    """Wait; replaced in tests."""
    time.sleep(seconds)


def _split(buffer: bytes) -> tuple[list[str], bytes]:
    """The complete, non-empty lines in buffer, cleaned, and the unterminated rest.

    Raises:
        SessionError: If a line is longer than any the unit sends.
    """
    *complete, rest = buffer.split(b'\n')
    if any(len(line) > _MAX_LINE_BYTES for line in (*complete, rest)):
        raise SessionError(f'the unit sent a line longer than {_MAX_LINE_BYTES} bytes')
    return [text for text in (_clean(line) for line in complete) if text], rest


class Session:
    """An open conversation with the unit.

    Attributes:
        baud: The speed both ends are believed to be at.
        firmware: The firmware version, as `ver` gave it; empty until found.
        model: The unit's model name, as `ver` gave it; empty until found.
    """

    def __init__(self, fd: int) -> None:
        """Take over an open port; the caller has set its speed."""
        self.baud = 0
        self.firmware = ''
        self.model = ''
        self._buffer = b''
        self._fd = fd

    def _exchange(
        self,
        line: str,
        until: Optional[Callable[[str], bool]] = None,
        first: float = REPLY_FIRST_S,
        idle: float = REPLY_IDLE_S,
    ) -> list[str]:
        """Send one line, if there is one, and collect the reply lines.

        Args:
            line: The text to send; empty sends nothing and only listens.
            until: Ends the reply early at the first line it accepts.
            first: How long to wait for the first line.
            idle: How long to wait after each line for another.

        Returns:
            The lines, prefix stripped.

        Raises:
            SessionError: If the reply runs past MAX_REPLY_S or MAX_REPLY_LINES.
        """
        self._buffer = b''
        if line:
            self._write(line.encode('latin-1') + b'\r')
        lines: list[str] = []
        start = _now()
        deadline = start + first
        limit = start + MAX_REPLY_S
        done = False
        while not done and _now() < min(deadline, limit):
            self._buffer += self._read(min(deadline, limit) - _now())
            found, self._buffer = _split(self._buffer)
            for text in found:
                if not done:
                    lines.append(text)
                    deadline = _now() + idle
                    done = until is not None and until(text)
            if len(lines) > MAX_REPLY_LINES:
                raise SessionError(f'reply ran past {MAX_REPLY_LINES} lines')
        if not done and _now() >= limit:
            raise SessionError(f'reply did not end within {MAX_REPLY_S:g} s')
        _sleep(PACING_S)
        return lines

    def _read(self, timeout: float) -> bytes:
        """Whatever the port has within timeout seconds; empty if nothing came."""
        data = b''
        if select.select([self._fd], [], [], max(0.0, timeout))[0]:
            try:
                data = os.read(self._fd, _READ_BYTES)
            except BlockingIOError:
                pass
        return data

    def _write(self, data: bytes) -> None:
        """Write every byte, waiting only while the kernel's buffer is full."""
        while data:
            try:
                data = data[os.write(self._fd, data) :]
            except BlockingIOError:
                if not select.select([], [self._fd], [], MAX_REPLY_S)[1]:
                    raise SessionError('the port would not take a write') from None

    def close(self) -> None:
        """Close the port; safe to call twice."""
        if self._fd >= 0:
            os.close(self._fd)
            self._fd = -1

    def exchange(
        self,
        command: commands.Command,
        value: Optional[str] = None,
        until: Optional[Callable[[str], bool]] = None,
        **fields: object,
    ) -> list[str]:
        """Send one allowlisted command and collect its reply lines.

        Args:
            command: The row to send.
            value: The command's argument, if it takes one.
            until: Ends the reply early at the first line it accepts.
            **fields: Named parts of the wire text.

        Returns:
            The reply lines, prefix stripped.

        Raises:
            commands.ValidationError: If the argument or a field is not safe to send; nothing is sent.
            SessionError: If the reply never ends.
        """
        return self._exchange(command.render(value, **fields), until)
