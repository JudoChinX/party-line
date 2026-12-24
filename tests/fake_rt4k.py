"""A fake RT4K on a pty, for tests: it answers the lines the unit answered in the captures, and records everything sent."""

from __future__ import annotations

import hashlib
import os
import re
import select
import termios
import threading
import tty
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
from typing import Optional

from party_line import rtl1
from tests import pngs

BLOCK_SIZE = 22876
BUILD_TAG = 'b1123h'
FRAME_BYTES = 2048
FIXTURES = Path(__file__).parent / 'fixtures'
POLL_S = 0.002
NONCE = 0x5B16
PREFIX = '[COM] '
# What a sleeping unit says to `pwr on`, recorded from an RT4K Pro on firmware 1.99.26.
POWER_ON = 'Power On Requested'
# The size of the profile `prof save` wrote on firmware 1.99.26.
PROFILE_BYTES = 23004

# Each capture holds only what the unit sent, so each is named by the wire line that drew it out: the `sent`
# value recorded for a text step, or the line the capture script sent. Then how many leading lines to skip.
_CAPTURES = {
    'text01-struct': ('struct', 0),
    'text02-prof': ('prof get', 0),
    'text03-input': ('input', 0),
    'text04-output': ('output', 0),
    'text05-snap': ('snap', 0),
    'text06-baud': ('baud', 0),
    'text07-banner': ('banner', 0),
    'text08-osd2': ('osd2 state', 0),
    'text09-get': ('get -h', 0),
    'text10-sget': ('sget -h', 0),
    'text11-stat': ('stat /profile/DV1/MENU.rt4', 0),
    'text12-stat': ('stat /rt4kup.bin', 0),
    'text13-stat': ('stat /image/KH - JVC D-Series - D200.bmp', 0),
    'text14-peek': ('peek 0x0 32', 0),
    'text15-peek': ('peek 0x40 8', 0),
    'text16-peek': ('peek 0x100 64', 0),
    'text17-status': ('status', 0),
    'ls-root': ('ls /', 0),
    'ls-screenshots': ('ls /screenshots', 0),
    # This capture began with a `ver` reply, two lines, before the reply to `stat`.
    'stat-spaced': ('stat /screenshots/snap 0.png', 2),
    # The unit's measurement of each input with the menu core loaded, recorded at 1,000,000 baud; they hold no probe.
    'vmeas-menu-s0': ('vmeas -s 0', 0),
    'vmeas-menu-s0-0-224': ('vmeas -s 0 0 224', 0),
    'vmeas-menu-s1': ('vmeas -s 1', 0),
    'vmeas-menu-s1-0-224': ('vmeas -s 1 0 224', 0),
    'vmeas-menu-s2': ('vmeas -s 2', 0),
    'vmeas-menu-s2-0-224': ('vmeas -s 2 0 224', 0),
    'vmeas-menu-s3': ('vmeas -s 3', 0),
    'vmeas-menu-s3-0-224': ('vmeas -s 3 0 224', 0),
}
_BAUD = re.compile(r'baud (\d+)')
_GET = re.compile(r'get -a -o (\d+) -l (\d+) -- (.+)')
_MKDIR = re.compile(r'mkdir (.+)')
_MV = re.compile(r'mv (-f )?([^|]+)\|(.+)')
_PEEK = re.compile(r'peek 0x([0-9a-f]+) (\d+)')
_PROF_SAVE = re.compile(r'prof save (.+)')
_PUT = re.compile(r'put (\d+) ([0-9a-f]{64}) (.+)')
_RM = re.compile(r'rm (.+)')
_SNAP = re.compile(r'snap ([12])')
_STAT = re.compile(r'stat (.+)')
_POKE = re.compile(r'poke 0x([0-9a-f]+) ((?:[0-9a-f]{2})+)')
_SPEEDS = {
    termios.B38400: 38400,
    termios.B115200: 115200,
    termios.B500000: 500000,
    termios.B1000000: 1000000,
    termios.B2000000: 2000000,
}


@dataclass
class Snap:
    """How the unit's captures go, set per test.

    Attributes:
        busy: When true a capture is already running when the test starts: `snap` says state 2 until a test
            turns it off.
        polls: How many times `snap` says the unit is capturing, after a `snap 1` or `snap 2`, before it says
            idle.
        lost: The `lost` count `snap` reports once a capture has been taken.
        size: The width and height of the pictures a capture makes, which are patterned stored PNGs.
        hdr: Whether those pictures carry the `cICP` chunk of an HDR one.
    """

    busy: bool = False
    polls: int = 2
    lost: int = 0
    size: tuple[int, int] = (8, 6)
    hdr: bool = False


@dataclass
class Frames:
    """What is wrong with the frames of a transfer, set per test.

    Attributes:
        seq_gap: When true the second frame of a transfer carries a sequence number one too high.
        bad_crc: When true the second frame of a transfer has a damaged checksum.
        trickle: When true a transfer sends no frame, only a stray byte every moment, for ever.
    """

    seq_gap: bool = False
    bad_crc: bool = False
    trickle: bool = False


