"""Tests for `save`, the card command that writes the live settings as a profile, against the fake RT4K."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from party_line import api
from party_line import cli
from party_line import commands
from party_line import session
from party_line import writes
from tests.fake_rt4k import FakeRT4K
from tests.on_card import on_card

SAVED = '/profile/mine.rt4'
_SAVE_LINE = 'prof save mine.rt4'
# The size of the profile the unit wrote when it was measured, on firmware 1.99.26.
_PROFILE_BYTES = 23004


@pytest.fixture(name='profiles')
def _profiles(rt4k: FakeRT4K) -> FakeRT4K:
    """A unit with its profile folder on the card."""
    rt4k.files['/profile/'] = b''
    return rt4k


def _answered(rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch, asked: str, data: bytes) -> None:
    """Send these bytes, which may be none, for one line, and do nothing to the card."""
    before = getattr(rt4k, '_reply')
    monkeypatch.setattr(rt4k, '_reply', lambda line: data if line == asked else before(line))


def _changes(rt4k: FakeRT4K) -> list[str]:
    """The `prof save` lines the unit was sent."""
    return [line for line in rt4k.lines if line.startswith('prof save')]


def _clause(result: api.Result) -> str:
    """The whole clause of a message that names what settles an unknown write."""
    return _message(result).split('; whether it was done is not known: ')[1].split('; the old file is kept in ')[0]


def _code(result: api.Result) -> str:
    """The error code of a result that failed."""
    assert not result.ok and result.error is not None
    return result.error['code']


def _copies(tmp_path: Path) -> list[Path]:
    """The files kept from the card."""
    return [path for path in (tmp_path / 'replaced').rglob('*') if path.is_file()]


def _message(result: api.Result) -> str:
    """The error message of a result that failed."""
    assert result.error is not None
    return result.error['message']


def _words(rt4k: FakeRT4K) -> list[str]:
    """The first word of every line the unit was sent."""
    return [line.split()[0] for line in rt4k.lines]


def test_save_writes_a_new_profile(profiles: FakeRT4K, tmp_path: Path) -> None:
    """Nothing was there, so nothing is read from the card or kept."""
    result = on_card(writes.save, 'mine.rt4', False, True)
    assert result.ok
    assert result.data == {'applied': True, 'path': SAVED, 'replaced': False, 'kept': None}
    assert result.raw == ['prof save ok']
    assert len(profiles.files[SAVED]) == _PROFILE_BYTES
    assert _changes(profiles) == [_SAVE_LINE]
    assert 'get' not in _words(profiles) and not _copies(tmp_path)


def test_save_onto_a_profile_keeps_the_old_one(profiles: FakeRT4K) -> None:
    """The old bytes are on the MiSTer before the `prof save` line goes out."""
    profiles.files[SAVED] = b'old bytes'
    result = on_card(writes.save, 'mine.rt4', True, True)
    assert result.ok
    kept = result.data['kept']
    assert result.data == {'applied': True, 'path': SAVED, 'replaced': True, 'kept': kept}
    assert kept.endswith(SAVED)
    assert Path(kept).read_bytes() == b'old bytes'
    assert len(profiles.files[SAVED]) == _PROFILE_BYTES
    assert profiles.lines.index(_SAVE_LINE) > max(n for n, line in enumerate(profiles.lines) if line.startswith('get '))


@pytest.mark.parametrize('apply', [False, True], ids=['dry', 'applied'])
def test_save_onto_a_profile_needs_replace(profiles: FakeRT4K, apply: bool) -> None:
    """Without --replace a profile that is there is not touched."""
    profiles.files[SAVED] = b'old'
    result = on_card(writes.save, 'mine.rt4', False, apply)
    assert _code(result) == api.REFUSED
    assert _message(result) == f'{SAVED} is there: --replace replaces it'
    assert (result.data['applied'], result.data['kept']) == (False, None)
    assert not _changes(profiles) and 'get' not in _words(profiles)
    assert profiles.files[SAVED] == b'old'


def test_save_onto_a_file_over_the_limit_is_refused(profiles: FakeRT4K) -> None:
    """No copy of it could be kept, so it is not written over."""
    profiles.files[SAVED] = b'old'
    profiles.replies[f'stat {SAVED}'] = [f'[COM] stat t=F sz={session.MAX_FILE + 1} nm={SAVED}']
    result = on_card(writes.save, 'mine.rt4', True, True)
    assert _code(result) == api.REFUSED
    assert 'left as it is' in _message(result)
    assert not _changes(profiles) and 'get' not in _words(profiles)


def test_save_onto_a_folder_is_refused(profiles: FakeRT4K) -> None:
    """A folder is never replaced."""
    profiles.files[f'{SAVED}/'] = b''
    result = on_card(writes.save, 'mine.rt4', True, True)
    assert _code(result) == api.REFUSED
    assert 'folder' in _message(result)
    assert not _changes(profiles)


@pytest.mark.parametrize('there', [False, True], ids=['not_there', 'there'])
def test_a_dry_save_reads_and_stops(profiles: FakeRT4K, tmp_path: Path, there: bool) -> None:
    """It says what would be done, and keeps nothing."""
    if there:
        profiles.files[SAVED] = b'old'
    before = dict(profiles.files)
    result = on_card(writes.save, 'mine.rt4', True, False)
    assert result.ok
    assert result.data == {'applied': False, 'path': SAVED, 'replaced': there, 'kept': None}
    assert result.raw == []
    assert set(_words(profiles)) <= {'ver', 'baud', 'stat'}
    assert profiles.files == before and not _copies(tmp_path)


def test_a_save_into_a_folder_that_is_not_there_is_not_applied(profiles: FakeRT4K) -> None:
    """The folder is not asked for first: the unit refuses at once and makes nothing."""
    before = dict(profiles.files)
    result = on_card(writes.save, 'gone/a.rt4', True, True)
    assert _code(result) == api.REFUSED
    assert result.data['applied'] is False
    assert result.raw == ['prof save fail']
    assert _message(result) == 'the unit refused prof save: prof save fail (seen when the folder is not there)'
    assert [line for line in profiles.lines if line.startswith('stat')] == ['stat /profile/gone/a.rt4'] * 2
    assert profiles.files == before


def test_a_failed_save_over_a_profile_is_not_called_undone(profiles: FakeRT4K) -> None:
    """Its folder is there, so the unit failed for a reason not measured and may have damaged the old file."""
    profiles.files[SAVED] = b'old bytes'
    profiles.replies[_SAVE_LINE] = ['[COM] prof save fail']
    result = on_card(writes.save, 'mine.rt4', True, True)
    kept = result.data['kept']
    assert _code(result) == api.REFUSED
    assert result.data['applied'] is None
    assert result.raw == ['prof save fail']
    assert Path(kept).read_bytes() == b'old bytes'
    assert _message(result) == (
        'the unit answered prof save with an error: prof save fail; whether it was done is not known: compare the '
        f'sha256 that rt4k --json get {SAVED} gives with that of the kept copy: if they are the same, the old profile '
        'is still there, or the live settings were the same as it; if they differ, the file was written, and may be '
        'cut short after an error (a whole profile was 23004 bytes on firmware 1.99.26); the old file is kept in '
        f'{kept}'
    )


def test_a_bad_command_to_a_save_over_a_profile_was_not_applied(profiles: FakeRT4K) -> None:
    """A line the unit did not take changed nothing."""
    profiles.files[SAVED] = b'old'
    profiles.replies[_SAVE_LINE] = [f'[COM] Bad Command: {_SAVE_LINE}']
    result = on_card(writes.save, 'mine.rt4', True, True)
    assert _code(result) == api.REFUSED
    assert result.data['applied'] is False
    assert 'not known' not in _message(result)


@pytest.mark.parametrize('said', ['prof save o\x00', 'prof save err=5 IO', 'prof load ok'])
def test_a_save_answered_by_another_line_is_not_known(profiles: FakeRT4K, said: str) -> None:
    """Only the unit's own ok or refusal is believed."""
    profiles.replies[_SAVE_LINE] = [f'[COM] {said}']
    result = on_card(writes.save, 'mine.rt4', False, True)
    assert _code(result) == api.PROTOCOL
    assert result.data['applied'] is None
    assert _clause(result) == f'rt4k stat {SAVED} says'
    assert _changes(profiles) == [_SAVE_LINE]


