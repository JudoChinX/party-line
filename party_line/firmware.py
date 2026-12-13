"""What the unit's firmware version allows.

Pure functions and constants, no I/O: version parsing, the minimum versions
for the features that need one, the firmware the settings layout was
measured on, and the firmware that gated reads were measured on.
`MEASURED_READS` lists those versions exactly; a version that is not in it
(a later patch release, a fourth part, a garbled text) is not offered them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

MAX_PART_DIGITS = 9
MAX_PARTS = 4
MEASURED_READS = ('1.99.26',)
MIN_PARTS = 2
MIN_READ = (1, 75, 0)
MIN_SHOT = (1, 99, 9)


@dataclass(frozen=True)
class Layout:
    """A settings layout measured on one firmware.

    Attributes:
        firmware: The firmware version it was measured on.
        struct: The unit's `struct` reply line on that firmware, verbatim.
        size: The settings block size in bytes, as the struct line states it.
        poke_limit: The first offset a poke may not reach, as the struct line states it.
    """

    firmware: str
    struct: str
    size: int
    poke_limit: int


LAYOUTS = (
    Layout('1.99.21', 'struct size=22876 poke_limit=22504 pad0=9696 ver=109', 22876, 22504),
    Layout('1.99.26', 'struct size=22876 poke_limit=22504 pad0=9696 ver=109', 22876, 22504),
)


def _at_least(firmware: str, minimum: tuple[int, ...]) -> bool:
    """Whether a version string parses and is not older than the minimum; a missing part counts as zero."""
    version = parse_version(firmware)
    if version is None:
        return False
    return version + (0,) * (MAX_PARTS - len(version)) >= minimum + (0,) * (MAX_PARTS - len(minimum))


def layout_for(firmware: str, struct_line: str) -> Optional[Layout]:
    """The measured layout for this firmware, or None unless the firmware and struct line both equal a row exactly."""
    return next((row for row in LAYOUTS if row.firmware == firmware and row.struct == struct_line), None)


def parse_version(text: str) -> Optional[tuple[int, ...]]:
    """Parse a dotted firmware version.

    Args:
        text: A version such as '1.99.21'.

    Returns:
        The numeric parts, or None unless there are two to four parts, each of one to nine ASCII digits.
    """
    parts = text.split('.', MAX_PARTS)
    plain = MIN_PARTS <= len(parts) <= MAX_PARTS and all(
        part.isascii() and part.isdecimal() and len(part) <= MAX_PART_DIGITS for part in parts
    )
    return tuple(int(part) for part in parts) if plain else None


def supports_measured_reads(firmware: str) -> bool:
    """Whether the gated reads were measured on this exact firmware; any other text is not offered them."""
    return firmware in MEASURED_READS


def supports_reads(firmware: str) -> bool:
    """Whether this firmware can serve the read commands; an unparseable version cannot."""
    return _at_least(firmware, MIN_READ)


def supports_shot(firmware: str) -> bool:
    """Whether this firmware can take a screenshot; an unparseable version cannot."""
    return _at_least(firmware, MIN_SHOT)
