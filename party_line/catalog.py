"""The unit's named settings and how each is stored in its live settings block.

Pure data and functions, no I/O. Every row but the Input Crop trims was first measured on an RT4K Pro, firmware 1.99.21;
the trims were measured on firmware 1.99.26 only. On firmware 1.99.26 fourteen rows of the Advanced CRT Effects page
(Tube Shape, Bezel Style, Glass Glow, Glow Blur, Vertical Bow, Horizontal Bow, Bezel Reflection, H. and V.
Convergence, Breathing, Bezel Brightness, Bezel Size, Bezel Zoom and Encoding) were checked against the unit's own
menu, which found and corrected one scale (Bezel Brightness); the other rows were checked against a loaded profile
only. On 2026-12-11, also on 1.99.26, the menu was stepped to both ends of
seventeen numbers and the live block read at each end, which gave their ranges and corrected one base (Refl. Inset, to
-65: a stored 1 is shown as -64); Bezel Zoom and Motion Clarity, walked the same day as controls, agreed with their
ranges. Every number but the sixteen Input Crop trims is settable. The trims are not: the menu reached +2500 in 2,500
presses to the right of Left Trim and Right Trim without stopping and came back to 0 in 2,500 to the left, the negative
side was not reached, and Top and Bottom Trim were not walked, so no trim has a range. Each trim is an array of 16-bit
numbers with one slot for each input mode. Four modes were measured on 1.99.26, one row each for Top, Bottom, Left and
Right Trim: HDMI. 1080p (slot 3), MiSTer 240p (slot 10), MiSTer 480i (slot 11) and MiSTer Gen. (slot 14). Each row's
offset was seen to move by one notch of its trim on the unit's own menu in that mode. The arrays start at file offsets
0x0480 (Right), 0x0580 (Left), 0x0680 (Top) and 0x0780 (Bottom), inferred from the 0x100 between them and not seen, and
that is what the slot numbers rest on; the slots of other input modes are not known and have no rows. A trim has no name
for the mode on screen: the mode comes from `rt4k mode`, and its rows are the ones to read. The ranges and the Refl.
Inset base were measured on firmware 1.99.26 only; firmware 1.99.21 has them, and the trims, only because its
settings-block layout line is the same, which is an inference, not a measurement.
On 2026-12-24, on firmware 1.99.34, one notch of every row but the trims of three input modes (MiSTer 240p, MiSTer 480i
and MiSTer Gen.) moved the same offset on the unit's own menu. Encoding was seen to have four values there, Off, Y/C
Separate, Simple and Full; the changelog of the firmware has them on 1.99.26 too. Firmware 1.99.21 had two, Off and On,
so a stored 1 is named wrongly there and 2 and 3 were not tried on it. No range was walked again.
On 2026-12-29, on firmware 1.99.37, every settable row was written with a value of its own and the unit's menu showed
it, or the menu was stepped on the row and moved the same offset; one notch of the four trims in the HDMI. 1080p mode
did too. The choices of every row but Auto-Decimate were stepped through, which corrected two rows: RF Noise has seven
levels, not four (the firmware's changelog has them from 1.99.14 on), and the third Comb Filter is 2-Line Comb. With
Standard on PAL the menu has other names for Cycles/Line, 283.7516 Standard, 285 Mega Drive and 284.167 NES/SNES for 0
to 2, and passes over 1-Line Comb. No range was walked again.
A row's offset is where the setting lives in the live block that `peek` and `poke` reach, and its labels or its base and
scale are what the unit's menu shows for the stored number.
Values are little-endian.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from party_line.commands import ValidationError

MAX_CANDIDATES = 10
MAX_INPUT_CHARS = 32

_FORMATS = {'u8': (1, False), 'i8': (1, True), 'i16': (2, True), 'i32': (4, True)}
_NUMBER = re.compile(r'-?[0-9]+(?:\.[0-9]+)?')
_TOLERANCE = 1e-6


@dataclass(frozen=True)
class Setting:
    """One named setting.

    Attributes:
        name: Its dotted name, from the menu page it is on, e.g. 'advanced.crt_effects.tube.shape'.
        offset: Where it starts in the live settings block.
        fmt: How it is stored: 'u8', 'i8', 'i16' or 'i32', little-endian.
        labels: For a setting that is a choice, the stored number to the label the menu shows; None for a number.
        base: For a number, what a stored 0 is shown as.
        scale: For a number, what each step of the stored value adds to what is shown.
        unit: For a number, the unit the menu shows after it, if any.
        desc: Where it lives in the menu.
        minimum: For a number, the least value the menu takes, in the menu's units; None when not known.
        maximum: For a number, the greatest value the menu takes; None when not known.
        step: For a number, the step the menu moves in, when it is not the stored step.

    A number is only written when both its minimum and its maximum are known; otherwise it is read-only.
    """

    name: str
    offset: int
    fmt: str
    labels: Optional[dict[int, str]] = None
    base: float = 0.0
    scale: float = 1.0
    unit: str = ''
    desc: str = ''
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    step: Optional[float] = None


SETTINGS = (
    Setting(
        'advanced.hdmi_receiver.mister_dv1.auto_decimate',
        7800,
        'u8',
        labels={0: 'Infoframe', 1: 'Measure', 2: 'Off'},
        desc='Advanced -> HDMI Receiver -> MiSTer DV1 -> Auto-Decimate',
    ),
    Setting(
        'advanced.hdmi_receiver.mister_dv1.auto_crop',
        7804,
        'u8',
        labels={0: 'On', 1: 'Off'},
        desc='Advanced -> HDMI Receiver -> MiSTer DV1 -> Auto-Crop',
    ),
    Setting(
        'advanced.crt_effects.tube.shape',
        9652,
        'u8',
        labels={0: 'Flat', 1: 'Cylindrical', 2: 'Spherical'},
        desc='Advanced -> Advanced CRT Effects -> Tube Shape',
    ),
    Setting(
        'advanced.crt_effects.bezel.style',
        9653,
        'u8',
        labels={0: 'Off', 1: 'Classic', 2: 'Scatter', 3: 'No Bezel', 4: 'Consumer', 5: 'PVM', 6: 'Slim', 7: 'Rounded'},
        desc='Advanced -> Advanced CRT Effects -> Bezel Style',
    ),
    Setting(
        'advanced.crt_effects.glass.glow',
        9654,
        'i8',
        unit='notch',
        desc=(
            'Advanced -> Advanced CRT Effects -> Glass Glow (notches from 2.3 %; the menu shows 0 % to 50 % through a'
            ' fixed lookup, not a straight line)'
        ),
        minimum=-5.0,
        maximum=9.0,
    ),
    Setting(
        'advanced.crt_effects.glass.glow_blur',
        9655,
        'u8',
        labels={0: 'Normal', 1: 'Extra'},
        desc='Advanced -> Advanced CRT Effects -> Glow Blur',
    ),
    Setting(
        'advanced.crt_effects.tube.vertical_bow',
        9656,
        'i16',
        base=60.0,
        desc=(
            'Advanced -> Advanced CRT Effects -> Vertical Bow (0..100; at 1080p output the menu shows a cap beside'
            ' the value, the stored one goes past it)'
        ),
        minimum=0.0,
        maximum=100.0,
    ),
    Setting(
        'advanced.crt_effects.tube.horizontal_bow',
        9658,
        'i16',
        base=50.0,
        step=5.0,
        desc='Advanced -> Advanced CRT Effects -> Horizontal Bow (Spherical only; 0..300 in steps of 5)',
        minimum=0.0,
        maximum=300.0,
    ),
    Setting(
        'advanced.crt_effects.bezel.reflection',
        9660,
        'i16',
        base=70.0,
        unit='%',
        desc='Advanced -> Advanced CRT Effects -> Bezel Reflection (0..200 %, to 200 % since 1.99.11)',
        minimum=0.0,
        maximum=200.0,
    ),
    Setting(
        'advanced.crt_effects.tube.h_convergence',
        9662,
        'i16',
        scale=0.001,
        unit='px',
        step=0.01,
        desc='Advanced -> Advanced CRT Effects -> H. Convergence (0 to 0.5 px)',
        minimum=0.0,
        maximum=0.5,
    ),
    Setting(
        'advanced.crt_effects.tube.v_convergence',
        9664,
        'i16',
        scale=0.001,
        unit='line',
        step=0.01,
        desc='Advanced -> Advanced CRT Effects -> V. Convergence (0 to 0.5 line)',
        minimum=0.0,
        maximum=0.5,
    ),
    Setting(
        'advanced.crt_effects.glass.breathing',
        9667,
        'i8',
        base=1.0,
        scale=0.1,
        unit='%',
        desc=(
            'Advanced -> Advanced CRT Effects -> Breathing (0 to 5 %; at 1080p output the menu shows a cap beside'
            ' the value, the stored one goes past it)'
        ),
        minimum=0.0,
        maximum=5.0,
    ),
    Setting(
        'advanced.crt_effects.composite.encoding',
        9668,
        'u8',
        labels={0: 'Off', 1: 'Y/C Separate', 2: 'Simple', 3: 'Full'},
        desc='Advanced -> Advanced CRT Effects -> Encoding (before firmware 1.99.24 the menu had Off and On only, On stored as 1)',
    ),
    Setting(
        'advanced.crt_effects.composite.standard',
        9669,
        'u8',
        labels={0: 'NTSC', 1: 'PAL'},
        desc='Advanced -> Advanced CRT Effects -> Standard',
    ),
    Setting(
        'advanced.crt_effects.composite.cycles_per_line',
        9670,
        'u8',
        labels={0: '227.5 Standard', 1: '227.333 NES/SNES', 2: '228 Genesis'},
        desc=(
            'Advanced -> Advanced CRT Effects -> Cycles/Line (the names are those for NTSC; '
            'for PAL the menu shows 283.7516 Standard, 285 Mega Drive and 284.167 NES/SNES)'
        ),
    ),
    Setting(
        'advanced.crt_effects.composite.comb_filter',
        9671,
        'u8',
        labels={0: 'Notch', 1: '1-Line Comb', 2: '2-Line Comb'},
        desc='Advanced -> Advanced CRT Effects -> Comb Filter',
    ),
    Setting(
        'advanced.crt_effects.composite.lock_phase',
        9672,
        'u8',
        labels={0: 'Off', 1: 'On'},
        desc='Advanced -> Advanced CRT Effects -> Lock Phase',
    ),
    Setting(
        'advanced.crt_effects.composite.luma_bandwidth',
        9673,
        'u8',
        labels={0: 'Full', 1: '3.4 MHz', 2: '2.5 MHz', 3: '1.5 MHz'},
        desc='Advanced -> Advanced CRT Effects -> Luma Bandwidth',
    ),
    Setting(
        'advanced.crt_effects.composite.rf_noise',
        9674,
        'u8',
        labels={0: 'Off', 1: 'Faint', 2: 'Soft', 3: 'Light', 4: 'Medium', 5: 'Heavy', 6: 'Extreme'},
        desc='Advanced -> Advanced CRT Effects -> RF Noise',
    ),
    Setting(
        'advanced.crt_effects.composite.chroma_bandwidth',
        9675,
        'i8',
        labels={-1: '1.8 MHz', 0: '1.3 MHz', 1: '1.0 MHz', 2: '0.6 MHz'},
        desc='Advanced -> Advanced CRT Effects -> Chroma Bandwidth',
    ),
    Setting(
        'advanced.crt_effects.bezel.size',
        9676,
        'u8',
        labels={0: '4:3', 1: '16:9', 2: 'Crop'},
        desc='Advanced -> Advanced CRT Effects -> Bezel Size',
    ),
    Setting(
        'advanced.crt_effects.bezel.brightness',
        9677,
        'i8',
        base=40.0,
        unit='%',
        step=5.0,
        desc='Advanced -> Advanced CRT Effects -> Bezel Brightness (0..100 %, 5 % steps)',
        minimum=0.0,
        maximum=100.0,
    ),
    Setting(
        'advanced.crt_effects.bezel.zoom',
        9678,
        'i8',
        unit='%',
        desc='Advanced -> Advanced CRT Effects -> Bezel Zoom (-30..+12)',
        minimum=-30.0,
        maximum=12.0,
    ),
    Setting(
        'advanced.crt_effects.bezel.details.extended',
        9690,
        'u8',
        labels={0: 'Off', 1: 'On'},
        desc='Advanced -> Advanced CRT Effects -> Bezel Details -> Extended Bezel',
    ),
    Setting(
        'advanced.crt_effects.bezel.details.mitre_base',
        9691,
        'u8',
        labels={0: 'Default', 2: '1/32', 3: '1/16', 4: '1/8', 5: '1/4', 6: '1/2', 7: 'Full'},
        desc='Advanced -> Advanced CRT Effects -> Bezel Details -> Mitre Base',
    ),
    Setting(
        'advanced.crt_effects.bezel.details.face_shading',
        9692,
        'u8',
        labels={0: 'Default', 2: 'Light', 3: 'Medium', 4: 'Strong'},
        desc='Advanced -> Advanced CRT Effects -> Bezel Details -> Face Shading',
    ),
    Setting(
        'advanced.crt_effects.bezel.details.grain',
        9693,
        'u8',
        labels={0: 'Default', 2: 'Light', 3: 'Medium', 4: 'Strong'},
        desc='Advanced -> Advanced CRT Effects -> Bezel Details -> Bezel Grain',
    ),
    Setting(
        'advanced.crt_effects.bezel.details.edge_reflect_tb',
        9694,
        'u8',
        base=-1.0,
        unit='%',
        desc=(
            'Advanced -> Advanced CRT Effects -> Bezel Details -> Edge Reflect T/B (0 % shown as Off to 100 %, 5 %'
            " steps; a stored 0, the bezel style's default, cannot be set)"
        ),
        step=5.0,
        minimum=0.0,
        maximum=100.0,
    ),
    Setting(
        'advanced.crt_effects.bezel.details.edge_reflect_lr',
        9695,
        'u8',
        base=-1.0,
        unit='%',
        desc=(
            'Advanced -> Advanced CRT Effects -> Bezel Details -> Edge Reflect L/R (0 % shown as Off to 100 %, 5 %'
            " steps; a stored 0, the bezel style's default, cannot be set)"
        ),
        step=5.0,
        minimum=0.0,
        maximum=100.0,
    ),
    Setting(
        'advanced.crt_effects.bezel.details.tube_corner',
        9683,
        'u8',
        base=-1.0,
        unit='px',
        desc=(
            'Advanced -> Advanced CRT Effects -> Bezel Details -> Tube Corner (0 to 160 px, 2 px steps; a stored 0,'
            " the bezel style's default, cannot be set)"
        ),
        step=2.0,
        minimum=0.0,
        maximum=160.0,
    ),
    Setting(
        'advanced.crt_effects.bezel.details.inner_border',
        9684,
        'u8',
        base=-1.0,
        unit='px',
        desc=(
            'Advanced -> Advanced CRT Effects -> Bezel Details -> Inner Border (0 to 200 px; a stored 0, the bezel'
            " style's default, cannot be set)"
        ),
        minimum=0.0,
        maximum=200.0,
    ),
    Setting(
        'advanced.crt_effects.bezel.details.mitre_light',
        9685,
        'u8',
        base=-1.0,
        desc=(
            'Advanced -> Advanced CRT Effects -> Bezel Details -> Mitre Light (0 shown as Off, 5-unit steps up to 250,'
            " the last notch on the grid; the menu's next press stores 255 and shows 254; a stored 0, the bezel"
            " style's default, cannot be set)"
        ),
        step=5.0,
        minimum=0.0,
        maximum=250.0,
    ),
    Setting(
        'advanced.crt_effects.bezel.details.outer_rim',
        9686,
        'u8',
        labels={0: 'Default', 1: 'Hard', 2: 'Soft'},
        desc='Advanced -> Advanced CRT Effects -> Bezel Details -> Outer Rim',
    ),
    Setting(
        'advanced.crt_effects.bezel.details.refl_spread',
        9687,
        'u8',
        labels={0: 'Default', 2: '1x', 3: '2x', 4: '4x'},
        desc='Advanced -> Advanced CRT Effects -> Bezel Details -> Refl. Spread',
    ),
    Setting(
        'advanced.crt_effects.bezel.details.refl_inset',
        9688,
        'u8',
        base=-65.0,
        unit='px',
        desc=(
            'Advanced -> Advanced CRT Effects -> Bezel Details -> Refl. Inset (-64 px in 4 px steps up to +188,'
            " the last notch on the grid; the menu's next press stores 255 and shows +190; a stored 0, the bezel"
            " style's default, shown as Auto and read as"
            ' -65, cannot be set)'
        ),
        step=4.0,
        minimum=-64.0,
        maximum=188.0,
    ),
    Setting(
        'advanced.crt_effects.bezel.details.thickness',
        9689,
        'u8',
        base=-1.0,
        unit='px',
        desc=(
            'Advanced -> Advanced CRT Effects -> Bezel Details -> Bezel Thickness (4 to 200 px, 2 px steps; a stored 0,'
            " the bezel style's default, cannot be set)"
        ),
        step=2.0,
        minimum=4.0,
        maximum=200.0,
    ),
    Setting(
        'advanced.crt_effects.bezel.details.corner_dimming',
        9666,
        'u8',
        unit='%',
        desc=(
            'Advanced -> Advanced CRT Effects -> Bezel Details -> Corner Dimming (0 % shown as Off to 100 %, 5 % steps)'
        ),
        step=5.0,
        minimum=0.0,
        maximum=100.0,
    ),
    Setting(
        'advanced.bfi.color.blending_mode',
        6280,
        'u8',
        labels={0: 'Solid', 1: 'Alpha', 2: 'Solid Color', 3: 'Alpha Color', 4: 'CRT Beam', 5: 'Variable MPRT'},
        desc='Advanced -> Black Frame Insertion -> BFI Color -> Blending Mode',
    ),
    Setting(
        'advanced.bfi.variable_mprt.gain',
        7900,
        'i32',
        desc='Advanced -> Black Frame Insertion -> Variable MPRT -> Gain (-10..10)',
        minimum=-10.0,
        maximum=10.0,
    ),
    Setting(
        'advanced.bfi.rolling.beam_steepness',
        7868,
        'u8',
        labels={
            0: 'Smooth',
            1: 'Sharp 1',
            2: 'Sharp 2',
            3: 'Sharp 3',
            4: 'Sharp 4',
            5: 'Sharp 5',
            6: 'Sharp 6',
            7: 'Hard',
        },
        desc='Advanced -> Black Frame Insertion -> Rolling BFI -> Beam Steepness',
    ),
    Setting(
        'advanced.bfi.rolling.motion_clarity',
        7870,
        'i16',
        desc='Advanced -> Black Frame Insertion -> Rolling BFI -> Motion Clarity (-12..12)',
        minimum=-12.0,
        maximum=12.0,
    ),
    Setting(
        'output.input_crop.hdmi_1080p.top_trim',
        1542,
        'i16',
        desc=(
            'Advanced -> Scaling/Cropping -> Input Crop -> Top Trim,'
            ' for the HDMI. 1080p input mode (its range is not known)'
        ),
    ),
    Setting(
        'output.input_crop.hdmi_1080p.bottom_trim',
        1798,
        'i16',
        desc=(
            'Advanced -> Scaling/Cropping -> Input Crop -> Bottom Trim,'
            ' for the HDMI. 1080p input mode (its range is not known)'
        ),
    ),
    Setting(
        'output.input_crop.hdmi_1080p.left_trim',
        1286,
        'i16',
        desc=(
            'Advanced -> Scaling/Cropping -> Input Crop -> Left Trim,'
            ' for the HDMI. 1080p input mode (its range is not known)'
        ),
    ),
    Setting(
        'output.input_crop.hdmi_1080p.right_trim',
        1030,
        'i16',
        desc=(
            'Advanced -> Scaling/Cropping -> Input Crop -> Right Trim,'
            ' for the HDMI. 1080p input mode (its range is not known)'
        ),
    ),
    Setting(
        'output.input_crop.mister_240p.top_trim',
        1556,
        'i16',
        desc=(
            'Advanced -> Scaling/Cropping -> Input Crop -> Top Trim,'
            ' for the MiSTer 240p input mode (its range is not known)'
        ),
    ),
    Setting(
        'output.input_crop.mister_240p.bottom_trim',
        1812,
        'i16',
        desc=(
            'Advanced -> Scaling/Cropping -> Input Crop -> Bottom Trim,'
            ' for the MiSTer 240p input mode (its range is not known)'
        ),
    ),
    Setting(
        'output.input_crop.mister_240p.left_trim',
        1300,
        'i16',
        desc=(
            'Advanced -> Scaling/Cropping -> Input Crop -> Left Trim,'
            ' for the MiSTer 240p input mode (its range is not known)'
        ),
    ),
    Setting(
        'output.input_crop.mister_240p.right_trim',
        1044,
        'i16',
        desc=(
            'Advanced -> Scaling/Cropping -> Input Crop -> Right Trim,'
            ' for the MiSTer 240p input mode (its range is not known)'
        ),
    ),
    Setting(
        'output.input_crop.mister_480i.top_trim',
        1558,
        'i16',
        desc=(
            'Advanced -> Scaling/Cropping -> Input Crop -> Top Trim,'
            ' for the MiSTer 480i input mode (its range is not known)'
        ),
    ),
    Setting(
        'output.input_crop.mister_480i.bottom_trim',
        1814,
        'i16',
        desc=(
            'Advanced -> Scaling/Cropping -> Input Crop -> Bottom Trim,'
            ' for the MiSTer 480i input mode (its range is not known)'
        ),
    ),
    Setting(
        'output.input_crop.mister_480i.left_trim',
        1302,
        'i16',
        desc=(
            'Advanced -> Scaling/Cropping -> Input Crop -> Left Trim,'
            ' for the MiSTer 480i input mode (its range is not known)'
        ),
    ),
    Setting(
        'output.input_crop.mister_480i.right_trim',
        1046,
        'i16',
        desc=(
            'Advanced -> Scaling/Cropping -> Input Crop -> Right Trim,'
            ' for the MiSTer 480i input mode (its range is not known)'
        ),
    ),
    Setting(
        'output.input_crop.mister_gen.top_trim',
        1564,
        'i16',
        desc=(
            'Advanced -> Scaling/Cropping -> Input Crop -> Top Trim,'
            ' for the MiSTer Gen. input mode (its range is not known)'
        ),
    ),
    Setting(
        'output.input_crop.mister_gen.bottom_trim',
        1820,
        'i16',
        desc=(
            'Advanced -> Scaling/Cropping -> Input Crop -> Bottom Trim,'
            ' for the MiSTer Gen. input mode (its range is not known)'
        ),
    ),
    Setting(
        'output.input_crop.mister_gen.left_trim',
        1308,
        'i16',
        desc=(
            'Advanced -> Scaling/Cropping -> Input Crop -> Left Trim,'
            ' for the MiSTer Gen. input mode (its range is not known)'
        ),
    ),
    Setting(
        'output.input_crop.mister_gen.right_trim',
        1052,
        'i16',
        desc=(
            'Advanced -> Scaling/Cropping -> Input Crop -> Right Trim,'
            ' for the MiSTer Gen. input mode (its range is not known)'
        ),
    ),
    Setting(
        'advanced.hdmi_receiver.mister_dv1.target_decimate',
        7888,
        'u8',
        labels={0: 'Off', 1: '720', 2: '1024', 3: '1280', 4: '1440', 5: '1600'},
        desc='Advanced -> HDMI Receiver -> MiSTer DV1 -> Target Decimate',
    ),
    Setting(
        'advanced.bfi.rolling.multi_frame_glow',
        9121,
        'u8',
        labels={0: 'Off', 1: 'On'},
        desc='Advanced -> Black Frame Insertion -> Rolling BFI -> Multi-frame Glow',
    ),
)


def _bounds(setting: Setting) -> tuple[int, int]:
    """The smallest and largest stored number the setting's format holds."""
    size, signed = _FORMATS[setting.fmt]
    bits = 8 * size
    return (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if signed else (0, (1 << bits) - 1)


def _raw(setting: Setting, number: float) -> Optional[int]:
    """The stored number for a menu value, or None unless it is on the storage grid and the menu's range and steps."""
    steps = (number - setting.base) / setting.scale
    raw = round(steps)
    low, high = _bounds(setting)
    shown = setting.base + raw * setting.scale
    step = setting.step or setting.scale
    least, greatest, _ = limits(setting) or (0.0, 0.0, 0.0)
    cells = (shown - least) / step
    slack = _TOLERANCE * max(1.0, step)
    fits = abs(steps - raw) <= _TOLERANCE and low <= raw <= high and least - slack <= shown <= greatest + slack
    return raw if fits and abs(cells - round(cells)) <= _TOLERANCE else None


def _refusal(setting: Setting, value: str) -> ValidationError:
    """The error for a value the setting cannot take: it says what it can."""
    shown = value[:MAX_INPUT_CHARS]
    bounds = limits(setting)
    if bounds is None:
        return ValidationError(f'{setting.name} takes one of {", ".join(choices(setting) or [])}, not {shown!r}')
    low, high, step = (_show(number) for number in bounds)
    unit = f' {setting.unit}' if setting.unit else ''
    return ValidationError(
        f'{setting.name} takes a number from {low} to {high} in steps of {step}{unit}, not {shown!r}'
    )


def _show(number: float) -> str:
    """A number as the menu shows it: no trailing zeros, no trailing point, no negative zero."""
    text = f'{number:.6f}'.rstrip('0').rstrip('.')
    return '0' if text == '-0' else text


def choices(setting: Setting) -> Optional[list[str]]:
    """The labels a choice can take, in the order of their stored numbers; None for a number."""
    return None if setting.labels is None else [label for _, label in sorted(setting.labels.items())]


def decode(setting: Setting, data: bytes) -> str:
    """Turn the stored bytes of a setting into what the menu shows.

    Args:
        setting: The setting.
        data: Its stored bytes, as many as `width` says.

    Returns:
        The label, or the number without a trailing '.0'; 'unknown(<n>)' for a stored number the menu has no
        label for.

    Raises:
        ValidationError: If there are not exactly `width` bytes.
    """
    if len(data) != width(setting):
        raise ValidationError(f'{setting.name} is {width(setting)} bytes, not {len(data)}')
    raw = int.from_bytes(data, 'little', signed=_FORMATS[setting.fmt][1])
    if setting.labels is None:
        return _show(setting.base + raw * setting.scale)
    return setting.labels.get(raw, f'unknown({raw})')


def encode(setting: Setting, value: str) -> bytes:
    """Turn what a person typed into the bytes to store.

    Args:
        setting: The setting.
        value: A label (in any case), or for a number a plain decimal in the menu's units.

    Returns:
        The stored bytes, `width` of them.

    Raises:
        ValidationError: If the value is too long, is not a label or a finite decimal number, is off the
            setting's grid of steps, or is out of its range.
    """
    if len(value) > MAX_INPUT_CHARS:
        raise ValidationError(f'{setting.name}: the value is too long (more than {MAX_INPUT_CHARS} characters)')
    if not writable(setting):
        raise ValidationError(f'{setting.name}: its range is not known, so it can be read but not set')
    text = value.strip()
    if setting.labels is not None:
        found = [raw for raw, label in setting.labels.items() if label.lower() == text.lower()]
        raw = found[0] if found else None
    else:
        raw = _raw(setting, float(text)) if _NUMBER.fullmatch(text) else None
    if raw is None:
        raise _refusal(setting, value)
    return raw.to_bytes(width(setting), 'little', signed=_FORMATS[setting.fmt][1])


def limits(setting: Setting) -> Optional[tuple[Optional[float], Optional[float], Optional[float]]]:
    """The least and greatest value a number takes and the step between values; None for a choice.

    Only what is known: a writable number has all three, and a read-only one has just the ends and the step its
    description states, never what its storage format could hold.
    """
    if setting.labels is not None:
        return None
    step = setting.step or (setting.scale if writable(setting) else None)
    least, greatest = (None if number is None else round(number, 6) for number in (setting.minimum, setting.maximum))
    return least, greatest, None if step is None else round(step, 6)


def lookup(name: str) -> Setting:
    """Find a setting by its full name, or by the end of its name when only one setting ends so.

    Args:
        name: A setting's dotted name, or its last parts, e.g. 'bezel.style'.

    Returns:
        The setting.

    Raises:
        ValidationError: If no setting or more than one fits; the message lists up to MAX_CANDIDATES that do, or
            that contain the name.
    """
    found = [row for row in SETTINGS if row.name == name] or [row for row in SETTINGS if row.name.endswith('.' + name)]
    if len(found) == 1:
        return found[0]
    shown = name[:MAX_INPUT_CHARS]
    near = found or [row for row in SETTINGS if name and name in row.name]
    named = ', '.join(row.name for row in near[:MAX_CANDIDATES])
    if found:
        raise ValidationError(f'{shown!r} fits more than one setting: {named}')
    if near:
        raise ValidationError(f'no setting is called {shown!r}; did you mean: {named}')
    raise ValidationError(f'no setting is called {shown!r}; `rt4k set list` shows them all')


def width(setting: Setting) -> int:
    """How many bytes the setting takes in the block."""
    return _FORMATS[setting.fmt][0]


def writable(setting: Setting) -> bool:
    """Whether the setting can be set: a choice, or a number whose range the menu is known to limit."""
    return setting.labels is not None or (setting.minimum is not None and setting.maximum is not None)