@pytest.mark.parametrize('there', [False, True], ids=['new', 'replaced'])
def test_a_save_the_unit_does_not_answer_is_not_known(
    profiles: FakeRT4K, monkeypatch: pytest.MonkeyPatch, there: bool
) -> None:
    """`no_reply`, one line sent, and what settles it: `stat` for a new name, the content for a replaced one."""
    if there:
        profiles.files[SAVED] = b'old'
    _answered(profiles, monkeypatch, _SAVE_LINE, b'')
    result = on_card(writes.save, 'mine.rt4', True, True)
    assert _code(result) == api.NO_REPLY
    assert result.data['applied'] is None
    assert _message(result).startswith('no reply to prof save; ')
    if there:
        assert f'compare the sha256 that rt4k --json get {SAVED} gives' in _clause(result)
        assert 'if they differ, the file was written' in _clause(result)
        assert _message(result).endswith(f'; the old file is kept in {result.data["kept"]}')
    else:
        assert _clause(result) == f'rt4k stat {SAVED} says'
    assert _changes(profiles) == [_SAVE_LINE]


def test_save_waits_as_long_as_the_unit_takes(profiles: FakeRT4K, monkeypatch: pytest.MonkeyPatch) -> None:
    """The wait for the unit's line is that of the other writes of one line."""
    seen: list[tuple[str, float]] = []
    send = session.Session.send

    def noted(
        link: session.Session,
        command: commands.Command,
        value: Any = None,
        first: float = session.REPLY_FIRST_S,
        **fields: object,
    ) -> session.Reply:
        seen.append((command.name, first))
        return send(link, command, value, first, **fields)

    monkeypatch.setattr(session.Session, 'send', noted)
    assert on_card(writes.save, 'mine.rt4', False, True).ok
    assert dict(seen)['prof-save'] == writes.WRITE_FIRST_S == 5.0
    assert profiles.files[SAVED]


def test_a_bad_name_is_refused_before_the_port(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """What may be loaded may still not be saved under."""
    assert cli.main(['save', 'a|b.rt4', '--replace', '--apply']) == cli.EXIT_CODES[api.INVALID_ARGUMENT]
    assert capsys.readouterr().err.startswith(f'rt4k: {api.INVALID_ARGUMENT}: ')
    assert rt4k.written == b''
