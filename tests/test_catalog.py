"""Tests for the settings catalog: its rows, and the encodings between what a person types and what is stored."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from party_line import catalog
from party_line import commands
from party_line import firmware

SHAPE = catalog.Setting('x.shape', 100, 'u8', labels={0: 'Flat', 1: 'Cylindrical'})
BOW = catalog.Setting('x.bow', 200, 'i16', base=60.0, unit='px')
CONVERGENCE = catalog.Setting('x.convergence', 300, 'i16', scale=0.001, unit='px')
CROP = catalog.Setting('x.crop', 400, 'u8', base=-1.0)
BIG = catalog.Setting('x.big', 500, 'i32')
SMALL = catalog.Setting('x.small', 600, 'i8', base=1.0, scale=0.1, unit='%')


def _raw(setting: catalog.Setting) -> list[int]:
    """The stored numbers that make sense for a setting: each label's, or the format's least and greatest."""
    if setting.labels is not None:
        return sorted(setting.labels)
    bits = 8 * catalog.width(setting)
    signed = setting.fmt.startswith('i')
    return [-(1 << (bits - 1)), (1 << (bits - 1)) - 1] if signed else [0, (1 << bits) - 1]


def _stored(setting: catalog.Setting, raw: int) -> bytes:
    """A stored number as the bytes of the setting."""
    return raw.to_bytes(catalog.width(setting), 'little', signed=setting.fmt.startswith('i'))


def test_the_catalog_has_forty_five_settings_in_a_fixed_order() -> None:
    """The first and last rows pin the order; the count pins the data."""
    assert len(catalog.SETTINGS) == 45
    assert catalog.SETTINGS[0].name == 'advanced.hdmi_receiver.mister_dv1.auto_decimate'
    assert catalog.SETTINGS[-1].name == 'advanced.bfi.rolling.multi_frame_glow'


def test_names_are_unique_and_none_is_a_subcommand_word() -> None:
    """`set list` and `set get` must never be a setting's name."""
    names = [setting.name for setting in catalog.SETTINGS]
    assert len(set(names)) == len(names)
    assert not {'list', 'get'} & set(names)
    assert not {name.rsplit('.', 1)[-1] for name in names} & {'list', 'get'}


def test_no_two_settings_overlap() -> None:
    """Each setting has its own bytes."""
    spans = sorted((setting.offset, setting.offset + catalog.width(setting)) for setting in catalog.SETTINGS)
    assert all(end <= start for (_, end), (start, _) in zip(spans, spans[1:]))


@pytest.mark.parametrize('layout', firmware.LAYOUTS, ids=[layout.firmware for layout in firmware.LAYOUTS])
def test_catalog_fits_every_layout(layout: firmware.Layout) -> None:
    """A write never reaches the first offset a poke may not: this is what makes the check before the port sound."""
    assert all(setting.offset + catalog.width(setting) <= layout.poke_limit for setting in catalog.SETTINGS)


def test_every_setting_has_a_known_format_and_a_description() -> None:
    """The format is one of the four, and the description says where in the menu."""
    assert {setting.fmt for setting in catalog.SETTINGS} <= {'u8', 'i8', 'i16', 'i32'}
    assert all(setting.desc and setting.name.count('.') >= 1 for setting in catalog.SETTINGS)


def test_a_labelled_setting_has_no_base_scale_or_unit() -> None:
    """A choice is its labels alone; a number is its base, scale and unit alone."""
    assert all(
        setting.labels is None or (setting.base, setting.scale, setting.unit) == (0.0, 1.0, '')
        for setting in catalog.SETTINGS
    )
    assert all(
        len({label.lower() for label in s.labels.values()}) == len(s.labels) for s in catalog.SETTINGS if s.labels
    )


_widths = {'u8': 1, 'i8': 1, 'i16': 2, 'i32': 4}


@pytest.mark.parametrize('fmt', _widths)
def test_width_is_the_formats(fmt: str) -> None:
    """One, one, two and four bytes."""
    assert catalog.width(catalog.Setting('a.b', 0, fmt)) == _widths[fmt]


@pytest.mark.parametrize('setting', catalog.SETTINGS, ids=[setting.name for setting in catalog.SETTINGS])
def test_every_row_round_trips_at_its_ends_and_every_label(setting: catalog.Setting) -> None:
    """Encoding what decoding shows gives back the stored bytes, for each label or the least and greatest number."""
    for raw in _raw(setting):
        stored = _stored(setting, raw)
        shown = catalog.decode(setting, stored)
        assert catalog.encode(setting, shown) == stored
        assert len(stored) == catalog.width(setting)


