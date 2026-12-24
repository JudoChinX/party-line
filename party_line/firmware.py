"""What the unit's firmware version allows.

Pure functions and constants, no I/O: version parsing, the minimum versions
for the features that need one, the firmware the settings layout was
measured on, and the firmware that `osd2`, `sget`, `vmeas`, `mode` and `dv1`
were measured on. `MEASURED_READS` lists those versions exactly; a version that is
not in it (a later patch release, a fourth part, a garbled text) is not
offered them. A firmware older than `MIN_READ`, 1.99.0, is not talked to past
the probe `ver`, and a staged firmware older than it is not flashed.

The layout of the unit's input measurement (`vmeas`) was measured on firmware
1.99.26, where the block is 224 bytes. On 1.99.34 the block of a 1080p input was
read the same way and gave the same numbers. Its pixel clock field was
confirmed by the rates it gives on three input modes (67.500 kHz and 60.000 Hz
at 1080p; 15.746 kHz and 60.098 Hz, and 15.732 kHz and 60.045 Hz, on the two
15 kHz modes) and is doubtful on the `MiSTer Gen.` mode, where it gives
7.867 kHz and 42.3 Hz.

The same block holds a mode number, which on 1.99.26 was 113, 120, 121 and 124
with four input modes (`MODE_NAMES`). Each is the Input Crop trim slot of its
mode plus 110, but that was seen on those four modes only, and the slot numbers
rest on array starting points inferred from their spacing; any other number has
no slot and no name.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

MAX_PART_DIGITS = 9
MAX_PARTS = 4
MEASURED_READS = ('1.99.26', '1.99.34')
MIN_PARTS = 2
MIN_READ = (1, 99, 0)
MIN_SHOT = (1, 99, 9)
# The input modes read on firmware 1.99.26, by the number the unit's measurement holds for each.
MODE_NAMES = {113: 'HDMI. 1080p', 120: 'MiSTer 240p', 121: 'MiSTer 480i', 124: 'MiSTer Gen.'}
MODE_SLOT_OFFSET = 110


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


@dataclass(frozen=True)
class VmeasLayout:
    """Where the input timing is in the block `vmeas` returns, measured on one firmware.

    Every offset is a byte offset into the block and every value is little-endian.

    Attributes:
        firmware: The firmware version it was measured on.
        size: The block's size in bytes, as the header's `size` states it.
        ver: The layout version, as the header's `ver` states it.
        mode: The offset of the mode number (one byte).
        htotal: The offset of the total pixels in a line (two bytes).
        hactive: The offset of the active pixels in a line (two bytes).
        hfront: The offset of the horizontal front porch (two bytes).
        hsync: The offset of the horizontal sync width (two bytes).
        hback: The offset of the horizontal back porch (two bytes).
        vactive: The offset of the active lines in a frame (two bytes).
        vtotal: The offset of the total lines in a frame (two bytes).
        pixel_clock: The offset of the pixel clock in kHz (four bytes).
    """

    firmware: str
    size: int
    ver: str
    mode: int
    htotal: int
    hactive: int
    hfront: int
    hsync: int
    hback: int
    vactive: int
    vtotal: int
    pixel_clock: int


LAYOUTS = (
    Layout('1.99.21', 'struct size=22876 poke_limit=22504 pad0=9696 ver=109', 22876, 22504),
    Layout('1.99.26', 'struct size=22876 poke_limit=22504 pad0=9696 ver=109', 22876, 22504),
    Layout('1.99.34', 'struct size=22876 poke_limit=22504 pad0=9696 ver=109', 22876, 22504),
)
VMEAS_LAYOUTS = (
    VmeasLayout(
        '1.99.26',
        224,
        '109',
        mode=0x18,
        htotal=0x6E,
        hactive=0x70,
        hfront=0x72,
        hsync=0x74,
        hback=0x76,
        vactive=0x78,
        vtotal=0x7A,
        pixel_clock=0x9C,
    ),
    VmeasLayout(
        '1.99.34',
        224,
        '109',
        mode=0x18,
        htotal=0x6E,
        hactive=0x70,
        hfront=0x72,
        hsync=0x74,
        hback=0x76,
        vactive=0x78,
        vtotal=0x7A,
        pixel_clock=0x9C,
    ),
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


def mode_slot(number: int) -> Optional[int]:
    """The Input Crop trim slot of a measured input mode, or None for any other number.

    On firmware 1.99.26 the numbers of four input modes (113, 120, 121 and 124) were each the trim slot of the same
    mode (3, 10, 11 and 14) plus 110. That relation was seen on those four modes only, and the slot numbers rest on
    array starting points inferred from their spacing; it is not known for any other number, which therefore has no
    slot, and no name in `MODE_NAMES`.
    """
    return number - MODE_SLOT_OFFSET if number in MODE_NAMES else None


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


def vmeas_layout_for(firmware: str, size: int, ver: str) -> Optional[VmeasLayout]:
    """The measured `vmeas` layout, or None unless the firmware, block size and layout version all equal a row."""
    return next(
        (row for row in VMEAS_LAYOUTS if (row.firmware, row.size, row.ver) == (firmware, size, ver)),
        None,
    )
