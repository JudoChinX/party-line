"""Tests for the allowlist and its validators."""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any
from typing import Callable

import pytest

from party_line import commands
from party_line import firmware
from party_line import rtl1
from tests import fake_rt4k

FIXTURES = Path(__file__).parent / 'fixtures'

_render_cases = {
    'ver': {'name': 'ver', 'value': None, 'expected': 'ver'},
    'profile': {'name': 'profile', 'value': None, 'expected': 'prof get'},
    'load_with_spaces': {'name': 'load', 'value': '_CRT/JVC D200.rt4', 'expected': 'prof load _CRT/JVC D200.rt4'},
    'load_upper_suffix': {'name': 'load', 'value': 'DV1/SNES.RT4', 'expected': 'prof load DV1/SNES.RT4'},
    'osd': {'name': 'osd', 'value': None, 'expected': 'osd -a'},
    'get': {
        'name': 'get',
        'value': '/profile/DV1/MENU.rt4',
        'fields': {'offset': 0, 'length': 262144},
        'expected': 'get -a -o 0 -l 262144 -- /profile/DV1/MENU.rt4',
    },
    'get_screenshot': {
        'name': 'get',
        'value': '/screenshots/snap 0.png',
        'fields': {'offset': 262144, 'length': 262144},
        'expected': 'get -a -o 262144 -l 262144 -- /screenshots/snap 0.png',
    },
    'stat_screenshot': {'name': 'stat', 'value': '/screenshots/snap 0.png', 'expected': 'stat /screenshots/snap 0.png'},
    'ls': {'name': 'ls', 'value': '/profile', 'expected': 'ls /profile'},
    'remote': {'name': 'remote', 'value': 'menu', 'expected': 'remote menu'},
    'remote_aux8': {'name': 'remote', 'value': 'aux8', 'expected': 'remote aux8'},
    'struct': {'name': 'struct', 'value': None, 'expected': 'struct'},
    'peek': {'name': 'peek', 'value': None, 'fields': {'offset': 0x100, 'length': 64}, 'expected': 'peek 0x100 64'},
    'poke': {'name': 'poke', 'value': None, 'fields': {'offset': 0x40, 'data': '0aff'}, 'expected': 'poke 0x40 0aff'},
    'apply': {'name': 'apply', 'value': None, 'expected': 'apply full'},
    'snap_status': {'name': 'snap-status', 'value': None, 'expected': 'snap'},
    'snap_take_1': {'name': 'snap-take', 'value': '1', 'expected': 'snap 1'},
    'snap_take_2': {'name': 'snap-take', 'value': '2', 'expected': 'snap 2'},
    'rm': {'name': 'rm', 'value': '/screenshots/snap 0.png', 'expected': 'rm /screenshots/snap 0.png'},
    'wake': {'name': 'wake', 'value': None, 'expected': 'pwr on'},
    'card_mv': {
        'name': 'card-mv',
        'value': '/a b.bin',
        'fields': {'target': '/c/d e.bin'},
        'expected': 'mv /a b.bin|/c/d e.bin',
    },
    'card_mv_force': {
        'name': 'card-mv-force',
        'value': '/a.bin',
        'fields': {'target': '/b.bin'},
        'expected': 'mv -f /a.bin|/b.bin',
    },
    'card_rm': {'name': 'card-rm', 'value': '/rt4kup.bin', 'expected': 'rm /rt4kup.bin'},
    'card_mkdir': {'name': 'card-mkdir', 'value': '/profile/My Profiles', 'expected': 'mkdir /profile/My Profiles'},
    'prof_save': {'name': 'prof-save', 'value': 'DV1/My SNES.rt4', 'expected': 'prof save DV1/My SNES.rt4'},
    'fwup_go': {'name': 'fwup-go', 'value': '1a2b3c4d', 'expected': 'fwup go 1a2b3c4d'},
    'vmeas_info': {'name': 'vmeas-info', 'value': '2', 'expected': 'vmeas -s 2'},
    'vmeas_chunk': {
        'name': 'vmeas-chunk',
        'value': '0',
        'fields': {'offset': 0, 'length': 224},
        'expected': 'vmeas -s 0 0 224',
    },
    'vmeas_chunk_decimal': {
        'name': 'vmeas-chunk',
        'value': '1',
        'fields': {'offset': 256, 'length': 256},
        'expected': 'vmeas -s 1 256 256',
    },
}

_refuse_cases = {
    'crlf_injection': {'name': 'load', 'value': 'DV1/A.rt4\rrm /x'},
    'newline_injection': {'name': 'stat', 'value': '/a\nrm /b'},
    'tab': {'name': 'stat', 'value': '/a\tb'},
    'dotdot': {'name': 'load', 'value': '../x.rt4'},
    'dotdot_middle': {'name': 'stat', 'value': '/profile/../x'},
    'dotdot_backslash': {'name': 'get', 'value': '/profile\\..\\x'},
    'too_long': {'name': 'load', 'value': 'a' * 197 + '.rt4'},
    'empty': {'name': 'stat', 'value': ''},
    'non_ascii': {'name': 'load', 'value': 'DV1/é.rt4'},
    'load_absolute': {'name': 'load', 'value': '/profile/DV1/A.rt4'},
    'load_wrong_suffix': {'name': 'load', 'value': 'DV1/A.txt'},
    'card_relative': {'name': 'stat', 'value': 'profile/A.rt4'},
    'card_space': {'name': 'ls', 'value': '/_CRT Emulation'},
    'unknown_key': {'name': 'remote', 'value': 'rm'},
    'missing_arg': {'name': 'stat', 'value': None},
    'unexpected_arg': {'name': 'ver', 'value': 'x'},
    'snap_slot_0': {'name': 'snap-take', 'value': '0'},
    'snap_slot_3': {'name': 'snap-take', 'value': '3'},
    'snap_slot_12': {'name': 'snap-take', 'value': '12'},
    'snap_slot_newline': {'name': 'snap-take', 'value': '1\n'},
    'snap_slot_empty': {'name': 'snap-take', 'value': ''},
    'rm_a_profile': {'name': 'rm', 'value': '/profile/DV1/MENU.rt4'},
    'rm_a_subfolder': {'name': 'rm', 'value': '/screenshots/a/b.png'},
    'rm_two_commands': {'name': 'rm', 'value': '/screenshots/a.png\rrm /profile'},
}


_screenshot_accept_cases = {
    'plain': '/screenshots/snap0.png',
    'with_space': '/screenshots/snap 0.png',
    'upper_suffix': '/screenshots/snap 12.PNG',
}

