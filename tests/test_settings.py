"""Tests for the typed settings: listing them, and reading them from a unit whose layout is known."""

from __future__ import annotations

import os
from typing import Any
from typing import Optional

import pytest

from party_line import api
from party_line import catalog
from party_line import firmware
from party_line import port
from party_line import session
from party_line import settings
from tests.fake_rt4k import FakeRT4K

BEZEL = 'advanced.crt_effects.bezel.style'
BOW = 'advanced.crt_effects.bezel.zoom'
STRUCT = '[COM] struct size=22876 poke_limit=22504 pad0=9696 ver=109'
STRUCT_MOVED = '[COM] struct size=22876 poke_limit=22504 pad0=9692 ver=109'


def _words(rt4k: FakeRT4K) -> list[str]:
    """The first word of each line sent to the unit, without the session's own."""
    return [line.split()[0] for line in rt4k.lines if line.split()[0] not in ('ver', 'baud')]


def _store(rt4k: FakeRT4K, name: str, raw: int) -> None:
    """Put a stored number into the fake's live block where the setting lives."""
    row = catalog.lookup(name)
    size = catalog.width(row)
    rt4k.block[row.offset : row.offset + size] = raw.to_bytes(size, 'little', signed=row.fmt.startswith('i'))


def _no_unit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make taking the lock or finding the unit fail the test, even if the lock were released again."""

    def forbidden(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError('the unit or its lock was touched')

    monkeypatch.setattr(port, 'take_lock', forbidden)
    monkeypatch.setattr(session, 'connect', forbidden)


def test_the_listing_describes_every_setting_without_a_unit(monkeypatch: pytest.MonkeyPatch) -> None:
    """No port is looked for and no lock is taken; every setting has its description and its line."""
    _no_unit(monkeypatch)
    result = settings.listing()
    assert (result.command, result.ok, result.error) == ('set list', True, None)
    assert list(result.data['settings']) == [row.name for row in catalog.SETTINGS]
    assert len(result.raw) == len(catalog.SETTINGS)
    assert not os.path.exists(port.LOCK)


def test_the_listing_shows_numbers_as_the_menu_does() -> None:
    """A range prints without a trailing `.0`, as a value does when it is read."""
    lines = {line.split()[0]: line for line in settings.listing().raw}
    assert '[-30 to 12, step 1 %]' in lines[BOW]
    assert '[-12 to 12, step 1]' in lines['advanced.bfi.rolling.motion_clarity']


def test_the_listing_of_a_choice_has_its_labels_and_no_range() -> None:
    """A choice lists its labels, and its range and step are null."""
    entry = settings.listing().data['settings'][BEZEL]
    assert entry['values'][:3] == ['Off', 'Classic', 'Scatter']
    assert (entry['minimum'], entry['maximum'], entry['step'], entry['unit']) == (None, None, None, '')
    assert entry['desc'] == 'Advanced -> Advanced CRT Effects -> Bezel Style'


def test_the_listing_of_a_number_has_its_range_step_and_unit() -> None:
    """A number the menu was stepped through lists its unit, range and step, and is writable."""
    entry = settings.listing().data['settings']['advanced.crt_effects.glass.breathing']
    assert entry == {
        'values': None,
        'minimum': 0.0,
        'maximum': 5.0,
        'step': 0.1,
        'unit': '%',
        'desc': entry['desc'],
        'writable': True,
    }
    line = next(line for line in settings.listing().raw if line.startswith('advanced.crt_effects.glass.breathing'))
    assert '[0 to 5, step 0.1 %]' in line and not line.endswith('(read-only)')


def test_the_listing_of_a_number_whose_range_is_not_known_has_no_range_and_is_read_only() -> None:
    """The trims have no range to list, and say so."""
    entry = settings.listing().data['settings']['output.input_crop.mister_240p.left_trim']
    assert (entry['values'], entry['minimum'], entry['maximum'], entry['step'], entry['writable']) == (
        None,
        None,
        None,
        None,
        False,
    )
    line = next(line for line in settings.listing().raw if line.startswith('output.input_crop.mister_240p.left_trim'))
    assert '[range not known]' in line and line.endswith('(read-only)')


def test_the_listing_gives_the_step_the_menu_moves_in() -> None:
    """Seen on firmware 1.99.26: Bezel Brightness and Horizontal Bow move 5 at a time, the convergences 0.01."""
    shown = settings.listing().data['settings']
    steps = {
        name: shown[f'advanced.crt_effects.{name}']['step'] for name in ('bezel.brightness', 'tube.horizontal_bow')
    }
    steps.update({
        name: shown[f'advanced.crt_effects.tube.{name}']['step'] for name in ('h_convergence', 'v_convergence')
    })
    assert steps == {'bezel.brightness': 5.0, 'tube.horizontal_bow': 5.0, 'h_convergence': 0.01, 'v_convergence': 0.01}
    assert shown['advanced.crt_effects.bezel.brightness']['writable']


def test_a_read_gives_the_settings_values_by_name(rt4k: FakeRT4K) -> None:
    """Short names are accepted; the result is keyed by full name, in the order asked, with one line each."""
    _store(rt4k, BEZEL, 5)
    _store(rt4k, BOW, -5)
    result = settings.read(['bezel.zoom', 'bezel.style'], 1.0)
    assert (result.command, result.ok, result.error) == ('set get', True, None)
    assert result.data == {'settings': {BOW: '-5', BEZEL: 'PVM'}}
    assert result.raw == [f'{BOW} = -5', f'{BEZEL} = PVM']
    assert _words(rt4k) == ['struct', 'peek', 'peek']
    assert port.lock_holder() is None


def test_a_setting_named_twice_is_read_once(rt4k: FakeRT4K) -> None:
    """The same setting under two names is one reading."""
    result = settings.read([BEZEL, 'bezel.style'], 1.0)
    assert list(result.data['settings']) == [BEZEL]
    assert _words(rt4k) == ['struct', 'peek']


def test_an_unlabelled_stored_value_is_named_not_guessed(rt4k: FakeRT4K) -> None:
    """A number the menu has no label for reads as unknown(<n>)."""
    _store(rt4k, BEZEL, 200)
    assert settings.read([BEZEL], 1.0).data == {'settings': {BEZEL: 'unknown(200)'}}


@pytest.mark.parametrize('version', [row.firmware for row in firmware.LAYOUTS], ids=lambda text: text)
def test_a_read_and_a_write_work_on_every_firmware_with_a_measured_layout(rt4k: FakeRT4K, version: str) -> None:
    """Each firmware in the table reads and writes; the table is the three measured."""
    assert [row.firmware for row in firmware.LAYOUTS] == ['1.99.21', '1.99.26', '1.99.34', '1.99.37']
    rt4k.firmware = version
    _store(rt4k, BEZEL, 5)
    assert settings.read([BEZEL], 1.0).data == {'settings': {BEZEL: 'PVM'}}
    result = settings.write([(BEZEL, 'classic')], 1.0)
    assert (result.ok, result.data) == (True, {'settings': {BEZEL: 'Classic'}})


TRIMS = [row.name for row in catalog.SETTINGS if '.input_crop.' in row.name]


@pytest.mark.parametrize('version', [row.firmware for row in firmware.LAYOUTS], ids=lambda text: text)
def test_set_get_reads_every_trim_of_the_four_modes(rt4k: FakeRT4K, version: str) -> None:
    """All sixteen read, on both layouts, each from its own stored word and signed."""
    rt4k.firmware = version
    assert len(TRIMS) == 16
    for index, name in enumerate(TRIMS):
        _store(rt4k, name, index - 8)
    result = settings.read(TRIMS, 1.0)
    assert result.ok, result.error
    assert result.data == {'settings': {name: str(index - 8) for index, name in enumerate(TRIMS)}}
    assert _words(rt4k) == ['struct'] + ['peek'] * 16


_new_numbers = {
    'glow': ('glass.glow', ['-5', '9']),
    'vertical_bow': ('tube.vertical_bow', ['0', '100']),
    'convergence': ('tube.h_convergence', ['0', '0.5']),
    'breathing': ('glass.breathing', ['0', '5']),
    'brightness': ('bezel.brightness', ['0', '100']),
    'refl_inset': ('bezel.details.refl_inset', ['-64', '188']),
    'thickness': ('bezel.details.thickness', ['4', '200']),
    'gain': ('bfi.variable_mprt.gain', ['-10', '10']),
}


@pytest.mark.parametrize('case', _new_numbers.values(), ids=list(_new_numbers))
def test_a_number_is_written_at_both_ends_of_its_menu_and_read_back(
    rt4k: FakeRT4K, case: tuple[str, list[str]]
) -> None:
    """The least and greatest value go to the block and read back as typed."""
    name, values = case
    for value in values:
        result = settings.write([(name, value)], 1.0)
        assert result.ok, result.error
        assert settings.read([name], 1.0).data == {'settings': {catalog.lookup(name).name: value}}
    assert 'apply full' in rt4k.lines


_unknown_layouts = {
    'a_struct_line_that_moved': {'struct': [STRUCT_MOVED], 'firmware': '1.99.21'},
    'another_firmware': {'struct': [STRUCT], 'firmware': '1.99.22'},
    'no_struct_line': {'struct': ['[COM] nothing like it'], 'firmware': '1.99.21'},
}


@pytest.mark.parametrize('case', _unknown_layouts.values(), ids=list(_unknown_layouts))
def test_an_unknown_layout_is_unsupported_and_nothing_is_peeked(rt4k: FakeRT4K, case: dict[str, Any]) -> None:
    """Only the firmware check and `struct` are sent; no setting is read."""
    rt4k.replies['struct'] = case['struct']
    rt4k.firmware = case['firmware']
    result = settings.read([BEZEL], 1.0)
    assert (result.ok, (result.error or {}).get('code')) == (False, 'unsupported')
    assert (result.error or {})['message'].startswith('unsupported firmware layout')
    assert _words(rt4k) == ['struct']
    assert port.lock_holder() is None


_bad_names = {
    'unknown': ['nonsense'],
    'ambiguous': ['advanced'],
    'the_second_unknown': [BEZEL, 'nonsense'],
    'none': [],
}


@pytest.mark.parametrize('names', _bad_names.values(), ids=list(_bad_names))
def test_a_name_that_does_not_resolve_sends_nothing(rt4k: FakeRT4K, names: list[str]) -> None:
    """The names are resolved before the lock, the port or the unit is touched."""
    result = settings.read(names, 1.0)
    assert (result.ok, (result.error or {}).get('code')) == (False, 'invalid_argument')
    assert rt4k.written == b''


_garbled = {
    'not_a_peek_row': ['[COM] garbage'],
    'the_wrong_offset': ['[COM] peek 00000 05'],
    'too_few_bytes': ['[COM] peek 025b5 '],
    'too_many_bytes': ['[COM] peek 025b5 0505'],
}


@pytest.mark.parametrize('lines', _garbled.values(), ids=list(_garbled))
def test_a_reply_that_is_not_the_settings_bytes_is_a_protocol_error_naming_it(rt4k: FakeRT4K, lines: list[str]) -> None:
    """A garbled or short reply never raises and never becomes a value."""
    row = catalog.lookup(BEZEL)
    rt4k.replies[f'peek 0x{row.offset:x} 1'] = lines
    result = settings.read([BEZEL], 1.0)
    assert (result.ok, (result.error or {}).get('code')) == (False, 'protocol')
    assert BEZEL in (result.error or {})['message']


def _peek_line(row: catalog.Setting) -> str:
    """The line that reads a setting."""
    return f'peek 0x{row.offset:x} {catalog.width(row)}'


def test_read_all_reads_every_setting_in_catalog_order(rt4k: FakeRT4K) -> None:
    """Every name of the catalog is read, in its order, after one `struct`."""
    result = settings.read_all(1.0)
    assert (result.command, result.ok, result.error) == ('set get', True, None)
    assert list(result.data['settings']) == [row.name for row in catalog.SETTINGS]
    assert _words(rt4k) == ['struct', *['peek'] * 59]


def test_read_all_with_one_garbled_reply_names_the_setting_and_gives_none(rt4k: FakeRT4K) -> None:
    """One bad reply, even the last, fails the whole call: no partial settings."""
    row = catalog.SETTINGS[-1]
    rt4k.replies[_peek_line(row)] = _garbled['not_a_peek_row']
    result = settings.read_all(1.0)
    assert (result.ok, _code(result)) == (False, 'protocol')
    assert row.name in (result.error or {})['message']
    assert result.data == {}


@pytest.mark.parametrize('how', ['silent', 'unplugged'])
def test_read_all_that_loses_the_unit_partway_gives_none_and_frees_the_port(
    rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    """The unit goes away at the 30th read: a failure with no partial settings, and the lock is released."""
    row = catalog.SETTINGS[29]
    send = session.Session.send

    def failing(link: session.Session, command: Any, value: Any = None, **fields: Any) -> Any:
        if command.name == 'peek' and fields['offset'] == row.offset:
            raise OSError('gone')
        return send(link, command, value, **fields)

    if how == 'silent':
        rt4k.replies[_peek_line(row)] = []
    else:
        monkeypatch.setattr(session.Session, 'send', failing)
    result = settings.read_all(1.0)
    assert (result.ok, _code(result)) == (False, {'silent': 'no_reply', 'unplugged': 'io'}[how])
    assert result.data == {}
    assert _words(rt4k).count('peek') == {'silent': 30, 'unplugged': 29}[how]
    assert port.lock_holder() is None


def test_read_all_on_an_unknown_layout_sends_no_peek(rt4k: FakeRT4K) -> None:
    """The layout gate comes first, as for any read."""
    rt4k.replies['struct'] = [STRUCT_MOVED]
    result = settings.read_all(1.0)
    assert (result.ok, _code(result)) == (False, 'unsupported')
    assert 'peek' not in _words(rt4k)


def test_a_setting_past_the_layouts_poke_limit_is_refused_before_it_is_read(
    rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The limit is checked against the layout that matched, though the catalog test makes it hold."""
    short = firmware.Layout('1.99.21', STRUCT[len('[COM] ') :], 22876, 100)
    monkeypatch.setattr(firmware, 'LAYOUTS', (short,))
    result = settings.read([BEZEL], 1.0)
    assert (result.ok, (result.error or {}).get('code')) == (False, 'invalid_argument')
    assert 'poke limit 100' in (result.error or {})['message']
    assert _words(rt4k) == ['struct']


