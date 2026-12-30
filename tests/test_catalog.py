"""Tests for the settings catalog: its rows, and the encodings between what a person types and what is stored."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from party_line import catalog
from party_line import commands
from party_line import firmware

SHAPE = catalog.Setting('x.shape', 100, 'u8', labels={0: 'Flat', 1: 'Cylindrical'})
BOW = catalog.Setting('x.bow', 200, 'i16', base=60.0, unit='px', minimum=-100.0, maximum=100.0)
CONVERGENCE = catalog.Setting('x.convergence', 300, 'i16', scale=0.001, unit='px', minimum=-1.0, maximum=1.0)
CROP = catalog.Setting('x.crop', 400, 'u8', base=-1.0, minimum=-1.0, maximum=100.0)
BIG = catalog.Setting('x.big', 500, 'i32', minimum=-1000.0, maximum=1000.0)
SMALL = catalog.Setting('x.small', 600, 'i8', base=1.0, scale=0.1, unit='%', minimum=-5.0, maximum=5.0)
STEPPED = catalog.Setting('x.stepped', 700, 'u8', unit='%', minimum=10.0, maximum=100.0, step=5.0)
UNBOUNDED = catalog.Setting('x.unbounded', 800, 'i16', step=2.0)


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


def test_the_catalog_has_fifty_nine_settings_in_a_fixed_order() -> None:
    """The first and last rows pin the order; the count pins the data."""
    assert len(catalog.SETTINGS) == 59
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


def _writable_values(setting: catalog.Setting) -> list[str]:
    """What a person may type for a writable setting: each label, or the menu's least and greatest value."""
    labels = catalog.choices(setting)
    bounds = catalog.limits(setting)
    return labels if labels is not None else [f'{number:g}' for number in (bounds[0], bounds[1])] if bounds else []


@pytest.mark.parametrize('setting', catalog.SETTINGS, ids=[setting.name for setting in catalog.SETTINGS])
def test_every_row_round_trips_at_its_ends_and_every_label(setting: catalog.Setting) -> None:
    """Encoding what decoding shows gives back the stored bytes, for each label or the menu's least and greatest."""
    if not catalog.writable(setting):
        assert setting.labels is None
        return
    for value in _writable_values(setting):
        stored = catalog.encode(setting, value)
        assert len(stored) == catalog.width(setting)
        assert catalog.encode(setting, catalog.decode(setting, stored)) == stored
        assert catalog.decode(setting, stored).lower() == value.lower()


_numbers = [setting for setting in catalog.SETTINGS if setting.labels is None]
_writable_numbers = [setting for setting in _numbers if catalog.writable(setting)]


@pytest.mark.parametrize('setting', _writable_numbers, ids=[setting.name for setting in _writable_numbers])
def test_a_writable_number_is_bounded_by_the_menu_at_both_ends(setting: catalog.Setting) -> None:
    """The ends and one step inside are taken; one step outside and half a step off are not."""
    low, high, step = catalog.limits(setting) or (0.0, 0.0, 1.0)
    for taken in (low, high, low + step, high - step):
        assert catalog.decode(setting, catalog.encode(setting, f'{taken:.6f}')) == f'{taken:.6f}'.rstrip('0').rstrip(
            '.'
        )
    for refused in (low - step, high + step, low + step / 2, high - step / 2):
        with pytest.raises(commands.ValidationError):
            catalog.encode(setting, f'{refused:.6f}')


@pytest.mark.parametrize('setting', _writable_numbers, ids=[setting.name for setting in _writable_numbers])
def test_a_writable_number_has_a_range_that_its_format_holds(setting: catalog.Setting) -> None:
    """Both ends are known, and each is a value the format can store."""
    assert setting.minimum is not None and setting.maximum is not None
    low, high = (setting.minimum - setting.base) / setting.scale, (setting.maximum - setting.base) / setting.scale
    bits = 8 * catalog.width(setting)
    signed = setting.fmt.startswith('i')
    assert (
        (-(1 << (bits - 1)) if signed else 0) <= low <= high <= ((1 << (bits - 1)) - 1 if signed else (1 << bits) - 1)
    )


