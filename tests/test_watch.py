"""Tests for the watcher: its map, its loop and its log."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any
from typing import Callable
from typing import Optional

import pytest

from party_line import api
from party_line import cli
from party_line import port
from party_line import watch
from tests.fake_rt4k import FakeRT4K


@pytest.fixture(name='paths', autouse=True)
def _paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the watcher's files at tmp_path, never at the real /tmp or /media/fat."""
    monkeypatch.setattr(watch, 'CORENAME', str(tmp_path / 'CORENAME'))
    monkeypatch.setattr(watch, 'MAP', str(tmp_path / 'map.ini'))
    monkeypatch.setattr(watch, 'LOG', str(tmp_path / 'party-line' / 'watch.log'))
    return tmp_path


def logged() -> list[str]:
    """The log's lines, without their time stamps."""
    try:
        with open(watch.LOG, encoding='utf-8') as handle:
            return [line.split(' ', 1)[1].rstrip('\n') for line in handle]
    except OSError:
        return []


def write_map(raw: bytes) -> str:
    """Write the map file as these bytes and give its path."""
    with open(watch.MAP, 'wb') as handle:
        handle.write(raw)
    return watch.MAP


_map_cases = {
    'a_windows_file': {
        'raw': b'\xef\xbb\xbf[cores]\r\nSNES = DV1/SNES.rt4\r\nNES=DV1/NES.rt4\r\n',
        'want': {'SNES': 'DV1/SNES.rt4', 'NES': 'DV1/NES.rt4'},
    },
    'a_name_with_spaces_and_a_colon': {
        'raw': b'[cores]\nSonic Mania (4:3) = DV1/x.rt4\n',
        'want': {'Sonic Mania (4:3)': 'DV1/x.rt4'},
    },
    'a_name_keeps_its_case': {'raw': b'[cores]\nGenesis = DV1/g.rt4\n', 'want': {'Genesis': 'DV1/g.rt4'}},
    'comments_whole_and_inline': {
        'raw': b'[cores]\n# a note\nSNES = DV1/SNES.rt4  # the good one\n',
        'want': {'SNES': 'DV1/SNES.rt4'},
    },
    'a_percent_is_not_interpolated': {'raw': b'[cores]\nGB = DV1/100%.rt4\n', 'want': {'GB': 'DV1/100%.rt4'}},
    'a_bad_path_is_dropped': {
        'raw': b'[cores]\nA = DV1/a.rt4\nB = /etc/passwd\nC = DV1/c.txt\nD =\n',
        'want': {'A': 'DV1/a.rt4'},
    },
    'a_line_that_is_not_a_setting_is_skipped': {
        'raw': b'[cores]\nA = DV1/a.rt4\njust words\nB = DV1/b.rt4\n',
        'want': {'A': 'DV1/a.rt4', 'B': 'DV1/b.rt4'},
    },
    'a_blank_line_does_not_glue_an_indented_entry_on': {
        'raw': b'[cores]\nA = DV1/a.rt4\n\n  B = DV1/b.rt4\n',
        'want': {'A': 'DV1/a.rt4', 'B': 'DV1/b.rt4'},
    },
    'an_indented_line_continues_the_value': {'raw': b'[cores]\nA = DV1/a.rt4\n  B = DV1/b.rt4\n', 'want': {}},
    'default_entries_are_not_cores': {
        'raw': b'[DEFAULT]\nX = DV1/x.rt4\n[cores]\nA = DV1/a.rt4\n',
        'want': {'A': 'DV1/a.rt4'},
    },
    'no_cores_section': {'raw': b'[other]\nA = DV1/a.rt4\n', 'want': {}},
    'no_section_at_all': {'raw': b'A = DV1/a.rt4\n', 'want': {}},
    'not_text': {'raw': b'[cores]\nA = \xff\xfe\x80\n', 'want': {}},
    'an_empty_file': {'raw': b'', 'want': {}},
}


