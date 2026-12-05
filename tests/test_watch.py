"""Tests for the watcher: its map, its loop and its log."""

from __future__ import annotations

from pathlib import Path

import pytest

from party_line import watch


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
    except FileNotFoundError:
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
    """A bad path and a skipped line each leave a `map:` line."""
    watch.load_map(write_map(b'[cores]\nB = /etc/passwd\nwords\n'))
    assert len(logged()) == 2 and all(line.startswith('map: ') for line in logged())


def test_a_log_that_cannot_be_written_is_carried_on_without(paths: Path) -> None:
    """A file where the log's folder should be does not stop the map loading."""
    (paths / 'party-line').write_text('in the way', encoding='ascii')
    assert not watch.load_map(str(paths / 'nope.ini'))
