"""Tests for the commands that change the card, against the fake RT4K."""

from __future__ import annotations

import hashlib
import io
import os
import re
import time
from pathlib import Path
from typing import Any

import pytest

from party_line import api
from party_line import cli
from party_line import commands
from party_line import port
from party_line import rtl1
from party_line import session
from party_line import writes
from tests.fake_rt4k import FakeRT4K

ROOT = Path(__file__).resolve().parent.parent
CARD = '/scratch/a.bin'
# Read when this module is imported, before a test points the constant at its own folder.
_KEPT = writes.KEPT


@pytest.fixture(name='card')
def _card(rt4k: FakeRT4K) -> FakeRT4K:
    """A unit with one folder, /scratch, on its card."""
    rt4k.files['/scratch/'] = b''
    return rt4k


def _put(
    tmp_path: Path, content: bytes = b'new', path: str = CARD, replace: bool = False, apply: bool = True
) -> api.Result:
    """Put a file of the given bytes on the card."""
    source = tmp_path / 'source'
    source.write_bytes(content)
    return writes.run_put(str(source), path, replace, apply)


def _words(rt4k: FakeRT4K) -> list[str]:
    """The first word of every line the unit was sent."""
    return [line.split()[0] for line in rt4k.lines]


def _copies(tmp_path: Path) -> list[Path]:
    """The files kept from the card, oldest folder first."""
    return sorted(path for path in (tmp_path / 'replaced').rglob('*') if path.is_file())


def _code(result: api.Result) -> str:
    """The error code of a result that failed."""
    assert not result.ok and result.error is not None
    return result.error['code']


def _message(result: api.Result) -> str:
    """The error message of a result that failed."""
    assert result.error is not None
    return result.error['message']


def test_put_writes_a_new_file(card: FakeRT4K, tmp_path: Path) -> None:
    """Nothing was there, so nothing is read from the card or kept."""
    result = _put(tmp_path)
    assert result.ok
    assert result.data == {
        'applied': True,
        'path': CARD,
        'size': 3,
        'sha256': hashlib.sha256(b'new').hexdigest(),
        'replaced': False,
        'kept': None,
    }
    assert result.raw == ['put done']
    assert card.files[CARD] == b'new'
    assert 'get' not in _words(card)
    assert not _copies(tmp_path)


def test_put_replaces_a_file_and_keeps_the_old_one(card: FakeRT4K, tmp_path: Path) -> None:
    """The old bytes are under the run's time and then the card path."""
    card.files[CARD] = b'old bytes'
    result = _put(tmp_path, replace=True)
    assert result.ok
    assert result.data['replaced'] is True
    kept = result.data['kept']
    assert re.fullmatch(re.escape(writes.KEPT) + r'/\d{8}T\d{6}Z' + re.escape(CARD), kept)
    assert Path(kept).read_bytes() == b'old bytes'
    assert card.files[CARD] == b'new'


@pytest.mark.parametrize('there', [False, True], ids=['not_there', 'there'])
def test_a_dry_put_reads_and_stops(card: FakeRT4K, tmp_path: Path, there: bool) -> None:
    """It says what would be done, and sends nothing but the probe, the speed changes and `stat`."""
    if there:
        card.files[CARD] = b'old'
    before = dict(card.files)
    result = _put(tmp_path, replace=True, apply=False)
    assert result.ok
    assert (result.data['applied'], result.data['replaced'], result.data['kept']) == (False, there, None)
    assert result.raw == []
    assert set(_words(card)) <= {'ver', 'baud', 'stat'}
    assert not card.frames
    assert card.files == before
    assert not (tmp_path / 'replaced').exists()


@pytest.mark.parametrize('apply', [False, True], ids=['dry', 'applied'])
def test_an_existing_file_needs_replace(card: FakeRT4K, tmp_path: Path, apply: bool) -> None:
    """Without --replace a file that is there is not touched."""
    card.files[CARD] = b'old'
    result = _put(tmp_path, apply=apply)
    assert _code(result) == api.REFUSED
    assert CARD in _message(result)
    assert card.files[CARD] == b'old'
    assert not {'get', 'put'} & set(_words(card))
    assert (result.data['applied'], result.data['kept']) == (False, None)


