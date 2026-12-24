"""Screenshots: the unit saves a picture of its input or output to its card, and this reads it back.

The unit writes an uncompressed PNG: one `IDAT` whose zlib stream is one stored block for each row, so the
bytes of any row sit at an offset worked out from the header. That is what lets a band of rows, or a scaled
copy, be read without reading the whole file.
"""

from __future__ import annotations

import re
import struct
import time
import zlib
from dataclasses import dataclass
from typing import Optional

from party_line import api
from party_line import commands
from party_line import firmware
from party_line import port
from party_line import session

HEAD_BYTES = 256
MAX_DIMENSION = 8192
MAX_STEP = 16
SNAP_MAX_S = 900
SNAP_POLL_S = 2.0
SNAP_REPLY_S = 2.0

Rows = Optional[tuple[int, int]]

_BLOCK_HEADER = 5
_CHUNK_OVERHEAD = 12
_CICP = b'\x09\x10\x00\x01'
_CICP_CHUNK = 16
_FAILURES = (commands.ValidationError, port.PortError, session.SessionError, OSError)
_FILTER_BYTE = 1
_IHDR_END = 33
_IHDR_LENGTH = 13
_PIXELS_AT = _BLOCK_HEADER + _FILTER_BYTE
_NAME_OK = re.compile(r'(?![. ])[A-Za-z0-9 _.-]{1,64}\.png', re.IGNORECASE)
_SIGNATURE = b'\x89PNG\r\n\x1a\n'
_NAME = 'shot'
_SLOTS = {'input': '1', 'output': '2'}
_ZLIB_HEADER = 2


@dataclass(frozen=True)
class _Keep:
    """What is to be done with a capture once it is made: where to save it, which part, and whether to remove it."""

    out: Optional[str]
    rows: Rows
    step: int
    remove: bool
    sdr: bool = False


@dataclass(frozen=True)
class Header:
    """What the first bytes of a capture say about the rest.

    Attributes:
        width: Pixels in a row.
        height: Rows.
        idat: Where the first byte of the zlib stream is.
        hdr: Whether the capture carries the `cICP` chunk of an HDR picture.
    """

    width: int
    height: int
    idat: int
    hdr: bool