_screenshot_refuse_cases = {
    'subfolder': '/screenshots/a/b.png',
    'backslash': '/screenshots/a\\b.png',
    'dotdot_name': '/screenshots/..png',
    'dotdot_inside': '/screenshots/a..b.png',
    'hidden': '/screenshots/.x.png',
    'empty_name': '/screenshots/.png',
    'wrong_suffix': '/screenshots/x.bmp',
    'other_folder': '/profile/a b.rt4',
    'carriage_return': '/screenshots/snap\r0.png',
    'non_ascii': '/screenshots/é.png',
    'too_long': '/screenshots/' + 'a' * 184 + '.png',
}


@pytest.mark.parametrize('path', list(_screenshot_accept_cases.values()), ids=list(_screenshot_accept_cases))
def test_screenshot_paths_accepted(path: str) -> None:
    """Test a screenshot path may hold spaces and any case of the suffix, and is readable too."""
    commands.validate_screenshot_path(path)
    commands.validate_readable_path(path)


@pytest.mark.parametrize('path', list(_screenshot_refuse_cases.values()), ids=list(_screenshot_refuse_cases))
def test_screenshot_paths_refused(path: str) -> None:
    """Test only a flat, visible .png name under /screenshots passes."""
    with pytest.raises(commands.ValidationError):
        commands.validate_screenshot_path(path)


_write_accept_cases = {
    'the_updater': '/rt4kup.bin',
    'in_a_folder': '/a/b.rt4',
    'of_200_characters': '/' + 'a' * 199,
    'with_spaces_inside_names': '/a b/c',
}

_write_refuse_cases = {
    'the_root': '/',
    'relative': 'a',
    'dotdot': '/a/../b',
    'a_pipe': '/a|b',
    'a_backslash': '/a\\b',
    'two_slashes': '/a//b',
    'a_trailing_slash': '/a/',
    'a_leading_space': '/ a',
    'a_space_ending_a_folder': '/a /b',
    'a_trailing_space': '/a ',
    'of_201_characters': '/' + 'a' * 200,
    'a_carriage_return': '/a\rrm /b',
    'non_ascii': '/é',
}


@pytest.mark.parametrize('path', list(_write_accept_cases.values()), ids=list(_write_accept_cases))
def test_write_paths_accepted(path: str) -> None:
    """Test a path to write may hold spaces inside its names, and can be read too."""
    commands.validate_write_path(path)
    commands.validate_readable_path(path)


@pytest.mark.parametrize('path', list(_write_refuse_cases.values()), ids=list(_write_refuse_cases))
def test_write_paths_refused(path: str) -> None:
    """Test a path to write names one thing below the root, with nothing that could end or split the line."""
    with pytest.raises(commands.ValidationError):
        commands.validate_write_path(path)


def test_a_line_of_255_characters_is_rendered_and_one_of_256_is_refused() -> None:
    """Test the unit's limit on a command line is checked, as it drops a longer one without a word."""
    row = commands.BY_NAME['card-put']
    path = '/' + 'a' * 183
    assert len(row.render(path, size=3, digest='0' * 64)) == commands.MAX_LINE_LENGTH == 255
    with pytest.raises(commands.ValidationError, match='255'):
        row.render(path + 'a', size=3, digest='0' * 64)


_target_refuse_cases = {
    'a_pipe': '/a|b',
    'two_commands': '/a\rrm /b',
    'the_root': '/',
    'relative': 'a.bin',
    'dotdot': '/a/../b',
    'not_a_string': 3,
}


@pytest.mark.parametrize('target', list(_target_refuse_cases.values()), ids=list(_target_refuse_cases))
@pytest.mark.parametrize('name', ['card-mv', 'card-mv-force'])
def test_a_target_is_held_to_the_rows_path_rule(name: str, target: object) -> None:
    """Test the second path of a `mv` is checked as the first is."""
    with pytest.raises(commands.ValidationError):
        commands.BY_NAME[name].render('/a.bin', target=target)


def test_a_row_without_a_path_rule_takes_no_target() -> None:
    """Test there is nothing to check a target by, so none is formatted."""
    with pytest.raises(commands.ValidationError):
        commands.BY_NAME['peek'].render(offset=0, length=4, target='/b.bin')


_line_cases = {
    'mv': {'name': 'card-mv', 'target': 100},
    'mv_force': {'name': 'card-mv-force', 'target': 97},
}


@pytest.mark.parametrize('case', _line_cases.values(), ids=list(_line_cases))
def test_a_mv_line_of_255_characters_is_rendered_and_one_of_256_is_refused(case: dict) -> None:
    """Test the limit counts both paths."""
    row = commands.BY_NAME[case['name']]
    source, target = '/' + 'a' * 150, '/' + 'b' * (case['target'] - 1)
    assert len(row.render(source, target=target)) == 255
    with pytest.raises(commands.ValidationError, match='255'):
        row.render(source, target=target + 'b')


_save_accept_cases = {
    'a_profile': 'a.rt4',
    'in_a_folder': 'DV1/a.rt4',
    'of_191_characters': 'a' * 187 + '.rt4',
}


@pytest.mark.parametrize('name', list(_save_accept_cases.values()), ids=list(_save_accept_cases))
def test_save_names_accepted(name: str) -> None:
    """Test a profile may be saved under any name that can be loaded and whose path can be written."""
    commands.validate_save_name(name)
    assert commands.BY_NAME['prof-save'].render(name) == f'prof save {name}'


_save_refuse_cases = {
    'a_leading_dash': '-a.rt4',
    'a_pipe': 'a|b.rt4',
    'absolute': '/a.rt4',
    'no_suffix': 'a',
    'dotdot': 'a/../b.rt4',
    'of_192_characters': 'a' * 188 + '.rt4',
}


@pytest.mark.parametrize('name', list(_save_refuse_cases.values()), ids=list(_save_refuse_cases))
def test_save_names_refused(name: str) -> None:
    """Test a name the unit could read as something else, or whose path could not be checked, is never sent."""
    with pytest.raises(commands.ValidationError):
        commands.validate_save_name(name)
    with pytest.raises(commands.ValidationError):
        commands.BY_NAME['prof-save'].render(name)


_readable_spaced_cases = {
    'outside_screenshots': '/profile/a b.rt4',
    'in_a_screenshot_subfolder': '/screenshots/a b/c.png',
    'a_screenshot_name_with_no_suffix': '/screenshots/snap 0',
}


@pytest.mark.parametrize('path', list(_readable_spaced_cases.values()), ids=list(_readable_spaced_cases))
def test_readable_path_takes_spaces_inside_names(path: str) -> None:
    """Test `stat` and `get` take what a write takes, as each takes a spaced name whole."""
    commands.validate_readable_path(path)
    with pytest.raises(commands.ValidationError):
        commands.BY_NAME['ls'].render(path)