@pytest.mark.parametrize('case', _map_cases.values(), ids=_map_cases.keys())
def test_the_map_is_read_as_written(case: dict[str, object]) -> None:
    """A map edited on Windows loads; what cannot be used is left out and never raises."""
    assert watch.load_map(write_map(case['raw'])) == case['want']  # type: ignore[arg-type]


def test_a_missing_map_is_empty_and_logged(paths: Path) -> None:
    """No file is no map, said once in the log."""
    assert not watch.load_map(str(paths / 'nope.ini'))
    assert len(logged()) == 1 and logged()[0].startswith('map: ')


def test_what_was_dropped_is_logged() -> None:
    """A bad path, a skipped line and a map left with nothing each leave a `map:` line."""
    watch.load_map(write_map(b'[cores]\nB = /etc/passwd\nwords\n'))
    assert len(logged()) == 3 and all(line.startswith('map: ') for line in logged())


def test_a_huge_map_of_junk_cannot_fill_the_log() -> None:
    """Skipped lines are counted, not quoted: 20,000 of them leave the log a few lines long."""
    watch.load_map(write_map(b'[cores]\nA = DV1/a.rt4\n' + b'junk line\n' * 20000))
    assert os.path.getsize(watch.LOG) <= watch.LOG_MAX
    assert any('20000 lines skipped' in line and 'first at line 3' in line for line in logged())


def test_one_skipped_line_is_said_in_the_singular() -> None:
    """The count agrees with its noun."""
    watch.load_map(write_map(b'[cores]\nA = DV1/a.rt4\njunk line\n'))
    assert any('1 line skipped' in line and 'lines' not in line for line in logged())


def test_control_characters_never_reach_the_log() -> None:
    """A core or section name can carry anything: NUL, escape and delete become question marks."""
    getattr(watch, '_log')('core a\x00b\x1b[31m\x7fc\td\r\ne')
    assert logged() == ['core a?b?[31m?c?d e']


def test_one_line_of_the_log_has_a_limit() -> None:
    """A 10,000-character bad path is cut to LOG_LINE_MAX characters, with a marker, and is still one line."""
    watch.load_map(write_map(b'[cores]\nB = ' + b'x' * 10000 + b'\n'))
    lines = logged()
    assert lines and all(len(line) <= watch.LOG_LINE_MAX for line in lines)
    assert lines[0].endswith('\u2026')


def test_a_log_that_cannot_be_written_is_carried_on_without(paths: Path) -> None:
    """A file where the log's folder should be does not stop the map loading."""
    (paths / 'party-line').write_text('in the way', encoding='ascii')
    assert not watch.load_map(str(paths / 'nope.ini'))


def test_a_watcher_with_an_unwritable_log_still_loads(rt4k: FakeRT4K, paths: Path) -> None:
    """The log is for the person; the loop does its work whether or not it can be written."""
    (paths / 'party-line').write_text('in the way', encoding='ascii')
    accepts(rt4k, 'DV1/SNES.rt4', 'DV1/NES.rt4')
    write_map(b'[cores]\nSNES = DV1/SNES.rt4\nNES = DV1/NES.rt4\n')
    set_core('SNES')
    with pytest.raises(Stop):
        watch.run(sleep=scripted('NES'))
    assert loads(rt4k) == ['prof load DV1/SNES.rt4', 'prof load DV1/NES.rt4']
    assert not logged()


class Stop(Exception):
    """Ends a loop the test scripted."""


def scripted(*contents: Optional[str]) -> Callable[[float], None]:
    """A sleep that costs no time: each call sets the core file to the next content (None deletes it), then Stop."""
    steps = list(contents)

    def sleep(seconds: float) -> None:
        assert seconds == watch.POLL_S
        if not steps:
            raise Stop
        step = steps.pop(0)
        if step is None:
            os.unlink(watch.CORENAME)
        else:
            set_core(step)

    return sleep


