"""RTL1, the RT4K's framed binary transfer format. Pure: no I/O.

A frame is: A5 5A | nonce lo hi | length lo hi | type | seq | payload | crc16 lo hi,
with CRC-16/CCITT-FALSE over nonce..payload.
"""

from __future__ import annotations

import binascii
import re
from dataclasses import dataclass

CRC_INIT = 0xFFFF
CRC_LENGTH = 2
HEADER_LENGTH = 8
MAGIC = b'\xa5\x5a'
MAX_PAYLOAD = 2048
TYPE_ABORT = 6
TYPE_ACK = 4
TYPE_DATA = 3
TYPE_NAK = 5
TYPE_RESPONSE = 2

# A magic followed by the nonce, a length low byte and a length high byte small enough to be a frame's.
_CANDIDATE = re.compile(rb'\xa5\x5a.{3}[\x00-\x08]', re.DOTALL)
_CANDIDATE_LENGTH = 6


@dataclass(frozen=True)
class Frame:
    """One decoded frame.

    Attributes:
        nonce: The transfer's session number.
        kind: The frame type (TYPE_*).
        seq: Sequence number, modulo 256.
        payload: The frame's bytes.
        crc_ok: Whether the checksum matched.
    """

    nonce: int
    kind: int
    seq: int
    payload: bytes
    crc_ok: bool


def _unfinished(buffer: bytes, position: int) -> int:
    """Where the end of the buffer starts, if it could be the beginning of a header not yet all here."""
    return next(
        (
            index
            for index in range(max(position, len(buffer) - _CANDIDATE_LENGTH + 1), len(buffer))
            if MAGIC.startswith(buffer[index : index + 2])
        ),
        len(buffer),
    )


def crc16(data: bytes) -> int:
    """CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF).

    Args:
        data: The bytes to checksum.

    Returns:
        The 16-bit checksum.
    """
    return binascii.crc_hqx(data, CRC_INIT)


def encode_frame(nonce: int, kind: int, seq: int, payload: bytes = b'') -> bytes:
    """Build one frame.

    Args:
        nonce: The transfer's session number.
        kind: The frame type (TYPE_*).
        seq: Sequence number; only the low byte is sent.
        payload: At most MAX_PAYLOAD bytes.

    Returns:
        The frame, ready to write.

    Raises:
        ValueError: If the payload is too long.
    """
    if len(payload) > MAX_PAYLOAD:
        raise ValueError(f'payload exceeds {MAX_PAYLOAD} bytes')
    body = nonce.to_bytes(2, 'little') + len(payload).to_bytes(2, 'little') + bytes([kind, seq & 0xFF]) + payload
    return MAGIC + body + crc16(body).to_bytes(CRC_LENGTH, 'little')


class Decoder:
    """Turns a byte stream into frames, tolerating noise between them.

    Attributes:
        rest: The bytes that followed the last complete frame of the latest `feed`, noise and text lines included;
            empty if it completed none.
    """

    def __init__(self) -> None:
        """Start with an empty buffer."""
        self.rest = b''
        self._buffer = b''

    def feed(self, data: bytes) -> list[Frame]:
        """Add bytes and return every frame they complete.

        The buffer is walked once by position and cut once at the end, so a long run of noise or of frames
        in one read costs time in proportion to its length.

        Args:
            data: Bytes as read from the port.

        Returns:
            Complete frames, in order.
        """
        buffer = self._buffer + data
        position = 0
        frames = []
        finished = None
        while position < len(buffer):
            found = _CANDIDATE.search(buffer, position)
            if found is None:
                position = _unfinished(buffer, position)
                break
            position = found.start()
            if len(buffer) - position < HEADER_LENGTH:
                break
            length = buffer[position + 4] | buffer[position + 5] << 8
            end = position + HEADER_LENGTH + length + CRC_LENGTH
            if length > MAX_PAYLOAD:
                position += len(MAGIC)
            elif len(buffer) < end:
                break
            else:
                body = buffer[position + len(MAGIC) : end - CRC_LENGTH]
                frames.append(
                    Frame(
                        nonce=int.from_bytes(body[0:2], 'little'),
                        kind=body[4],
                        seq=body[5],
                        payload=body[HEADER_LENGTH - len(MAGIC) :],
                        crc_ok=int.from_bytes(buffer[end - CRC_LENGTH : end], 'little') == crc16(body),
                    )
                )
                position = end
                finished = end
        self.rest = b'' if finished is None else buffer[finished:]
        self._buffer = buffer[position:]
        return frames
