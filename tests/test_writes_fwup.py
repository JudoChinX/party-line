"""Tests for `fwup`, the commands about the firmware staged on the unit's card, against the fake RT4K."""

from __future__ import annotations

from typing import Any

import pytest

from party_line import api
from party_line import cli
from party_line import writes
from tests.fake_rt4k import FakeRT4K


def _code(result: api.Result) -> str:
    """The error code of a result that failed."""
    assert not result.ok and result.error is not None
    return result.error['code']


def _message(result: api.Result) -> str:
    """The error message of a result that failed."""
    assert result.error is not None
    return result.error['message']


def test_fwup_check_gives_both_versions_and_no_token(rt4k: FakeRT4K) -> None:
    """The token is in the unit's line, which is kept as it came, and nowhere in the data."""
    result = writes.run_fwup_check()
    assert result.ok and result.command == 'fwup check'
    assert result.data == {'running': '1.99.21', 'staged': '1.99.27'}
    assert result.raw[0].startswith('fwup ok version=1.99.27 token=')
    assert rt4k.lines == ['ver', 'fwup check']


_nothing_staged_cases = {
    'the_recorded_line': 'fwup fail: no valid /rt4kup.bin',
    'a_bad_command': 'Bad Command: fwup check',
}


@pytest.mark.parametrize('said', _nothing_staged_cases.values(), ids=list(_nothing_staged_cases))
def test_fwup_check_with_nothing_staged_is_refused(rt4k: FakeRT4K, said: str) -> None:
    """With the unit's words, and no staged version."""
    rt4k.replies['fwup check'] = [f'[COM] {said}']
    result = writes.run_fwup_check()
    assert _code(result) == api.REFUSED
    assert _message(result) == f'the unit refused fwup check: {said}'
    assert result.raw == [said]
    assert result.data == {'running': '1.99.21', 'staged': None}


_damaged_cases = {
    'a_damaged_ok': 'fwup o version=1.99.27 token=1a2b3c4d',
    'a_damaged_token_word': 'fwup o version=1.99.27 tokn=1a2b3c4d',
}


@pytest.mark.parametrize('said', _damaged_cases.values(), ids=list(_damaged_cases))
def test_a_damaged_fwup_line_is_refused_without_its_token(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str], said: str
) -> None:
    """A `fwup ok` line that lost bytes is not quoted, as it holds the token; it is in `raw`."""
    rt4k.replies['fwup check'] = [f'[COM] {said}']
    result = writes.run_fwup_check()
    assert _code(result) == api.REFUSED
    assert _message(result) == "the unit's answer to fwup check is not one rt4k knows"
    assert result.raw == [said]
    assert cli.main(['fwup', 'check']) == 1
    printed = capsys.readouterr()
    assert '1a2b3c4d' not in printed.out + printed.err


_unusable_cases: dict[str, Any] = {
    'no_version': 'fwup ok token=1a2b3c4d',
    'no_token': 'fwup ok version=1.99.27',
    'a_version_that_is_not_one': 'fwup ok version=1.99.x token=1a2b3c4d',
    'a_token_of_17_digits': 'fwup ok version=1.99.27 token=0123456789abcdef0',
    'a_token_that_is_not_hex': 'fwup ok version=1.99.27 token=x',
}


@pytest.mark.parametrize('said', _unusable_cases.values(), ids=list(_unusable_cases))
def test_a_fwup_line_that_cannot_be_used_is_a_protocol_error(rt4k: FakeRT4K, said: str) -> None:
    """The line is kept in raw, and the message does not repeat what may hold a token."""
    rt4k.replies['fwup check'] = [f'[COM] {said}']
    result = writes.run_fwup_check()
    assert _code(result) == api.PROTOCOL
    assert result.raw == [said]
    assert 'token=' not in _message(result)
    assert result.data == {'running': '1.99.21', 'staged': None}


def test_a_silent_fwup_check_is_no_reply(rt4k: FakeRT4K) -> None:
    """Silence is waited for under the longest a reply may take, so that it is not a `protocol` failure."""
    rt4k.replies['fwup check'] = []
    result = writes.run_fwup_check()
    assert _code(result) == api.NO_REPLY
    assert _message(result) == 'no reply to fwup check'


def test_fwup_check_reports_a_version_below_the_floor(rt4k: FakeRT4K) -> None:
    """It only reads, so a version that would not be flashed is told all the same."""
    rt4k.faults.writes.staged = '1.98.0'
    result = writes.run_fwup_check()
    assert result.ok
    assert result.data['staged'] == '1.98.0'