def test_a_busy_port_is_busy(rt4k: FakeRT4K) -> None:
    """The lock is the same as every other command's."""
    os.mkdir(port.LOCK)
    with open(os.path.join(port.LOCK, 'pid'), 'w', encoding='ascii') as handle:
        handle.write(str(os.getppid()))
    assert settings.read([BEZEL], 0.0).error == {
        'code': api.BUSY,
        'message': f'the RT4K is in use by process {os.getppid()}',
    }
    assert rt4k.written == b''


def _code(result: api.Result) -> Any:
    """The error code of a Result, or None."""
    return (result.error or {}).get('code')


def test_a_write_pokes_applies_and_reads_back_in_that_order(rt4k: FakeRT4K) -> None:
    """The wire order is struct, a poke for each pair, one apply, a peek for each pair; the block holds the bytes."""
    bezel, bow = catalog.lookup(BEZEL), catalog.lookup(BOW)
    result = settings.write([('bezel.style', 'pvm'), ('bezel.zoom', '-5')], 1.0)
    assert (result.command, result.ok, result.error) == ('set', True, None)
    assert result.data == {'settings': {BEZEL: 'PVM', BOW: '-5'}}
    assert result.raw == [f'{BEZEL} = PVM', f'{BOW} = -5']
    assert _words(rt4k) == ['struct', 'poke', 'poke', 'apply', 'peek', 'peek']
    assert [line for line in rt4k.lines if line.startswith(('poke', 'peek'))] == [
        f'poke 0x{bezel.offset:x} 05',
        f'poke 0x{bow.offset:x} {(-5).to_bytes(1, "little", signed=True).hex()}',
        f'peek 0x{bezel.offset:x} 1',
        f'peek 0x{bow.offset:x} 1',
    ]
    assert rt4k.block[bezel.offset] == 5
    assert port.lock_holder() is None


