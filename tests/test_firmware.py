"""Tests for firmware version parsing and feature gates."""

from __future__ import annotations

import re

import pytest

from party_line import firmware

_parse_cases = {
    'three_parts': {'text': '1.99.21', 'expected': (1, 99, 21)},
    'two_parts': {'text': '1.75', 'expected': (1, 75)},
    'four_parts': {'text': '1.2.3.4', 'expected': (1, 2, 3, 4)},
    'leading_zero': {'text': '1.099.021', 'expected': (1, 99, 21)},
    'nine_digits': {'text': '1.123456789', 'expected': (1, 123456789)},
    'superscript': {'text': '1.9²', 'expected': None},
    'arabic_indic_digits': {'text': '1.٣', 'expected': None},
    'empty': {'text': '', 'expected': None, 'measured_reads': False},
    'one_part': {'text': '1', 'expected': None},
    'five_parts': {'text': '1.2.3.4.5', 'expected': None},
    'empty_part': {'text': '1..2', 'expected': None},
    'trailing_dot': {'text': '1.2.', 'expected': None},
    'letters': {'text': '1.99.x', 'expected': None},
    'sign': {'text': '1.-9', 'expected': None},
    'space': {'text': '1. 9', 'expected': None},
    'ten_digits': {'text': '1.1234567890', 'expected': None},
    'huge_part': {'text': '1.' + '9' * 5000, 'expected': None},
}


class _Spy(str):
    """A string that remembers how it was asked to split."""

    splits: list[int]

    def split(self, sep=None, maxsplit=-1):  # type: ignore[no-untyped-def, override]
        """Record the split's limit, then split."""
        self.splits.append(maxsplit)
        return str.split(self, sep, maxsplit)


def test_a_version_of_many_dots_is_not_split_into_all_its_pieces() -> None:
    """The part count is bounded before the list is built, and a fifth piece still fails it."""
    spy = _Spy('.' * 100000)
    spy.splits = []
    assert firmware.parse_version(spy) is None
    assert spy.splits == [firmware.MAX_PARTS]
    assert firmware.parse_version('1.2.3.4.5') is None


_gate_cases = {
    'read_below': {'text': '1.98.9', 'reads': False, 'shot': False, 'measured_reads': False},
    'read_boundary': {'text': '1.99.0', 'reads': True, 'shot': False, 'measured_reads': False},
    'the_old_floor': {'text': '1.75.0', 'reads': False, 'shot': False, 'measured_reads': False},
    'shot_below': {'text': '1.99.8', 'reads': True, 'shot': False, 'measured_reads': False},
    'shot_boundary': {'text': '1.99.9', 'reads': True, 'shot': True, 'measured_reads': False},
    'measured': {'text': '1.99.21', 'reads': True, 'shot': True, 'measured_reads': False},
    'measured_later': {'text': '1.99.26', 'reads': True, 'shot': True, 'measured_reads': True},
    'measured_before_the_last': {'text': '1.99.34', 'reads': True, 'shot': True, 'measured_reads': True},
    'after_every_measured': {'text': '1.99.38', 'reads': True, 'shot': True, 'measured_reads': False},
    'measured_last': {'text': '1.99.37', 'reads': True, 'shot': True, 'measured_reads': True},
    'just_after_measured': {'text': '1.99.27', 'reads': True, 'shot': True, 'measured_reads': False},
    'measured_with_a_fourth_part': {'text': '1.99.26.0', 'reads': True, 'shot': True, 'measured_reads': False},
    'two_parts_below': {'text': '1.98', 'reads': False, 'shot': False, 'measured_reads': False},
    'two_parts_below_shot': {'text': '1.99', 'reads': True, 'shot': False, 'measured_reads': False},
    'four_parts_past_shot': {'text': '1.99.9.1', 'reads': True, 'shot': True, 'measured_reads': False},
    'newer_major': {'text': '2.0', 'reads': True, 'shot': True, 'measured_reads': False},
    'garbled': {'text': '1.9²', 'reads': False, 'shot': False, 'measured_reads': False},
    'empty': {'text': '', 'reads': False, 'shot': False, 'measured_reads': False},
}

_MEASURED = 'struct size=22876 poke_limit=22504 pad0=9696 ver=109'

_layout_cases = {
    'measured': {'firmware': '1.99.21', 'line': _MEASURED, 'matches': True},
    'measured_later': {'firmware': '1.99.26', 'line': _MEASURED, 'matches': True},
    'between_the_two': {'firmware': '1.99.22', 'line': _MEASURED, 'matches': False},
    'measured_before_the_last': {'firmware': '1.99.34', 'line': _MEASURED, 'matches': True},
    'after_every_measured': {'firmware': '1.99.38', 'line': _MEASURED, 'matches': False},
    'measured_last': {'firmware': '1.99.37', 'line': _MEASURED, 'matches': True},
    'between_two': {'firmware': '1.99.27', 'line': _MEASURED, 'matches': False},
    'later_other_pad': {'firmware': '1.99.26', 'line': _MEASURED.replace('pad0=9696', 'pad0=9692'), 'matches': False},
    'other_pad': {'firmware': '1.99.21', 'line': _MEASURED.replace('pad0=9696', 'pad0=9692'), 'matches': False},
    'other_firmware': {'firmware': '1.99.19', 'line': _MEASURED, 'matches': False},
    'newer_firmware': {'firmware': '1.99.22', 'line': _MEASURED, 'matches': False},
    'trailing_space': {'firmware': '1.99.21', 'line': _MEASURED + ' ', 'matches': False},
    'prefix_only': {'firmware': '1.99.21', 'line': 'struct size=22876', 'matches': False},
    'empty_line': {'firmware': '1.99.21', 'line': '', 'matches': False},
    'empty_firmware': {'firmware': '', 'line': _MEASURED, 'matches': False},
}