_readable_refuse_cases = {
    'a_space_ending_a_name_outside_screenshots': '/profile/a /b.rt4',
    'carriage_return': '/screenshots/snap\r0.png',
    'non_ascii': '/screenshots/é.png',
    'dotdot': '/screenshots/../x.png',
    'relative': 'screenshots/snap0.png',
}


@pytest.mark.parametrize('path', list(_readable_refuse_cases.values()), ids=list(_readable_refuse_cases))
def test_readable_path_refuses_what_neither_validator_accepts(path: str) -> None:
    """Test a readable path must be a card path or a screenshot path."""
    with pytest.raises(commands.ValidationError):
        commands.validate_readable_path(path)


_readable_message_cases = {
    'a_relative_path': ('profile/x.rt4', 'card paths start with'),
    'a_name_that_begins_with_a_space': ('/profile/ a.rt4', 'no .* space at either end of a name'),
    'a_screenshot_with_a_bad_name': ('/screenshots/ a/c.png', 'screenshot names are flat'),
    'a_screenshot_with_a_space_and_no_suffix': ('/screenshots/snap ', 'screenshot paths are'),
}


@pytest.mark.parametrize('case', list(_readable_message_cases.values()), ids=list(_readable_message_cases))
def test_readable_path_reports_the_rule_that_applies(case: tuple[str, str]) -> None:
    """Test a path outside /screenshots/ is told the card-path rule, not the screenshot one."""
    path, message = case
    with pytest.raises(commands.ValidationError, match=message):
        commands.validate_readable_path(path)


def test_readable_path_still_takes_a_card_path() -> None:
    """Test the wider validator keeps accepting what the card validator accepts."""
    commands.validate_readable_path('/profile/DV1/MENU.rt4')


def test_card_paths_still_refuse_spaces() -> None:
    """Test the space allowance stays with screenshots."""
    with pytest.raises(commands.ValidationError):
        commands.validate_card_path('/screenshots/snap 0.png')


@pytest.mark.parametrize(
    'name, value, fields, expected',
    [(case['name'], case['value'], case.get('fields', {}), case['expected']) for case in _render_cases.values()],
    ids=list(_render_cases.keys()),
)
def test_render(name: str, value: str, fields: dict[str, int], expected: str) -> None:
    """Test each row renders its exact wire text."""
    assert commands.BY_NAME[name].render(value, **fields) == expected


@pytest.mark.parametrize(
    'name, value',
    [(case['name'], case['value']) for case in _refuse_cases.values()],
    ids=list(_refuse_cases.keys()),
)
def test_render_refuses(name: str, value: str) -> None:
    """Test unsafe or malformed arguments never become wire text."""
    with pytest.raises(commands.ValidationError):
        commands.BY_NAME[name].render(value)


_ranged = commands.Command(
    'x',
    'x -o {offset} -l {length} -- {}',
    commands.KIND_TEXT,
    'A test row.',
    commands.parse_nothing,
    'PATH',
    commands.validate_card_path,
)
_peek = commands.Command('x', 'x 0x{offset:x} {length}', commands.KIND_TEXT, 'A test row.', commands.parse_nothing)


def test_render_fills_named_fields_beside_the_argument() -> None:
    """Test a row with an argument formats it positionally and the fields by name."""
    assert _ranged.render('/a.rt4', offset=0, length=262144) == 'x -o 0 -l 262144 -- /a.rt4'


def test_render_fills_named_fields_without_an_argument() -> None:
    """Test a row without an argument still formats its fields, in hex where the wire says so."""
    assert _peek.render(offset=0x100, length=64) == 'x 0x100 64'


def test_render_refuses_a_missing_field() -> None:
    """Test a field the wire text names but the caller left out is a ValidationError, not a KeyError."""
    with pytest.raises(commands.ValidationError):
        _peek.render(offset=0x100)


_field_refuse_cases = {
    'string_offset': {'offset': '0', 'length': 64},
    'negative_offset': {'offset': -1, 'length': 64},
    'offset_too_big': {'offset': 0x4000001, 'length': 64},
    'bool_length': {'offset': 0, 'length': True},
    'float_length': {'offset': 0, 'length': 1.5},
    'unknown_field': {'offset': 0, 'length': 64, 'extra': 1},
    'size_over_64_mib': {'offset': 0, 'length': 64, 'size': 0x4000001},
    'digest_too_short': {'offset': 0, 'length': 64, 'digest': 'a' * 63},
    'digest_too_long': {'offset': 0, 'length': 64, 'digest': 'a' * 65},
    'digest_in_upper_case': {'offset': 0, 'length': 64, 'digest': 'A' * 64},
}


@pytest.mark.parametrize('fields', list(_field_refuse_cases.values()), ids=list(_field_refuse_cases))
def test_render_refuses_unsafe_fields(fields: dict[str, object]) -> None:
    """Test a number is an int in 0..0x4000000 (offset, length, size), a digest 64 hex digits; no other name."""
    with pytest.raises(commands.ValidationError):
        _peek.render(**fields)


def test_a_field_can_name_any_offset_in_the_largest_file_the_session_reads() -> None:
    """Test a ranged read can start at the last byte of a 64 MiB file."""
    assert commands.MAX_FIELD_NUMBER == 64 * 1024 * 1024
    assert _ranged.render('/a.rt4', offset=commands.MAX_FIELD_NUMBER - 1, length=1).endswith(
        '-o 67108863 -l 1 -- /a.rt4'
    )


def test_render_takes_the_largest_field() -> None:
    """Test the top of the range is accepted."""
    assert _peek.render(offset=0x4000000, length=0x4000000) == 'x 0x4000000 67108864'


_data_row = commands.Command('x', 'x {data}', commands.KIND_TEXT, 'A test row.', commands.parse_nothing)

_data_refuse_cases = {
    'carriage_return': '00\rrm x',
    'upper_case': 'AB',
    'odd_length': '000',
    'empty': '',
    'not_hex': 'zz',
    'too_long': '00' * 65,
    'trailing_newline': '00\n',
    'not_text': 0,
}


@pytest.mark.parametrize('data', list(_data_refuse_cases.values()), ids=list(_data_refuse_cases))
def test_render_refuses_unsafe_data(data: object) -> None:
    """Test data is 2-128 lower-case hex characters of even length and nothing else."""
    with pytest.raises(commands.ValidationError):
        _data_row.render(data=data)


def test_render_takes_the_longest_data() -> None:
    """Test 64 bytes of hex pass."""
    assert _data_row.render(data='ab' * 64) == 'x ' + 'ab' * 64


def test_a_ranged_read_needs_its_range() -> None:
    """Test get refuses to render without an offset and a length."""
    with pytest.raises(commands.ValidationError):
        commands.BY_NAME['get'].render('/profile/DV1/MENU.rt4')