def test_a_write_that_does_not_stick_is_verify_failed_naming_the_settings(rt4k: FakeRT4K) -> None:
    """The read-back is the check: a unit that says ok and keeps nothing fails, and says what it holds."""
    rt4k.faults.poke_sticks = False
    result = settings.write([(BEZEL, 'PVM'), (BOW, '-5')], 1.0)
    assert (result.ok, _code(result)) == (False, 'verify_failed')
    assert (result.error or {})['message'] == f'the unit did not keep: {BEZEL}, {BOW}'
    assert result.data == {'settings': {BEZEL: 'Off', BOW: '0'}}
    assert _words(rt4k) == ['struct', 'poke', 'poke', 'apply', 'peek', 'peek']


def test_only_the_settings_that_did_not_stick_are_named(rt4k: FakeRT4K) -> None:
    """A setting already at the value written is kept; the one that is not is named alone."""
    _store(rt4k, BEZEL, 5)
    rt4k.faults.poke_sticks = False
    result = settings.write([(BEZEL, 'PVM'), (BOW, '-5')], 1.0)
    assert (result.error or {})['message'] == f'the unit did not keep: {BOW}'


def test_a_garbled_read_back_is_verify_failed_never_an_exception(rt4k: FakeRT4K) -> None:
    """A reply that is not the bytes counts as not kept, and the setting reads as unreadable."""
    row = catalog.lookup(BEZEL)
    rt4k.replies[f'peek 0x{row.offset:x} 1'] = ['[COM] garbage']
    result = settings.write([(BEZEL, 'PVM')], 1.0)
    assert (result.ok, _code(result)) == (False, 'verify_failed')
    assert result.data == {'settings': {BEZEL: None}}
    assert result.raw == [f'{BEZEL} = unreadable']


