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
