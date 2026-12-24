"""The conversation with the RT4K: the only module that writes to its tty.

A Session holds the open port. It sends one allowlisted line at a time and reads the reply, so that nothing
the unit sends can hold the caller past a deadline.
"""

from __future__ import annotations

import hashlib
import os
import re
import select
import string
import time
from typing import Callable
from typing import Optional

from party_line import answers
from party_line import commands
from party_line import errors
from party_line import firmware
from party_line import port
from party_line import rtl1
from party_line import wording

BAUD_REVERT_S = 5.3
DONE_S = 1.0
LADDER = (2000000, 1000000, 500000)
MAX_DONE_LINES = 8
MAX_FILE = 64 * 1024 * 1024
MAX_RANGES = 16384
MAX_REPLY_LINES = 1024
MAX_REPLY_S = 30.0
PACING_S = 0.03
REPLY_FIRST_S = 0.6
REPLY_IDLE_S = 0.18
RUN_BAUD = 2000000
STALL_S = 2.0
TRANSFER_BAUD = 1000000
UPLOAD_DONE_S = 10.0
# The unit gives up an upload 4.4 to 4.5 s after the last byte (firmware 1.99.26).
UPLOAD_DRAIN_S = 6.0
UPLOAD_RATE = 100000
WAKE_REPLY_S = 2.0
WINDOW = 262144
WINDOW_ATTEMPTS = 4
WINDOW_MAX_S = 30.0

_ABORT_DRAIN_S = 1.5
# The other line that closes a transfer, for the verbs whose transfer the unit closes under another command's name.
_ALSO_CLOSING = {'osd2': 'osd done', 'sget': 'get done'}
_CONFIRMED = re.compile(r'baud confirmed (\d+)')
_DONE = re.compile(r'[a-z]+ done')
_DRAIN_S = 0.1
_LISTING_FIRST_S = 3.0
_LISTING_IDLE_S = 2.0
_MAX_LINE_BYTES = 4096
_MAX_NONCE = 0xFFFF
_NONCE = re.compile(r'0[xX]([0-9a-fA-F]{1,8})')
_POLL_S = 0.2
_PREFIXES = tuple(prefix.encode('latin-1') for prefix in wording.REPLY_PREFIXES)
_RANGE_FIELDS = frozenset(['length', 'offset'])
_READ_BYTES = 65536
_READY_S = 2.0
_RESYNC_S = 0.02
_SESSION_TIMEOUT_S = 5.0
_SETTLE_S = 0.12
_SWITCH_SETTLE_S = 0.08
_SWITCHING = re.compile(r'baud switching to (\d+)')
_WAKE_REPLIES = (commands.WOKEN, 'Bad Command: pwr on')

Ranged = answers.Ranged
Reply = answers.Reply
SessionError = errors.SessionError
MissingError = errors.MissingError
NoReplyError = errors.NoReplyError
RefusedError = errors.RefusedError
UnsupportedError = errors.UnsupportedError
UnreadableVersionError = errors.UnreadableVersionError


class _Mismatch(SessionError):
    """A window was received and acknowledged in full, but its data does not match the SHA-256 the unit sent."""


class _Retry(SessionError):
    """One attempt at a window failed in a way another attempt may not."""


class _Receiver:
    """The receiving end of one acknowledged window: what has arrived and what is owed to the unit."""

    def __init__(self, nonce: int) -> None:
        """Expect frames of this transfer, from sequence 0."""
        self.chunks: list[bytes] = []
        self.digest: Optional[bytes] = None
        self.nonce = nonce
        self.seq = 0
        self.size = 0

    def accept(self, frame: rtl1.Frame) -> bytes:
        """Check one frame and return the acknowledgement for it.

        Raises:
            _Retry: If the frame is damaged, belongs to another transfer, is out of sequence, is not a
                data or response frame, or takes the window past WINDOW bytes.
        """
        if not frame.crc_ok or frame.nonce != self.nonce:
            raise _Retry('a frame failed its checksum or belongs to another transfer')
        if frame.kind not in (rtl1.TYPE_DATA, rtl1.TYPE_RESPONSE) or frame.seq != self.seq & 0xFF:
            raise _Retry(f'unexpected frame: type {frame.kind}, sequence {frame.seq}, wanted {self.seq & 0xFF}')
        if frame.kind == rtl1.TYPE_DATA:
            self.chunks.append(frame.payload)
            self.size += len(frame.payload)
        else:
            self.digest = frame.payload
        if self.size > WINDOW:
            raise _Retry(f'the unit sent more than {WINDOW} bytes in one window')
        self.seq += 1
        return rtl1.encode_frame(self.nonce, rtl1.TYPE_ACK, frame.seq)


class _Upload:
    """The lines the unit says while a file is going to it."""

    def __init__(self) -> None:
        """Nothing has been said."""
        self.ended = False
        self.others = 0

    def accept(self, text: str, sent: bool) -> bool:
        """Whether a line is `put done`, once the whole file is sent.

        Raises:
            RefusedError: If it refuses the file: before the last frame any `put ...` line but `put ready`, after it a
                known ending.
            SessionError: For another `put ...` line after the last frame, or more than MAX_REPLY_LINES other lines.
        """
        said = wording.upload_line(text)
        done = sent and said == 'put done'
        refusal = wording.upload_end(text) if sent else said
        if refusal is not None and (sent or not refusal.startswith('put ready')):
            self.ended = True
            raise RefusedError(f'the unit ended the upload: {refusal}', [refusal])
        if sent and said is not None and not done:
            self.ended = True
            raise SessionError(f'whether the file was stored is not known: after the last frame the unit said {said!r}')
        if not done:
            self.others += 1
            if self.others > MAX_REPLY_LINES:
                raise SessionError(f'the unit said more than {MAX_REPLY_LINES} lines during an upload')
        return done