_nothing_sent = {
    'an_invalid_second_value': [(BEZEL, 'PVM'), (BOW, 'abc')],
    'an_out_of_range_second_value': [(BEZEL, 'PVM'), (BOW, '13')],
    'a_read_only_number': [(BEZEL, 'PVM'), ('mister_240p.left_trim', '55')],
    'an_unknown_second_name': [(BEZEL, 'PVM'), ('nonsense', '1')],
    'an_ambiguous_name': [(BEZEL, 'PVM'), ('advanced', '1')],
    'a_label_for_a_number': [(BOW, 'PVM')],
    'a_setting_named_twice': [(BEZEL, 'PVM'), ('bezel.style', 'Off')],
    'no_pairs': [],
}


@pytest.mark.parametrize('pairs', _nothing_sent.values(), ids=list(_nothing_sent))
def test_a_pair_that_does_not_fit_sends_nothing_at_all(rt4k: FakeRT4K, pairs: list[tuple[str, str]]) -> None:
    """Every name and value is resolved and encoded first: not the port, the lock or one byte is touched."""
    result = settings.write(pairs, 1.0)
    assert (result.ok, _code(result)) == (False, 'invalid_argument')
    assert rt4k.written == b'' and not os.path.exists(port.LOCK)


@pytest.mark.parametrize('case', _unknown_layouts.values(), ids=list(_unknown_layouts))
def test_a_write_on_an_unknown_layout_pokes_nothing(rt4k: FakeRT4K, case: dict[str, Any]) -> None:
    """Only `struct` is sent after the firmware check, and the block is as it was."""
    rt4k.replies['struct'] = case['struct']
    rt4k.firmware = case['firmware']
    result = settings.write([(BEZEL, 'PVM')], 1.0)
    assert (result.ok, _code(result)) == (False, 'unsupported')
    assert _words(rt4k) == ['struct']
    assert not any(rt4k.block)