@pytest.mark.parametrize('case', _parse_cases.values(), ids=_parse_cases.keys())
def test_parse_version(case: dict) -> None:
    """Test a version parses to its numbers, or to None when any part is not plain ASCII digits."""
    assert firmware.parse_version(case['text']) == case['expected']


def test_versions_compare_numerically() -> None:
    """Test parsed versions order by number, not by text."""
    newest = firmware.parse_version('1.99.21')
    middle = firmware.parse_version('1.99.9')
    oldest = firmware.parse_version('1.75.0')
    assert newest is not None
    assert middle is not None
    assert oldest is not None
    assert newest > middle > oldest


@pytest.mark.parametrize('case', _gate_cases.values(), ids=_gate_cases.keys())
def test_gates(case: dict) -> None:
    """Test each gate opens at its boundary version and stays shut for an unparseable one."""
    assert firmware.supports_reads(case['text']) is case['reads']
    assert firmware.supports_shot(case['text']) is case['shot']
    assert firmware.supports_measured_reads(case['text']) is case['measured_reads']


@pytest.mark.parametrize('case', _layout_cases.values(), ids=_layout_cases.keys())
def test_layout_for(case: dict) -> None:
    """Test a layout is returned only when firmware and struct line both equal a measured row exactly."""
    layout = firmware.layout_for(case['firmware'], case['line'])
    assert (layout is not None) is case['matches']
    if case['matches']:
        assert layout == next(row for row in firmware.LAYOUTS if row.firmware == case['firmware'])


def test_the_table_holds_the_four_measured_layouts() -> None:
    """1.99.21, 1.99.26, 1.99.34 and 1.99.37 printed the same `struct` line, and each has its own row."""
    assert [(row.firmware, row.struct) for row in firmware.LAYOUTS] == [
        ('1.99.21', _MEASURED),
        ('1.99.26', _MEASURED),
        ('1.99.34', _MEASURED),
        ('1.99.37', _MEASURED),
    ]


@pytest.mark.parametrize('layout', firmware.LAYOUTS, ids=[row.firmware for row in firmware.LAYOUTS])
def test_layout_numbers_agree_with_struct_line(layout: firmware.Layout) -> None:
    """Test each row's size and poke_limit are the numbers inside its own struct string."""
    fields = dict(re.findall(r'(\w+)=(\d+)', layout.struct))
    assert layout.size == int(fields['size'])
    assert layout.poke_limit == int(fields['poke_limit'])
    assert firmware.parse_version(layout.firmware) is not None


def test_the_measured_reads_gate_names_only_the_firmware_it_was_measured_on() -> None:
    """The gate for the measured reads names each firmware they ran on, versions the package can parse."""
    assert firmware.MEASURED_READS == ('1.99.26', '1.99.34', '1.99.37')
    assert all(firmware.parse_version(version) is not None for version in firmware.MEASURED_READS)


_vmeas_layout_cases = {
    'the_measured_one': {'args': ('1.99.26', 224, '109'), 'matches': True},
    'the_one_before_the_last': {'args': ('1.99.34', 224, '109'), 'matches': True},
    'the_last_one': {'args': ('1.99.37', 224, '109'), 'matches': True},
    'another_firmware': {'args': ('1.99.21', 224, '109'), 'matches': False},
    'a_fourth_part': {'args': ('1.99.26.0', 224, '109'), 'matches': False},
    'another_size': {'args': ('1.99.26', 540, '109'), 'matches': False},
    'another_version': {'args': ('1.99.26', 224, '110'), 'matches': False},
}


@pytest.mark.parametrize('case', _vmeas_layout_cases.values(), ids=_vmeas_layout_cases.keys())
def test_vmeas_layout_matches_only_its_own_numbers(case: dict) -> None:
    """Test a layout is returned only when the firmware, the block size and the layout version all equal a row."""
    layout = firmware.vmeas_layout_for(*case['args'])
    assert (layout is not None) is case['matches']
    if case['matches']:
        assert layout == next(row for row in firmware.VMEAS_LAYOUTS if row.firmware == case['args'][0])


@pytest.mark.parametrize('layout', firmware.VMEAS_LAYOUTS, ids=[row.firmware for row in firmware.VMEAS_LAYOUTS])
def test_vmeas_layout_offsets_fit_its_size(layout: firmware.VmeasLayout) -> None:
    """Test every field of a layout, at its width, lies inside the block."""
    widths = {'mode': 1, 'pixel_clock': 4}
    for name in ('mode', 'htotal', 'hactive', 'hfront', 'hsync', 'hback', 'vactive', 'vtotal', 'pixel_clock'):
        assert getattr(layout, name) + widths.get(name, 2) <= layout.size
    assert firmware.parse_version(layout.firmware) is not None


def test_the_measured_modes_are_their_trim_slots_plus_110() -> None:
    """The four input modes read on 1.99.26 are named, and their numbers are the trim slots 3, 10, 11 and 14 plus 110."""
    assert firmware.MODE_NAMES == {113: 'HDMI. 1080p', 120: 'MiSTer 240p', 121: 'MiSTer 480i', 124: 'MiSTer Gen.'}
    assert firmware.MODE_SLOT_OFFSET == 110
    assert [firmware.mode_slot(number) for number in firmware.MODE_NAMES] == [3, 10, 11, 14]


@pytest.mark.parametrize('number', [0, 109, 110, 112, 114, 125, 255])
def test_an_unmeasured_mode_number_has_no_slot(number: int) -> None:
    """Only the four measured numbers give a slot: that the number is the slot plus 110 is not shown for any other."""
    assert firmware.mode_slot(number) is None
