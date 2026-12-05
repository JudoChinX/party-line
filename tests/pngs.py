"""Pictures for tests: a PNG laid out as the unit writes one, and the pixels to put in it."""

from __future__ import annotations

import struct
import zlib

CICP = b'\x09\x10\x00\x01'
SIGNATURE = b'\x89PNG\r\n\x1a\n'


def chunk(kind: bytes, data: bytes) -> bytes:
    """One PNG chunk."""
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xFFFFFFFF)


def pixels(width: int, height: int) -> list[bytes]:
    """Rows of RGB bytes that differ from pixel to pixel and row to row."""
    return [bytes((x * 3 + y * 7 + channel) % 256 for x in range(width) for channel in range(3)) for y in range(height)]


def stored_png(rows: list[bytes], hdr: bool = False, depth: int = 8, interlace: int = 0) -> bytes:
    """A capture as the unit writes it: one `IDAT` holding one stored deflate block for each row."""
    width = len(rows[0]) // 3
    blocks = b''
    for number, row in enumerate(rows):
        body = b'\x00' + row
        last = 1 if number == len(rows) - 1 else 0
        blocks += bytes([last]) + struct.pack('<HH', len(body), len(body) ^ 0xFFFF) + body
    raw = b''.join(b'\x00' + row for row in rows)
    stream = b'\x78\x01' + blocks + struct.pack('>I', zlib.adler32(raw))
    header = struct.pack('>IIBBBBB', width, len(rows), depth, 2, 0, 0, interlace)
    return b''.join([
        SIGNATURE,
        chunk(b'IHDR', header),
        chunk(b'cICP', CICP) if hdr else b'',
        chunk(b'IDAT', stream),
        chunk(b'IEND', b''),
    ])


def decoded(png: bytes) -> tuple[int, list[bytes], bool]:
    """The width, the rows and whether there is a `cICP` chunk of a PNG whose rows all use filter 0."""
    position, data, width, hdr = len(SIGNATURE), b'', 0, False
    while position < len(png):
        length, kind = struct.unpack('>I4s', png[position : position + 8])
        body = png[position + 8 : position + 8 + length]
        assert struct.unpack('>I', png[position + 8 + length : position + 12 + length])[0] == zlib.crc32(kind + body)
        width = struct.unpack('>I', body[:4])[0] if kind == b'IHDR' else width
        data += body if kind == b'IDAT' else b''
        hdr = hdr or kind == b'cICP'
        position += 12 + length
    raw = zlib.decompress(data)
    stride = 1 + width * 3
    assert len(raw) % stride == 0 and all(raw[start] == 0 for start in range(0, len(raw), stride))
    return width, [raw[start + 1 : start + stride] for start in range(0, len(raw), stride)], hdr