def test_a_write_past_the_layouts_poke_limit_pokes_nothing(rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch) -> None:
    """The limit is checked again against the layout that matched, before the first poke."""
    short = firmware.Layout('1.99.21', STRUCT[len('[COM] ') :], 22876, 9653)
    monkeypatch.setattr(firmware, 'LAYOUTS', (short,))
    result = settings.write([(BEZEL, 'PVM')], 1.0)
    assert (result.ok, _code(result)) == (False, 'invalid_argument')
    assert _words(rt4k) == ['struct'] and not any(rt4k.block)


def _first_poke() -> str:
    """The wire line of the first poke of a write of BEZEL and BOW."""
    return f'poke 0x{catalog.lookup(BEZEL).offset:x} 05'


def _second_poke() -> str:
    """The wire line of the second poke of a write of BEZEL and BOW."""
    row = catalog.lookup(BOW)
    return f'poke 0x{row.offset:x} {(-5).to_bytes(1, "little", signed=True).hex()}'


def test_a_refused_poke_ends_the_write_before_apply_and_names_what_was_already_poked(rt4k: FakeRT4K) -> None:
    """The unit's refusal keeps its code; the first setting is in the block, unapplied, and is reported."""
    rt4k.replies[_second_poke()] = ['[COM] Bad Command: poke']
    result = settings.write([(BEZEL, 'PVM'), (BOW, '-5')], 1.0)
    assert (result.ok, _code(result)) == (False, 'refused')
    assert (result.error or {})['message'].endswith(f'written but not applied: {BEZEL}')
    assert result.data['settings'] == {BEZEL: 'PVM'}
    assert result.raw == ['Bad Command: poke', f'{BEZEL} = PVM']
    assert _words(rt4k) == ['struct', 'poke', 'poke', 'peek'] and 'apply full' not in rt4k.lines


def test_a_unit_that_goes_silent_on_the_second_poke_names_both(rt4k: FakeRT4K) -> None:
    """Silence is `no_reply`; the first setting was poked and the second may have been, and both are read back."""
    rt4k.replies[_second_poke()] = []
    result = settings.write([(BEZEL, 'PVM'), (BOW, '-5')], 1.0)
    assert (result.ok, _code(result)) == (False, 'no_reply')
    message = (result.error or {})['message']
    assert f'written but not applied: {BEZEL}' in message
    assert message.endswith(f'may have been written, and not applied: {BOW}')
    assert result.data['settings'] == {BEZEL: 'PVM', BOW: '0'}
    assert _words(rt4k) == ['struct', 'poke', 'poke', 'peek', 'peek'] and 'apply full' not in rt4k.lines


def test_a_unit_that_goes_silent_on_the_first_poke_still_names_it(rt4k: FakeRT4K) -> None:
    """A poke with no reply may be in the block: it is read back, named and not applied."""
    rt4k.replies[_first_poke()] = []
    result = settings.write([(BEZEL, 'PVM'), (BOW, '-5')], 1.0)
    assert (result.ok, _code(result)) == (False, 'no_reply')
    assert (result.error or {})['message'].endswith(f'may have been written, and not applied: {BEZEL}')
    assert result.data['settings'] == {BEZEL: 'Off'}
    assert _words(rt4k) == ['struct', 'poke', 'peek'] and 'apply full' not in rt4k.lines


def test_a_reply_that_is_neither_ok_nor_a_refusal_leaves_the_setting_uncertain(rt4k: FakeRT4K) -> None:
    """Only `Bad Command` proves nothing was written."""
    rt4k.replies[_first_poke()] = ['[COM] something else']
    result = settings.write([(BEZEL, 'PVM')], 1.0)
    assert (result.ok, _code(result)) == (False, 'refused')
    assert (result.error or {})['message'].endswith(f'may have been written, and not applied: {BEZEL}')
    assert result.data['settings'] == {BEZEL: 'Off'}
    assert 'apply full' not in rt4k.lines