def test_downloads_are_acknowledged_or_ranged() -> None:
    """Test the menu is one acknowledged download and a file read goes window by window."""
    assert [
        (command.name, command.kind)
        for command in commands.COMMANDS
        if command.parse in {commands.parse_osd, commands.parse_osd2, commands.parse_file, commands.parse_sget}
    ] == [
        ('osd', commands.KIND_ACKED),
        ('osd2', commands.KIND_ACKED),
        ('get', commands.KIND_RANGED),
        ('sget', commands.KIND_ACKED),
    ]


def test_every_argument_row_has_a_validator() -> None:
    """Test no row can put an unchecked argument on the wire."""
    assert all(command.validate is not None for command in commands.COMMANDS if command.arg is not None)


def test_remote_keys_are_documented_buttons() -> None:
    """Test the key set is the 50 documented buttons, without the two that start a capture."""
    assert len(commands.REMOTE_KEYS) == 50
    assert {'menu', 'pwr', 'prof12', 'aux8', 'res4'} <= commands.REMOTE_KEYS


@pytest.mark.parametrize('key', ['aux5', 'aux6'])
def test_capture_keys_are_not_remote_keys(key: str) -> None:
    """Test the buttons that start a screenshot are refused, and their neighbours are not."""
    with pytest.raises(commands.ValidationError):
        commands.validate_remote_key(key)
    commands.validate_remote_key('aux4')
    commands.validate_remote_key('aux7')


_parse_cases = {
    'ver': {
        'name': 'ver',
        'lines': ['RT4KPRO, FW Version: 1.86.0', 'Build tag: b0817c'],
        'expected': {'model': 'RT4KPRO', 'firmware': '1.86.0', 'build': 'b0817c'},
    },
    'ver_without_build': {
        'name': 'ver',
        'lines': ['RT4KPRO, FW Version: 1.86.0'],
        'expected': {'model': 'RT4KPRO', 'firmware': '1.86.0'},
    },
    'profile': {
        'name': 'profile',
        'lines': ['prof loaded=1 dir=/profile file=DV1/MENU.rt4'],
        'expected': {'loaded': '1', 'dir': '/profile', 'file': 'DV1/MENU.rt4'},
    },
    'profile_with_spaces': {
        'name': 'profile',
        'lines': ['prof loaded=1 dir=/profile file=_CRT Emulation/JVC D200.rt4'],
        'expected': {'loaded': '1', 'dir': '/profile', 'file': '_CRT Emulation/JVC D200.rt4'},
    },
    'input': {
        'name': 'input',
        'lines': ['input=0 HDMI ic=2 model=0'],
        'expected': {'input': '0', 'name': 'HDMI', 'ic': '2', 'model': '0'},
    },
    'input_without_a_name': {
        'name': 'input',
        'lines': ['input=0 ic=2 model=0'],
        'expected': {'input': '0', 'ic': '2', 'model': '0'},
    },
    'output': {
        'name': 'output',
        'lines': ['output sel=0 live=0 model=0'],
        'expected': {'sel': '0', 'live': '0', 'model': '0'},
    },
    'stat': {
        'name': 'stat',
        'lines': ['stat t=F sz=23040 mt=1577836800 at=0x20 nm=/profile/DV1/MENU.rt4'],
        'expected': {'t': 'F', 'sz': '23040', 'mt': '1577836800', 'at': '0x20', 'nm': '/profile/DV1/MENU.rt4'},
    },
    'stat_error': {'name': 'stat', 'lines': ['stat err=2 NOSUCH'], 'expected': {'err': '2'}},
    'ls': {
        'name': 'ls',
        'lines': ['ent t=D sz=0 mt=1 nm=DV1', 'ent t=F sz=9 mt=2 nm=JVC D200.rt4', 'ls end 2'],
        'expected': {
            'entries': [
                {'t': 'D', 'sz': '0', 'mt': '1', 'nm': 'DV1'},
                {'t': 'F', 'sz': '9', 'mt': '2', 'nm': 'JVC D200.rt4'},
            ],
            'count': 2,
            'truncated': False,
        },
    },
    'ls_truncated': {
        'name': 'ls',
        'lines': ['ent t=F sz=9 mt=2 nm=A.rt4', 'ls truncated at 512', 'ls end 512'],
        'expected': {'entries': [{'t': 'F', 'sz': '9', 'mt': '2', 'nm': 'A.rt4'}], 'count': 1, 'truncated': True},
    },
    'struct': {
        'name': 'struct',
        'lines': ['struct size=22876 poke_limit=22504 pad0=9696 ver=109'],
        'expected': {'size': '22876', 'poke_limit': '22504', 'pad0': '9696', 'ver': '109'},
    },
    'peek_one_row': {
        'name': 'peek',
        'lines': ['peek 00000 0100ff'],
        'expected': {'offset': 0, 'data': b'\x01\x00\xff'},
    },
    'peek_two_rows': {
        'name': 'peek',
        'lines': ['peek 00100 ' + '01' * 32, 'peek 00120 ' + 'ab' * 32],
        'expected': {'offset': 0x100, 'data': b'\x01' * 32 + b'\xab' * 32},
    },
    'peek_captured_32_bytes': {
        'name': 'peek',
        'lines': ['peek 00000 01000000120000005A00000001000000524742204D61736B732F41204772696C'],
        'expected': {
            'offset': 0,
            'data': bytes.fromhex('01000000120000005A00000001000000524742204D61736B732F41204772696C'),
        },
    },
    'peek_captured_two_rows': {
        'name': 'peek',
        'lines': ['peek 00100 ' + '0' * 64, 'peek 00120 ' + '0' * 64],
        'expected': {'offset': 0x100, 'data': bytes(64)},
    },
    'poke': {'name': 'poke', 'lines': ['poke ok'], 'expected': {}},
    'apply': {'name': 'apply', 'lines': ['apply ok'], 'expected': {}},
    'snap_status': {
        'name': 'snap-status',
        'lines': ['snap state 0 row 0 lost 0'],
        'expected': {'state': 0, 'row': 0, 'lost': 0},
    },
    'snap_status_busy': {
        'name': 'snap-status',
        'lines': ['snap state 2 row 540 lost 3'],
        'expected': {'state': 2, 'row': 540, 'lost': 3},
    },
    'snap_take': {
        'name': 'snap-take',
        'lines': ['snap: snap 0.png 1920x1080'],
        'expected': {'file': 'snap 0.png', 'width': 1920, 'height': 1080},
    },
    'rm': {'name': 'rm', 'lines': ['rm ok'], 'expected': {}},
    'remote': {'name': 'remote', 'lines': ['Serial Remote: menu'], 'expected': {'key': 'menu'}},
    'load': {'name': 'load', 'lines': ['prof load ok'], 'expected': {}},
    'wake_awake': {'name': 'wake', 'lines': ['Bad Command: pwr on'], 'expected': {'woken': False}},
    'wake_asleep': {'name': 'wake', 'lines': ['Power On Requested'], 'expected': {'woken': True}},
}