@pytest.mark.parametrize('setting', [row for row in _numbers if not catalog.writable(row)], ids=lambda row: row.name)
def test_a_number_with_no_known_range_is_read_only(setting: catalog.Setting) -> None:
    """It decodes, and it is refused by name for any value."""
    assert catalog.decode(setting, bytes(catalog.width(setting))) is not None
    with pytest.raises(commands.ValidationError, match='can be read but not set'):
        catalog.encode(setting, '0')


def test_only_the_numbers_whose_menu_was_stepped_to_both_ends_are_writable() -> None:
    """The ranges in the catalog are those measured at the unit's menu (firmware 1.99.26), and no others."""
    assert {
        row.name.removeprefix('advanced.').removeprefix('crt_effects.'): (row.minimum, row.maximum, row.step)
        for row in _writable_numbers
    } == {
        'glass.glow': (-5.0, 9.0, None),
        'tube.vertical_bow': (0.0, 100.0, None),
        'tube.horizontal_bow': (0.0, 300.0, 5.0),
        'bezel.reflection': (0.0, 200.0, None),
        'tube.h_convergence': (0.0, 0.5, 0.01),
        'tube.v_convergence': (0.0, 0.5, 0.01),
        'glass.breathing': (0.0, 5.0, None),
        'bezel.brightness': (0.0, 100.0, 5.0),
        'bezel.zoom': (-30.0, 12.0, None),
        'bezel.details.edge_reflect_tb': (0.0, 100.0, 5.0),
        'bezel.details.edge_reflect_lr': (0.0, 100.0, 5.0),
        'bezel.details.tube_corner': (0.0, 160.0, 2.0),
        'bezel.details.inner_border': (0.0, 200.0, None),
        'bezel.details.mitre_light': (0.0, 250.0, 5.0),
        'bezel.details.refl_inset': (-64.0, 188.0, 4.0),
        'bezel.details.thickness': (4.0, 200.0, 2.0),
        'bezel.details.corner_dimming': (0.0, 100.0, 5.0),
        'bfi.variable_mprt.gain': (-10.0, 10.0, None),
        'bfi.rolling.motion_clarity': (-12.0, 12.0, None),
    }


_TRIM_MODES = ('hdmi_1080p', 'mister_240p', 'mister_480i', 'mister_gen')
_TRIM_EDGES = ('top_trim', 'bottom_trim', 'left_trim', 'right_trim')
_TRIM_NAMES = [f'output.input_crop.{mode}.{edge}' for mode in _TRIM_MODES for edge in _TRIM_EDGES]


def test_the_trims_are_the_numbers_that_stay_read_only() -> None:
    """The menu did not stop a trim, so 19 of the 35 numbers can be set and the sixteen trims cannot."""
    assert len(_numbers) == 35 and len(_writable_numbers) == 19
    assert [row.name for row in _numbers if not catalog.writable(row)] == _TRIM_NAMES


_trim_offsets = {
    'hdmi_1080p': (1542, 1798, 1286, 1030),
    'mister_240p': (1556, 1812, 1300, 1044),
    'mister_480i': (1558, 1814, 1302, 1046),
    'mister_gen': (1564, 1820, 1308, 1052),
}


def test_each_trim_row_is_at_its_measured_offset() -> None:
    """Four i16 rows for each mode, in the menu's order, at the live offsets the menu's notches were seen to move."""
    expected = {
        f'output.input_crop.{mode}.{edge}': offset
        for mode, offsets in _trim_offsets.items()
        for edge, offset in zip(_TRIM_EDGES, offsets)
    }
    assert {row.name: row.offset for row in catalog.SETTINGS if '.input_crop.' in row.name} == expected
    assert all(catalog.lookup(name).fmt == 'i16' for name in expected)


