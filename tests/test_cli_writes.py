"""Tests for the command line of the commands that change the unit's card."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from party_line import cli
from party_line import port
from party_line import rtl1
from party_line import session
from party_line import writes
from tests.fake_rt4k import FakeRT4K

_put_texts = {
    'a_new_file': {'there': False, 'flags': [], 'said': ['/s/a.bin would be written, 3 bytes']},
    'a_file_to_replace': {
        'there': True,
        'flags': ['--replace'],
        'said': ['/s/a.bin would be written, 3 bytes, replacing the file there'],
    },
}


@pytest.mark.parametrize('case', _put_texts.values(), ids=list(_put_texts))
def test_put_says_what_it_did_and_what_it_would_do(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str], tmp_path: Path, case: dict[str, Any]
) -> None:
    """A dry run says what would be written and that nothing was; with --apply it says what was and where the old is."""
    source = tmp_path / 'new'
    source.write_bytes(b'new')
    rt4k.files['/s/'] = b''
    if case['there']:
        rt4k.files['/s/a.bin'] = b'old'
    args = ['put', str(source), '/s/a.bin', *case['flags']]
    assert cli.main(args) == 0
    assert capsys.readouterr().out.splitlines() == [*case['said'], 'Nothing was changed. Add --apply to do it.']
    assert cli.main([*args, '--apply']) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == '/s/a.bin written, 3 bytes'
    kept = [str(path) for path in (tmp_path / 'replaced').glob('*/s/a.bin')]
    assert lines[1:] == [f'the old file is kept in {path}' for path in kept]
    assert len(kept) == case['there']


def test_ctrl_c_in_a_replace_leaves_everything_in_order(
    rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Exit 130, the old file kept whole, the lock free and the unit ready for the next command."""
    source = tmp_path / 'new'
    source.write_bytes(bytes(10000))
    rt4k.files['/a.bin'] = b'old' * 100
    write = getattr(session.Session, '_write')

    def interrupted(link: session.Session, data: bytes) -> None:
        if data[6:7] == bytes([rtl1.TYPE_DATA]):
            raise KeyboardInterrupt
        write(link, data)

    # The fake cannot press Ctrl-C, so the first data frame's write raises it.
    monkeypatch.setattr(session.Session, '_write', interrupted)
    assert cli.main(['put', str(source), '/a.bin', '--replace', '--apply']) == 130
    assert [path.read_bytes() for path in (tmp_path / 'replaced').glob('*/a.bin')] == [b'old' * 100]
    assert port.lock_holder() is None
    assert rt4k.files['/a.bin'] == b'old' * 100
    assert [frame.kind for frame in rt4k.frames][-1] == rtl1.TYPE_ABORT


_write_texts = {
    'mv': {
        'args': ['mv', '/s/a.bin', '/s/b.bin'],
        'dry': '/s/a.bin would be moved to /s/b.bin',
        'done': '/s/a.bin moved to /s/b.bin',
        'keeps': None,
    },
    'mv_onto_a_file': {
        'args': ['mv', '/s/a.bin', '/s/c.bin', '--replace'],
        'dry': '/s/a.bin would be moved to /s/c.bin, replacing the file there',
        'done': '/s/a.bin moved to /s/c.bin',
        'keeps': 's/c.bin',
    },
    'rm': {
        'args': ['rm', '/s/a.bin'],
        'dry': '/s/a.bin would be removed',
        'done': '/s/a.bin removed',
        'keeps': 's/a.bin',
    },
    'mkdir': {
        'args': ['mkdir', '/s/{braces}'],
        'dry': '/s/{braces} would be made',
        'done': '/s/{braces} made',
        'keeps': None,
    },
    'save': {
        'args': ['save', 'new.rt4'],
        'dry': 'the live settings would be saved as /profile/new.rt4',
        'done': 'the live settings are saved as /profile/new.rt4',
        'keeps': None,
    },
    'save_over_a_profile': {
        'args': ['save', 'old.rt4', '--replace'],
        'dry': 'the live settings would be saved as /profile/old.rt4, replacing the file there',
        'done': 'the live settings are saved as /profile/old.rt4',
        'keeps': 'profile/old.rt4',
    },
}