def _average(row: bytes, step: int) -> bytes:
    """A row with each run of `step` pixels replaced by its per-channel integer mean; the last run may be shorter.

    Averaging, not keeping one pixel in `step`: that lands on the same phase of a CRT-mask picture every time and
    draws vertical stripes over it.
    """
    channels = [row[channel::3] for channel in range(3)]
    runs = [
        [sum(found[at : at + step]) // len(found[at : at + step]) for at in range(0, len(found), step)]
        for found in channels
    ]
    return bytes(value for pixel in zip(*runs) for value in pixel)


def _busy(found: commands.Data) -> api.Result:
    """The Result for a unit that is already capturing."""
    message = f'a capture is already running: state {found["state"]}, row {found["row"]}'
    return api.Result(_NAME, False, error={'code': api.REFUSED, 'message': message})


def _pixels(row: bytes, width: int) -> bytes:
    """The pixel bytes of a row as stored, once its block header and filter byte are known to be what is expected.

    Raises:
        session.SessionError: If the block is compressed, its length is not one filtered row, its check value is
            wrong, or the row uses a filter: the pixels would not be the ones stored.
    """
    block, length, check, flter = row[0], int.from_bytes(row[1:3], 'little'), int.from_bytes(row[3:5], 'little'), row[5]
    if block & 0x06 or length != 1 + width * 3 or check != ~length & 0xFFFF or flter != 0:
        raise session.SessionError(
            f'a row is not stored as one unfiltered block: block {block:#04x}, length {length}, check {check:#06x}, filter {flter}'
        )
    return row[_PIXELS_AT:]


def _read(link: session.Session, path: str, header: Header, ranges: list[tuple[int, int]]) -> list[bytes]:
    """Read these ranges of the capture in one stay at the transfer speed, each exactly as long as asked.

    Raises:
        session.SessionError: If a range comes back shorter, or the unit's size for the file is not the header's.
    """
    got = link.fetch_ranges(commands.BY_NAME['get'], path, ranges)
    if got.total != str(file_size(header)):
        raise session.SessionError(f'{path} is {got.total!r} bytes by the unit, not the {file_size(header)} it has')
    for (offset, length), part in zip(ranges, got.parts):
        if len(part) != length:
            raise session.SessionError(f'read {len(part)} bytes at {offset} of {path}, not the {length} asked for')
    return got.parts


def _capture(link: session.Session, slot: str, keep: _Keep) -> api.Result:
    """Start a capture, and finish it; a failure on the way says where the capture is."""
    path, taken = _started(link, slot)
    try:
        return _finished(link, path, taken, keep)
    except _FAILURES as error:
        return _stranded(path, error)


def _checked_idat(head: bytes, start: int) -> None:
    """Refuse a zlib stream that is not made of stored blocks.

    Raises:
        ValueError: If the first bytes of it are not in the head, are not a zlib header, or start a block that is
            compressed.
    """
    if len(head) < start + _ZLIB_HEADER + 1:
        raise ValueError('the picture header ends before the picture data')
    if head[start] != 0x78 or head[start + _ZLIB_HEADER] & 0x06:
        raise ValueError('the picture is not stored in uncompressed blocks')


def _checked_range(rows: Rows, step: int) -> None:
    """Refuse rows or a step that no picture could take.

    Raises:
        commands.ValidationError: If the step is not 1 to MAX_STEP, or the rows are not 0 <= first < last <= MAX_DIMENSION.
    """
    if not 1 <= step <= MAX_STEP:
        raise commands.ValidationError(f'step runs from 1 to {MAX_STEP}: {step}')
    if rows is not None and not 0 <= rows[0] < rows[1] <= MAX_DIMENSION:
        raise commands.ValidationError(
            f'rows are FIRST:LAST with 0 <= FIRST < LAST <= {MAX_DIMENSION}: {rows[0]}:{rows[1]}'
        )


def _chunk(kind: bytes, data: bytes) -> bytes:
    """One PNG chunk: length, type, data and the checksum of the type and data."""
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xFFFFFFFF)


def _conversation(link: session.Session, slot: str, keep: _Keep) -> api.Result:
    """What `take` does on the open session, once its arguments are known to be good."""
    if not firmware.supports_shot(link.firmware):
        return _unsupported(link)
    state = _state(link)
    return _busy(state) if state['state'] != 0 else _capture(link, slot, keep)


def _dimensions(head: bytes) -> tuple[int, int]:
    """The width and height of a picture from the start of its head.

    Raises:
        ValueError: If the head is not that of an 8-bit RGB picture without interlacing, or a side is out of range.
    """
    if len(head) < _IHDR_END or head[:8] != _SIGNATURE or head[8:16] != struct.pack('>I', _IHDR_LENGTH) + b'IHDR':
        raise ValueError('not a PNG')
    width, height, depth, kind, _, _, interlace = struct.unpack('>IIBBBBB', head[16:29])
    if (depth, kind, interlace) != (8, 2, 0):
        raise ValueError(f'expected 8-bit RGB without interlacing: depth {depth}, type {kind}, interlace {interlace}')
    if not (1 <= width <= MAX_DIMENSION and 1 <= height <= MAX_DIMENSION):
        raise ValueError(f'the picture is {width}x{height}; sides run from 1 to {MAX_DIMENSION}')
    return width, height


def _expanded(data: memoryview, width: int, height: int) -> bytes:
    """The filtered rows of a zlib stream, which must be exactly the rows of a picture of this size.

    No more than one byte past that size is ever expanded, so a damaged file cannot fill the memory.

    Raises:
        ValueError: If the stream does not end after exactly the rows, or a row uses a filter.
        zlib.error: If the stream is damaged.
    """
    stride = 1 + width * 3
    size = height * stride
    unpacker = zlib.decompressobj()
    raw = unpacker.decompress(data, size + 1)
    if len(raw) != size or not unpacker.eof:
        raise ValueError(f'the picture data is not the {size} bytes of its {height} rows')
    if any(raw[::stride]):
        raise ValueError('a row of the picture uses a filter')
    return raw