def test_a_trim_name_of_0_3_0_is_no_longer_a_setting() -> None:
    """The two names that read one mode's slot are gone; the error points at the full list."""
    for name in ('output.input_crop.left_trim', 'output.input_crop.right_trim'):
        with pytest.raises(commands.ValidationError, match='rt4k set list` shows them all'):
            catalog.lookup(name)


def test_a_bare_trim_name_is_ambiguous() -> None:
    """`left_trim` fits one row for each of the four modes, and the error lists them."""
    with pytest.raises(commands.ValidationError, match='fits more than one setting') as caught:
        catalog.lookup('left_trim')
    assert str(caught.value).split(': ', 1)[1].split(', ') == [
        f'output.input_crop.{mode}.left_trim' for mode in _TRIM_MODES
    ]


_menu_ends = {
    'vertical_bow': (-60, 40, '0', '100'),
    'horizontal_bow': (-50, 250, '0', '300'),
    'h_convergence': (0, 500, '0', '0.5'),
    'v_convergence': (0, 500, '0', '0.5'),
    'breathing': (-10, 40, '0', '5'),
    'brightness': (-40, 60, '0', '100'),
    'reflection': (-70, 130, '0', '200'),
    'glow': (-5, 9, '-5', '9'),
    'thickness': (5, 201, '4', '200'),
    'inner_border': (1, 201, '0', '200'),
    'tube_corner': (1, 161, '0', '160'),
    'mitre_light': (1, 251, '0', '250'),
    'refl_inset': (1, 253, '-64', '188'),
    'edge_reflect_tb': (1, 101, '0', '100'),
    'edge_reflect_lr': (1, 101, '0', '100'),
    'corner_dimming': (0, 100, '0', '100'),
    'gain': (-10, 10, '-10', '10'),
}


@pytest.mark.parametrize('case', _menu_ends.items(), ids=list(_menu_ends))
def test_a_number_ends_where_the_menu_was_seen_to_end(case: tuple[str, tuple[int, int, str, str]]) -> None:
    """The stored number seen at each end of the menu is what the catalog stores for the least and greatest value it takes.

    For Mitre Light and Refl. Inset the greatest value `set` takes is the last notch on the step grid, 250 and 188,
    which stores 251 and 253; the menu's own last press, to 254 and +190, stores 255.
    """
    name, (low, high, shown_low, shown_high) = case
    setting = catalog.lookup(name)
    assert [catalog.encode(setting, shown) for shown in (shown_low, shown_high)] == [
        _stored(setting, raw) for raw in (low, high)
    ]


_off_grid_ends = {'mitre_light': ('254', '254'), 'refl_inset': ('190', '190')}


@pytest.mark.parametrize('case', _off_grid_ends.items(), ids=list(_off_grid_ends))
def test_a_menu_that_ends_off_its_step_grid_is_set_to_the_last_value_on_it(case: tuple[str, tuple[str, str]]) -> None:
    """Mitre Light's last notch is 254 and Refl. Inset's +190, off their grids of 5 and 4: read, not set."""
    name, (last, read) = case
    setting = catalog.lookup(name)
    with pytest.raises(commands.ValidationError):
        catalog.encode(setting, last)
    assert catalog.decode(setting, _stored(setting, 255)) == read
    assert catalog.limits(setting)[1] == {'mitre_light': 250.0, 'refl_inset': 188.0}[name]


@pytest.mark.parametrize(
    'name',
    ['edge_reflect_tb', 'edge_reflect_lr', 'tube_corner', 'inner_border', 'mitre_light', 'refl_inset', 'thickness'],
)
def test_a_bezel_details_number_cannot_be_set_to_the_styles_default(name: str) -> None:
    """A stored 0 is the bezel style's own default: it reads, but the menu cannot step to it and neither can `set`."""
    setting = catalog.lookup(name)
    shown = catalog.decode(setting, b'\x00')
    assert float(shown) < (setting.minimum or 0.0)
    with pytest.raises(commands.ValidationError):
        catalog.encode(setting, shown)


