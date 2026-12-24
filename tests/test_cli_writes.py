"""Tests for the command line of the commands that change the unit's card."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from party_line import cli
from party_line import port
from party_line import rtl1
from party_line import session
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