class _Stay:
    """One `with` of `Session.transfer()`."""

    def __init__(self, enter: Callable[[], None], leave: Callable[[], None]) -> None:
        """Keep what to do on the way in and on the way out."""
        self._enter = enter
        self._leave = leave

    def __enter__(self) -> None:
        """Begin the stay."""
        self._enter()

    def __exit__(self, *_: object) -> None:
        """End the stay, however the block ended."""
        self._leave()


def _checked(command: commands.Command, lines: list[str]) -> list[str]:
    """The reply lines of a text command, once they are known to be an answer and not a refusal.

    Raises:
        NoReplyError: If there are none.
        MissingError: If the unit says the file is not there.
        RefusedError: If the unit refused the command, or its reply lacks what the command expects.
    """
    if not lines:
        raise NoReplyError(f'no reply to {command.name}')
    if missing := next((text for text in lines if wording.MISSING.fullmatch(text)), None):
        raise MissingError(missing, lines)
    refused = not command.bad_command_ok and any(text.startswith(wording.BAD_COMMAND) for text in lines)
    if refused or (command.expect is not None and not any(text.startswith(command.expect) for text in lines)):
        raise RefusedError(f'the unit refused {command.name}: {lines[-1]}', lines)
    return lines


def _expecting(position: int, end: Optional[int], want: int) -> Callable[[dict[str, str], bytes], None]:
    """What a window of a file must be: placed and sized as asked, not empty, and a whole frame unless the last."""

    def check(ready: dict[str, str], data: bytes) -> None:
        stop = _stop(ready, end)
        if ready.get('off') != str(position) or _size(ready, 'len') != len(data):
            raise _Retry(f'the window is not the one asked for at {position}: {ready}')
        if not data and position < stop:
            raise _Retry(f'the window at {position} came back empty')
        if position + len(data) < stop and len(data) < min(want, rtl1.MAX_PAYLOAD):
            raise _Retry(f'the window at {position} was shorter than {rtl1.MAX_PAYLOAD} bytes and not the last')

    return check


def _listed(lines: list[str]) -> list[str]:
    """The lines of a folder listing, once they are known to end in `ls end`.

    Raises:
        NoReplyError: If there are none.
        RefusedError: If the unit refused the listing.
        SessionError: If the listing stopped short of its end.
    """
    if not lines:
        raise NoReplyError('no reply to ls')
    if any(text.startswith(('ls err', wording.BAD_COMMAND)) for text in lines):
        raise RefusedError(f'the unit refused ls: {lines[-1]}', lines)
    if not lines[-1].startswith('ls end'):
        raise SessionError('the listing stopped before `ls end`')
    return lines


def _nonce(ready: dict[str, str]) -> int:
    """The transfer's session number from a ready line's fields.

    Raises:
        SessionError: If there is none, or it does not fit in the 16 bits a frame carries.
    """
    found = _NONCE.fullmatch(ready.get('nonce', ''))
    nonce = int(found.group(1), 16) if found else -1
    if not 0 <= nonce <= _MAX_NONCE:
        raise SessionError(f'the ready line has no usable nonce: {ready.get("nonce")!r}')
    return nonce


def _now() -> float:
    """The monotonic clock every deadline reads; replaced in tests."""
    return time.monotonic()


def _size(ready: dict[str, str], key: str) -> int:
    """A ready-line field as a number of bytes.

    Raises:
        SessionError: If it is missing or is not a plain decimal number.
    """
    value = ready.get(key, '')
    if not value.isascii() or not value.isdecimal() or len(value) > commands.MAX_NUMBER_DIGITS:
        raise SessionError(f'the ready line has no usable {key}: {value!r}')
    return int(value)


def _sized(ready: dict[str, str]) -> Optional[str]:
    """A reason to refuse a block whose ready line gives a size over one window; None if it fits.

    A size of more digits than the package reads is over the window, as it is for a file.

    Raises:
        SessionError: If the size is missing or is not a plain decimal number.
    """
    value = ready.get('size', '')
    huge = value.isascii() and value.isdecimal() and len(value) > commands.MAX_NUMBER_DIGITS
    size = int(value) if huge else _size(ready, 'size')
    return f'the ready line gives a size of {size} bytes, over the {WINDOW} one window takes' if size > WINDOW else None


def _sleep(seconds: float) -> None:
    """Wait; replaced in tests."""
    time.sleep(seconds)


def _stop(ready: dict[str, str], end: Optional[int]) -> int:
    """Where a read of a file ends: the end of the range, or of the file if that comes first."""
    size = _size(ready, 'total')
    return size if end is None else min(size, end)


def _too_big(ready: dict[str, str]) -> Optional[str]:
    """A reason to refuse a file the ready line says is larger than the package will take.

    Raises:
        SessionError: If the size is missing or is not a plain decimal number.
    """
    value = ready.get('total', '')
    huge = value.isascii() and value.isdecimal() and len(value) > commands.MAX_NUMBER_DIGITS
    size = int(value) if huge else _size(ready, 'total')
    return f'the file is {size} bytes, over the {MAX_FILE} the package reads' if size > MAX_FILE else None


def connect() -> tuple[Session, Optional[str]]:
    """Find the unit's port, open it and find the unit.

    Returns:
        The session, and the port's warning, if it has one.

    Raises:
        port.NotFoundError: If the unit's port is not there.
        port.PortError: If the line refuses a speed.
        NoReplyError: If the unit answers at no speed.
        UnsupportedError: If its firmware is too old.
        SessionError: If the conversation fails.
        OSError: If the port cannot be opened or breaks.
    """
    path, warning = port.find_tty()
    if path is None:
        raise port.NotFoundError('the RT4K is not plugged in: no FT232R serial port found')
    link = Session(port.open_tty(path))
    try:
        link.start()
    except BaseException:
        link.close()
        raise
    return link, warning