@pytest.mark.parametrize('case', _write_texts.values(), ids=list(_write_texts))
def test_a_card_command_says_what_it_did_and_what_it_would_do(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str], tmp_path: Path, case: dict[str, Any]
) -> None:
    """A dry run says what would be done and that nothing was; with --apply it says what was and where the old is."""
    rt4k.files.update({
        '/s/': b'',
        '/s/a.bin': b'new',
        '/s/c.bin': b'old',
        '/profile/': b'',
        '/profile/old.rt4': b'old',
    })
    assert cli.main(case['args']) == 0
    assert capsys.readouterr().out.splitlines() == [case['dry'], 'Nothing was changed. Add --apply to do it.']
    assert cli.main([*case['args'], '--apply']) == 0
    kept = [str(path) for path in (tmp_path / 'replaced').glob(f'*/{case["keeps"]}')]
    said = [f'the old file is kept in {path}' for path in kept]
    assert capsys.readouterr().out.splitlines() == [case['done'], *said]
    assert len(kept) == (case['keeps'] is not None)


@pytest.mark.parametrize('command', ['mv', 'rm', 'mkdir', 'save'])
def test_the_help_of_a_card_command_says_what_it_does_without_apply(
    capsys: pytest.CaptureFixture[str], command: str
) -> None:
    """Each says so, and `rm` that a file is copied first and a folder that is not empty is refused."""
    assert cli.main([command, '--help']) == 0
    said = ' '.join(capsys.readouterr().out.split())
    assert 'Without --apply it only says what would be done.' in said
    if command == 'rm':
        assert 'a file is copied to the MiSTer first' in said
        assert 'refuses a folder that is not empty' in said
    if command == 'save':
        assert 'copied to the MiSTer first' in said


def test_fwup_check_says_both_versions(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """One line, which says so when the staged version is the one the unit runs."""
    assert cli.main(['fwup', 'check']) == 0
    assert capsys.readouterr().out == 'running 1.99.21, staged 1.99.27\n'
    rt4k.faults.writes.staged = '1.99.21'
    assert cli.main(['fwup', 'check']) == 0
    assert capsys.readouterr().out == 'running 1.99.21, staged 1.99.21 (the same version)\n'


@pytest.mark.parametrize('words', [['fwup'], ['fwup', 'check', '--apply']], ids=['alone', 'check_with_apply'])
def test_fwup_needs_a_word_and_only_go_takes_apply(rt4k: FakeRT4K, words: list[str]) -> None:
    """A usage error, with nothing sent."""
    assert cli.main(words) == 2
    assert rt4k.written == b''


def test_fwup_go_tells_of_the_flash_on_stderr_in_the_text_form_only(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]
) -> None:
    """The text form warns before the line goes out; with --json stderr stays empty."""
    assert cli.main(['fwup', 'go', '1.99.27', '--apply']) == 0
    said = capsys.readouterr()
    assert said.out == 'the unit came back on 1.99.27\n'
    assert said.err == "rt4k: flashing 1.99.21 to 1.99.27: do not cut the unit's power\n"
    rt4k.faults.writes.staged = '1.99.28'
    assert cli.main(['--json', 'fwup', 'go', '1.99.28', '--apply']) == 0
    assert capsys.readouterr().err == ''


@pytest.mark.usefixtures('rt4k')
def test_ctrl_c_while_waiting_for_the_unit_frees_the_port(
    monkeypatch: pytest.MonkeyPatch, clock: SimpleNamespace
) -> None:
    """Exit 130, the lock free and no descriptor left open."""

    def interrupted(_seconds: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(writes, '_sleep', interrupted)
    before = len(os.listdir('/proc/self/fd'))
    assert cli.main(['fwup', 'go', '1.99.27', '--apply']) == 130
    clock.settle()
    assert port.lock_holder() is None
    assert len(os.listdir('/proc/self/fd')) == before


@pytest.mark.usefixtures('rt4k')
def test_ctrl_c_right_after_fwup_go_sends_nothing_more(monkeypatch: pytest.MonkeyPatch) -> None:
    """No speed change goes to a unit that may be flashing."""
    sent: list[bytes] = []
    read, write = getattr(session.Session, '_read'), getattr(session.Session, '_write')

    def noted(link: session.Session, data: bytes) -> None:
        sent.append(data)
        write(link, data)

    def interrupted(link: session.Session, timeout: float) -> bytes:
        if sent and sent[-1].startswith(b'fwup go'):
            raise KeyboardInterrupt
        return read(link, timeout)

    monkeypatch.setattr(session.Session, '_write', noted)
    monkeypatch.setattr(session.Session, '_read', interrupted)
    assert cli.main(['fwup', 'go', '1.99.27', '--apply']) == 130
    assert sent[-1].startswith(b'fwup go')
    assert port.lock_holder() is None