@pytest.mark.parametrize(
    'name, lines, expected',
    [(case['name'], case['lines'], case['expected']) for case in _parse_cases.values()],
    ids=list(_parse_cases.keys()),
)
def test_parse(name: str, lines: list[str], expected: dict[str, object]) -> None:
    """Test each text row's parser turns real firmware replies into strings, as sent."""
    assert commands.BY_NAME[name].parse(lines) == expected


def test_osd_rows_use_stride_and_mark_non_printables() -> None:
    """Test rows are cut by stride, trimmed to width, NUL is a space and others a dot."""
    cells = b'AB\x00\x01' + b'zz' + b'CD' + b'\x00' * 4
    assert commands.parse_osd(cells, {'rows': '2', 'width': '4', 'stride': '6'}) == {
        'rows': ['AB .', 'CD'],
        'cursor': None,
    }


_garbled_osd_cases = {
    'rows_not_a_number': {'rows': 'x', 'width': '2', 'stride': '2'},
    'rows_superscript_digit': {'rows': '\u00b2', 'width': '2', 'stride': '2'},
    'rows_too_long': {'rows': '9' * 5000, 'width': '2', 'stride': '2'},
    'stride_not_a_number': {'rows': '2', 'width': '2', 'stride': 'x'},
    'width_missing': {'rows': '2', 'stride': '2'},
    'width_over_stride': {'rows': '2', 'width': '4', 'stride': '2'},
}


@pytest.mark.parametrize('ready', list(_garbled_osd_cases.values()), ids=list(_garbled_osd_cases))
def test_osd_with_a_garbled_ready_line_has_no_rows(ready: dict[str, str]) -> None:
    """Test missing or garbled geometry gives no rows instead of raising or repeating a row."""
    assert commands.parse_osd(b'ABCD', ready) == {'rows': [], 'cursor': None}


def test_osd_never_has_more_rows_than_the_data() -> None:
    """Test a row count beyond the data is cut to the rows the data holds."""
    assert commands.parse_osd(b'ABCDE', {'rows': '9', 'width': '2', 'stride': '2'}) == {
        'rows': ['AB', 'CD', 'E'],
        'cursor': None,
    }


_garbled_cases = {
    'peek_non_hex': {'name': 'peek', 'lines': ['peek 00000 zz'], 'expected': {}},
    'peek_odd_digits': {'name': 'peek', 'lines': ['peek 00000 010'], 'expected': {}},
    'peek_short_address': {'name': 'peek', 'lines': ['peek 0000 01'], 'expected': {}},
    'peek_skipped_address': {'name': 'peek', 'lines': ['peek 00000 0102', 'peek 00004 0304'], 'expected': {}},
    'peek_overlapping_address': {'name': 'peek', 'lines': ['peek 00000 0102', 'peek 00001 0304'], 'expected': {}},
    'peek_a_stray_line': {'name': 'peek', 'lines': ['peek 00000 0102', 'Bad Command: peek'], 'expected': {}},
    'peek_no_lines': {'name': 'peek', 'lines': [], 'expected': {}},
    'peek_too_many_rows': {
        'name': 'peek',
        'lines': [f'peek {number:05x} 00' for number in range(65)],
        'expected': {},
    },
    'snap_status_superscript': {
        'name': 'snap-status',
        'lines': ['snap state 0 row 0 lost \u00b2'],
        'expected': {'state': 0, 'row': 0},
    },
    'snap_status_too_long': {
        'name': 'snap-status',
        'lines': ['snap state 1234567890 row 0 lost 0'],
        'expected': {'row': 0, 'lost': 0},
    },
    'snap_status_not_numbers': {'name': 'snap-status', 'lines': ['snap state x row y lost z'], 'expected': {}},
    'snap_status_other_text': {'name': 'snap-status', 'lines': ['Bad Command: snap'], 'expected': {}},
    'snap_take_bad_height': {
        'name': 'snap-take',
        'lines': ['snap: snap 0.png 1920xZ'],
        'expected': {'file': 'snap 0.png', 'width': 1920},
    },
    'snap_take_no_size': {'name': 'snap-take', 'lines': ['snap: snap 0.png'], 'expected': {}},
    'snap_take_nothing': {'name': 'snap-take', 'lines': ['snap: '], 'expected': {}},
    'snap_take_other_text': {'name': 'snap-take', 'lines': ['snap busy'], 'expected': {}},
}


@pytest.mark.parametrize(
    'name, lines, expected',
    [(case['name'], case['lines'], case['expected']) for case in _garbled_cases.values()],
    ids=list(_garbled_cases.keys()),
)
def test_parse_garbled(name: str, lines: list[str], expected: dict[str, object]) -> None:
    """Test a garbled reply gives no data or leaves out the key it garbles, and never raises."""
    assert commands.BY_NAME[name].parse(lines) == expected


def test_internal_rows_are_the_settings_and_screenshot_helpers() -> None:
    """Test exactly these rows have no CLI subcommand."""
    assert {command.name for command in commands.COMMANDS if command.internal} == {
        'peek',
        'poke',
        'apply',
        'snap-status',
        'snap-take',
        'rm',
        'vmeas-info',
        'vmeas-chunk',
        'card-put',
        'card-mv',
        'card-mv-force',
        'card-rm',
        'card-mkdir',
        'prof-save',
        'fwup-check',
        'fwup-go',
    }


def test_poke_refuses_data_that_carries_a_second_command() -> None:
    """Test a carriage return in poke's data never reaches the wire."""
    with pytest.raises(commands.ValidationError):
        commands.BY_NAME['poke'].render(offset=0, data='00\rrm x')


def test_counters_are_every_field_the_unit_gave() -> None:
    """Test each key of the recorded reply is kept as text, and the profile's name whole with its spaces."""
    data = commands.BY_NAME['counters'].parse(_recorded_rows('text17-status'))
    keys = 'fw tag model ver_int uptime_s baud input_source input_ic output_res sd xfer loop_min_us loop_avg_us '
    keys += 'loop_max_us loop_n oerr ring_drop queue_drop linedrop u5oerr profile'
    assert set(data) == set(keys.split())
    assert all(isinstance(value, str) for value in data.values())
    assert data['profile'] == '_CRT Emulation/CRT TV and PVM Emulation by Kuro Houou/JVC D-Series-D200 - 4K HDR.rt4'
    assert (data['fw'], data['linedrop'], data['uptime_s']) == ('1.99.26', '3', '1000')