def set_core(text: str) -> None:
    """Write the core file as the MiSTer does."""
    with open(watch.CORENAME, 'w', encoding='utf-8') as handle:
        handle.write(text)


def accepts(rt4k: FakeRT4K, *profiles: str) -> None:
    """Make the unit answer these profile loads with ok."""
    for profile in profiles:
        rt4k.replies[f'prof load {profile}'] = ['[COM] prof load ok']


def loads(rt4k: FakeRT4K) -> list[str]:
    """The profiles the unit was asked to load, in order."""
    return [line for line in rt4k.lines if line.startswith('prof load ')]


def hold_lock() -> None:
    """Make the port lock look held by this process's parent."""
    os.mkdir(port.LOCK)
    with open(os.path.join(port.LOCK, 'pid'), 'w', encoding='ascii') as handle:
        handle.write(str(os.getppid()))


def fail_with(code: str) -> Callable[..., api.Result]:
    """An `api.run` that fails with this code."""

    def fake(name: str, *_args: object, **_kwargs: object) -> api.Result:
        return api.Result(name, False, error={'code': code, 'message': 'no'})

    return fake


def test_a_mapped_core_is_loaded_at_start_and_on_each_change(rt4k: FakeRT4K) -> None:
    """The core present at start is acted on; a change is; a rewrite with the same content is not."""
    accepts(rt4k, 'DV1/SNES.rt4', 'DV1/NES.rt4')
    write_map(b'[cores]\nSNES = DV1/SNES.rt4\nNES = DV1/NES.rt4\n')
    set_core('SNES')
    with pytest.raises(Stop):
        watch.run(sleep=scripted('SNES\n', 'SNES', 'NES', 'NES\n', 'SNES'))
    assert loads(rt4k) == ['prof load DV1/SNES.rt4', 'prof load DV1/NES.rt4', 'prof load DV1/SNES.rt4']
    assert logged() == ['SNES -> DV1/SNES.rt4: ok', 'NES -> DV1/NES.rt4: ok', 'SNES -> DV1/SNES.rt4: ok']