def _finished(link: session.Session, path: str, taken: commands.Data, keep: _Keep) -> api.Result:
    """Wait for the capture, keep the picture if there is a file for it, and then remove the capture if asked.

    The `rm` is sent only once the picture is fetched and written, and only for the capture this run took. When a
    viewing copy is wanted, the picture's bytes go back in the Result's `content`, for `_viewed` once the port is
    given back.
    """
    status = _waited(link)
    if status['lost']:
        raise session.SessionError(f'the unit lost {status["lost"]} rows of the capture')
    picture = b''
    if keep.out is not None:
        picture = fetch_picture(link, path, keep.rows, keep.step)
        api.save(keep.out, picture)
    failed = _removed(link, path, keep.out) if keep.remove else None
    data = {
        'path': path,
        'width': taken['width'],
        'height': taken['height'],
        'saved': keep.out,
        'sdr': None,
        'removed': keep.remove and failed is None,
    }
    result = api.Result(_NAME, failed is None, data, [path], content=picture if keep.sdr else b'')
    if failed is not None:
        said = api.failure(_NAME, failed)
        message = f'the picture is saved in {keep.out}, but the capture was not removed: {failed}'
        result.raw = [path, *said.raw]
        result.error = {'code': (said.error or {})['code'], 'message': message}
    return result


def _framed(width: int, height: int, stream: bytes, hdr: bool) -> bytes:
    """An 8-bit RGB PNG around a zlib stream of filtered rows, with the `cICP` chunk of an HDR picture if `hdr`."""
    header = struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)
    return b''.join([
        _SIGNATURE,
        _chunk(b'IHDR', header),
        _chunk(b'cICP', _CICP) if hdr else b'',
        _chunk(b'IDAT', stream),
        _chunk(b'IEND', b''),
    ])


def _laid_out(path: str, head: bytes, total: str) -> Header:
    """The layout of a capture from its first bytes, once the unit's own size for the file agrees with it.

    Raises:
        session.SessionError: If the head is not a stored capture, or the file is not the length its header implies.
    """
    try:
        header = parse_header(head[:HEAD_BYTES])
    except ValueError as error:
        raise session.SessionError(f'{path} is not a capture laid out as the unit writes one: {error}') from error
    expected = file_size(header)
    if total != str(expected):
        raise session.SessionError(f'{path} is {total!r} bytes by the unit, not the {expected} its header implies')
    return header


def _marked(png: bytes) -> tuple[Optional[bytes], Optional[memoryview]]:
    """The body of a picture's `cICP` chunk, or None, and the body of its `IDAT` chunk, not copied, or None.

    A second `IDAT` is refused as it is met, so a file of many chunks cannot fill the memory. A chunk cut short gives
    what there is of it; a cut picture is found when its data is expanded.

    Raises:
        ValueError: If there is more than one `IDAT` chunk.
    """
    view = memoryview(png)
    position, cicp, data = _IHDR_END, None, None
    while position + 8 <= len(png):
        length, kind = struct.unpack('>I4s', png[position : position + 8])
        body = view[position + 8 : position + 8 + length]
        if kind == b'cICP':
            cicp = bytes(body)
        elif kind == b'IDAT':
            if data is not None:
                raise ValueError('the picture data is in more than one chunk')
            data = body
        position += length + _CHUNK_OVERHEAD
    return cicp, data


def _now() -> float:
    """The monotonic clock the wait for a capture reads; replaced in tests."""
    return time.monotonic()


def _removed(link: session.Session, path: str, saved: Optional[str]) -> Optional[Exception]:
    """Delete the capture from the card, once its picture is saved; what went wrong, if anything did.

    Raises:
        ValueError: If there is no saved picture: nothing is sent, as the capture may be the only copy.
    """
    if saved is None:
        raise ValueError('the capture is not removed unless its picture was saved')
    try:
        link.send(commands.BY_NAME['rm'], path, first=SNAP_REPLY_S)
    except _FAILURES as error:
        return error
    return None


def _rows_of(header: Header, rows: Rows) -> tuple[int, int]:
    """The rows to read, whole picture if none were named.

    Raises:
        commands.ValidationError: If the band reaches past the picture.
    """
    first, last = rows if rows is not None else (0, header.height)
    if last > header.height:
        raise commands.ValidationError(f'rows {first}:{last} reach past the picture, which has {header.height} rows')
    return first, last