_decodes: dict[str, tuple[catalog.Setting, bytes, str]] = {
    'a_label': (SHAPE, b'\x01', 'Cylindrical'),
    'an_unlabelled_value': (SHAPE, b'\x07', 'unknown(7)'),
    'a_based_number': (BOW, (-20).to_bytes(2, 'little', signed=True), '40'),
    'a_scaled_number': (CONVERGENCE, (-300).to_bytes(2, 'little', signed=True), '-0.3'),
    'a_fraction_that_is_whole': (SMALL, b'\x0a', '2'),
    'a_negative_base': (CROP, b'\x00', '-1'),
    'zero_shown_plainly': (CONVERGENCE, b'\x00\x00', '0'),
    'bezel_brightness_one_notch': (catalog.lookup('bezel.brightness'), b'\x05', '45'),
    'bezel_brightness_below_forty': (catalog.lookup('bezel.brightness'), b'\xfb', '35'),
    'refl_inset_at_its_least_stored_number': (catalog.lookup('refl_inset'), b'\x01', '-64'),
    'refl_inset_at_its_greatest_stored_number': (catalog.lookup('refl_inset'), b'\xff', '190'),
    'refl_inset_at_the_styles_default': (catalog.lookup('refl_inset'), b'\x00', '-65'),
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
    'the_greatest_value': (BIG, '1000', (1000).to_bytes(4, 'little')),
    'a_stepped_least': (STEPPED, '10', b'\x0a'),
    'a_stepped_value': (STEPPED, '55', b'\x37'),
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
    'just_over_the_menus_range': (BIG, '1001'),
    'off_the_menus_step': (STEPPED, '12'),
    'half_a_menu_step': (STEPPED, '12.5'),
    'under_the_menus_least': (STEPPED, '5'),
    'a_number_with_no_known_range': (UNBOUNDED, '0'),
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
    with pytest.raises(commands.ValidationError, match='in steps of 1'):
        catalog.encode(BIG, '1' * catalog.MAX_INPUT_CHARS)
    assert catalog.encode(BOW, '0' * 30 + '60') == (0).to_bytes(2, 'little')


def test_the_rows_are_plain_data() -> None:
    """Rows are values: equal rows are equal, and they cannot be changed."""
    first: Any = catalog.SETTINGS[0]
    assert first == dataclasses.replace(first)
    with pytest.raises(dataclasses.FrozenInstanceError):
        first.offset = 0


def test_lookup_takes_an_exact_name() -> None:
    """The full dotted name finds its setting."""
    first = catalog.SETTINGS[0]
    assert catalog.lookup(first.name) is first


def test_lookup_takes_the_last_parts_of_a_name_when_one_setting_ends_so() -> None:
    """A short name works when exactly one setting's name ends with it after a dot."""
    assert catalog.lookup('bezel.style').name == 'advanced.crt_effects.bezel.style'
    assert catalog.lookup('auto_crop').name == 'advanced.hdmi_receiver.mister_dv1.auto_crop'


def test_lookup_of_an_ambiguous_name_lists_what_it_matches(monkeypatch: pytest.MonkeyPatch) -> None:
    """With two settings ending the same way, neither is chosen and both are named."""
    rows = (catalog.Setting('a.x.size', 0, 'u8'), catalog.Setting('b.x.size', 1, 'u8'), catalog.Setting('c.y', 2, 'u8'))
    monkeypatch.setattr(catalog, 'SETTINGS', rows)
    with pytest.raises(commands.ValidationError, match=r'a\.x\.size, b\.x\.size'):
        catalog.lookup('size')


def test_lookup_of_an_exact_name_wins_over_a_suffix(monkeypatch: pytest.MonkeyPatch) -> None:
    """A name that is whole is that setting, though another setting ends with it."""
    rows = (catalog.Setting('size', 0, 'u8'), catalog.Setting('b.size', 1, 'u8'))
    monkeypatch.setattr(catalog, 'SETTINGS', rows)
    assert catalog.lookup('size') is rows[0]


def test_lookup_of_an_unknown_name_offers_the_names_that_contain_it() -> None:
    """A misspelt tail still points at the settings it resembles, and never more than the cap."""
    with pytest.raises(commands.ValidationError, match='advanced.crt_effects.bezel.style'):
        catalog.lookup('bezel.styl')
    with pytest.raises(commands.ValidationError) as many:
        catalog.lookup('advanced')
    assert str(many.value).count('advanced.') == catalog.MAX_CANDIDATES


@pytest.mark.parametrize('name', ['', 'nonsense', 'Bezel.Style', 'bezel..style', 'set list'])
def test_lookup_of_a_name_nothing_matches_says_so(name: str) -> None:
    """No match, and nothing to offer, is an error that points at the listing."""
    with pytest.raises(commands.ValidationError, match='rt4k set list'):
        catalog.lookup(name)


def test_the_error_for_a_choice_names_its_labels() -> None:
    """A refused label says what the choices are."""
    with pytest.raises(commands.ValidationError, match='one of Flat, Cylindrical'):
        catalog.encode(SHAPE, 'Square')


_range_messages = {
    'a_unit_after_the_number': (
        catalog.Setting('x.pct', 0, 'u8', base=-1.0, unit='%', minimum=-1.0, maximum=100.0),
        '12 %',
        '-1 to 100 in steps of 1 %',
    ),
    'an_off_grid_fraction': (CONVERGENCE, '0.0005', '-1 to 1 in steps of 0.001 px'),
    'words': (BOW, 'abc', '-100 to 100 in steps of 1 px'),
    'out_of_range': (SMALL, '99', '-5 to 5 in steps of 0.1 %'),
    'a_unitless_number': (BIG, 'x', '-1000 to 1000 in steps of 1'),
}


@pytest.mark.parametrize('case', _range_messages.values(), ids=list(_range_messages))
def test_the_error_for_a_number_names_its_range_step_and_unit(case: tuple[catalog.Setting, str, str]) -> None:
    """An out-of-range or off-grid value says what would have been taken."""
    setting, value, said = case
    with pytest.raises(commands.ValidationError, match=said) as caught:
        catalog.encode(setting, value)
    assert setting.name in str(caught.value)


def test_limits_and_choices() -> None:
    """What the listing shows: the labels of a choice, the range and step of a number."""
    assert catalog.choices(SHAPE) == ['Flat', 'Cylindrical']
    assert catalog.choices(BOW) is None
    assert catalog.limits(BOW) == (-100.0, 100.0, 1.0)
    assert catalog.limits(UNBOUNDED) == (None, None, 2.0)
    assert catalog.limits(catalog.Setting('x.nothing', 0, 'u8')) == (None, None, None)
    assert catalog.limits(STEPPED) == (10.0, 100.0, 5.0)
    assert catalog.limits(SHAPE) is None


@pytest.mark.parametrize('setting', [SHAPE, BOW])
def test_a_value_over_the_cap_is_said_to_be_too_long(setting: catalog.Setting) -> None:
    """The message says what is wrong, not what the setting takes."""
    with pytest.raises(commands.ValidationError, match='the value is too long') as caught:
        catalog.encode(setting, 'x' * (catalog.MAX_INPUT_CHARS + 1))
    assert setting.name in str(caught.value)


def test_rf_noise_has_the_seven_levels_of_the_menu() -> None:
    """The levels stepped through on the unit's menu on firmware 1.99.37, in the order they are stored."""
    setting = next(s for s in catalog.SETTINGS if s.name.endswith('.rf_noise'))
    assert setting.labels == dict(enumerate(('Off', 'Faint', 'Soft', 'Light', 'Medium', 'Heavy', 'Extreme')))