@dataclass
class Done:
    """How the unit closes a completed transfer, set per test.

    After the response frame is acknowledged the unit prints `<verb> done`. On the device that line comes after
    the unit has stopped listening: a command written before it is printed is not answered at all, and the line is
    printed only once the client has waited.

    Attributes:
        omit: When true the unit never prints the line, as a unit or firmware that does not is imagined to; none has
            been seen to.
        deaf: Whether the unit is deaf from the last acknowledgement until the line is printed, as the device is: a
            line the client writes before that is dropped, never answered, and the closing line is printed after it.
            True unless a test turns it off for a firmware that is not deaf, when the line is printed at once.
            `FakeRT4K.release` prints it for a client that is waiting.
        joined: When true the line is written in the same write as the transfer's last frame, so that the client may
            read both at once.
        word: When set, the word the closing line names instead of the transfer's own verb, as a firmware that closed
            `sget` as `sget done` would.
    """

    omit: bool = False
    deaf: bool = True
    joined: bool = False
    word: Optional[str] = None


@dataclass
class Writes:
    """What goes wrong while a file is being sent to the unit, set per test.

    Attributes:
        silent_after_ready: When true the unit says `put ready` and then nothing, whatever frames it is sent; an abort
            ends the upload, silently.
        timeout_after: When set, the unit gives up after this many data frames, as it does after silence. It is a
            count and not a clock, so that no test races the virtual one.
        nak_at: When set, the unit takes the data frame of this number, counting from 1, to be out of sequence.
        no_done: When true the empty frame that ends a file draws no line, and the upload stays open.
        done_says: When set, what the unit says to the empty frame instead of its own word, the file being stored or
            not as it would be: a line that arrives damaged, or an ending a test wants to see.
        unplug: When true the unit is unplugged at the first data frame. `Faults.eio` would do it at the reply to
            `baud`, before there is an upload.
        staged: The version `fwup check` says is staged.
        never_back: When true the unit does not come back from `fwup go`.
        returns: The version it comes back on; None for the staged one.
    """

    silent_after_ready: bool = False
    timeout_after: Optional[int] = None
    nak_at: Optional[int] = None
    no_done: bool = False
    done_says: Optional[str] = None
    unplug: bool = False
    staged: str = '1.99.27'
    never_back: bool = False
    returns: Optional[str] = None


@dataclass
class Faults:
    """What a test can make go wrong; each is off until the test turns it on.

    Attributes:
        confirm: When false the unit does not confirm `baud ok` and falls back to its earlier speed, as it does
            when the confirmation does not come in time.
        silent: When true the unit answers nothing.
        done: How the unit closes a completed transfer; see `Done`.
        babble: When true the unit answers any line with an endless stream of lines.
        claim_total: When set, a ranged `get`'s ready line says the file has this size (any integer), and so does
            an `sget`'s ready line, whatever the block holds.
        window_offset: When set, a ranged `get`'s ready line says the window starts here.
        window_size: When set, a ranged `get` serves this many bytes in a window (fewer at the end of the file),
            whatever length it was asked for.
        stall_after: When set, the next transfer stops sending after this many frames, once.
        corrupt_sha: How many of the next transfers end with a digest that does not match their data.
        bad_nonce: When set, a ready line carries this text as its nonce, or none at all when it is empty, while
            the frames keep the real one.
        frames: What is wrong with the frames of a transfer; see `Frames`.
        eio: When true the unit is unplugged in the middle of its next reply: the pty's master end closes.
        snap: How the unit's captures go; see `Snap`.
        poke_sticks: When false a `poke` is acknowledged but leaves the block as it was, like a write that fails;
            it is true, not false, until a test turns it off.
        writes: What goes wrong with a file being sent to the unit; see `Writes`.
    """

    confirm: bool = True
    silent: bool = False
    babble: bool = False
    claim_total: Optional[int] = None
    window_offset: Optional[int] = None
    window_size: Optional[int] = None
    stall_after: Optional[int] = None
    corrupt_sha: int = 0
    bad_nonce: Optional[str] = None
    eio: bool = False
    snap: Snap = field(default_factory=Snap)
    done: Done = field(default_factory=Done)
    frames: Frames = field(default_factory=Frames)
    poke_sticks: bool = True
    writes: Writes = field(default_factory=Writes)


@dataclass
class _Put:
    """A file on its way to the unit: what the `put` line promised, and what has come."""

    size: int
    digest: str
    path: str
    data: bytearray = field(default_factory=bytearray)
    frames: int = 0


@dataclass
class _Link:
    """What the unit is in the middle of: a speed switch not yet confirmed, a transfer, a read being handled."""

    previous: Optional[int] = None
    send: Optional[_Send] = None
    owed: bytes = b''
    deaf: bool = False
    stray: bytes = b''
    asleep: Optional[str] = None
    busy: bool = False
    polls: int = 0
    snaps: int = 0
    put: Optional[_Put] = None
    token: str = ''
    node: tuple[str, str] = ('', '')