def test_a_port_that_fails_partway_names_what_was_already_poked(
    rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An OS error on the second poke keeps the `io` code and names both settings."""
    send = session.Session.send

    def failing(link: session.Session, command: Any, value: Any = None, **fields: Any) -> Any:
        if command.name == 'poke' and fields['offset'] == catalog.lookup(BOW).offset:
            raise OSError('gone')
        return send(link, command, value, **fields)

    monkeypatch.setattr(session.Session, 'send', failing)
    result = settings.write([(BEZEL, 'PVM'), (BOW, '-5')], 1.0)
    assert (result.ok, _code(result)) == (False, 'io')
    message = (result.error or {})['message']
    assert f'written but not applied: {BEZEL}' in message and message.endswith(BOW)
    assert 'apply full' not in rt4k.lines


def test_the_settings_poked_before_a_failure_are_named_even_if_they_cannot_be_read_back(rt4k: FakeRT4K) -> None:
    """A failed read-back says so with None and still names the setting."""
    row = catalog.lookup(BEZEL)
    rt4k.replies[_second_poke()] = ['[COM] Bad Command: poke']
    rt4k.replies[f'peek 0x{row.offset:x} 1'] = ['[COM] garbage']
    result = settings.write([(BEZEL, 'PVM'), (BOW, '-5')], 1.0)
    assert (result.error or {})['message'].endswith(f'written but not applied: {BEZEL}')
    assert result.data['settings'] == {BEZEL: None}
    assert result.raw == ['Bad Command: poke', f'{BEZEL} = unreadable']


def test_a_first_poke_that_fails_has_written_nothing_and_says_only_that(rt4k: FakeRT4K) -> None:
    """With no setting poked there is nothing to name."""
    row = catalog.lookup(BEZEL)
    rt4k.replies[f'poke 0x{row.offset:x} 05'] = ['[COM] Bad Command: poke']
    result = settings.write([(BEZEL, 'PVM')], 1.0)
    assert (result.ok, _code(result)) == (False, 'refused')
    assert 'written but not applied' not in (result.error or {})['message']
    assert _words(rt4k) == ['struct', 'poke']


def test_a_refused_apply_is_refused_and_names_what_was_left_poked(rt4k: FakeRT4K) -> None:
    """A `Bad Command` for apply is the unit saying no; the settings are in the block, unapplied, and are read back."""
    rt4k.replies['apply full'] = ['[COM] Bad Command: apply full']
    result = settings.write([(BEZEL, 'PVM')], 1.0)
    assert (result.ok, _code(result)) == (False, 'refused')
    assert (result.error or {})['message'].endswith(f'written but not applied: {BEZEL}')
    assert result.data['settings'] == {BEZEL: 'PVM'}
    assert _words(rt4k) == ['struct', 'poke', 'apply', 'peek']


def test_apply_waits_two_seconds_for_its_first_line(rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch) -> None:
    """Its reply is unconfirmed, so a late line must not land in the next `peek`."""
    firsts: list[tuple[str, Any]] = []
    real = session.Session.send

    def spy(link: session.Session, command: Any, value: Any = None, **fields: Any) -> Any:
        firsts.append((command.name, fields.get('first')))
        return real(link, command, value, **fields)

    monkeypatch.setattr(session.Session, 'send', spy)
    assert rt4k.running
    assert settings.write([(BEZEL, 'PVM')], 1.0).ok
    assert ('apply', 2.0) in firsts and settings.APPLY_REPLY_S == 2.0


def _fail_peek(rt4k: FakeRT4K, how: str) -> None:
    """Make the read-back of BEZEL fail the way `how` says."""
    row = catalog.lookup(BEZEL)
    rt4k.replies[f'peek 0x{row.offset:x} 1'] = {
        'silent': [],
        'refused': ['[COM] Bad Command: peek'],
    }[how]


_readback_cases = {
    'silent': ('silent', 'no_reply'),
    'refused': ('refused', 'refused'),
}


@pytest.mark.parametrize('case', _readback_cases.values(), ids=list(_readback_cases))
def test_a_read_back_that_fails_after_apply_says_the_settings_were_applied(
    rt4k: FakeRT4K, case: tuple[str, str]
) -> None:
    """The failure keeps its code, and the message says the block was applied and which setting could not be read."""
    how, code = case
    _fail_peek(rt4k, how)
    result = settings.write([(BEZEL, 'PVM'), (BOW, '-5')], 1.0)
    assert (result.ok, _code(result)) == (False, code)
    message = (result.error or {})['message']
    assert message.startswith('applied; could not read back: ') and BEZEL in message and BOW not in message
    assert result.data['settings'] == {BEZEL: None, BOW: '-5'}
    assert result.raw[-2:] == [f'{BEZEL} = unreadable', f'{BOW} = -5']
    assert _words(rt4k) == ['struct', 'poke', 'poke', 'apply', 'peek', 'peek']


def test_a_read_back_that_fails_for_one_setting_still_names_another_that_was_not_kept(rt4k: FakeRT4K) -> None:
    """The unread setting and the one that read back as something else are both named."""
    _fail_peek(rt4k, 'silent')
    row = catalog.lookup(BOW)
    rt4k.replies[f'peek 0x{row.offset:x} 1'] = [f'[COM] peek {row.offset:05x} 07']
    result = settings.write([(BEZEL, 'PVM'), (BOW, '-5')], 1.0)
    assert (result.ok, _code(result)) == (False, 'no_reply')
    message = (result.error or {})['message']
    assert message.startswith('applied; could not read back: ') and f'not read: {BEZEL}' in message
    assert message.endswith(f'; did not keep: {BOW}')
    assert result.data['settings'] == {BEZEL: None, BOW: '7'}


def test_a_port_that_fails_in_the_read_back_is_io_and_says_applied(
    rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An OS error in the read-back is `io`, and every setting that could not be read is named."""
    send = session.Session.send

    def failing(link: session.Session, command: Any, value: Any = None, **fields: Any) -> Any:
        if command.name == 'peek':
            raise OSError('gone')
        return send(link, command, value, **fields)

    monkeypatch.setattr(session.Session, 'send', failing)
    result = settings.write([(BEZEL, 'PVM'), (BOW, '-5')], 1.0)
    assert (result.ok, _code(result)) == (False, 'io')
    message = (result.error or {})['message']
    assert message.startswith('applied; could not read back: ') and BEZEL in message and BOW in message
    assert 'apply full' in rt4k.lines


def test_an_apply_that_says_nothing_is_not_a_failure(rt4k: FakeRT4K) -> None:
    """Older firmware printed other lines than `apply full ok`, so no reply is required: the read-back decides."""
    rt4k.replies['apply full'] = []
    result = settings.write([(BEZEL, 'PVM')], 1.0)
    assert (result.ok, result.error) == (True, None)
    assert _words(rt4k) == ['struct', 'poke', 'apply', 'peek']


def test_a_write_when_the_unit_goes_away_is_an_io_result(rt4k: FakeRT4K) -> None:
    """A dead unit is `io` and the lock is released."""
    rt4k.faults.eio = True
    result = settings.write([(BEZEL, 'PVM')], 1.0)
    assert (result.ok, _code(result)) == (False, 'io')
    assert port.lock_holder() is None


def test_the_listing_marks_what_can_be_set() -> None:
    """A choice and a number with a known range are writable; the rest are marked read-only."""
    rows = settings.listing().data['settings']
    assert (
        rows[BEZEL]['writable']
        and rows[BOW]['writable']
        and not rows['output.input_crop.mister_240p.left_trim']['writable']
    )
    assert (rows[BOW]['minimum'], rows[BOW]['maximum'], rows[BOW]['step']) == (-30.0, 12.0, 1.0)


def test_a_read_back_that_raises_is_still_named(rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch) -> None:
    """A unit that stops answering during the read-back does not hide what was poked."""

    def silent(_link: session.Session, row: catalog.Setting) -> bytes:
        raise session.NoReplyError(f'no reply to peek {row.name}')

    rt4k.replies[_second_poke()] = ['[COM] Bad Command: poke']
    monkeypatch.setattr(settings, '_peek', silent)
    result = settings.write([(BEZEL, 'PVM'), (BOW, '-5')], 1.0)
    assert (result.error or {})['message'].endswith(f'written but not applied: {BEZEL}')
    assert result.data['settings'] == {BEZEL: None}


_acknowledged = {
    'the_wrong_count': ('[COM] poke ok 2 @ 9653', 'verify_failed'),
    'the_wrong_offset': ('[COM] poke ok 1 @ 9654', 'verify_failed'),
    'the_right_ones': ('[COM] poke ok 1 @ 9653', None),
    'the_right_ones_and_more': ('[COM] poke ok 1 @ 9653 crc 00', None),
    'a_hexadecimal_offset': ('[COM] poke ok 1 @ 0x25b5', None),
    'a_hexadecimal_count': ('[COM] poke ok 0x1 @ 9653', None),
    'an_offset_with_letters_after': ('[COM] poke ok 1 @ 9653ab', None),
    'a_bare_ok': ('[COM] poke ok', None),
    'another_ending': ('[COM] poke ok done', None),
}


@pytest.mark.parametrize('case', _acknowledged.values(), ids=list(_acknowledged))
def test_a_poke_acknowledged_with_other_bytes_than_were_sent_is_verify_failed(
    rt4k: FakeRT4K, case: tuple[str, Optional[str]]
) -> None:
    """Where the reply says how many bytes at what offset, they must be the ones sent; no apply follows a mismatch."""
    reply, code = case
    row = catalog.lookup(BEZEL)
    assert row.offset == 9653
    rt4k.replies[f'poke 0x{row.offset:x} 05'] = [reply]
    result = settings.write([(BEZEL, 'PVM')], 1.0)
    if code is not None:
        assert _code(result) == code
        assert BEZEL in (result.error or {})['message'] and 'apply full' not in rt4k.lines
        assert list(result.data['settings']) == [BEZEL]
    else:
        assert 'apply full' in rt4k.lines


def test_the_listing_of_a_read_only_number_shows_only_what_the_description_states(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A step, a maximum and the unit appear; nothing is made up from the storage format."""
    capped = catalog.Setting('x.capped', 0, 'i16', base=70.0, unit='%', maximum=200.0)
    stepped = catalog.Setting('x.stepped', 2, 'u8', base=-1.0, unit='px', step=2.0)
    monkeypatch.setattr(catalog, 'SETTINGS', (capped, stepped))
    rows = settings.listing()
    shown = rows.data['settings']
    assert (shown['x.capped']['minimum'], shown['x.capped']['maximum'], shown['x.capped']['step']) == (
        None,
        200.0,
        None,
    )
    assert (shown['x.stepped']['minimum'], shown['x.stepped']['maximum'], shown['x.stepped']['step']) == (
        None,
        None,
        2.0,
    )
    assert not shown['x.capped']['writable'] and not shown['x.stepped']['writable']
    lines = {line.split()[0]: line for line in rows.raw}
    assert '[range not known, maximum 200 %]' in lines['x.capped']
    assert '[range not known, step 2 px]' in lines['x.stepped']
    assert '-1 to' not in ''.join(rows.raw) and '254' not in ''.join(rows.raw)


def _measured(rt4k: FakeRT4K, stored: str) -> None:
    """A unit on the firmware Auto Load DV1 was measured on, with this stored at the word the setting lives in."""
    rt4k.firmware = '1.99.26'
    rt4k.block[0x1EAC : 0x1EAC + 4] = bytes.fromhex(stored)


def test_dv1_on_unmeasured_firmware_is_unsupported_and_sends_nothing_past_ver(rt4k: FakeRT4K) -> None:
    """Firmware 1.99.21 is refused after the probe: no `struct`, no `baud 1000000` and no frame."""
    result = settings.dv1(1.0)
    assert (result.ok, _code(result)) == (False, 'unsupported')
    assert '1.99.21' in (result.error or {})['message']
    assert [line for line in rt4k.lines if not line.startswith('baud')] == ['ver']
    assert 'baud 1000000' not in rt4k.lines
    assert rt4k.frames == []
    assert port.lock_holder() is None


_dv1_states = {'on': ('01000000', True, 'On'), 'off': ('00000000', False, 'Off')}


@pytest.mark.parametrize('case', _dv1_states.values(), ids=list(_dv1_states))
def test_dv1_reads_on_and_off(rt4k: FakeRT4K, case: tuple[str, bool, str]) -> None:
    """The word at 0x1eac is read with `struct` and one `peek` of four bytes, and nothing else is sent."""
    stored, enabled, state = case
    _measured(rt4k, stored)
    result = settings.dv1(1.0)
    assert (result.ok, result.error) == (True, None)
    assert (result.command, result.data, result.raw) == (
        'dv1',
        {'enabled': enabled, 'state': state},
        [f'Auto Load DV1: {state}'],
    )
    assert _words(rt4k) == ['struct', 'peek'] and 'peek 0x1eac 4' in rt4k.lines
    assert port.lock_holder() is None


@pytest.mark.parametrize('stored', ['02000000', '01000001', 'ffffffff'], ids=lambda text: text)
def test_dv1_of_a_value_other_than_0_or_1_is_a_protocol_error(rt4k: FakeRT4K, stored: str) -> None:
    """Only 0 and 1 are a state; any other stored word is never guessed at."""
    _measured(rt4k, stored)
    result = settings.dv1(1.0)
    assert (result.ok, _code(result), result.data) == (False, 'protocol', {})


_dv1_peeks = {
    'another_offset': ['[COM] peek 01EB0 01000000'],
    'fewer_bytes': ['[COM] peek 01EAC 0100'],
    'more_bytes': ['[COM] peek 01EAC 0100000000'],
}


@pytest.mark.parametrize('lines', _dv1_peeks.values(), ids=list(_dv1_peeks))
def test_dv1_whose_peek_answers_another_offset_or_length_is_a_protocol_error(rt4k: FakeRT4K, lines: list[str]) -> None:
    """A row for another offset or of another length is not the setting, though the bytes look like On."""
    _measured(rt4k, '01000000')
    rt4k.replies['peek 0x1eac 4'] = lines
    result = settings.dv1(1.0)
    assert (result.ok, _code(result), result.data) == (False, 'protocol', {})


def test_dv1_that_the_unit_refuses_is_refused_and_one_that_is_silent_is_no_reply(rt4k: FakeRT4K) -> None:
    """`Bad Command` to the `struct` or to the `peek` is `refused`; silence is `no_reply`."""
    _measured(rt4k, '01000000')
    for word, line in (('struct', 'struct'), ('peek', 'peek 0x1eac 4')):
        kept = rt4k.replies.get(line)
        rt4k.replies[line] = [f'[COM] Bad Command: {word}']
        assert _code(settings.dv1(1.0)) == 'refused'
        rt4k.replies[line] = []
        assert _code(settings.dv1(1.0)) == 'no_reply'
        rt4k.replies.pop(line)
        if kept is not None:
            rt4k.replies[line] = kept
    assert _code(settings.dv1(1.0)) is None


def test_dv1_on_an_unknown_layout_sends_no_peek(rt4k: FakeRT4K) -> None:
    """A `struct` line that moved is `unsupported`, with only `struct` sent after the probe."""
    _measured(rt4k, '01000000')
    rt4k.replies['struct'] = [STRUCT_MOVED]
    result = settings.dv1(1.0)
    assert (result.ok, _code(result)) == (False, 'unsupported')
    assert _words(rt4k) == ['struct']


def test_dv1_offset_is_below_every_layouts_poke_limit() -> None:
    """The word lies wholly below the first offset a poke may not reach, in every layout the package knows."""
    assert all(0x1EAC + 4 <= row.poke_limit for row in firmware.LAYOUTS)


def test_dv1_past_the_layouts_poke_limit_is_refused_before_it_is_read(
    rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The limit is checked against the layout that matched, as a read of a named setting does."""
    _measured(rt4k, '01000000')
    short = firmware.Layout('1.99.26', STRUCT[len('[COM] ') :], 22876, 100)
    monkeypatch.setattr(firmware, 'LAYOUTS', (short,))
    result = settings.dv1(1.0)
    assert (result.ok, _code(result)) == (False, 'invalid_argument')
    assert _words(rt4k) == ['struct']