@pytest.mark.parametrize('key', ['oerr', 'ring_drop', 'queue_drop', 'linedrop'])
def test_counters_without_a_loss_counter_are_nothing(key: str) -> None:
    """Test a reply that lost any one of the four loss counters gives nothing."""
    lines = [re.sub(rf' {key}=\S+', '', line) for line in _recorded_rows('text17-status')]
    assert lines != _recorded_rows('text17-status')
    assert not commands.parse_counters(lines)


def test_more_counters_than_the_cap_are_nothing() -> None:
    """Test 64 keys are taken and 65 give nothing."""
    losses = 'status oerr=0 ring_drop=0 queue_drop=0 linedrop=0'
    extra = [f'status key{number}=1' for number in range(commands.MAX_COUNTERS - 4)]
    assert len(commands.parse_counters([losses, *extra])) == commands.MAX_COUNTERS == 64
    assert not commands.parse_counters([losses, *extra, 'status one_more=1'])


_LOSSES = 'status oerr=0 ring_drop=0 queue_drop=0 linedrop=0'
_LOSS_DATA = {'oerr': '0', 'ring_drop': '0', 'queue_drop': '0', 'linedrop': '0'}
# The recorded reply's fourth and fifth lines with the line break between them lost.
_JOINED = ''.join((FIXTURES / 'text17-status.raw').read_text('latin-1').splitlines()[3:5])[len('[COM] ') :]

_status_line_cases = {
    'a_nul_before_the_first_line': {'lines': [f'\x00[COM] {_LOSSES}'], 'expected': _LOSS_DATA},
    'a_profile_line_that_lost_its_status_word': {
        'lines': [_LOSSES, 'profile=_CRT Emulation/JVC.rt4'],
        'expected': _LOSS_DATA,
    },
    'a_line_that_is_not_the_replys': {
        'lines': [_LOSSES, '[MCU] note queue_drop=9 profile=x y'],
        'expected': _LOSS_DATA,
    },
    'no_status_line_at_all': {'lines': ['oerr=1 ring_drop=1 queue_drop=1 linedrop=1'], 'expected': {}},
    'an_empty_profile': {'lines': [_LOSSES, 'status profile='], 'expected': {**_LOSS_DATA, 'profile': ''}},
    'a_profile_that_holds_the_word_itself': {
        'lines': [_LOSSES, 'status profile=a=b profile=status c.rt4'],
        'expected': {**_LOSS_DATA, 'profile': 'a=b profile=status c.rt4'},
    },
    'a_profile_line_joined_to_the_one_before': {
        'lines': [_JOINED],
        'expected': {
            **_LOSS_DATA,
            'linedrop': '3',
            'u5oerr': '0[COM]',
            'profile': '_CRT Emulation/CRT TV and PVM Emulation by Kuro Houou/JVC D-Series-D200 - 4K HDR.rt4',
        },
    },
}


@pytest.mark.parametrize(
    'lines, expected',
    [(case['lines'], case['expected']) for case in _status_line_cases.values()],
    ids=list(_status_line_cases.keys()),
)
def test_counters_are_read_only_from_status_lines(lines: list[str], expected: dict[str, str]) -> None:
    """Test only what follows `status ` is read, and the profile's line is never cut at a space."""
    assert commands.parse_counters(lines) == expected


def test_parse_fields_is_linear_on_a_long_line() -> None:
    """Test a long line with no key=value pair is scanned once, not once per character."""
    start = time.perf_counter()
    assert not commands.parse_fields(['a' * 200000])
    assert time.perf_counter() - start < 1


def test_osd_has_at_most_256_rows() -> None:
    """Test a ready line claiming more rows than the cap gets the cap, however much data follows."""
    result = commands.parse_osd(b'A' * 4096, {'rows': '9999', 'width': '1', 'stride': '1'})
    assert len(result['rows']) == commands.MAX_OSD_ROWS == 256
    assert result['cursor'] is None


def test_osd2_has_at_most_256_rows() -> None:
    """Test the second plane's rows have the menu's cap, however many its ready line claims."""
    ready = {'on': '0', 'osk': '0', 'rows': '9999', 'cols': '1', 'stride': '1'}
    assert len(commands.parse_osd2(b'A' * 4096, ready)['rows']) == commands.MAX_OSD_ROWS == 256


def test_parse_file() -> None:
    """Test get's data describes the bytes: size and SHA-256; the base64 is made only for the JSON."""
    assert commands.BY_NAME['get'].parse(b'hi', {}) == {
        'size': 2,
        'sha256': '8f434346648f6b96df89dda901c5176b10a6d83961dd3c1ac88b59b2dc327aa4',
    }


def test_parse_sget_describes_the_block() -> None:
    """Test sget's data is the block's size, the layout version its ready line gave and the SHA-256 of the bytes."""
    assert commands.BY_NAME['sget'].parse(b'hi', {'size': '2', 'ver': '109'}) == {
        'size': 2,
        'ver': '109',
        'sha256': '8f434346648f6b96df89dda901c5176b10a6d83961dd3c1ac88b59b2dc327aa4',
    }
    assert commands.BY_NAME['sget'].parse(b'', {})['ver'] == ''


def test_only_these_rows_expect_a_fixed_line() -> None:
    """The rows that must see a fixed line, and only 'prof load' repeats its path."""
    assert [(command.name, command.expect, command.echo) for command in commands.COMMANDS if command.expect] == [
        ('load', 'prof load ok', 'profile'),
        ('poke', 'poke ok', None),
        ('snap-take', 'snap: ', None),
        ('rm', 'rm ok', None),
        ('card-mv', 'mv ok', None),
        ('card-mv-force', 'mv ok', None),
        ('card-rm', 'rm ok', None),
        ('card-mkdir', 'mkdir ok', None),
        ('prof-save', 'prof save ok', None),
        ('fwup-check', 'fwup ok', None),
    ]


@pytest.mark.parametrize('token', ['0', '1a2b3c4d', '1A2B3C4D', '0123456789abcdef'])
def test_tokens_accepted(token: str) -> None:
    """Test a token of 1 to 16 hex digits passes."""
    commands.validate_token(token)


@pytest.mark.parametrize('token', ['', '0123456789abcdef0', 'x', '1a 2b', '1a\r'])
def test_tokens_refused(token: str) -> None:
    """Test anything else, a second line included, is refused."""
    with pytest.raises(commands.ValidationError):
        commands.validate_token(token)


def _recorded_rows(stem: str) -> list[str]:
    """The lines of a recorded reply, with the prefix removed as the session removes it."""
    text = (FIXTURES / f'{stem}.raw').read_bytes().decode('latin-1')
    return [line[len('[COM] ') :] for line in text.splitlines()]