@dataclass
class _Send:
    """One acknowledged transfer in progress: the frames still owed to the client, one per acknowledgement.

    The verb is the word the unit puts in the lines that close the transfer, `<verb> done` and `<verb> aborted`: the
    command's first word, except for `sget`, which the unit closes and aborts as `get`, and `osd2`, which it closes as
    `osd` (the abort line is assumed).
    """

    nonce: int
    frames: list[rtl1.Frame]
    verb: str
    sent: int = 0
    closed: bool = False


def _capture(stem: str, skip: int) -> list[str]:
    """The lines of a capture, after skipping some; binary parts survive a latin-1 round trip."""
    lines = (FIXTURES / f'{stem}.raw').read_bytes().decode('latin-1').split('\n')
    if lines[-1] == '':
        lines.pop()
    return lines[skip:]


def _open_pty() -> tuple[int, int]:
    """A new pty pair as the unit's port: the master end does not block and the slave is raw."""
    master, slave = os.openpty()
    os.set_blocking(master, False)
    tty.setraw(slave)
    return master, slave


def _window_frames(data: bytes) -> list[rtl1.Frame]:
    """The data frames and the response frame the unit sends for one window of a file."""
    chunks = [data[start : start + FRAME_BYTES] for start in range(0, len(data), FRAME_BYTES)]
    frames = [rtl1.Frame(NONCE, rtl1.TYPE_DATA, seq & 0xFF, chunk, True) for seq, chunk in enumerate(chunks)]
    digest = hashlib.sha256(data).digest()
    return [*frames, rtl1.Frame(NONCE, rtl1.TYPE_RESPONSE, len(chunks) & 0xFF, digest, True)]


def _has_response(state: _Send) -> bool:
    """Whether the frames of a transfer end with the response frame that closes it."""
    return bool(state.frames) and state.frames[-1].kind == rtl1.TYPE_RESPONSE


def _osd_capture(stem: str = 'osd-acked-1M') -> tuple[str, list[rtl1.Frame]]:
    """The ready line and the frames of a recorded acknowledged `osd -a`; its baud handshake lines are left out.

    The default is the closed menu on firmware 1.99.21; `osd-menu-open` and `osd-menu-open-snes` are a menu page,
    and `osd-status` the status overlay, recorded on firmware 1.99.26. `osd2` is the second text plane, what an
    acknowledged `osd2 -a` gave on firmware 1.99.26, with the same transfer shape.
    """
    raw = (FIXTURES / f'{stem}.raw').read_bytes()
    start = raw.index(rtl1.MAGIC)
    ready = next(line for line in raw[:start].decode('latin-1').split('\n') if ' ready ' in line)
    return ready, rtl1.Decoder().feed(raw[start:])