def wake(notes: list[str]) -> Reply:
    """Send `pwr on`, to a unit that answers `ver` or to one that is asleep and answers nothing.

    The one command that is sent before the unit has been found: if `ver` is answered at no speed, `pwr on` is sent
    once at RUN_BAUD and WAKE_REPLY_S is waited for a reply. Nothing else is ever sent on that path. The port is
    closed however this ends.

    Args:
        notes: Where to put what is worth telling the caller whether or not this succeeds: the port's warning, and a
            port that would not close cleanly.

    Returns:
        The reply: `Power On Requested` for a unit that was asleep, `Bad Command: pwr on` for one that was awake.

    Raises:
        port.NotFoundError: If the unit's port is not there.
        port.PortError: If the line refuses a speed.
        NoReplyError: If the unit answers neither `ver` nor `pwr on`.
        UnsupportedError: If the unit answers `ver` and its firmware is too old.
        RefusedError: If a sleeping unit answers `pwr on` with something else.
        SessionError: If the conversation fails.
        OSError: If the port cannot be opened or breaks.
    """
    path, warning = port.find_tty()
    if path is None:
        raise port.NotFoundError('the RT4K is not plugged in: no FT232R serial port found')
    notes.extend([warning] if warning else [])
    link = Session(port.open_tty(path))
    try:
        return link.wake()
    finally:
        try:
            link.close()
        except OSError as error:
            notes.append(f'the port did not close cleanly: {error}')