_decodes: dict[str, tuple[catalog.Setting, bytes, str]] = {
    'a_label': (SHAPE, b'\x01', 'Cylindrical'),
    'an_unlabelled_value': (SHAPE, b'\x07', 'unknown(7)'),
    'a_based_number': (BOW, (-20).to_bytes(2, 'little', signed=True), '40'),
    'a_scaled_number': (CONVERGENCE, (-300).to_bytes(2, 'little', signed=True), '-0.3'),
    'a_fraction_that_is_whole': (SMALL, b'\x0a', '2'),
    'a_negative_base': (CROP, b'\x00', '-1'),
    'zero_shown_plainly': (CONVERGENCE, b'\x00\x00', '0'),
    'a_wide_number': (BIG, (-5).to_bytes(4, 'little', signed=True), '-5'),
}


@pytest.mark.parametrize('case', _decodes.values(), ids=list(_decodes))
def test_decode(case: tuple[catalog.Setting, bytes, str]) -> None:
    """The label, or the number without a trailing zero; an unlabelled value is named, not guessed."""
    setting, data, shown = case
    assert catalog.decode(setting, data) == shown


@pytest.mark.parametrize('data', [b'', b'\x00\x00'])
def test_decode_of_the_wrong_length_is_refused(data: bytes) -> None:
    """Bytes of another length than the format's are not a value."""
    with pytest.raises(commands.ValidationError, match='1 bytes'):
        catalog.decode(SHAPE, data)


_encodes: dict[str, tuple[catalog.Setting, str, bytes]] = {
    'a_label': (SHAPE, 'Cylindrical', b'\x01'),
    'a_label_in_another_case': (SHAPE, 'cYLINDRICAL', b'\x01'),
    'a_label_with_spaces_round_it': (SHAPE, '  flat ', b'\x00'),
    'a_based_number': (BOW, '40', (-20).to_bytes(2, 'little', signed=True)),
    'a_scaled_number': (CONVERGENCE, '-0.3', (-300).to_bytes(2, 'little', signed=True)),
    'a_scaled_fraction': (CONVERGENCE, '0.007', (7).to_bytes(2, 'little', signed=True)),
    'a_tenth': (SMALL, '1.7', b'\x07'),
    'a_negative_base': (CROP, '-1', b'\x00'),
    'the_greatest_value': (BIG, '2147483647', (2**31 - 1).to_bytes(4, 'little')),
}


@pytest.mark.parametrize('case', _encodes.values(), ids=list(_encodes))
def test_encode(case: tuple[catalog.Setting, str, bytes]) -> None:
    """A label in any case, or a decimal in the menu's units, gives the stored bytes."""
    setting, value, stored = case
    assert catalog.encode(setting, value) == stored


_refused: dict[str, tuple[catalog.Setting, str]] = {
    'an_unknown_label': (SHAPE, 'Square'),
    'a_number_for_a_choice': (SHAPE, '1'),
    'an_empty_value': (BOW, ''),
    'a_unit_after_the_number': (BOW, '12 %'),
    'words': (BOW, 'abc'),
    'a_hexadecimal_number': (BOW, '0x10'),
    'an_exponent': (BOW, '1e1'),
    'an_underscore': (BOW, '1_0'),
    'a_plus_sign': (BOW, '+5'),
    'a_leading_point': (CONVERGENCE, '.5'),
    'an_off_grid_number': (BOW, '40.5'),
    'an_off_grid_fraction': (CONVERGENCE, '0.0005'),
    'out_of_range_below': (CROP, '-2'),
    'out_of_range_above': (CROP, '255'),
    'a_wide_number_out_of_range': (BIG, '2147483648'),
    'infinity': (BOW, 'inf'),
    'minus_infinity': (BOW, '-inf'),
    'not_a_number': (BOW, 'nan'),
    'a_word_for_infinity': (BOW, 'Infinity'),
    'a_number_of_many_digits': (BIG, '1' * 33),
    'a_long_label': (SHAPE, 'Flat' + ' ' * 40),
    'a_newline': (SHAPE, 'Flat\nCylindrical'),
}


@pytest.mark.parametrize('case', _refused.values(), ids=list(_refused))
def test_encode_refuses_what_does_not_fit(case: tuple[catalog.Setting, str]) -> None:
    """A value that is not a label or a number on the grid and in the range is refused, never rounded or clamped."""
    setting, value = case
    with pytest.raises(commands.ValidationError):
        catalog.encode(setting, value)


def test_a_value_of_thirty_two_characters_is_not_too_long() -> None:
    """The cap is on the length of the input, and a 32-digit number is then out of range, not too long."""
    with pytest.raises(commands.ValidationError, match='cannot take'):
        catalog.encode(BIG, '1' * catalog.MAX_INPUT_CHARS)
    assert catalog.encode(BOW, '0' * 30 + '60') == (0).to_bytes(2, 'little')


def test_the_rows_are_plain_data() -> None:
    """Rows are values: equal rows are equal, and they cannot be changed."""
    first: Any = catalog.SETTINGS[0]
    assert first == dataclasses.replace(first)
    with pytest.raises(dataclasses.FrozenInstanceError):
        first.offset = 0