class FakeRT4K:
    """The unit as the package sees it: a tty that answers lines from a table and records what it is sent.

    `put <size> <sha256> <path>` is answered `put ready nonce=0x...`, and data frames (type 3) are then taken in
    sequence until an empty one, when the size and digest are checked: the file is stored and the unit says
    `put done`, or it says `put fail: size/sha mismatch`. A frame out of sequence draws a NAK frame with
    `[COM] put fail: seq` on the same line. Lines sent during an upload are swallowed. An abort does nothing on the
    unit (firmware 1.99.26), which then gives up as it does after silence, with a NAK frame (payload 06) and
    `[COM] put timeout` on the same line; the fake, which has no clock, says that at once. A file for a folder that is
    not there is taken whole, then stored as `/.rtl1up.tmp`, with `put err: rename failed (...)` (1.99.26). A data frame that comes
    when no upload runs is taken as a late abort is, which for this frame type is an assumption. What the unit does
    with a data frame of another nonce during an upload was not measured: the fake ignores it.

    An abort frame (type 6) is answered as an RT4K Pro on firmware 1.99.26 answered it (measured on 2026-12-11, on a
    ranged `get` of a large file at 1,000,000 baud, aborted after 0, 3, 3 and 40 acknowledged frames):

    - During a transfer the unit does not echo the frame. It finishes the data frame it was sending and prints one
      line, `[COM] get aborted`; the next command is answered as usual. The fake sends each frame whole when the
      previous one is acknowledged, so the frame that a client's abort overtakes is already on the line when the abort
      is read, and the fake prints the line after it. `get` was measured on 2026-12-11 and `sget -a` the same way on
      firmware 1.99.26, which answered `[COM] get aborted` too; for `osd` and `osd2` the fake assumes the same shape,
      `[COM] osd aborted`.
    - With no transfer running the unit prints nothing, takes the frame for the start of a command line, and
      answers the next line written with `Bad Command: ` and the frame's bytes up to the first NUL, where a C string
      ends; that line is lost, and the one after it is answered normally. The fake does not end the line at a line
      feed that the frame may hold, which the device may.

    Attributes:
        replies: Wire line to the lines sent back, exactly as sent (the prefix included); each ends in a bare
            newline on the wire. Loaded from the captures; a test may add to it or change it.
        files: File contents by path, for the transfers later tests drive. A key that ends in `/`, with no content, is
            a folder. `stat` answers from it unless `replies` has the line.
        block: The live settings block, zeros until a test sets it; `peek` serves it, `poke` writes it and `sget -a`
            sends it whole.
        osd: The ready line and frames an acknowledged `osd -a` sends, recorded from the unit.
        firmware: The version `ver` reports.
        rate: The speed the unit listens and talks at; bytes sent at any other speed are lost. Changed by the
            `baud <n>` handshake, and by a test to leave the unit where a dead transfer left it.
        faults: What goes wrong, set per test.
        written: Every byte received.
        lines: The text lines received, in order, without their terminator.
        frames: The RTL1 frames received, in order.
    """

    def __init__(self) -> None:
        """Open a pty pair, load the captured replies and set the slave to raw mode."""
        self.replies = {line: _capture(stem, skip) for stem, (line, skip) in _CAPTURES.items()}
        self.files: dict[str, bytes] = {}
        self.block = bytearray(BLOCK_SIZE)
        self.osd = _osd_capture()
        self.firmware = '1.99.21'
        self.rate = 2000000
        self.faults = Faults()
        self.written = b''
        self.lines: list[str] = []
        self.frames: list[rtl1.Frame] = []
        self._master, self._slave = _open_pty()
        self._buffer = b''
        self._link = _Link()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @property
    def baud(self) -> int:
        """The speed the client set on the line, as the pty reports it; 0 if it is not one the package uses."""
        return _SPEEDS.get(termios.tcgetattr(self._slave)[5], 0)

    def idle(self, heard: int) -> bool:
        """Whether the unit has taken in all `heard` bytes the client has written and has nothing left to do with them."""
        return not self._link.busy and len(self.written) == heard

    @property
    def running(self) -> bool:
        """Whether the responder thread is alive."""
        return self._thread is not None and self._thread.is_alive()

    def _answer(self, line: str) -> None:
        """Send what the unit sends for a line, unless it is set to be silent or to babble."""
        if self.faults.babble:
            while not self._stop.is_set():
                self._send((f'{PREFIX}babble\n' * 64).encode('latin-1'))
        elif self._link.asleep is not None:
            self._sleeping(line)
        elif not self.faults.silent and not self._transfer(line):
            if self.faults.eio:
                self._unplug()
            else:
                self._send(self._reply(line))

    def _baud(self, line: str) -> list[str]:
        """The handshake: `baud <n>` switches the unit's speed at once and `baud ok` confirms it."""
        lines = []
        if line == 'baud ok':
            if self._link.previous is None:
                lines = [f'{PREFIX}no baud switch pending']
            elif self.faults.confirm:
                lines = [f'{PREFIX}baud confirmed {self.rate}']
            else:
                self.rate = self._link.previous
            self._link.previous = None
        else:
            self._link.previous = self.rate
            self.rate = int(line.split()[1])
            lines = [f"{PREFIX}baud switching to {self.rate} -- send 'baud ok' within 5000 ms"]
        return lines

    def _begin(self, verb: str, ready: str, nonce: int, frames: list[rtl1.Frame]) -> None:
        """Send a ready line and the first frame of an acknowledged transfer; each later one waits for an ACK."""
        if self.faults.corrupt_sha > 0:
            self.faults.corrupt_sha -= 1
            last = frames[-1]
            frames = [*frames[:-1], rtl1.Frame(last.nonce, last.kind, last.seq, bytes(len(last.payload)), True)]
        if self.faults.frames.seq_gap and len(frames) > 1:
            gapped = frames[1]
            frames = [
                frames[0],
                rtl1.Frame(gapped.nonce, gapped.kind, gapped.seq + 1, gapped.payload, True),
                *frames[2:],
            ]
        if self.faults.bad_nonce is not None:
            ready = re.sub(r' nonce=\S+', f' nonce={self.faults.bad_nonce}' if self.faults.bad_nonce else '', ready)
        self._link.send = _Send(nonce, frames, verb)
        self._send(f'{ready}\n'.encode('latin-1'))
        if self.faults.eio:
            self._unplug()
        else:
            self._next_frame()

    def _block(self, line: str) -> list[str]:
        """What the unit says to a line about its live block, as it said it; nothing for any other line.

        `peek` sends rows of 32 bytes, `poke` says `poke ok <count> @ <offset>` and `apply full` says `apply full ok`,
        as recorded from an RT4K Pro on firmware 1.99.26 (`peek 025B4 01`, `poke ok 1 @ 9652`).
        """
        peek, poke = _PEEK.fullmatch(line), _POKE.fullmatch(line)
        lines: list[str] = []
        if peek:
            offset = int(peek.group(1), 16)
            data = bytes(self.block[offset : offset + int(peek.group(2))])
            lines = [
                f'{PREFIX}peek {offset + at:05X} {data[at : at + 32].hex().upper()}' for at in range(0, len(data), 32)
            ]
        elif poke:
            offset, data = int(poke.group(1), 16), bytes.fromhex(poke.group(2))
            if self.faults.poke_sticks:
                self.block[offset : offset + len(data)] = data
            lines = [f'{PREFIX}poke ok {len(data)} @ {offset}']
        elif line == 'apply full':
            lines = [f'{PREFIX}apply full ok']
        return lines

    def _change(self, line: str) -> list[str]:
        """What the unit says to `mv`, `rm`, `mkdir` and `prof save`, in its words on 1.99.26, and what each does.

        Nothing for any other line. That `mv` into a folder that is not there is answered `NOSUCH` is assumed; it was
        not measured.
        """
        said = []
        if moved := _MV.fullmatch(line):
            said = [f'mv {self._move(moved.group(2), moved.group(3), bool(moved.group(1)))}']
        elif removed := _RM.fullmatch(line):
            said = [f'rm {self._remove(removed.group(1))}']
        elif made := _MKDIR.fullmatch(line):
            said = [f'mkdir {self._make(made.group(1))}']
        elif saved := _PROF_SAVE.fullmatch(line):
            said = [f'prof save {self._save(saved.group(1))}']
        return [PREFIX + text for text in said]

    def _consume(self) -> None:
        """Handle every complete frame or line in the buffer."""
        progress = True
        while progress and self._buffer:
            if self._buffer[:2] == rtl1.MAGIC or self._buffer == rtl1.MAGIC[:1]:
                progress = self._consume_frame()
            else:
                progress = self._consume_line()

    def _consume_frame(self) -> bool:
        """Record one frame if it is all here; drop the magic if its length cannot be a frame's."""
        progress = False
        if len(self._buffer) >= rtl1.HEADER_LENGTH:
            length = int.from_bytes(self._buffer[4:6], 'little')
            end = rtl1.HEADER_LENGTH + length + rtl1.CRC_LENGTH
            if length > rtl1.MAX_PAYLOAD:
                self._buffer = self._buffer[len(rtl1.MAGIC) :]
                progress = True
            elif len(self._buffer) >= end:
                arrived = rtl1.Decoder().feed(self._buffer[:end])
                self.frames.extend(arrived)
                for frame in arrived:
                    self._heard(frame)
                self._buffer = self._buffer[end:]
                progress = True
        return progress

    def _consume_line(self) -> bool:
        """Answer one line if its terminator is here; a bare terminator is not a line."""
        ends = [self._buffer.find(terminator) for terminator in (b'\r', b'\n') if terminator in self._buffer]
        progress = bool(ends)
        if progress:
            end = min(ends)
            line = self._buffer[:end].decode('latin-1')
            self._buffer = self._buffer[end + 1 :]
            if line:
                self.lines.append(line)
                if self._link.deaf:
                    self.release()  # the line is dropped: the unit was busy closing the transfer
                elif self._link.stray:
                    self._swallow()
                elif self._link.put is None:  # a unit in the middle of an upload swallows a line
                    self._answer(line)
        return progress

    def _fwup(self, line: str) -> list[str]:
        """What the unit says to `fwup check`, in its words on 1.99.26; nothing for any other line."""
        lines: list[str] = []
        if line == 'fwup check':
            self._link.token = os.urandom(4).hex()
            lines = [f'{PREFIX}fwup ok version={self.faults.writes.staged} token={self._link.token}']
        return lines

    def _has_parent(self, path: str) -> bool:
        """Whether the folder a name would be in is there; the root always is."""
        folder = path.rsplit('/', 1)[0]
        return not folder or f'{folder}/' in self.files

    def _heard(self, frame: rtl1.Frame) -> None:
        """React to a frame from the client: an ACK of the last frame sent releases the next one."""
        state = self._link.send
        if self._link.put is not None:
            self._uploading(self._link.put, frame)
        elif state is not None and frame.kind == rtl1.TYPE_ACK and frame.nonce == state.nonce:
            if frame.seq == state.frames[state.sent - 1].seq:
                self._next_frame()
        elif frame.kind == rtl1.TYPE_ABORT and state is not None:
            self._link.send = None
            self._send(f'{PREFIX}{state.verb} aborted\n'.encode('latin-1'))
        elif state is None and frame.kind in (rtl1.TYPE_ABORT, rtl1.TYPE_DATA):
            # No transfer is running: the frame starts a command line, which the next line written ends.
            self._link.stray = rtl1.encode_frame(frame.nonce, frame.kind, frame.seq, frame.payload).split(b'\x00')[0]

    def _make(self, path: str) -> str:
        """Make a folder, if the name is free and its parent is there."""
        if path in self.files or f'{path}/' in self.files:
            said = 'err=64 EXIST'
        elif not self._has_parent(path):
            said = 'err=2 NOSUCH'
        else:
            self.files[f'{path}/'] = b''
            said = 'ok'
        return said

    def _move(self, source: str, target: str, force: bool) -> str:
        """Rename a file, or a folder with all that is in it; `force` overwrites a file at the target."""
        names = [name for name in self.files if name == source or name.startswith(f'{source}/')]
        if not names or not self._has_parent(target):
            said = 'err=2 NOSUCH'
        elif f'{target}/' in self.files or target in self.files and not force:
            said = 'err=64 EXIST'
        else:
            for name in names:
                self.files[target + name[len(source) :]] = self.files.pop(name)
            said = 'ok'
        return said

    def _next_frame(self) -> None:
        """Send the next frame of the transfer, or end it when every frame has been sent and acknowledged."""
        state = self._link.send
        stalled = state is not None and state.sent == self.faults.stall_after
        if stalled:
            self.faults.stall_after = None
        # A transfer whose frames end without a response frame is one the unit has not finished: it waits for the client.
        unfinished = state is not None and state.sent == len(state.frames) and not _has_response(state)
        if state is not None and (stalled or unfinished or self.faults.frames.trickle):
            pass  # nothing more is sent; the client has to give up
        elif state is not None and state.sent < len(state.frames):
            frame = state.frames[state.sent]
            state.sent += 1
            data = rtl1.encode_frame(frame.nonce, frame.kind, frame.seq, frame.payload)
            if self.faults.frames.bad_crc and state.sent == 2:
                data = data[:-1] + bytes([data[-1] ^ 0xFF])
            if self.faults.done.joined and state.sent == len(state.frames) and not self.faults.done.omit:
                data += f'{PREFIX}{self.faults.done.word or state.verb} done\n'.encode('latin-1')
                state.closed = True
            self._send(data)
        else:
            self._link.send = None
            self._finish(state)

    def _end_upload(self, said: str, expected: Optional[int] = None) -> None:
        """End the upload with a line.

        Args:
            said: The line.
            expected: When set, a NAK frame numbered with this, the frame expected next, stands before the line.
        """
        # The payload 06 was measured for a timeout; what a sequence error carries was not.
        head = b'' if expected is None else rtl1.encode_frame(NONCE, rtl1.TYPE_NAK, expected & 0xFF, b'\x06')
        self._link.put = None
        self._send(head + f'{PREFIX}{said}\n'.encode('latin-1'))

    def _finish(self, state: Optional[_Send]) -> None:
        """Close a completed transfer with the unit's `<verb> done` line, as recorded after its last frame."""
        if state is not None and not self.faults.done.omit and not state.closed:
            line = f'{PREFIX}{self.faults.done.word or state.verb} done\n'.encode('latin-1')
            if self.faults.done.deaf:
                self._link.owed, self._link.deaf = line, True
            else:
                self._send(line)

    def _remove(self, path: str) -> str:
        """Delete a file, or a folder that is empty."""
        folder = f'{path}/'
        if path in self.files:
            del self.files[path]
            said = 'ok'
        elif any(name.startswith(folder) and name != folder for name in self.files):
            said = 'err=70 NOTEMPTY'
        elif folder in self.files:
            del self.files[folder]
            said = 'ok'
        else:
            said = 'err=2 NOSUCH'
        return said

    def _reply(self, line: str) -> bytes:
        """What the unit sends for a line."""
        if line == 'baud ok' or _BAUD.fullmatch(line):
            lines = self._baud(line)
        elif self._link.token and line == f'fwup go {self._link.token}':
            # Invented: it says nothing and its port goes. A unit printed a line and NULs, and its port stayed: that is
            # a case of its own in test_writes_fwup.py.
            self._restart()
            lines = []
        elif self._snapping(line):
            lines = self._snap(line)
        elif line == 'ver':
            lines = [f'{PREFIX}RT4KPRO, FW Version: {self.firmware}', f'{PREFIX}Build tag: {BUILD_TAG}']
        else:
            lines = (
                self.replies[line]
                if line in self.replies
                else self._stat(line)
                or self._change(line)
                or self._block(line)
                or self._fwup(line)
                or [f'{PREFIX}Bad Command: {line}']
            )
        return ('\n'.join(lines) + '\n').encode('latin-1') if lines else b''

    def _restart(self) -> None:
        """Restart after `fwup go`: the port goes away and, unless never_back, a new one appears under the same names.

        The new pair is in place before the old one is closed, so a client that sees the port go finds the new one.
        """
        writes = self.faults.writes
        if writes.never_back:
            self._unplug()
            return
        old = (self._master, self._slave)
        self._master, self._slave = _open_pty()
        self.firmware = writes.returns or writes.staged
        self.rate = 2000000
        self._buffer = b''
        self._link = _Link(busy=True, node=self._link.node)
        dev, sys_tty = self._link.node
        node = os.ttyname(self._slave)
        number = os.stat(node).st_rdev
        (Path(sys_tty) / 'ttyUSB0' / 'dev').write_text(f'{os.major(number)}:{os.minor(number)}\n')
        new = Path(dev) / 'rt4k-serial.new'
        new.symlink_to(node)
        os.replace(new, Path(dev) / 'rt4k-serial')
        for descriptor in old:
            os.close(descriptor)

    def _save(self, name: str) -> str:
        """Write a profile of the size one had on 1.99.26, over a file of that name, if its folder is there."""
        path = f'/profile/{name}'
        there = self._has_parent(path)
        if there:
            self.files[path] = bytes(PROFILE_BYTES)
        return 'ok' if there else 'fail'

    def _send(self, data: bytes) -> None:
        """Write to the client, waiting for it to read when the pty is full, but not past stop()."""
        while data and not self._stop.is_set():
            if select.select([], [self._master], [], POLL_S)[1]:
                data = data[os.write(self._master, data) :]

    def _serve(self) -> None:
        """The responder thread: read, record, answer, until stopped or unplugged."""
        while not self._stop.is_set() and self._master >= 0:
            if self.faults.frames.trickle and self._link.send is not None:
                self._send(b'\x00')
            if select.select([self._master], [], [], POLL_S)[0]:
                self._link.busy = True
                data = os.read(self._master, 65536)
                self.written += data
                if self.baud == self.rate:
                    self._buffer += data
                    self._consume()
                else:
                    self._buffer = b''  # the line is at another speed: only noise reaches the unit
                self._link.busy = False

    def _serve_get(self, offset: int, length: int, path: str) -> None:
        """Answer a ranged `get` from the files: one window, or the unit's error for a file that is not there."""
        if path in self.files:
            content = self.files[path]
            size = length if self.faults.window_size is None else self.faults.window_size
            data = content[offset : offset + size]
            said = offset if self.faults.window_offset is None else self.faults.window_offset
            total = len(content) if self.faults.claim_total is None else self.faults.claim_total
            ready = f'{PREFIX}get ready off={said} len={len(data)} total={total} nonce=0x{NONCE:04X}'
            self._begin('get', ready, NONCE, _window_frames(data))
        else:
            self._send(f'{PREFIX}get err: cannot open {path}\n'.encode('latin-1'))

    def _serve_put(self, size: int, digest: str, path: str) -> None:
        """Answer a `put` line and wait for the file's frames."""
        self._link.put = _Put(size, digest, path)
        self._send(f'{PREFIX}put ready nonce=0x{NONCE:04X}\n'.encode('latin-1'))

    def _serve_sget(self) -> None:
        """Answer `sget -a` with the live block whole; the unit closes and aborts it as it does a `get`."""
        size = len(self.block) if self.faults.claim_total is None else self.faults.claim_total
        ready = f'{PREFIX}sget ready size={size} ver=109 nonce=0x{NONCE:04X}'
        self._begin('get', ready, NONCE, _window_frames(bytes(self.block)))

    def _sleeping(self, line: str) -> None:
        """An asleep unit hears one line: `pwr on` wakes it; nothing else is answered."""
        if line == 'pwr on':
            said, self._link.asleep = self._link.asleep, None
            self._send(f'{PREFIX}{said}\n'.encode('latin-1'))

    def _snap(self, line: str) -> list[str]:
        """The unit's capture dialogue.

        `snap 1|2` saves a picture and says its name and `snap` says how far the capture is, as the unit answered them.
        """
        taken = _SNAP.fullmatch(line)
        if taken:
            name = f'snap {self._link.snaps}.png'
            width, height = self.faults.snap.size
            self.files[f'/screenshots/{name}'] = pngs.stored_png(pngs.pixels(width, height), self.faults.snap.hdr)
            self._link.snaps += 1
            self._link.polls = self.faults.snap.polls
            lines = [f'{PREFIX}snap: {name} {width}x{height}']
        else:
            busy = self._link.polls > 0 or self.faults.snap.busy
            self._link.polls = max(0, self._link.polls - 1)
            lost = 0 if busy else self.faults.snap.lost
            lines = [
                f'{PREFIX}snap state {2 if busy else 0} row {100 if busy else self.faults.snap.size[1]} lost {lost}'
            ]
        return lines

    def _snapping(self, line: str) -> bool:
        """Whether a line is answered by the capture dialogue and not from the reply table.

        The `snap` status is, once a capture was taken or the unit is set to be busy; `snap 1|2` always is, unless a
        test has scripted that line.
        """
        dialogue = bool(_SNAP.fullmatch(line)) and line not in self.replies
        return dialogue or line == 'snap' and (self._link.snaps > 0 or self.faults.snap.busy)

    def _stat(self, line: str) -> list[str]:
        """What the unit says to `stat`, in its words on firmware 1.99.26; nothing for any other line."""
        found = _STAT.fullmatch(line)
        path = found.group(1) if found else ''
        if path in self.files:
            said = f'stat t=F sz={len(self.files[path])} mt=1577836800 at=0x20 nm={path}'
        elif f'{path}/' in self.files:
            said = f'stat t=D sz=0 mt=1577836800 at=0x10 nm={path}'
        else:
            said = 'stat err=2 NOSUCH'
        return [PREFIX + said] if found else []

    def _store(self, put: _Put) -> str:
        """Keep a file whose frames have all come, if it can be kept, and give the unit's word on it."""
        folder = put.path.rsplit('/', 1)[0]
        if len(put.data) != put.size or hashlib.sha256(put.data).hexdigest() != put.digest:
            said = 'put fail: size/sha mismatch'
        elif folder and f'{folder}/' not in self.files and put.path not in self.files:
            self.files['/.rtl1up.tmp'] = bytes(put.data)
            said = 'put err: rename failed (upload kept at 0:/.rtl1up.tmp)'
        else:
            self.files[put.path] = bytes(put.data)
            said = 'put done'
        return said

    def _swallow(self) -> None:
        """End the command line that an abort frame began: the unit refuses it, and the line just written is lost."""
        stray, self._link.stray = self._link.stray, b''
        self._send(f'{PREFIX}Bad Command: '.encode('latin-1') + stray + b'\n')

    def _transfer(self, line: str) -> bool:
        """Start an acknowledged transfer if the line asks for one the fake serves; False if it does not."""
        found, put = _GET.fullmatch(line), _PUT.fullmatch(line)
        started = line not in self.replies and (
            line in ('osd -a', 'osd2 -a', 'sget -a') or found is not None or put is not None
        )
        if started and put is not None:
            self._serve_put(int(put.group(1)), put.group(2), put.group(3))
        elif started and line == 'sget -a':
            self._serve_sget()
        elif started and found is None:
            # The unit names `osd` in the line that closes an `osd2 -a` too.
            ready, frames = self.osd if line == 'osd -a' else _osd_capture('osd2')
            self._begin('osd', ready, frames[0].nonce, frames)
        elif started and found is not None:
            self._serve_get(int(found.group(1)), int(found.group(2)), found.group(3))
        return started

    def _unplug(self) -> None:
        """Close the master end of the pty, so the client's reads fail with EIO."""
        os.close(self._master)
        self._master = -1

    def _uploading(self, put: _Put, frame: rtl1.Frame) -> None:
        """Take one frame of a file, or what comes instead of one."""
        faults = self.faults.writes
        if faults.unplug:
            self._link.put = None
            self._unplug()
        elif frame.kind == rtl1.TYPE_ABORT and faults.silent_after_ready:
            self._link.put = None
        elif frame.kind == rtl1.TYPE_ABORT:
            self._end_upload('put timeout', put.frames)
        elif frame.kind == rtl1.TYPE_DATA and frame.nonce == NONCE and not faults.silent_after_ready:
            put.frames += 1
            if put.frames == faults.nak_at or frame.seq != (put.frames - 1) & 0xFF or not frame.crc_ok:
                self._end_upload('put fail: seq', put.frames - 1)
            elif put.frames == faults.timeout_after:
                self._end_upload('put timeout', put.frames)
            elif frame.payload:
                put.data += frame.payload
            elif not faults.no_done:
                said = self._store(put)
                self._end_upload(faults.done_says or said)

    def sleep(self, says: str = POWER_ON) -> None:
        """Put the unit to sleep: it answers nothing, whatever the speed, but `pwr on`, which it answers with `says`."""
        self._link.asleep = says

    def release(self) -> None:
        """Print the closing line a deaf unit owes, if it owes one: what the unit does once the client has waited."""
        owed, self._link.owed, self._link.deaf = self._link.owed, b'', False
        self._send(owed)

    def attach(self, dev: str, sys_tty: str) -> None:
        """Appear as the unit: a renamed node in dev and the sysfs entries find_tty reads.

        Args:
            dev: The directory standing in for /dev.
            sys_tty: The directory standing in for /sys/class/tty; its USB parent goes beside it.
        """
        node = Path(os.ttyname(self._slave))
        usb = Path(sys_tty + '-usb') / '1-1'
        device = usb / '1-1:1.0' / 'ttyUSB0'
        device.mkdir(parents=True)
        (usb / 'idVendor').write_text('0403\n')
        (usb / 'idProduct').write_text('6001\n')
        entry = Path(sys_tty) / 'ttyUSB0'
        entry.mkdir()
        number = node.stat().st_rdev
        (entry / 'dev').write_text(f'{os.major(number)}:{os.minor(number)}\n')
        (entry / 'device').symlink_to(device)
        (Path(dev) / 'rt4k-serial').symlink_to(node)
        self._link.node = (dev, sys_tty)

    def start(self) -> None:
        """Start answering."""
        self._thread = threading.Thread(target=self._serve, name='fake-rt4k', daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop the thread and close both ends of the pty; safe to call twice."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
            self._thread = None
        for descriptor in (self._master, self._slave):
            if descriptor >= 0:
                os.close(descriptor)
        self._master = self._slave = -1