@pytest.mark.parametrize('replace', [False, True], ids=['plain', 'replace'])
def test_a_folder_is_never_replaced(card: FakeRT4K, tmp_path: Path, replace: bool) -> None:
    """Not with --replace either."""
    result = _put(tmp_path, path='/scratch', replace=replace)
    assert _code(result) == api.REFUSED
    assert 'folder' in _message(result)
    assert 'put' not in _words(card)


@pytest.mark.parametrize('apply', [False, True], ids=['dry', 'applied'])
@pytest.mark.parametrize('a_file', [False, True], ids=['missing', 'a_file'])
def test_a_put_into_a_missing_folder_writes_nothing(card: FakeRT4K, tmp_path: Path, apply: bool, a_file: bool) -> None:
    """The unit would take the whole upload before it found out, so it is asked first."""
    if a_file:
        card.files['/gone'] = b'not a folder'
    before = dict(card.files)
    result = _put(tmp_path, path='/gone/a.bin', apply=apply)
    assert _code(result) == api.REFUSED
    assert '/gone' in _message(result)
    assert 'put' not in _words(card)
    assert card.files == before


_one_stat_cases = {
    'a_file_that_is_there': {'path': CARD, 'there': True},
    'a_file_in_the_root': {'path': '/a.bin', 'there': False},
}


@pytest.mark.parametrize('case', _one_stat_cases.values(), ids=list(_one_stat_cases))
def test_the_folder_is_asked_for_only_when_needed(card: FakeRT4K, tmp_path: Path, case: dict[str, Any]) -> None:
    """A file that is there has its folder, and the root is always there.

    A path that is there is asked for once, one that is not there twice.
    """
    if case['there']:
        card.files[case['path']] = b'old'
    assert _put(tmp_path, path=case['path'], replace=True).ok
    asked = 1 if case['there'] else 2
    assert [line for line in card.lines if line.startswith('stat')] == [f'stat {case["path"]}'] * asked


_odd_stat_cases = {'another_error': 'stat err=9 BUSY', 'a_reply_without_a_type': 'stat sz=3'}


@pytest.mark.parametrize('said', _odd_stat_cases.values(), ids=list(_odd_stat_cases))
def test_a_stat_that_is_neither_there_nor_missing_is_refused(card: FakeRT4K, tmp_path: Path, said: str) -> None:
    """Nothing more is sent."""
    card.replies[f'stat {CARD}'] = [f'[COM] {said}']
    result = _put(tmp_path, replace=True)
    assert _code(result) == api.REFUSED
    assert result.raw == [said]
    assert said in _message(result)
    assert 'put' not in _words(card)


_HERE = f'stat t=F sz=3 nm={CARD}'
_GONE = 'stat err=2 NOSUCH'
_mixed_stat_cases = {
    'there_then_gone': [_HERE, _GONE],
    'gone_then_there': [_GONE, _HERE],
    'there_then_a_get_error': [_HERE, 'get err: cannot open /zzz'],
    'a_get_error_alone': ['get err: cannot open /zzz'],
    'another_path': ['stat t=F sz=3 nm=/scratch/b.bin'],
    'no_path': ['stat t=F sz=3'],
    'another_word': [f'ls t=F sz=3 nm={CARD}'],
}


@pytest.mark.parametrize('said', _mixed_stat_cases.values(), ids=list(_mixed_stat_cases))
def test_a_stat_reply_is_judged_whole(card: FakeRT4K, tmp_path: Path, said: list[str]) -> None:
    """One line, about the path asked, or nothing is written: a reply of two lines never reads as "not there"."""
    card.files[CARD] = b'old'
    card.replies[f'stat {CARD}'] = [f'[COM] {line}' for line in said]
    before = dict(card.files)
    result = _put(tmp_path)
    assert _code(result) == api.REFUSED
    assert result.raw == said
    assert 'put' not in _words(card)
    assert card.files == before


def _in_turn(rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch, asked: str, *said: str) -> None:
    """Answer a line with each of these replies of one line, one each time, and after them as before."""
    before = getattr(rt4k, '_reply')
    queue = [f'[COM] {line}\n'.encode('latin-1') for line in said]
    monkeypatch.setattr(rt4k, '_reply', lambda line: queue.pop(0) if line == asked and queue else before(line))


_late_nosuch_cases = {
    'without_replace': {'replace': False, 'apply': True},
    'replaced': {'replace': True, 'apply': True},
}


