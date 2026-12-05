"""Screenshots: the unit saves a picture of its input or output to its card, and this reads it back.

The unit writes an uncompressed PNG: one `IDAT` whose zlib stream is one stored block for each row, so the
bytes of any row sit at an offset worked out from the header. That is what lets a band of rows, or a scaled
copy, be read without reading the whole file.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass

HEAD_BYTES = 256
MAX_DIMENSION = 8192

_BLOCK_HEADER = 5
_CHUNK_OVERHEAD = 12
_CICP = b'\x09\x10\x00\x01'
_CICP_CHUNK = 16
_FILTER_BYTE = 1
_IHDR_END = 33
_IHDR_LENGTH = 13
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
