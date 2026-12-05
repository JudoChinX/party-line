"""Screenshots: the unit saves a picture of its input or output to its card, and this reads it back.

The unit writes an uncompressed PNG: one `IDAT` whose zlib stream is one stored block for each row, so the
bytes of any row sit at an offset worked out from the header. That is what lets a band of rows, or a scaled
copy, be read without reading the whole file.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass
from typing import Optional

from party_line import api
from party_line import commands
from party_line import session

HEAD_BYTES = 256
MAX_DIMENSION = 8192
MAX_STEP = 16

Rows = Optional[tuple[int, int]]

_BLOCK_HEADER = 5
_CHUNK_OVERHEAD = 12
_CICP = b'\x09\x10\x00\x01'
_CICP_CHUNK = 16
_FILTER_BYTE = 1
_IHDR_END = 33
_IHDR_LENGTH = 13
_PIXELS_AT = _BLOCK_HEADER + _FILTER_BYTE
_SIGNATURE = b'\x89PNG\r\n\x1a\n'
_ZLIB_HEADER = 2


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


def _bytes(link: session.Session, path: str, offset: int, length: int) -> session.Reply:
    """Read exactly this range of a file on the card.

    Raises:
        session.SessionError: If the unit's answer is not that many bytes.
    """
    reply = link.fetch(commands.BY_NAME['get'], path, offset, length)
    if len(reply.content) != length:
        raise session.SessionError(f'read {len(reply.content)} bytes at {offset} of {path}, not the {length} asked for')
    return reply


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


def _rows_of(header: Header, rows: Rows) -> tuple[int, int]:
    """The rows to read, whole picture if none were named.

    Raises:
        commands.ValidationError: If the band reaches past the picture.
    """
    first, last = rows if rows is not None else (0, header.height)
    if last > header.height:
        raise commands.ValidationError(f'rows {first}:{last} reach past the picture, which has {header.height} rows')
    return first, last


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
    header = struct.pack('>IIBBBBB', width, len(rows), 8, 2, 0, 0, 0)
    stream = zlib.compress(b''.join(b'\x00' + row for row in rows), 6)
    return b''.join([
        _SIGNATURE,
        _chunk(b'IHDR', header),
        _chunk(b'cICP', _CICP) if hdr else b'',
        _chunk(b'IDAT', stream),
        _chunk(b'IEND', b''),
    ])


def fetch_picture(link: session.Session, path: str, rows: Rows, step: int) -> bytes:
    """Read a capture from the card: whole as the unit stored it, or a band of its rows, or a scaled copy.

    With neither rows nor a step, the whole file is read as it is. Otherwise the header is read, then only the rows
    asked for, one read for a band and one for each kept row of a scaled copy; the picture is rebuilt as an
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
        band = _bytes(link, path, row_offset(header, start) - _PIXELS_AT, (end - start) * stride).content
        kept = [band[at * stride + _PIXELS_AT : (at + 1) * stride] for at in range(end - start)]
    else:
        kept = [
            _average(_bytes(link, path, row_offset(header, y), header.width * 3).content, step)
            for y in range(start, end, step)
        ]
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
        commands.ValidationError: If it is not two plain decimal numbers around a colon.
    """
    first, colon, last = text.partition(':')
    if not (colon and first.isascii() and first.isdecimal() and last.isascii() and last.isdecimal()):
        raise commands.ValidationError(f'rows are FIRST:LAST, two numbers around a colon: {text!r}')
    return int(first), int(last)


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