@pytest.mark.parametrize('case', _late_nosuch_cases.values(), ids=list(_late_nosuch_cases))
def test_one_nosuch_is_not_believed(
    card: FakeRT4K, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: dict[str, bool]
) -> None:
    """An earlier `stat`'s late NOSUCH can arrive alone, so the path is asked again and the second reply counts."""
    card.files['/a.bin'] = b'old'
    there = 'stat t=F sz=3 mt=1577836800 at=0x20 nm=/a.bin'
    _in_turn(card, monkeypatch, 'stat /a.bin', _GONE, there)
    result = _put(tmp_path, path='/a.bin', **case)
    assert [line for line in card.lines if line.startswith('stat')] == ['stat /a.bin'] * 2
    assert result.data['replaced'] is case['replace']
    if case['replace']:
        assert result.ok
        assert Path(result.data['kept']).read_bytes() == b'old'
        assert card.files['/a.bin'] == b'new'
    else:
        assert _code(result) == api.REFUSED
        assert card.files['/a.bin'] == b'old'
        assert 'put' not in _words(card)


def test_a_damaged_second_reply_is_refused(card: FakeRT4K, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """After a NOSUCH, only a second NOSUCH or a usable line for the path is taken."""
    damaged = 'stat t=F sz=3 nm=/a.bi'
    _in_turn(card, monkeypatch, 'stat /a.bin', _GONE, damaged)
    result = _put(tmp_path, path='/a.bin')
    assert _code(result) == api.REFUSED
    assert result.raw == [damaged]
    assert 'put' not in _words(card)


def test_stat_may_give_the_path_in_another_case(card: FakeRT4K, tmp_path: Path) -> None:
    """The unit's card does not tell case apart."""
    card.files[CARD] = b'old'
    card.replies[f'stat {CARD}'] = ['[COM] stat t=F sz=3 nm=/Scratch/A.BIN']
    assert _put(tmp_path, replace=True).ok


def test_a_field_inside_the_path_is_not_a_field_of_the_reply(card: FakeRT4K, tmp_path: Path) -> None:
    """A name may hold `t=D`."""
    path = '/scratch/a t=D'
    card.files[path] = b'old'
    assert _put(tmp_path, path=path, replace=True).ok


_size_cases = {
    'no_size': {'sz': '', 'claim': None},
    'a_garbled_size': {'sz': 'sz=1x', 'claim': None},
    'one_too_big': {'sz': 'sz=4', 'claim': None},
    'a_total_one_too_big': {'sz': 'sz=3', 'claim': 4},
    'a_total_one_too_small': {'sz': 'sz=3', 'claim': 2},
}


@pytest.mark.parametrize('case', _size_cases.values(), ids=list(_size_cases))
def test_a_size_that_does_not_agree_writes_nothing(card: FakeRT4K, tmp_path: Path, case: dict[str, Any]) -> None:
    """The copy would be of something else: `stat`, the download's size and the bytes must be one number."""
    card.files[CARD] = b'old'
    card.replies[f'stat {CARD}'] = [f'[COM] stat t=F {case["sz"]} nm={CARD}']
    card.faults.claim_total = case['claim']
    result = _put(tmp_path, replace=True)
    assert _code(result) == api.PROTOCOL
    assert rtl1.TYPE_DATA not in [frame.kind for frame in card.frames]
    assert not _copies(tmp_path)
    assert card.files[CARD] == b'old'


@pytest.mark.parametrize('apply', [False, True], ids=['dry', 'applied'])
def test_a_file_on_the_card_over_the_limit_is_not_fetched(card: FakeRT4K, tmp_path: Path, apply: bool) -> None:
    """It cannot be kept, so it cannot be replaced, and the dry run says so too."""
    card.replies[f'stat {CARD}'] = [f'[COM] stat t=F sz={session.MAX_FILE + 1} nm={CARD}']
    result = _put(tmp_path, replace=True, apply=apply)
    assert _code(result) == api.REFUSED
    assert not {'get', 'put'} & set(_words(card))


def test_a_file_over_the_limit_is_refused_before_it_is_read(
    rt4k: FakeRT4K, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its size is enough to say so."""
    source = tmp_path / 'big'
    with open(source, 'wb') as handle:
        handle.truncate(session.MAX_FILE + 1)

    def never(*_args: object) -> None:
        pytest.fail('the file must not be opened')

    monkeypatch.setattr(writes, 'open', never, raising=False)
    result = writes.run_put(str(source), CARD, False, True)
    assert _code(result) == api.INVALID_ARGUMENT
    assert rt4k.written == b''


def test_a_file_that_grows_while_it_is_read_is_refused(
    rt4k: FakeRT4K, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bytes read are counted, not only the size the file had."""
    source = tmp_path / 'source'
    source.write_bytes(b'abc')
    monkeypatch.setattr(session, 'MAX_FILE', 10)
    # No file grows on cue, so the open is patched to give more than the size said.
    monkeypatch.setattr(writes, 'open', lambda *_args: io.BytesIO(b'x' * 20), raising=False)
    result = writes.run_put(str(source), CARD, False, True)
    assert _code(result) == api.INVALID_ARGUMENT
    assert rt4k.written == b''


def test_an_empty_file_is_put_replaced_and_kept(card: FakeRT4K, tmp_path: Path) -> None:
    """No data frame but the empty one, and a copy that is empty, not missing."""
    assert _put(tmp_path, b'').ok
    assert card.files[CARD] == b''
    result = _put(tmp_path, b'', replace=True)
    assert result.ok
    assert Path(result.data['kept']).read_bytes() == b''
    assert [frame.payload for frame in card.frames if frame.kind == rtl1.TYPE_DATA] == [b'', b'']


def test_two_runs_in_one_second_keep_two_copies(
    card: FakeRT4K, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second folder of one time has a number after it."""
    moment = time.gmtime(0)
    monkeypatch.setattr(time, 'gmtime', lambda: moment)
    card.files[CARD] = b'first'
    assert _put(tmp_path, b'second', replace=True).ok
    assert _put(tmp_path, b'third', replace=True).ok
    assert [(path.parent.parent.name, path.read_bytes()) for path in _copies(tmp_path)] == [
        ('19700101T000000Z', b'first'),
        ('19700101T000000Z-2', b'second'),
    ]


def test_a_hundredth_run_in_one_second_stops_the_write(
    card: FakeRT4K, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """There is no 100th folder name."""
    moment = time.gmtime(0)
    monkeypatch.setattr(time, 'gmtime', lambda: moment)
    for name in ['19700101T000000Z', *(f'19700101T000000Z-{number}' for number in range(2, 100))]:
        (tmp_path / 'replaced' / name).mkdir(parents=True)
    card.files[CARD] = b'old'
    result = _put(tmp_path, replace=True)
    assert _code(result) == api.IO
    assert card.files[CARD] == b'old'


def test_a_copy_that_cannot_be_written_stops_the_write(
    card: FakeRT4K, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The card is as it was."""
    (tmp_path / 'file').write_bytes(b'')
    monkeypatch.setattr(writes, 'KEPT', str(tmp_path / 'file' / 'replaced'))
    card.files[CARD] = b'old'
    result = _put(tmp_path, replace=True)
    assert _code(result) == api.IO
    assert (result.data['applied'], result.data['kept']) == (False, None)
    assert card.files[CARD] == b'old'
    assert 'put' not in _words(card)


_unknown_end_cases = {
    'a_new_file': {'there': False, 'check': f'rt4k stat {CARD}'},
    'a_replaced_file': {'there': True, 'check': f'the sha256 that rt4k --json get {CARD} gives'},
}


@pytest.mark.parametrize('case', _unknown_end_cases.values(), ids=list(_unknown_end_cases))
def test_a_put_whose_end_is_not_known_says_so(card: FakeRT4K, tmp_path: Path, case: dict[str, Any]) -> None:
    """`applied` is null, the copy is named if there is one, and so is the command that settles it.

    `stat` cannot tell a file from the one it replaced when both have one size, so then the content is named.
    """
    if case['there']:
        card.files[CARD] = b'old'
    card.faults.writes.no_done = True
    result = _put(tmp_path, replace=True)
    assert _code(result) == api.NO_REPLY
    assert result.data['applied'] is None
    kept = result.data['kept']
    copy = ''
    if case['there']:
        assert Path(kept).read_bytes() == b'old'
        copy = f'; the old file is kept in {kept}'
    assert _message(result).endswith(f'; whether it was done is not known: {case["check"]} says{copy}')


def test_a_path_with_a_space_is_quoted_in_the_check_named(card: FakeRT4K, tmp_path: Path) -> None:
    """So that it can be pasted."""
    card.faults.writes.no_done = True
    result = _put(tmp_path, path="/scratch/a b's")
    assert _message(result).endswith("rt4k stat '/scratch/a b'\\''s' says")


def test_the_copy_is_flushed_with_its_folders_before_the_write(
    card: FakeRT4K, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The folders above the copy are new, and a power cut must not lose them with the old file overwritten."""
    seen: list[tuple[int, bool]] = []
    monkeypatch.setattr(os, 'sync', lambda: seen.append((len(_copies(tmp_path)), 'put' in _words(card))))
    card.files[CARD] = b'old'
    assert _put(tmp_path, replace=True).ok
    assert seen == [(1, False)]


def test_a_put_the_unit_refuses_was_not_applied(card: FakeRT4K, tmp_path: Path) -> None:
    """A refusal is the unit's own word that nothing was stored."""
    card.files[CARD] = b'old'
    card.faults.writes.nak_at = 1
    result = _put(tmp_path, replace=True)
    assert _code(result) == api.REFUSED
    assert result.data['applied'] is False
    assert result.raw == ['put fail: seq']
    assert 'not known' not in _message(result)
    assert _message(result).endswith(f'; the old file is kept in {result.data["kept"]}')


_RENAME_FAILED = 'put err: rename failed (upload kept at 0:/.rtl1up.tmp)'
_upload_error_cases = {
    'a_rename_that_fails_in_a_replace': {'there': True, 'said': _RENAME_FAILED, 'applied': None},
    'a_rename_that_fails_for_a_new_file': {'there': False, 'said': _RENAME_FAILED, 'applied': False},
    'a_digest_that_fails_in_a_replace': {'there': True, 'said': 'put fail: size/sha mismatch', 'applied': False},
}


@pytest.mark.parametrize('case', _upload_error_cases.values(), ids=list(_upload_error_cases))
def test_an_error_after_the_upload_of_a_replace_leaves_it_unknown(
    card: FakeRT4K, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: dict[str, Any]
) -> None:
    """The unit may delete the old file before a rename that fails (inferred), so `put err` there is not "not done"."""
    if case['there']:
        card.files[CARD] = b'old'

    def store(_sent: object) -> str:
        if case['said'] == _RENAME_FAILED:
            card.files.pop(CARD, None)
        return case['said']

    monkeypatch.setattr(card, '_store', store)
    result = _put(tmp_path, replace=True)
    assert _code(result) == api.REFUSED
    assert result.data['applied'] is case['applied']
    assert result.raw == [case['said']]
    message = f'the unit ended the upload: {case["said"]}'
    if case['applied'] is None:
        message += f'; whether it was done is not known: the sha256 that rt4k --json get {CARD} gives says'
    if case['there']:
        kept = result.data['kept']
        assert Path(kept).read_bytes() == b'old'
        message += f'; the old file is kept in {kept}'
    assert _message(result) == message


_fault_cases: dict[str, tuple[str, object]] = {
    'silent_after_ready': ('silent_after_ready', True),
    'a_timeout': ('timeout_after', 1),
    'a_nak': ('nak_at', 1),
    'no_done': ('no_done', True),
    'a_damaged_done': ('done_says', 'put d\x00ne'),
    'unplugged': ('unplug', True),
}


@pytest.mark.parametrize('case', _fault_cases.values(), ids=list(_fault_cases))
def test_a_write_is_never_sent_twice(card: FakeRT4K, tmp_path: Path, case: tuple[str, object]) -> None:
    """Whatever goes wrong with it, one `put` line."""
    setattr(card.faults.writes, *case)
    assert not _put(tmp_path, bytes(5000)).ok
    assert _words(card).count('put') == 1


def _folder(tmp_path: Path) -> str:
    """A folder where a file is wanted."""
    return str(tmp_path)


def _fifo(tmp_path: Path) -> str:
    """A FIFO, which opening would wait on."""
    os.mkfifo(tmp_path / 'fifo')
    return str(tmp_path / 'fifo')


def _missing(tmp_path: Path) -> str:
    """A file that is not there."""
    return str(tmp_path / 'gone')


def _sparse(tmp_path: Path) -> str:
    """A file one byte over the limit."""
    with open(tmp_path / 'big', 'wb') as handle:
        handle.truncate(session.MAX_FILE + 1)
    return str(tmp_path / 'big')


def _fine(tmp_path: Path) -> str:
    """A file that can be put."""
    (tmp_path / 'fine').write_bytes(b'abc')
    return str(tmp_path / 'fine')


_unreadable_cases = {
    'a_folder': (_folder, CARD),
    'a_fifo': (_fifo, CARD),
    'a_missing_file': (_missing, CARD),
    'a_file_too_large': (_sparse, CARD),
    'a_bad_path': (_fine, '/a/../b'),
}


@pytest.mark.parametrize('case', _unreadable_cases.values(), ids=list(_unreadable_cases))
def test_what_put_reads_is_checked_before_the_port(rt4k: FakeRT4K, tmp_path: Path, case: tuple[Any, str]) -> None:
    """A FILE or PATH that cannot be used is `invalid_argument`, and nothing is sent."""
    source, path = case
    result = writes.run_put(source(tmp_path), path, False, True)
    assert _code(result) == api.INVALID_ARGUMENT
    assert rt4k.written == b''


def test_a_line_over_255_characters_is_refused_before_the_port(rt4k: FakeRT4K, tmp_path: Path) -> None:
    """A `put` line of 255 characters goes out; one of 256, which the unit would drop, never does."""
    path = '/' + 'a' * 183
    assert _put(tmp_path, path=path).ok
    assert [len(line) for line in rt4k.lines if line.startswith('put ')] == [255]
    before = rt4k.written
    result = _put(tmp_path, path=path + 'a')
    assert _code(result) == api.INVALID_ARGUMENT
    assert '255' in _message(result)
    assert rt4k.written == before


def test_an_open_session_refuses_a_bad_line_before_anything_is_sent(rt4k: FakeRT4K) -> None:
    """A caller of `put` gets the same check, with nothing left unknown."""
    result = api.with_session('put', 0.0, lambda link: writes.put(link, b'abc', '/' + 'a' * 199, False, True))
    assert _code(result) == api.INVALID_ARGUMENT
    assert 'not known' not in _message(result)
    assert not {'stat', 'put'} & set(_words(rt4k))


def test_the_copy_and_the_upload_share_one_stay(card: FakeRT4K, tmp_path: Path) -> None:
    """One change to the transfer speed for both."""
    card.files[CARD] = b'old'
    assert _put(tmp_path, replace=True).ok
    assert card.lines.count('baud 1000000') == 1
    words = _words(card)
    switch = card.lines.index('baud 1000000')
    assert switch < words.index('get') < words.index('put') < card.lines.index('baud 2000000', switch)


def test_control_characters_in_a_refusal_are_cleaned(
    card: FakeRT4K, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """What the unit said cannot drive the terminal."""
    source = tmp_path / 'source'
    source.write_bytes(b'new')
    card.replies[f'stat {CARD}'] = ['[COM] stat err=9 \x1b[2J']
    assert cli.main(['put', str(source), CARD]) == 1
    error = capsys.readouterr().err
    assert 'stat err=9 ?[2J' in error and '\x1b' not in error
    assert port.lock_holder() is None


def test_the_kept_copies_go_where_the_installer_leaves_them() -> None:
    """`writes.KEPT` and install.sh name one folder."""
    text = (ROOT / 'install.sh').read_text(encoding='utf-8')
    fat = re.search(r'FAT="\$\{PARTY_LINE_FAT:-([^}]+)\}"', text)
    dest = re.search(r'DEST="\$FAT/([^"]+)"', text)
    kept = re.search(r'\[ -d "\$DEST/([^"]+)" \]', text)
    assert fat and dest and kept
    assert _KEPT == f'{fat.group(1)}/{dest.group(1)}/{kept.group(1)}'


def test_the_gate_sends_a_row_that_carries_no_file(card: FakeRT4K) -> None:
    """A write of one line goes through `send`; `stat` stands in for one, as no such row is there yet."""
    card.files[CARD] = b'abc'
    result = api.with_session(
        'put', 0.0, lambda link: api.Result('put', True, raw=getattr(writes, '_send')(link, True, 'stat', CARD))
    )
    assert result.raw == [f'stat t=F sz=3 mt=1577836800 at=0x20 nm={CARD}']


def test_card_put_is_the_row_put_sends() -> None:
    """The row is internal: only the gate sends it."""
    row = commands.BY_NAME['card-put']
    assert (row.internal, row.kind) == (True, commands.KIND_UPLOAD)
