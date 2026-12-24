"""Tests for what a line from the unit says."""

from __future__ import annotations

from typing import Optional

import pytest

from party_line import rtl1
from party_line import wording

# The unit's NAK and its timeout line arrive with no line break between them, as measured on firmware 1.99.26.
_NAKED = wording.clean(rtl1.encode_frame(0x5B16, rtl1.TYPE_NAK, 0, b'\x06') + b'[COM] put timeout')

_upload_cases = {
    'a_plain_line': ('put done', 'put done'),
    'a_line_behind_the_bytes_of_a_nak': (_NAKED, 'put timeout'),
    'a_line_behind_bytes_and_the_other_prefix': ('\xa5Z[MCU] put fail: seq', 'put fail: seq'),
    'a_refused_command': ('Bad Command: put x', None),
    'a_usage_line': ('put: bad sha', None),
    'nothing': ('', None),
}


@pytest.mark.parametrize('case', _upload_cases.values(), ids=list(_upload_cases))
def test_the_upload_line_is_found_whatever_stands_before_it(case: tuple[str, Optional[str]]) -> None:
    """Only a `put ...` line, alone or after a prefix, is the unit's word on an upload."""
    text, said = case
    assert wording.upload_line(text) == said


_upload_end_cases = {
    'a_failure_behind_a_nak': (_NAKED, 'put timeout'),
    'an_error': ('put err: rename failed', 'put err: rename failed'),
    'an_abort': ('put aborted', 'put aborted'),
    'a_usage_line': ('put: bad sha', 'put: bad sha'),
    'done': ('put done', None),
    'a_damaged_done': ('put d\x00ne', None),
    'a_longer_word': ('put timeouts', None),
}


@pytest.mark.parametrize('case', _upload_end_cases.values(), ids=list(_upload_end_cases))
def test_only_a_known_ending_of_an_upload_is_one(case: tuple[str, Optional[str]]) -> None:
    """A damaged line is none of them, so it says nothing about the file."""
    text, said = case
    assert wording.upload_end(text) == said


_put_refusal_cases = {
    'a_colon': {'text': 'put: bad sha', 'refused': True},
    'an_error': {'text': 'put err: rename failed', 'refused': True},
    'a_failure': {'text': 'put fail: seq', 'refused': True},
    'a_bad_command': {'text': 'Bad Command: put x', 'refused': True},
    'a_damaged_ready_line': {'text': 'put rea\x00y nonce=0x5B16', 'refused': False},
    'noise': {'text': 'error', 'refused': False},
}


@pytest.mark.parametrize('case', _put_refusal_cases.values(), ids=list(_put_refusal_cases))
def test_only_a_known_refusal_of_a_put_line_is_one(case: dict) -> None:
    """Anything else may stand for an open upload."""
    assert wording.refuses_put(case['text']) is case['refused']


_write_refusals = {
    'the_words_error': ('mv err=64 EXIST', True),
    'a_bad_command': ('Bad Command: mv /a|/b', True),
    'another_words_error': ('rm err=2 NOSUCH', False),
    'no_name': ('mv err=64', False),
    'more_after_the_name': ('mv err=64 EXIST mv ok', False),
    'bytes_before_it': ('x mv err=64 EXIST', False),
    'the_ok_line': ('mv ok', False),
}


@pytest.mark.parametrize('case', _write_refusals.values(), ids=list(_write_refusals))
def test_only_the_units_known_lines_refuse_a_write(case: tuple[str, bool]) -> None:
    """Anything else leaves it unknown whether the write was done."""
    text, refused = case
    assert wording.refuses_write(text, 'mv') is refused


_save_refusals = {
    'its_own_refusal': ('prof save fail', True),
    'a_bad_command': ('Bad Command: prof save a.rt4', True),
    'an_error_never_seen': ('prof save err=5 IO', False),
    'more_after_it': ('prof save fail ok', False),
    'another_commands_failure': ('put fail: seq', False),
    'the_ok_line': ('prof save ok', False),
}


@pytest.mark.parametrize('case', _save_refusals.values(), ids=list(_save_refusals))
def test_only_the_units_known_lines_refuse_a_save(case: tuple[str, bool]) -> None:
    """`prof save` has one refusal of its own, not the form of the file words."""
    text, refused = case
    assert wording.refuses_write(text, 'prof save') is refused