def _shade(code: int, white: float) -> int:
    """The sRGB code of a PQ code, with `white` nits and above as white."""
    light = min(pq_nits(code) / white, 1.0)
    signal = 12.92 * light if light <= 0.0031308 else 1.055 * light ** (1 / 2.4) - 0.055
    return round(255 * signal)


def _sleep(seconds: float) -> None:
    """Wait; replaced in tests."""
    time.sleep(seconds)


def _started(link: session.Session, slot: str) -> tuple[str, commands.Data]:
    """Start a capture and say where it will be on the card, and what the unit said about it.

    Raises:
        session.SessionError: If the unit's answer lacks the file name or size, or names a file that is not one
            that can be read back, or whose name holds anything but letters, digits, spaces, dots, dashes and
            underscores.
    """
    taken = commands.parse_snap_take(link.send(commands.BY_NAME['snap-take'], slot, first=SNAP_REPLY_S).lines)
    if not {'file', 'width', 'height'} <= set(taken):
        raise session.SessionError('the unit did not say what the capture is called or how large it is')
    path = commands.SCREENSHOT_DIR + taken['file']
    try:
        commands.validate_screenshot_path(path)
    except commands.ValidationError as error:
        raise session.SessionError(f'the unit named a capture that is not a screenshot path: {path!r}') from error
    if _NAME_OK.fullmatch(taken['file']) is None:
        raise session.SessionError(f'the unit named a capture with a name that is not plain: {taken["file"]!r}')
    return path, taken


def _state(link: session.Session) -> commands.Data:
    """What `snap` says of the capture: its `state`, `row` and `lost`, all three.

    Raises:
        session.SessionError: If the unit's answer lacks one, or it is not a plain number.
    """
    found = commands.parse_snap_status(link.send(commands.BY_NAME['snap-status']).lines)
    if not {'state', 'row', 'lost'} <= set(found):
        raise session.SessionError('the unit did not say how the capture stands')
    return found


def _stranded(path: str, error: Exception) -> api.Result:
    """The failed Result for something that went wrong once the capture was made, which says where the capture is."""
    result = api.failure(_NAME, error)
    result.data['path'] = path
    if result.error is not None:
        result.error['message'] += f'; the capture is on the card at {path}'
    return result


def _unsupported(link: session.Session) -> api.Result:
    """The Result for a unit whose firmware has no `snap`."""
    message = f'firmware {link.firmware!r} cannot take a screenshot; 1.99.9 or later can'
    return api.Result(_NAME, False, error={'code': api.UNSUPPORTED, 'message': message})


def _viewed(result: api.Result, out: str) -> api.Result:
    """Make and save the viewing copy of the picture saved in `out`, whose bytes are the Result's `content`.

    The content is emptied. A picture that is not HDR gets no copy, and `data['sdr']` stays None. A copy that cannot
    be made (`protocol`) or written (`io`) fails the Result; one that had failed already keeps its code, and its
    message names both failures.
    """
    picture, result.content = result.content, b''
    copy = sdr_name(out)
    try:
        made = to_sdr(picture)
        if made is not None:
            api.save(copy, made)
            result.data['sdr'] = copy
    except (ValueError, zlib.error, OSError) as error:
        result.ok = False
        if result.error is None:
            code = api.IO if isinstance(error, OSError) else api.PROTOCOL
            result.error = {
                'code': code,
                'message': f'the picture is saved in {out}, but there is no SDR copy: {error}',
            }
        else:
            result.error['message'] += f'; and there is no SDR copy: {error}'
    return result


def _waited(link: session.Session) -> commands.Data:
    """Poll the capture every SNAP_POLL_S until the unit is idle.

    Raises:
        session.SessionError: If it is still running after SNAP_MAX_S, or the unit's answer cannot be read.
    """
    start = _now()
    while _now() - start < SNAP_MAX_S:
        _sleep(SNAP_POLL_S)
        found = _state(link)
        if found['state'] == 0:
            return found
    raise session.SessionError(f'the capture was still running after {SNAP_MAX_S} s')