class Session:
    """An open conversation with the unit.

    Attributes:
        baud: The speed both ends are believed to be at.
        firmware: The firmware version, as `ver` gave it; empty until found.
        heard: The lines of the reply being read or last read, kept also when the reading failed.
        model: The unit's model name, as `ver` gave it; empty until found.
        notes: Things that went wrong without failing the call, such as a failed return to RUN_BAUD.
    """

    def __init__(self, fd: int) -> None:
        """Take over an open port; the caller has set its speed."""
        self.baud = 0
        self.firmware = ''
        self.heard: list[str] = []
        self.model = ''
        self.notes: list[str] = []
        self._buffer = b''
        self._closes = True
        self._depth = 0
        self._fd = fd
        self._echoed = False
        self._pos = 0

    def _abort(self, nonce: int, seq: int) -> None:
        """Tell the unit to give up the transfer, then let what it already sent run out."""
        self._write(rtl1.encode_frame(nonce, rtl1.TYPE_ABORT, seq))
        self._drain(_ABORT_DRAIN_S)

    def _abort_quietly(self, nonce: int, seq: int) -> None:
        """Abort, and let go of a port that has broken or will not take a write meanwhile; the error that got us here is the one to report."""
        try:
            self._abort(nonce, seq)
        except (OSError, SessionError):
            pass

    def _abort_unnamed(self) -> None:
        """Abort a transfer whose ready line gave no usable nonce, using the nonce of the first frame it sends.

        Nothing is sent if no frame arrives within _SESSION_TIMEOUT_S; by then the unit has given up itself.
        """
        decoder = rtl1.Decoder()
        pending, self._buffer, self._pos = self._buffer[self._pos :], b'', 0
        end = _now() + _SESSION_TIMEOUT_S
        frames = decoder.feed(pending)
        while not frames and _now() < end:
            frames = decoder.feed(self._read(min(_POLL_S, end - _now())))
        if frames:
            self._abort_quietly(frames[0].nonce, 0)

    def _admit(self, ready: dict[str, str], screen: Optional[Callable[[dict[str, str]], Optional[str]]]) -> int:
        """The nonce of a transfer the unit has announced, if the transfer is one to take.

        A transfer that is refused, or whose screening fails, is aborted with the nonce. One with no usable
        nonce is aborted with the nonce its first frame carries, if one arrives within the unit's own
        session timeout.

        Raises:
            RefusedError: If the screen finds a reason against the transfer.
            SessionError: If the nonce is missing or does not fit in 16 bits, or the screen cannot read the
                ready line.
        """
        try:
            nonce = _nonce(ready)
        except SessionError:
            self._abort_unnamed()
            raise
        try:
            reason = screen(ready) if screen is not None else None
        except SessionError:
            self._abort_quietly(nonce, 0)
            raise
        if reason is not None:
            self._abort(nonce, 0)
            raise RefusedError(reason, [])
        return nonce

    def _closing(self, verb: str) -> None:
        """Read the line with which the unit closes an acknowledged transfer, `<verb> done`.

        For `sget` that line is `get done` and for `osd2` it is `osd done`, as firmware 1.99.26 prints them;
        `sget done` and `osd2 done` are taken as well.

        The unit prints it after the transfer's last frame, and answers no command written before it has: the next
        line is written only once this has read it. A unit that does not send it is not an error: the wait is
        DONE_S at most, and at most MAX_DONE_LINES lines are looked at, whatever the unit says. Once a window has
        ended without it, none is waited for again on this connection.
        """
        if not self._closes:
            return
        closing = (f'{verb} done', _ALSO_CLOSING.get(verb))
        end = _now() + DONE_S
        seen = 0
        found = False
        while not found and seen < MAX_DONE_LINES and _now() < end:
            text = self._next_line()
            if text is None:
                self._buffer = self._buffer[self._pos :] + self._read(end - _now())
                self._pos = 0
            else:
                seen += 1
                found = text in closing
        self._closes = found

    def _drain(self, timeout: float) -> None:
        """Read and throw away everything the unit sends for timeout seconds, a partial line included."""
        end = _now() + timeout
        while _now() < end:
            self._read(end - _now())
        self._buffer = b''
        self._pos = 0
        self._echoed = False

    def _enter(self) -> None:
        """Go to TRANSFER_BAUD, unless an outer stay already has."""
        if not self._depth:
            self._negotiate(TRANSFER_BAUD)
        self._depth += 1

    def _exchange(
        self,
        line: str,
        until: Optional[Callable[[str], bool]] = None,
        first: float = REPLY_FIRST_S,
        idle: float = REPLY_IDLE_S,
        pace: bool = True,
        strays: bool = False,
    ) -> list[str]:
        """Send one line, if there is one, and collect the reply lines.

        Args:
            line: The text to send; empty sends nothing and only listens.
            until: Ends the reply early at the first line it accepts.
            first: How long to wait for the first line.
            idle: How long to wait after each line for another.
            pace: Whether to give the unit a breath before the next command; not after a ready line, which
                the unit follows at once with data it is waiting to have acknowledged.
            strays: Whether to drop a line of the exact form `<word> done`, which the unit prints to close a transfer.
                The session reads it before it writes the next command, so this is only a backstop for one that
                still arrives late; it is neither kept nor allowed to end or extend the wait.

        Returns:
            The lines, prefix stripped.

        Raises:
            SessionError: If the reply runs past MAX_REPLY_S or MAX_REPLY_LINES.
        """
        self._buffer = b''
        self._pos = 0
        self._echoed = False
        self.heard = lines = []  # also here, so that what was read outlasts a failure
        if line:
            self._write(line.encode('latin-1') + b'\r')
        start = _now()
        deadline = start + first
        limit = start + MAX_REPLY_S
        done = False
        seen = 0
        while not done and _now() < min(deadline, limit):
            self._buffer = self._buffer[self._pos :] + self._read(min(deadline, limit) - _now())
            self._pos = 0
            text = self._next_line()
            while text is not None and not done:
                seen += 1
                if not (strays and _DONE.fullmatch(text)):
                    lines.append(text)
                    deadline = _now() + idle
                    done = until is not None and until(text)
                text = None if done or seen > MAX_REPLY_LINES else self._next_line()
            if seen > MAX_REPLY_LINES:
                raise SessionError(f'reply ran past {MAX_REPLY_LINES} lines')
        if not done and _now() >= limit:
            raise SessionError(f'reply did not end within {MAX_REPLY_S:g} s')
        if pace:
            _sleep(PACING_S)
        return lines

    def _frames(self, nonce: int) -> bytes:
        """Receive one window's frames, acknowledging each, and return its bytes once the SHA-256 agrees.

        A window that stalls for STALL_S, takes longer than WINDOW_MAX_S, brings a bad frame or is interrupted
        (Ctrl-C) is aborted: one abort frame, and what the unit still sends is drained. A port that has failed
        is not written to.

        Args:
            nonce: The transfer's session number from the ready line.

        Raises:
            _Retry: If the window failed; the unit has been told to stop.
            _Mismatch: If every frame was acknowledged and the digest does not agree; the unit has not been told
                to stop, and still has its closing line to print.
            OSError: If the port fails.
        """
        receiver = _Receiver(nonce)
        decoder = rtl1.Decoder()
        pending, self._buffer, self._pos = self._buffer[self._pos :], b'', 0
        started = last = _now()
        try:
            while receiver.digest is None:
                if _now() - started > WINDOW_MAX_S:
                    raise _Retry(f'the window took longer than {WINDOW_MAX_S:g} s')
                if not pending:
                    pending = self._read(_POLL_S)
                if pending:
                    last = _now()
                elif _now() - last > STALL_S:
                    raise _Retry(f'the unit stopped sending after {receiver.size} bytes')
                for frame in decoder.feed(pending):
                    if receiver.digest is None:
                        self._write(receiver.accept(frame))
                pending = b''
            self._buffer, self._pos = decoder.rest, 0
        except BaseException as error:
            # Whatever ends the window, Ctrl-C included, the unit is told to stop sending; a broken port is not tried.
            if not isinstance(error, OSError):
                self._abort_quietly(nonce, receiver.seq)
            raise
        data = b''.join(receiver.chunks)
        if hashlib.sha256(data).digest() != receiver.digest:
            raise _Mismatch('the data does not match the SHA-256 the unit sent')
        return data

    def _give_up(self, abort: bytes) -> None:
        """End an upload that did not succeed, and wait until the unit has given it up.

        The abort frame is written if there is one; on firmware 1.99.26 it does nothing, and the wait is what ends the
        upload. A bare line ending then clears what the unit may hold of a line. A port that fails here is let go: the
        error that ended the upload is the one to report.
        """
        try:
            if abort:
                self._write(abort)
            self._drain(UPLOAD_DRAIN_S)
            self._write(b'\r\n')
            self._drain(_DRAIN_S)
        except (OSError, SessionError):
            pass

    def _hear(self, upload: _Upload, timeout: float, sent: bool) -> bool:
        """Take in what arrives within timeout seconds, and say whether the unit has said `put done`."""
        self._buffer = self._buffer[self._pos :] + self._read(timeout)
        self._pos = 0
        done = False
        text = self._next_line()
        while text is not None and not done:
            done = upload.accept(text, sent)
            text = None if done else self._next_line()
        return done

    def _leave(self) -> None:
        """Come back from a stay; only the outermost one changes the speed."""
        self._depth -= 1
        if not self._depth:
            self._restore()

    def _negotiate(self, rate: int) -> None:
        """Move both ends to rate with the firmware's switch and confirm handshake.

        Raises:
            SessionError: If the unit refuses the speed or does not confirm it.
        """
        if rate != self.baud:
            lines = self._exchange(
                f'baud {rate}', until=lambda text: text.startswith(('baud', 'Bad Command')), strays=True
            )
            if not wording.says(lines, _SWITCHING, rate):
                raise SessionError(f'the unit would not switch to {rate} baud: {lines!r}')
            previous = self.baud
            port.set_baud(self._fd, rate)
            self.baud = rate
            _sleep(_SWITCH_SETTLE_S)
            lines = self._exchange(
                'baud ok', until=lambda text: text.startswith(('baud', 'no baud', 'Bad Command')), strays=True
            )
            if not wording.says(lines, _CONFIRMED, rate):
                # Unconfirmed, the unit goes back to its old speed on its own once its window has passed.
                _sleep(BAUD_REVERT_S)
                port.set_baud(self._fd, previous)
                self.baud = previous
                raise SessionError(f'the unit did not confirm {rate} baud: {lines!r}; back at {previous}')

    def _next_line(self) -> Optional[str]:
        """The next line in the buffer that has anything in it, or None when only part of one has arrived.

        Raises:
            SessionError: If a line is longer than any the unit sends.
        """
        text = None
        more = True
        while text is None and more:
            end = self._buffer.find(b'\n', self._pos)
            raw = self._buffer[self._pos : end if end >= 0 else len(self._buffer)]
            if len(raw) > _MAX_LINE_BYTES:
                raise SessionError(f'the unit sent a line longer than {_MAX_LINE_BYTES} bytes')
            more = end >= 0
            if more:
                self._pos = end + 1
                text = wording.clean(raw) or None
                if text is not None and wording.is_abort_echo(text):
                    # The answer to the command that followed a late abort. The unit cuts the frame at its first NUL,
                    # but a line feed in the nonce can cut it earlier: every line after it that is not a reply is
                    # its tail.
                    self._echoed = True
                    text = None
                elif text is not None and self._echoed:
                    self._echoed = not raw.startswith(_PREFIXES)
                    text = None if self._echoed else text
        return text

    def _ranged(
        self, command: commands.Command, path: str, offset: int, length: Optional[int]
    ) -> tuple[dict[str, str], bytes]:
        """Read a file window by window; the first window says how long the file is.

        Returns:
            The first window's `total` field, and the bytes from offset to the end of the range or file.

        Raises:
            SessionError: If a window comes back empty before the range ends, or says something the request
                does not account for, or the range takes more than ceil(length / MAX_PAYLOAD) + 1 windows.
        """
        chunks: list[bytes] = []
        position = offset
        end = None if length is None else offset + length
        stop: Optional[int] = None
        total = ''
        windows = 0
        allowed = 0
        while stop is None or position < stop:
            want = WINDOW if end is None else min(WINDOW, end - position)
            _, ready, data = self._window(
                command.render(path, offset=position, length=want), _expecting(position, end, want), _too_big
            )
            total = total or ready.get('total', '')
            stop = _stop(ready, end)
            windows += 1
            allowed = allowed or -(-max(stop - offset, 0) // min(WINDOW, rtl1.MAX_PAYLOAD)) + 1
            if windows > allowed:
                raise SessionError(f'the read of {path} needed more windows than {allowed}, the most its length allows')
            data = data[: max(0, stop - position)]
            chunks.append(data)
            position += len(data)
        return {'total': total}, b''.join(chunks)

    def _read(self, timeout: float) -> bytes:
        """Whatever the port has within timeout seconds; empty if nothing came.

        Raises:
            OSError: If the port fails, or reports the end of the stream, which a port that has data to read
                never does.
        """
        data = b''
        if select.select([self._fd], [], [], max(0.0, timeout))[0]:
            try:
                data = os.read(self._fd, _READ_BYTES)
            except BlockingIOError:
                return data
            if not data:
                raise OSError('the port reports end of file: the unit is gone')
        return data

    def _ready(self, wire: str) -> tuple[str, dict[str, str]]:
        """Send a transfer command and wait for its ready line.

        Returns:
            The ready line and its fields.

        Raises:
            MissingError: If the unit says the file is not there.
            RefusedError: If the unit refuses the command.
            NoReplyError: If it says nothing.
            SessionError: If it says something that is neither.
        """
        lines = self._exchange(wire, until=wording.is_ready, first=_READY_S, idle=_READY_S, pace=False, strays=True)
        last = lines[-1] if lines else ''
        if not lines:
            raise NoReplyError(f'no reply to {wire.split()[0]}')
        if wording.MISSING.fullmatch(last):
            raise MissingError(last)
        if wording.READY.fullmatch(last) is None:
            raise RefusedError(f'the unit refused {wire.split()[0]}: {last}', lines)
        return last, commands.parse_fields([last])

    def _received(self, wire: str, nonce: int) -> bytes:
        """One window's bytes, and then the line that closes it, which is read whether or not the digest agreed.

        Raises:
            _Retry: If the window failed, or its data does not match the digest; the closing line has been read.
            OSError: If the port fails.
        """
        try:
            data = self._frames(nonce)
        except _Mismatch as error:
            self._closing(wire.split()[0])
            raise _Retry(str(error)) from None
        self._closing(wire.split()[0])
        return data

    def _restore(self) -> None:
        """Go back to RUN_BAUD after a transfer; a failure is noted, since the transfer's own outcome matters more.

        Nothing is done once the port is closed.
        """
        if self._fd >= 0:
            try:
                self._negotiate(RUN_BAUD)
            except (OSError, port.PortError, SessionError) as error:
                self.notes.append(f'could not return to {RUN_BAUD} baud: {error}')

    def _send_file(self, nonce: int, content: bytes) -> None:
        """Send a file's frames after `put ready`, the empty one last, and wait for `put done`.

        Whatever ends this but success, Ctrl-C included, the upload is given up: with an abort frame unless the unit
        has already ended it, and not at all on a port that has failed.

        Raises:
            RefusedError: If the unit ends the upload.
            NoReplyError: If `put done` does not come in time.
            SessionError: If the unit says too much, a line that is too long, or ends the upload unreadably.
            OSError: If the port fails.
        """
        upload = _Upload()
        last = -(-len(content) // rtl1.MAX_PAYLOAD)
        seq = 0
        try:
            for seq in range(last + 1):
                chunk = content[seq * rtl1.MAX_PAYLOAD : (seq + 1) * rtl1.MAX_PAYLOAD]
                self._write(rtl1.encode_frame(nonce, rtl1.TYPE_DATA, seq, chunk))
                if seq < last:
                    self._hear(upload, 0.0, False)
            end = _now() + max(UPLOAD_DONE_S, len(content) / UPLOAD_RATE)
            while not self._hear(upload, end - _now(), True):
                if _now() >= end:
                    raise NoReplyError('no `put done`: whether the file was stored is not known')
        except OSError:
            raise
        except BaseException:
            self._give_up(b'' if upload.ended else rtl1.encode_frame(nonce, rtl1.TYPE_ABORT, seq))
            raise

    def _upload_nonce(self, wire: str) -> int:
        """Send a `put` line and take the nonce of its ready line.

        No frame can be built without it, so a unit that gives none is only waited out. So is one whose line is not a
        refusal it is known to give: it may be a damaged ready line, with the upload open.

        Raises:
            MissingError: If the unit says a file is not there.
            RefusedError: If the unit refuses the line.
            NoReplyError: If it says nothing.
            SessionError: If it says something that is neither, or gives no usable nonce.
            OSError: If the port fails.
        """
        try:
            _, ready = self._ready(wire)
            return _nonce(ready)
        except (OSError, MissingError):
            raise
        except RefusedError as error:
            if not wording.refuses_put(error.lines[-1]):
                self._give_up(b'')
            raise
        except BaseException:
            self._give_up(b'')
            raise

    def _ver(self) -> dict[str, str]:
        """Ask `ver` and parse what comes back; empty if the unit did not answer as an RT4K does."""
        lines = self._exchange('ver', until=lambda text: text.startswith(('Build tag', 'Bad Command')))
        return commands.parse_ver(lines)

    def _wake_blind(self) -> Reply:
        """Send `pwr on` at RUN_BAUD to a unit that has answered nothing, and wait for its reply.

        Raises:
            NoReplyError: If it says nothing within WAKE_REPLY_S.
            RefusedError: If it says something other than the two replies it gives to `pwr on`.
        """
        port.set_baud(self._fd, RUN_BAUD)
        self.baud = RUN_BAUD
        _sleep(_SETTLE_S)
        self._write(b'\r\n')
        _sleep(_RESYNC_S)
        self._drain(_DRAIN_S)
        reply = self.send(commands.BY_NAME['wake'], first=WAKE_REPLY_S)
        if not any(line in _WAKE_REPLIES for line in reply.lines):
            raise RefusedError(f'the unit answered pwr on with something else: {reply.lines[-1]}', reply.lines)
        return reply

    def _window(
        self,
        wire: str,
        check: Optional[Callable[[dict[str, str], bytes], None]] = None,
        screen: Optional[Callable[[dict[str, str]], Optional[str]]] = None,
    ) -> tuple[str, dict[str, str], bytes]:
        """One acknowledged window: the command, its ready line and its checked bytes.

        A window that fails is asked for again, up to WINDOW_ATTEMPTS times in all.

        Args:
            wire: The command to send.
            check: Looks at the ready line and the bytes of a window that arrived whole and raises _Retry if
                they are not what was asked for.
            screen: Looks at the ready line before any data is taken and gives a reason to refuse the transfer,
                or None.

        Raises:
            RefusedError: If the screen refuses the transfer; the unit has been told to stop.
            SessionError: If every attempt failed, or the ready line has no usable nonce.
        """
        failure = ''
        for _ in range(WINDOW_ATTEMPTS):
            try:
                line, ready = self._ready(wire)
                data = self._received(wire, self._admit(ready, screen))
                if check is not None:
                    check(ready, data)
                return line, ready, data
            except _Retry as error:
                failure = str(error)
        raise SessionError(f'{wire.split()[0]} failed {WINDOW_ATTEMPTS} times: {failure}')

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
            fd, self._fd = self._fd, -1  # first: a close that fails has released the descriptor all the same
            os.close(fd)

    def download(self, command: commands.Command, sized: bool = False) -> Reply:
        """Run one acknowledged download, such as the menu, at TRANSFER_BAUD.

        The unit sends a frame and waits for its acknowledgement before the next; the response frame's SHA-256
        must agree with the data.

        Args:
            command: The row to send; its kind must be KIND_ACKED.
            sized: Whether the ready line gives the size of the whole block, as `sget`'s does. A size that is
                missing, malformed or more than WINDOW aborts the transfer before any data is taken, and the data
                must be exactly that long.

        Returns:
            The bytes, and the ready line's fields as the unit wrote them.

        Raises:
            ValueError: If the command is not an acknowledged download.
            NoReplyError: If the unit says nothing.
            RefusedError: If the unit refuses.
            SessionError: If the transfer fails, or a sized one is not the length its ready line gave.
        """
        wire = command.render()
        if command.kind != commands.KIND_ACKED:
            raise ValueError(f'{command.name} is not an acknowledged download')
        with self.transfer():
            line, ready, data = self._window(wire, screen=_sized if sized else None)
        if sized and len(data) != _size(ready, 'size'):
            raise SessionError(f'the ready line gave {ready["size"]} bytes and {len(data)} arrived')
        return Reply([line], data, ready)

    def fetch(self, command: commands.Command, path: str, offset: int = 0, length: Optional[int] = None) -> Reply:
        """Read a file from the card, or a part of it, in windows of WINDOW bytes at TRANSFER_BAUD.

        Each window is its own acknowledged transfer. The first says how long the file is, and the read goes on
        until the end of the range or of the file; a size that is an exact number of windows costs no extra one.

        Args:
            command: The row to send; its kind must be KIND_RANGED.
            path: The file, as the row's validation accepts it.
            offset: Where to start reading.
            length: How many bytes to read at most; None reads to the end of the file, and 0 reads nothing
                and does not touch the port.

        Returns:
            The bytes, and `total` (the file's size, as the unit wrote it) in `ready`.

        Raises:
            commands.ValidationError: If the path or range is not safe to send; nothing is sent.
            ValueError: If the command is not a ranged read.
            MissingError: If the unit says the file is not there.
            NoReplyError: If the unit says nothing.
            RefusedError: If the unit refuses.
            SessionError: If a transfer fails.
        """
        span = WINDOW if length is None else length
        command.render(path, offset=offset, length=span)
        if length is not None and offset + length > commands.MAX_FIELD_NUMBER:
            raise commands.ValidationError(f'the range ends past {commands.MAX_FIELD_NUMBER}: {offset} + {length}')
        if command.kind != commands.KIND_RANGED:
            raise ValueError(f'{command.name} is not a ranged read')
        if length == 0:
            return Reply([])
        with self.transfer():
            ready, data = self._ranged(command, path, offset, length)
        return Reply([], data, ready)

    def fetch_ranges(self, command: commands.Command, path: str, ranges: list[tuple[int, int]]) -> Ranged:
        """Read several ranges of a file from the card, all inside one stay at TRANSFER_BAUD.

        Every range is read as `fetch` reads one (windows of WINDOW bytes, each retried, checked and acknowledged),
        but the speed is switched up once and back once, not once for each range. Ranges are read in the order
        given and need not be adjacent or in order; none is merged with another.

        Args:
            command: The row to send; its kind must be KIND_RANGED.
            path: The file, as the row's validation accepts it.
            ranges: Each range's offset and length in bytes, at most MAX_RANGES of them, adding up to at most
                MAX_FILE bytes. A range of length 0 reads nothing.

        Returns:
            The bytes of each range, and `total`, the file's size as the unit wrote it, which every range must agree on.

        Raises:
            commands.ValidationError: If the path or any range is not safe to send; nothing is sent.
            ValueError: If the command is not a ranged read.
            MissingError: If the unit says the file is not there.
            NoReplyError: If the unit says nothing.
            RefusedError: If the unit refuses.
            SessionError: If a transfer fails, or two ranges report different sizes for the file.
        """
        command.render(path, offset=0, length=0)
        if len(ranges) > MAX_RANGES:
            raise commands.ValidationError(f'{len(ranges)} ranges is more than the {MAX_RANGES} the package reads')
        for offset, length in ranges:
            command.render(path, offset=offset, length=length)
            if offset + length > commands.MAX_FIELD_NUMBER:
                raise commands.ValidationError(f'the range ends past {commands.MAX_FIELD_NUMBER}: {offset} + {length}')
        if sum(length for _, length in ranges) > MAX_FILE:
            raise commands.ValidationError(f'the ranges add up to more than the {MAX_FILE} bytes the package reads')
        if command.kind != commands.KIND_RANGED:
            raise ValueError(f'{command.name} is not a ranged read')
        wanted = [(offset, length) for offset, length in ranges if length > 0]
        if not wanted:
            return Ranged([b''] * len(ranges), '')
        with self.transfer():
            found = [self._ranged(command, path, offset, length) for offset, length in wanted]
        if len({ready['total'] for ready, _ in found}) != 1:
            raise SessionError(
                f'the unit gave different sizes for {path} in one read: {[ready["total"] for ready, _ in found]}'
            )
        parts = iter(data for _, data in found)
        return Ranged([next(parts) if length > 0 else b'' for _, length in ranges], found[0][0]['total'])

    def send(
        self, command: commands.Command, value: Optional[str] = None, first: float = REPLY_FIRST_S, **fields: object
    ) -> Reply:
        """Send one text or listing command and return what the unit answered.

        A listing runs at TRANSFER_BAUD, because long ones overrun the unit's serial chip at RUN_BAUD, and ends at
        the unit's `ls end` line, which is kept.

        Args:
            command: The row to send; its kind must be KIND_TEXT or KIND_LISTING.
            value: The command's argument, if it takes one.
            first: How long a text command waits for the first line of its reply, for a command the unit is slow
                to start answering; a listing has its own wait.
            **fields: Named parts of the wire text.

        Returns:
            The reply lines, prefix stripped.

        Raises:
            commands.ValidationError: If the argument or a field is not safe to send; nothing is sent.
            ValueError: If the command is neither.
            NoReplyError: If the unit says nothing.
            MissingError: If the unit says the file is not there.
            RefusedError: If the unit refuses the command or answers it with something else.
            SessionError: If the reply never ends, or a listing stops short.
        """
        wire = command.render(value, **fields)
        if command.kind == commands.KIND_TEXT:
            return Reply(_checked(command, self._exchange(wire, until=wording.ends(command), first=first)))
        if command.kind != commands.KIND_LISTING:
            raise ValueError(f'{command.name} is not a text or listing command')
        with self.transfer():
            lines = self._exchange(
                wire,
                until=lambda text: text.startswith(('ls end', 'ls err', wording.BAD_COMMAND)),
                first=_LISTING_FIRST_S,
                idle=_LISTING_IDLE_S,
            )
        return Reply(_listed(lines))

    def send_ranges(
        self, command: commands.Command, value: Optional[str], ranges: list[tuple[int, int]]
    ) -> list[Reply]:
        """Send a text command once for each range, all inside one stay at TRANSFER_BAUD.

        The unit loses bytes of a long text reply at RUN_BAUD, so a run of such requests is made as `fetch_ranges`
        reads a file: the speed is switched up once and back once, and each request is exchanged and checked exactly
        as `send` does a text command. The first failure ends the stay and passes through, and the line is back at
        RUN_BAUD either way.

        It takes any text row whose wire text holds both the `offset` and the `length` field: today the `vmeas`
        block row and `peek`. An escaped brace (`{{offset}}`) is printed as it stands and is not a field. A row
        that holds one field only, or none, is refused before anything is sent, since it would go out unchanged
        for every range.

        Args:
            command: The row to send; its kind must be KIND_TEXT and its wire text must take `offset` and `length`.
            value: The command's argument.
            ranges: Each request's offset and length, at most MAX_RANGES of them; an empty list sends nothing.

        Returns:
            One Reply for each range, in order.

        Raises:
            commands.ValidationError: If the argument, a range or the number of ranges is not safe to send; nothing
                is sent.
            ValueError: If the command is not a text command, or its wire text does not hold both `{offset}` and
                `{length}`; nothing is sent.
            NoReplyError: If the unit says nothing to a request.
            RefusedError: If the unit refuses a request.
            SessionError: If a reply never ends, or the unit will not switch speed.
        """
        if command.kind != commands.KIND_TEXT:
            raise ValueError(f'{command.name} is not a text command')
        if not _RANGE_FIELDS <= {name for _, name, _, _ in string.Formatter().parse(command.wire) if name}:
            raise ValueError(f'{command.name} does not take an offset and a length')
        command.render(value, offset=0, length=0)
        if len(ranges) > MAX_RANGES:
            raise commands.ValidationError(f'{len(ranges)} ranges is more than the {MAX_RANGES} the package reads')
        wires = [command.render(value, offset=offset, length=length) for offset, length in ranges]
        for offset, length in ranges:
            if offset + length > commands.MAX_FIELD_NUMBER:
                raise commands.ValidationError(f'the range ends past {commands.MAX_FIELD_NUMBER}: {offset} + {length}')
        replies: list[Reply] = []
        if wires:
            with self.transfer():
                replies = [
                    Reply(_checked(command, self._exchange(wire, until=wording.ends(command)))) for wire in wires
                ]
        return replies

    def start(self) -> None:
        """Find the speed the unit is at and what it is, and bring it to RUN_BAUD.

        Public only because `connect`, a function outside the class, runs it; nothing else should.

        A run that died mid-transfer leaves the unit below RUN_BAUD, so the ladder is walked, not assumed.

        Raises:
            NoReplyError: If `ver` is not answered at any speed.
            UnsupportedError: If the firmware is older than MIN_READ; an UnreadableVersionError if it cannot be read.
            SessionError: If the climb back to RUN_BAUD fails.
            port.PortError: If the line refuses a speed.
        """
        found: dict[str, str] = {}
        for rate in LADDER:
            if 'firmware' not in found:
                port.set_baud(self._fd, rate)
                self.baud = rate
                _sleep(_SETTLE_S)
                self._write(b'\r\n')
                _sleep(_RESYNC_S)
                self._drain(_DRAIN_S)
                found = self._ver()
        if 'firmware' not in found:
            raise NoReplyError('no reply to ver at any speed: the unit is off, asleep or not connected')
        self.model = found['model']
        self.firmware = found['firmware']
        if not firmware.supports_reads(self.firmware):
            kind = UnsupportedError if firmware.parse_version(self.firmware) else UnreadableVersionError
            raise kind(f'firmware {self.firmware!r} is older than 1.99.0 or not a version', self.firmware)
        self._negotiate(RUN_BAUD)

    def transfer(self) -> _Stay:
        """Stay at TRANSFER_BAUD, the speed binary transfers need, for the length of a `with` block.

        A stay may be inside another: the outermost goes to TRANSFER_BAUD on the way in and back to RUN_BAUD on the
        way out, and an inner one changes nothing. The return happens however the block ends. If it fails, the failure
        is added to `notes` and the unit stays where it is for the next connect to find; it never replaces what the
        block raised. A port closed inside the block is left alone.

        Returns:
            What to use in a `with` statement. Entering it raises SessionError if the unit will not switch to
            TRANSFER_BAUD; the block is then not run.
        """
        return _Stay(self._enter, self._leave)

    def upload(self, command: commands.Command, path: str, content: bytes) -> Reply:
        """Send a file to the card, at TRANSFER_BAUD. The unit overwrites a file that is there without asking.

        The unit checks the size and SHA-256 of what it received. Its data frames are not acknowledged, and nothing is
        sent a second time.

        Args:
            command: The row to send; its kind must be KIND_UPLOAD, and its wire text takes the path, `size` and
                `digest`.
            path: Where to put the file, as the row's validation accepts it.
            content: The whole file.

        Returns:
            A reply whose lines hold `put done`.

        Raises:
            commands.ValidationError: If the path or the size is not safe to send; nothing is sent.
            ValueError: If the command is not an upload; nothing is sent.
            RefusedError: If the unit refuses the file or ends the upload.
            NoReplyError: If the unit says nothing.
            SessionError: If the conversation fails.
            OSError: If the port fails.

        If every frame was sent and the failure is not RefusedError, whether the file was stored is not known.
        """
        if command.kind != commands.KIND_UPLOAD:
            raise ValueError(f'{command.name} is not an upload')
        wire = command.render(path, size=len(content), digest=hashlib.sha256(content).hexdigest())
        with self.transfer():
            self._send_file(self._upload_nonce(wire), content)
        return Reply(['put done'])

    def wake(self) -> Reply:
        """Send `pwr on`, finding the unit first if it answers `ver`; if it answers at no speed, send it blind.

        Public only because the function `wake`, outside the class, runs it; nothing else should.

        Returns:
            The unit's reply.

        Raises:
            NoReplyError: If the unit answers neither `ver` nor `pwr on`; the message is that of `ver`.
            UnsupportedError: If the unit answers `ver` and its firmware is too old.
            RefusedError: If a sleeping unit answers `pwr on` with something else.
            SessionError: If the conversation fails.
            port.PortError: If the line refuses a speed.
        """
        try:
            self.start()
        except NoReplyError as silent:
            try:
                return self._wake_blind()
            except NoReplyError:
                raise silent from None
        return self.send(commands.BY_NAME['wake'])