@pytest.mark.parametrize('source', ['4', '-1', '01', ' 1', '1\r', ''])
def test_vmeas_source_is_one_digit_from_0_to_3(source: str) -> None:
    """Test only the four sources the unit has are sent, and nothing that carries a second line."""
    with pytest.raises(commands.ValidationError):
        commands.validate_vmeas_source(source)
    with pytest.raises(commands.ValidationError):
        commands.BY_NAME['vmeas-info'].render(source)


@pytest.mark.parametrize('source', ['0', '1', '2', '3'])
def test_vmeas_source_accepts_the_four_sources(source: str) -> None:
    """Test each source the unit has is accepted."""
    commands.validate_vmeas_source(source)


def test_vmeas_rows_render_the_source_and_the_range() -> None:
    """Test the rows put the source and a decimal range on the wire, and refuse a range that is not a number."""
    assert commands.BY_NAME['vmeas-info'].render('2') == 'vmeas -s 2'
    assert commands.BY_NAME['vmeas-chunk'].render('0', offset=0, length=224) == 'vmeas -s 0 0 224'
    assert commands.BY_NAME['vmeas-chunk'].render('1', offset=256, length=256) == 'vmeas -s 1 256 256'
    with pytest.raises(commands.ValidationError):
        commands.BY_NAME['vmeas-chunk'].render('0', offset='0', length=224)


def test_parse_vmeas_chunk_reads_the_recorded_block() -> None:
    """Test the seven rows of the recorded reply join into the whole 224-byte block from offset 0."""
    lines = _recorded_rows('vmeas-menu-s0-0-224')
    assert len(lines) == 7
    data = commands.BY_NAME['vmeas-chunk'].parse(lines)
    assert data['offset'] == 0
    assert len(data['data']) == 224
    assert data['data'][:4] == bytes.fromhex('80079808')


_chunk_garbled_cases = {
    'nothing': {'lines': []},
    'bad_range': {'lines': ['vmeas: bad range']},
    'usage': {'lines': ['vmeas: usage']},
    'non_hex': {'lines': ['vmeas 00000 zz']},
    'skipped_address': {'lines': ['vmeas 00000 0102', 'vmeas 00004 0304']},
    'repeated_address': {'lines': ['vmeas 00000 0102', 'vmeas 00000 0304']},
    'odd_hex_length': {'lines': ['vmeas 00000 010']},
    'a_peek_row': {'lines': ['peek 00000 0102']},
    'a_stray_line': {'lines': ['vmeas 00000 0102', 'vmeas: usage']},
    'too_many_rows': {'lines': [f'vmeas {number:05x} 00' for number in range(commands.MAX_PEEK_ROWS + 1)]},
}


@pytest.mark.parametrize('case', _chunk_garbled_cases.values(), ids=list(_chunk_garbled_cases))
def test_parse_vmeas_chunk_refuses_what_is_not_a_block(case: dict[str, list[str]]) -> None:
    """Test anything but rows that continue each other from one address is nothing, and never raises."""
    assert not commands.parse_vmeas_chunk(case['lines'])


def _recorded_block(stem: str) -> bytes:
    """The 224 bytes of a recorded block reply."""
    data = commands.parse_vmeas_chunk(_recorded_rows(stem))['data']
    assert isinstance(data, bytes)
    return data


def test_parse_timing_of_the_recorded_1080p_input() -> None:
    """Test the block recorded with the menu core loaded decodes to 1080p at 60 Hz."""
    assert commands.parse_timing(_recorded_block('vmeas-menu-s0-0-224'), firmware.VMEAS_LAYOUTS[0]) == {
        'htotal': 2200,
        'hactive': 1920,
        'hfront': 88,
        'hsync': 44,
        'hback': 148,
        'vactive': 1080,
        'vtotal': 1125,
        'pixel_clock_khz': 148500,
        'hfreq_khz': 67.5,
        'vfreq_hz': 60.0,
    }


def test_parse_timing_of_the_recorded_snes_input() -> None:
    """Test the block recorded with the SNES core loaded decodes to its 240p rates."""
    timing = commands.parse_timing(_recorded_block('vmeas-snes-s0-0-224'), firmware.VMEAS_LAYOUTS[0])
    assert [timing[key] for key in ('htotal', 'hactive', 'hfront', 'hsync', 'hback', 'vactive', 'vtotal')] == [
        2728,
        2528,
        1,
        184,
        15,
        254,
        262,
    ]
    assert timing['pixel_clock_khz'] == 42954
    assert timing['hfreq_khz'] == pytest.approx(15.746, abs=1e-3)
    assert timing['vfreq_hz'] == pytest.approx(60.098, abs=1e-3)


def test_parse_timing_of_an_idle_source_has_no_frequencies() -> None:
    """Test a source with nothing on it, all zero, decodes to zero counts and no frequency, without dividing by 0."""
    timing = commands.parse_timing(_recorded_block('vmeas-menu-s2-0-224'), firmware.VMEAS_LAYOUTS[0])
    assert [value for key, value in timing.items() if key not in ('hfreq_khz', 'vfreq_hz')] == [0] * 8
    assert timing['hfreq_khz'] is None
    assert timing['vfreq_hz'] is None


def _recorded_plane(stem: str) -> tuple[bytes, dict[str, str]]:
    """The data of a recorded `osd -a` and its ready line's fields, as the session gives them to `parse_osd`."""
    ready, frames = getattr(fake_rt4k, '_osd_capture')(stem)
    data = b''.join(frame.payload for frame in frames if frame.kind == rtl1.TYPE_DATA)
    return data, commands.parse_fields([ready])


def _recorded_screen(stem: str) -> list[str]:
    """The rows of a recorded `osd -a`, as the session and `parse_osd` give them."""
    return commands.parse_osd(*_recorded_plane(stem))['rows']


_cursor_cases = {
    'the_menu_page': {'stem': 'osd-menu-open', 'cursor': 14, 'row': '. Manage Profiles'},
    'the_menu_page_with_a_core_loaded': {'stem': 'osd-menu-open-snes', 'cursor': 10, 'row': '. Input Source:'},
    'the_status_overlay_whose_last_row_is_0x55': {'stem': 'osd-status', 'cursor': None, 'row': None},
    'the_closed_menu': {'stem': 'osd-acked-1M', 'cursor': None, 'row': None},
}


@pytest.mark.parametrize('case', _cursor_cases.values(), ids=list(_cursor_cases))
def test_osd_gives_the_row_of_the_cursor(case: dict[str, Any]) -> None:
    """Test the cursor is the row whose first colour byte is 0x40 on each recording, and None where there is none."""
    result = commands.parse_osd(*_recorded_plane(case['stem']))
    assert result['cursor'] == case['cursor']
    if case['row'] is not None:
        assert result['rows'][result['cursor']].strip().startswith(case['row'])