def build_png(width: int, rows: list[bytes], hdr: bool) -> bytes:
    """Make an ordinary compressed 8-bit RGB PNG from rows of pixels.

    Args:
        width: Pixels in a row.
        rows: Each row's bytes, red, green and blue for every pixel, so `width * 3` bytes long.
        hdr: Whether to add the `cICP` chunk of an HDR picture.

    Returns:
        The PNG's bytes.

    Raises:
        ValueError: If there are no rows, too many, or a row is not `width` pixels, or the width is out of range.
    """
    if not (1 <= width <= MAX_DIMENSION and 1 <= len(rows) <= MAX_DIMENSION):
        raise ValueError(f'a picture of {width}x{len(rows)} is outside 1 to {MAX_DIMENSION} on a side')
    if any(len(row) != width * 3 for row in rows):
        raise ValueError(f'a row is not {width * 3} bytes')
    return _framed(width, len(rows), zlib.compress(b''.join(b'\x00' + row for row in rows), 6), hdr)


def fetch_picture(link: session.Session, path: str, rows: Rows, step: int) -> bytes:
    """Read a capture from the card: whole as the unit stored it, or a band of its rows, or a scaled copy.

    With neither rows nor a step, the whole file is read as it is. Otherwise the header is read, then only the rows
    asked for, in one more stay at the transfer speed: one read for a band and one for each kept row of a scaled copy; the picture is rebuilt as an
    ordinary PNG whose pixels are the per-channel means of each run of `step` source pixels, of every `step`th row.

    Args:
        link: The open session.
        path: The capture's path, '/screenshots/<name>.png'.
        rows: None, or the first row and the one after the last, as in `A:B`.
        step: How many pixels and rows make one: 1 to MAX_STEP.

    Returns:
        The PNG's bytes.

    Raises:
        commands.ValidationError: If the path, rows or step are not allowed, or the rows reach past the picture.
        session.SessionError: If the file is not a capture laid out as the unit writes one, or is not the length its
            header implies, or a read fails.
    """
    commands.validate_screenshot_path(path)
    _checked_range(rows, step)
    if rows is None and step == 1:
        whole = link.fetch(commands.BY_NAME['get'], path)
        header = _laid_out(path, whole.content, whole.ready.get('total', ''))
        if len(whole.content) != file_size(header):
            raise session.SessionError(f'read {len(whole.content)} bytes of {path}, not the {file_size(header)} it has')
        return whole.content
    first = link.fetch(commands.BY_NAME['get'], path, 0, HEAD_BYTES)
    header = _laid_out(path, first.content, first.ready.get('total', ''))
    start, end = _rows_of(header, rows)
    stride = row_stride(header.width)
    if step == 1:
        band = _read(link, path, header, [(row_offset(header, start) - _PIXELS_AT, (end - start) * stride)])[0]
        kept = [_pixels(band[at * stride : (at + 1) * stride], header.width) for at in range(end - start)]
    else:
        wanted = [(row_offset(header, y) - _PIXELS_AT, stride) for y in range(start, end, step)]
        kept = [_average(_pixels(part, header.width), step) for part in _read(link, path, header, wanted)]
    return build_png(len(kept[0]) // 3, kept, header.hdr)


def file_size(header: Header) -> int:
    """How long the whole capture is, from its header.

    Args:
        header: What `parse_header` found.

    Returns:
        The signature, the header chunk, the `cICP` chunk if there is one, the `IDAT` framing, every row and the end.
    """
    return (
        _IHDR_END
        + (_CICP_CHUNK if header.hdr else 0)
        + 8
        + _ZLIB_HEADER
        + header.height * row_stride(header.width)
        + 4
        + 4
        + _CHUNK_OVERHEAD
    )


def get(path: str, rows: Rows, step: int, wait_s: float = api.LOCK_WAIT_S) -> api.Result:
    """Read a screenshot from the card as `fetch_picture` does, in a conversation of its own.

    Args:
        path: The capture's path, '/screenshots/<name>.png'.
        rows: None, or the first row and the one after the last.
        step: How many pixels and rows make one: 1 to MAX_STEP.
        wait_s: How long to wait for another tool to finish with the port.

    Returns:
        A Result named `get` whose `content` is the PNG and whose `data` has its `path` and `size`. A path, rows or
        step that is not allowed is `invalid_argument` and the port is not opened.
    """
    try:
        commands.validate_screenshot_path(path)
        _checked_range(rows, step)
    except commands.ValidationError as error:
        return api.failure('get', error)

    def act(link: session.Session) -> api.Result:
        content = fetch_picture(link, path, rows, step)
        return api.Result('get', True, {'path': path, 'size': len(content)}, content=content)

    return api.with_session('get', wait_s, act)


def parse_header(head: bytes) -> Header:
    """Read the layout of a capture from its first bytes.

    Args:
        head: At least the bytes up to the first one of the zlib stream, such as the first HEAD_BYTES.

    Returns:
        The size, where the picture data starts and whether it is HDR.

    Raises:
        ValueError: If the bytes are not an 8-bit RGB PNG without interlacing, stored without compression, with
            sides from 1 to MAX_DIMENSION and no chunk before the picture data but an HDR `cICP`.
    """
    width, height = _dimensions(head)
    position, hdr = _IHDR_END, False
    while position + 8 <= len(head):
        length, kind = struct.unpack('>I4s', head[position : position + 8])
        if kind == b'IDAT':
            _checked_idat(head, position + 8)
            return Header(width, height, position + 8, hdr)
        if kind != b'cICP' or hdr or length != len(_CICP) or head[position + 8 : position + 12] != _CICP:
            raise ValueError(f'unexpected chunk {kind!r} before the picture data')
        position, hdr = position + _CICP_CHUNK, True
    raise ValueError(f'no picture data in the first {len(head)} bytes')


def parse_rows(text: str) -> tuple[int, int]:
    """Read `A:B` as the first row and the one after the last.

    Args:
        text: The rows as typed.

    Returns:
        The two numbers.

    Raises:
        commands.ValidationError: If it is not two plain decimal numbers, of at most MAX_NUMBER_DIGITS digits each,
            around a colon.
    """
    first, colon, last = text.partition(':')
    plain = all(
        part.isascii() and part.isdecimal() and len(part) <= commands.MAX_NUMBER_DIGITS for part in (first, last)
    )
    if not (colon and plain):
        raise commands.ValidationError(f'rows are FIRST:LAST, two numbers around a colon: {text!r}')
    return int(first), int(last)


def pq_nits(code: int) -> float:
    """The light an 8-bit code of an HDR picture stands for, by the SMPTE ST 2084 (PQ) curve.

    Args:
        code: The stored code, 0 to 255.

    Returns:
        Nits, from 0 to 10,000.
    """
    m1, m2 = 2610 / 16384, 2523 / 4096 * 128
    c1, c2, c3 = 3424 / 4096, 2413 / 4096 * 32, 2392 / 4096 * 32
    signal = (code / 255) ** (1 / m2)
    return 10000 * (max(signal - c1, 0) / (c2 - c3 * signal)) ** (1 / m1)


def row_offset(header: Header, y: int) -> int:
    """Where the pixel bytes of a row start in the file, after its block header and filter byte.

    Args:
        header: What `parse_header` found.
        y: The row, from 0.

    Returns:
        The offset of the row's first pixel.
    """
    return header.idat + _ZLIB_HEADER + y * row_stride(header.width) + _BLOCK_HEADER + _FILTER_BYTE


def row_stride(width: int) -> int:
    """How many bytes one row takes in the file: block header, filter byte and the pixels.

    Args:
        width: Pixels in a row.

    Returns:
        The distance between the start of one row and the next.
    """
    return _BLOCK_HEADER + _FILTER_BYTE + width * 3


def sdr_name(path: str) -> str:
    """The file a viewing copy of a picture goes to.

    Args:
        path: The picture's file.

    Returns:
        The path with a final `.png`, in any case, replaced by `-sdr.png`; without one, with `-sdr.png` added.
    """
    stem = path[:-4] if path[-4:].lower() == '.png' else path
    return f'{stem}-sdr.png'


def take(
    source: str,
    out: Optional[str],
    rows: Rows,
    step: int,
    remove: bool,
    wait_s: float = api.LOCK_WAIT_S,
    sdr: bool = False,
) -> api.Result:
    """Have the unit capture its input or output picture, wait for it, and optionally fetch it.

    The unit writes its own capture to the card, and `remove` deletes that same file; nothing else on the card is
    touched. Before the port is opened the source, the file or files to write and the rows and step are checked. Then,
    in one conversation: the firmware must be 1.99.9 or later, the unit must be idle, `snap 1` or `snap 2` starts the
    capture and `snap` is polled every SNAP_POLL_S, for at most SNAP_MAX_S, until it is idle. With `out`, the picture is
    fetched as `fetch_picture` does and saved there. With `sdr`, the port is then given back, and a copy of an HDR
    picture for ordinary screens is made as `to_sdr` does and saved as `sdr_name(out)` says; a picture that is not HDR
    gets none, and an older file of that name stays.

    Args:
        source: 'input' or 'output'.
        out: The file to save the picture in, or None to leave it on the card.
        rows: With `out`, None or the band of rows to fetch.
        step: With `out`, the scale-down: 1 to MAX_STEP.
        remove: Delete the capture from the card once the picture is saved; needs `out`. Only the capture this run
            took is ever removed, and only after the picture was fetched and written; a failure before that
            leaves it on the card and sends no `rm`.
        wait_s: How long to wait for another tool to finish with the port.
        sdr: Also save a viewing copy of an HDR picture, for looking at, not for measuring; needs `out`.

    Returns:
        A Result named `shot` whose `data` has `path` (on the card), `width` and `height` (of the capture there),
        `saved` (the file, or None), `sdr` (the viewing copy, or None) and `removed`. A copy that cannot be made is
        `protocol` and one that cannot be written `io`; both say the picture is saved. A capture that was saved but not
        removed is a failure that says so, with the code of what the unit said to `rm`. A unit that is already capturing
        is `refused`, a firmware that is too old `unsupported`, and a capture that loses rows, never ends, or whose
        answers cannot be read is `protocol`; a failure after the capture was made says where it is on the card.
    """
    try:
        slot = _SLOTS.get(source)
        if slot is None:
            raise commands.ValidationError(f'capture the input or the output, not {source!r}')
        if out is None and (rows is not None or step != 1 or remove or sdr):
            raise commands.ValidationError('--rows, --step, --rm and --sdr need -o FILE')
        if out is not None:
            api.check_output(out)
            if sdr:
                api.check_output(sdr_name(out))
        _checked_range(rows, step)
    except commands.ValidationError as error:
        return api.failure(_NAME, error)

    keep = _Keep(out, rows, step, remove, sdr)
    result = api.with_session(_NAME, wait_s, lambda link: _conversation(link, slot, keep))
    return _viewed(result, out) if out is not None and result.content else result


def to_sdr(png: bytes) -> Optional[bytes]:
    """Make a copy of an HDR picture for ordinary screens, for looking at, not for measuring.

    The brightest code found in the picture becomes white and every other code is placed below it, by the PQ curve
    and then sRGB; an all-black picture stays black. The colours are not moved from BT.2020 to sRGB, so they look
    muted. The copy has no `cICP` chunk.

    Args:
        png: The picture, stored or compressed, 8-bit RGB with rows that use no filter.

    Returns:
        The copy's bytes, or None if the picture has no `cICP` chunk, and at most one `IDAT`, and so is not HDR.

    Raises:
        ValueError: If the picture is not one the package can convert: not such a PNG, a `cICP` other than the
            unit's, not one `IDAT`, data that is not exactly its rows, or a filtered row.
        zlib.error: If its data is damaged.
    """
    width, height = _dimensions(png)
    cicp, data = _marked(png)
    if cicp is None:
        return None
    if cicp != _CICP or data is None:
        raise ValueError('the picture is not marked and laid out as the unit writes an HDR one')
    raw = _expanded(data, width, height)
    white = pq_nits(next((code for code in range(255, 0, -1) if code in raw), 1))
    table = bytes(_shade(code, white) for code in range(256))
    return _framed(width, height, zlib.compress(raw.translate(table), 6), False)