def test_every_line_has_an_iso_time_in_utc() -> None:
    """A log line starts with the time, to the second, in UTC."""
    watch.load_map(str(Path(watch.MAP).parent / 'nope.ini'))
    with open(watch.LOG, encoding='utf-8') as handle:
        assert re.match(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ map: ', handle.read())


def test_an_unmapped_core_is_not_acted_on_or_logged(rt4k: FakeRT4K) -> None:
    """The menu and cores with no entry cost nothing."""
    write_map(b'[cores]\nSNES = DV1/SNES.rt4\n')
    set_core('MENU')
    with pytest.raises(Stop):
        watch.run(sleep=scripted('Genesis'))
    assert not loads(rt4k) and not logged()


def test_a_name_with_spaces_and_colons_is_matched(rt4k: FakeRT4K) -> None:
    """The map's key and the core file's content are compared as written."""
    write_map(b'[cores]\nSonic Mania (4:3) = DV1/x.rt4\n')
    set_core('Sonic Mania (4:3)')
    assert watch.run(once=True) == 0
    assert loads(rt4k) == ['prof load DV1/x.rt4']


def test_a_busy_port_is_logged_and_not_retried(rt4k: FakeRT4K) -> None:
    """With another tool on the port the load is `busy`, once; the next polls do not try it again."""
    write_map(b'[cores]\nSNES = DV1/SNES.rt4\nNES = DV1/NES.rt4\n')
    hold_lock()
    set_core('SNES')
    with pytest.raises(Stop):
        watch.run(sleep=scripted('SNES', 'SNES', 'NES'))
    assert logged() == ['SNES -> DV1/SNES.rt4: busy', 'NES -> DV1/NES.rt4: busy']
    assert not rt4k.lines


@pytest.mark.parametrize('code', ['io', 'no_reply', 'refused', 'not_found', 'invalid_argument', 'protocol'])
def test_any_failure_code_is_logged(code: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Whatever the code, the loop goes on and the line says it."""
    monkeypatch.setattr(api, 'run', fail_with(code))
    write_map(b'[cores]\nSNES = DV1/SNES.rt4\n')
    set_core('SNES')
    with pytest.raises(Stop):
        watch.run(sleep=scripted('SNES'))
    assert logged() == [f'SNES -> DV1/SNES.rt4: {code}']


def test_a_load_that_raises_is_logged_and_the_loop_goes_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing but an interrupt leaves the loop."""

    def broken(*_args: object, **_kwargs: object) -> api.Result:
        raise RuntimeError('boom')

    monkeypatch.setattr(api, 'run', broken)
    write_map(b'[cores]\nSNES = DV1/SNES.rt4\nNES = DV1/NES.rt4\n')
    set_core('SNES')
    with pytest.raises(Stop):
        watch.run(sleep=scripted('NES'))
    assert logged() == ['SNES -> DV1/SNES.rt4: exception RuntimeError', 'NES -> DV1/NES.rt4: exception RuntimeError']


def polling(rt4k: FakeRT4K, loaded: dict[int, str], polls: int) -> Callable[[float], None]:
    """A sleep that costs no time: at the polls named, the unit has that profile; it stops after so many polls."""
    count = [0]

    def sleep(_seconds: float) -> None:
        count[0] += 1
        if count[0] in loaded:
            rt4k.replies['prof get'] = [f'[COM] prof loaded=1 dir=/profile file={loaded[count[0]]}']
        if count[0] == polls:
            raise Stop

    return sleep


_check_cases = {
    'it_stayed': {'loaded': {1: 'DV1/MENU.rt4'}, 'again': 0},
    'it_stayed_under_a_name_in_another_case': {'loaded': {1: 'dv1/menu.RT4'}, 'again': 0},
    'the_last_game_came_back': {'loaded': {1: 'DV1/SNES.rt4', 9: 'DV1/MENU.rt4'}, 'again': 1},
    'it_came_back_after_the_first_check': {'loaded': {1: 'DV1/MENU.rt4', 9: 'DV1/SNES.rt4'}, 'again': 1},
    'it_never_stays': {'loaded': {1: 'DV1/SNES.rt4'}, 'again': 2},
}


@pytest.mark.parametrize('case', _check_cases.values(), ids=_check_cases.keys())
def test_a_profile_the_unit_took_back_is_loaded_again(rt4k: FakeRT4K, case: dict[str, Any]) -> None:
    """Each core change is checked len(CHECK_POLLS) times, however long the core runs, and loaded again if need be."""
    accepts(rt4k, 'DV1/MENU.rt4')
    write_map(b'[cores]\nMENU = DV1/MENU.rt4\n')
    set_core('MENU')
    with pytest.raises(Stop):
        watch.run(sleep=polling(rt4k, case['loaded'], 200))
    assert rt4k.lines.count('prof get') == len(watch.CHECK_POLLS)
    assert loads(rt4k) == ['prof load DV1/MENU.rt4'] * (1 + case['again'])
    again = ['MENU: the unit has /profile/DV1/SNES.rt4', 'MENU -> DV1/MENU.rt4: ok'] * case['again']
    assert logged() == ['MENU -> DV1/MENU.rt4: ok', *again]


def test_a_core_the_map_does_not_name_is_not_checked(rt4k: FakeRT4K) -> None:
    """DV1's own choice is never looked at, nor is the last mapped core's once another core runs."""
    accepts(rt4k, 'DV1/MENU.rt4')
    write_map(b'[cores]\nMENU = DV1/MENU.rt4\n')
    set_core('MENU')
    with pytest.raises(Stop):
        watch.run(sleep=scripted('SNES', *['SNES'] * 40))
    assert rt4k.lines.count('prof get') == 0
    assert loads(rt4k) == ['prof load DV1/MENU.rt4']


def test_a_check_that_fails_is_logged_and_the_loop_goes_on() -> None:
    """With the port held throughout, the load and each check say so, and nothing else is tried."""
    write_map(b'[cores]\nMENU = DV1/MENU.rt4\n')
    hold_lock()
    set_core('MENU')
    with pytest.raises(Stop):
        watch.run(sleep=scripted(*['MENU'] * 40))
    assert logged() == ['MENU -> DV1/MENU.rt4: busy', *['MENU: not checked: busy'] * len(watch.CHECK_POLLS)]


def test_an_interrupt_is_not_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ctrl-C in a load reaches the caller."""

    def interrupted(*_args: object, **_kwargs: object) -> api.Result:
        raise KeyboardInterrupt

    monkeypatch.setattr(api, 'run', interrupted)
    write_map(b'[cores]\nSNES = DV1/SNES.rt4\n')
    set_core('SNES')
    with pytest.raises(KeyboardInterrupt):
        watch.run()


def test_a_core_file_that_comes_and_goes_changes_nothing(rt4k: FakeRT4K) -> None:
    """Missing and empty are 'no core': the loop goes on, and the same core coming back is not a change."""
    accepts(rt4k, 'DV1/SNES.rt4', 'DV1/NES.rt4')
    write_map(b'[cores]\nSNES = DV1/SNES.rt4\nNES = DV1/NES.rt4\n')
    with pytest.raises(Stop):
        watch.run(sleep=scripted('SNES', None, '', None, 'SNES', '', 'NES', None))
    assert loads(rt4k) == ['prof load DV1/SNES.rt4', 'prof load DV1/NES.rt4']
    assert logged() == ['SNES -> DV1/SNES.rt4: ok', 'NES -> DV1/NES.rt4: ok']


def test_an_unreadable_core_file_is_logged_once_per_occurrence() -> None:
    """A core file that cannot be read is one line however many polls it lasts; a second failure is a second line."""
    write_map(b'[cores]\nSNES = DV1/SNES.rt4\n')
    os.mkdir(watch.CORENAME)
    polls = [0]

    def sleep(_seconds: float) -> None:
        polls[0] += 1
        if polls[0] == 3:
            os.rmdir(watch.CORENAME)
            set_core('SNES')
        if polls[0] == 4:
            os.unlink(watch.CORENAME)
            os.mkdir(watch.CORENAME)
        if polls[0] == 7:
            raise Stop

    with pytest.raises(Stop):
        watch.run(sleep=sleep)
    assert len([line for line in logged() if line.startswith('corename: ')]) == 2
    assert any(line.startswith('SNES -> DV1/SNES.rt4: ') for line in logged())


def test_a_missing_map_does_not_stop_the_loop() -> None:
    """With no map every core is unmapped."""
    set_core('SNES')
    with pytest.raises(Stop):
        watch.run(sleep=scripted('NES'))
    assert len(logged()) == 1 and logged()[0].startswith('map: ')


def test_once_acts_once_and_returns_zero(rt4k: FakeRT4K) -> None:
    """`--once` loads the current core's profile and returns, never sleeping."""
    write_map(b'[cores]\nSNES = DV1/SNES.rt4\n')
    set_core('SNES')

    def never(_seconds: float) -> None:
        raise AssertionError('slept')

    assert watch.run(once=True, sleep=never) == 0
    assert loads(rt4k) == ['prof load DV1/SNES.rt4']


@pytest.mark.parametrize('core', [None, 'Genesis'], ids=['no_core', 'unmapped'])
def test_once_returns_zero_with_nothing_to_do(rt4k: FakeRT4K, core: Optional[str]) -> None:
    """No core, or one the map does not name, is not a failure."""
    write_map(b'[cores]\nSNES = DV1/SNES.rt4\n')
    if core is not None:
        set_core(core)
    assert watch.run(once=True) == 0
    assert not rt4k.lines


def test_the_command_line_runs_one_pass_with_once(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """`rt4k watch --once` loads the profile and exits 0, printing nothing."""
    write_map(b'[cores]\nSNES = DV1/SNES.rt4\n')
    set_core('SNES')
    assert cli.main(['watch', '--once']) == 0
    assert loads(rt4k) == ['prof load DV1/SNES.rt4']
    assert capsys.readouterr().out == ''


def test_the_command_line_exits_zero_when_interrupted(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ctrl-C is how the watcher is stopped, so it is not a failure."""

    def interrupted(once: bool = False) -> int:
        assert not once
        raise KeyboardInterrupt

    monkeypatch.setattr(watch, 'run', interrupted)
    assert cli.main(['watch']) == 0


def test_a_log_past_its_limit_starts_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """Once the file is over LOG_MAX it is emptied, and the line that found it so is the first of the new one."""
    monkeypatch.setattr(watch, 'LOG_MAX', 200)
    for number in range(40):
        watch.load_map(f'{watch.MAP}.{number}')
        assert os.path.getsize(watch.LOG) <= 200 + 300
    lines = logged()
    assert 0 < len(lines) < 40 and '.39' in lines[-1]


def test_a_log_at_its_limit_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    """A log that is no larger than LOG_MAX keeps what it has."""
    watch.load_map(watch.MAP)
    monkeypatch.setattr(watch, 'LOG_MAX', os.path.getsize(watch.LOG))
    watch.load_map(watch.MAP)
    assert len(logged()) == 2


_silent_map_cases = {
    'a_section_in_another_case': {
        'raw': b'[Cores]\nSNES = DV1/SNES.rt4\n',
        'says': 'map: no [cores] section in {MAP} (found: [Cores])',
    },
    'no_section_header': {'raw': b'A = DV1/a.rt4\n', 'says': 'map: cannot read {MAP}: '},
    'an_empty_file': {'raw': b'', 'says': 'map: no [cores] section in {MAP} (found: none)'},
    'a_section_with_nothing_in_it': {'raw': b'[cores]\n# nothing yet\n', 'says': 'map: no usable entries in {MAP}'},
    'only_bad_entries': {'raw': b'[cores]\nA = /etc/passwd\n', 'says': 'map: no usable entries in {MAP}'},
    'many_sections': {
        'raw': b''.join(b'[s%d]\n' % number for number in range(30)),
        'says': 'map: no [cores] section in {MAP} (found: [s0], [s1], [s2], [s3], [s4], [s5], [s6], [s7], ...)',
    },
}


@pytest.mark.parametrize('case', _silent_map_cases.values(), ids=_silent_map_cases.keys())
def test_a_map_that_gives_nothing_says_why(case: dict[str, object]) -> None:
    """The log is the only feedback a user editing the map gets, so an empty result is never silent."""
    assert not watch.load_map(write_map(case['raw']))  # type: ignore[arg-type]
    expected = str(case['says']).replace('{MAP}', watch.MAP)
    assert logged()[-1].startswith(expected)


def test_a_huge_core_file_is_read_as_its_first_256_characters(rt4k: FakeRT4K) -> None:
    """The file is never read whole: its first 256 characters, stripped, are the core's name."""
    accepts(rt4k, 'DV1/long.rt4')
    write_map(f'[cores]\n{"A" * 256} = DV1/long.rt4\n'.encode('ascii'))
    set_core('A' * 5_000_000)
    assert watch.run(once=True) == 0
    assert loads(rt4k) == ['prof load DV1/long.rt4']
    assert logged() == [f'{"A" * 256} -> DV1/long.rt4: ok']


def test_the_help_says_where_the_watcher_reports() -> None:
    """The command prints nothing and its exit code says nothing, so its help names the log."""
    assert 'prints nothing' in cli.WATCH_HELP
    assert '/tmp/party-line/watch.log' in cli.WATCH_HELP