def test_osd_takes_the_first_of_two_marked_rows() -> None:
    """Test of two rows whose first colour byte is 0x40 the upper one is the cursor."""
    ready = {'rows': '3', 'width': '1', 'stride': '1', 'cells': '3'}
    assert commands.parse_osd(b'ABC' + bytes([0x3F, 0x40, 0x40]), ready)['cursor'] == 1


def _without_cells(data: bytes, ready: dict[str, str]) -> tuple[bytes, dict[str, str]]:
    """The plane with a ready line that does not say where the colours start."""
    return data, {key: value for key, value in ready.items() if key != 'cells'}


def _marked_past_the_last_row(data: bytes, ready: dict[str, str]) -> tuple[bytes, dict[str, str]]:
    """The plane with the cursor's colour taken away and put in a colour row after the ready line's last."""
    colours = bytearray(data)
    colours[2048 + 14 * 64] = 0x3F
    return bytes(colours) + b'\x40' + bytes(63), ready


_unplaced_colour_cases = {
    'cells_one_less_than_the_rows_take': lambda data, ready: (data, {**ready, 'cells': '2047'}),
    'cells_a_whole_row_less': lambda data, ready: (data, {**ready, 'cells': '1984'}),
    'cells_a_whole_row_more': lambda data, ready: (data, {**ready, 'cells': '2112'}),
    'cells_missing': _without_cells,
    'data_cut_after_the_cells': lambda data, ready: (data[:2048], ready),
    'data_cut_before_the_cursor_rows_colour': lambda data, ready: (data[: 2048 + 14 * 64], ready),
    'a_marked_colour_row_past_the_last_row': _marked_past_the_last_row,
}


@pytest.mark.parametrize('spoil', _unplaced_colour_cases.values(), ids=list(_unplaced_colour_cases))
def test_osd_whose_colours_cannot_be_placed_has_no_cursor(spoil: Callable[..., tuple[bytes, dict[str, str]]]) -> None:
    """Test colours that do not fit the rows give no cursor and leave the rows as they were."""
    whole = commands.parse_osd(*_recorded_plane('osd-menu-open'))
    assert whole['cursor'] == 14
    assert commands.parse_osd(*spoil(*_recorded_plane('osd-menu-open'))) == {'rows': whole['rows'], 'cursor': None}


def test_osd_without_cells_takes_no_text_for_a_colour() -> None:
    """Test a text row starting `@`, the cursor's colour byte, is no cursor when `cells` does not place the colours."""
    ready = {'rows': '2', 'width': '1', 'stride': '1'}
    assert commands.parse_osd(b'@B' + bytes([0x3F, 0x3F]), ready) == {'rows': ['@', 'B'], 'cursor': None}


def test_parse_shown_mode_reads_the_footer_of_the_recorded_menu() -> None:
    """Test the footer of an open menu gives the mode, and the value row above it, `Scaling Mode:`, is not taken."""
    rows = _recorded_screen('osd-menu-open')
    assert ' . Scaling Mode:      Proportional' in rows
    assert commands.parse_shown_mode(rows) == {'shown': 'HDMI. 1080p', 'row': 'v1.99.26, Mode: HDMI. 1080p'}


def test_parse_shown_mode_keeps_a_core_in_the_text() -> None:
    """Test the core the footer names stays part of the text, never split off."""
    assert commands.parse_shown_mode(_recorded_screen('osd-menu-open-snes'))['shown'] == 'MiSTer 240p (SNES)'


def test_parse_shown_mode_reads_the_status_overlay() -> None:
    """Test the status overlay's `Detected Mode:` row gives the mode with its number in parentheses."""
    assert commands.parse_shown_mode(_recorded_screen('osd-status')) == {
        'shown': 'HDMI. 1080p (113)',
        'row': 'Detected Mode:  HDMI. 1080p (113)',
    }


@pytest.mark.parametrize(
    'row',
    [
        'v1.99.26, Mode: HDMI Custom (536x715p)',
        'v1.99.26, Mode: X (',
        'v1.99.26, Mode: A ((b))',
        'v1.99.26, Mode: MiSTer 240p (AcornAtom)',
        'Detected Mode:  HDMI Custom (536x715p)',
        'Detected Mode:  X (',
        'Detected Mode:  A ((b))',
        'Detected Mode:  MiSTer 240p (AcornAtom)',
    ],
)
def test_parse_shown_mode_keeps_any_parentheses_as_text(row: str) -> None:
    """Test whatever follows `Mode:` is kept whole, so a size, a core or a stray bracket never raises or is cut."""
    assert commands.parse_shown_mode(['', row]) == {'shown': row.split('Mode: ', 1)[1].lstrip(), 'row': row}


@pytest.mark.parametrize(
    'row',
    [
        'Video Mode: 1080p',
        ' . Scaling Mode:      Proportional',
        ' . Blending Mode:    Solid',
        '. v1.99.26 System Status: Page 1 of 3 .',
        'Mode: x',
        'v1.99.26, Mode: ',
        'v1.99.26, Mode:   ',
        'Detected Mode:',
        'Detected Mode:   ',
        'v1.99.26 Mode: x',
        'v1., Mode: x',
        'v١.٩٩, Mode: x',
        'v1.99.26, Mode: x\n',
    ],
)
def test_parse_shown_mode_skips_rows_that_are_not_the_footer(row: str) -> None:
    """Test a value row, the overlay's title, a row with no text and a near miss each give nothing."""
    assert not commands.parse_shown_mode([row])


def test_parse_shown_mode_of_a_closed_menu_is_empty() -> None:
    """Test a screen with only a toast on it, and no rows at all, give nothing; `osd-acked-1M` is such a screen."""
    rows = _recorded_screen('osd-acked-1M')
    assert any(rows)
    assert not commands.parse_shown_mode(rows)
    assert not commands.parse_shown_mode([])


def test_parse_shown_mode_takes_the_row_nearest_the_bottom() -> None:
    """Test the rows are looked at from the bottom, so the footer wins over an overlay row above it."""
    rows = ['Detected Mode:  HDMI. 1080p (113)', '', 'v1.99.26, Mode: MiSTer 240p (SNES)', '']
    assert commands.parse_shown_mode(rows)['shown'] == 'MiSTer 240p (SNES)'


def test_parse_shown_mode_of_many_long_rows_is_quick() -> None:
    """Test 256 rows of 40 characters that almost match are looked at in well under a second."""
    rows = ['v' + '1.' * 19 + 'x', 'Detected Mode:' + ' ' * 26] * 128
    assert len(rows) == commands.MAX_OSD_ROWS
    start = time.monotonic()
    assert not commands.parse_shown_mode(rows)
    assert time.monotonic() - start < 1.0
