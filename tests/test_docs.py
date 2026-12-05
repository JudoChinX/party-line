"""Tests that keep the documents true: their examples, lists, names and links are the package's own."""

from __future__ import annotations

import json
import os
import re
import shlex
from pathlib import Path
from typing import Any
from typing import Callable
from typing import Optional

import pytest

from party_line import api
from party_line import cli
from party_line import port
from tests.fake_rt4k import FakeRT4K
from tests.test_cli import subcommands

ROOT = Path(__file__).resolve().parent.parent
MENU = '/profile/DV1/MENU.rt4'
Setup = Callable[[FakeRT4K, pytest.MonkeyPatch], None]

# A line `$ rt4k --json <args>` and, on the next line, the one line of JSON it printed.
_EXAMPLE = re.compile(r'^\$ rt4k --json (?P<args>.+)\n(?P<json>\{.*\})$', re.MULTILINE)
_EXIT_ROW = re.compile(r'^\| `(?P<code>[a-z_]+)` \| (?P<exit>\d+) \|', re.MULTILINE)
# What is not a subcommand with a result: the watcher prints nothing, whatever the flags.
_NO_RESULT = frozenset(['watch'])


def _plain(_rt4k: FakeRT4K, _patch: pytest.MonkeyPatch) -> None:
    """A unit as it is."""


def _fault(name: str) -> Setup:
    """A setup that turns one of the fake's faults on."""

    def setup(rt4k: FakeRT4K, _patch: pytest.MonkeyPatch) -> None:
        setattr(rt4k.faults, name, True)

    return setup


def _file(rt4k: FakeRT4K, _patch: pytest.MonkeyPatch) -> None:
    """A unit with a small profile on its card."""
    rt4k.files[MENU] = b'profile bytes'


def _held(_rt4k: FakeRT4K, patch: pytest.MonkeyPatch) -> None:
    """Another tool holds the port, and the command does not wait for it."""
    patch.setattr(api, 'LOCK_WAIT_S', 0.0)
    os.mkdir(port.LOCK)


def _old(rt4k: FakeRT4K, _patch: pytest.MonkeyPatch) -> None:
    """A unit whose firmware is older than the package reads."""
    rt4k.firmware = '1.74.0'


def _quiet_listing(rt4k: FakeRT4K, _patch: pytest.MonkeyPatch) -> None:
    """The recorded listing of the screenshots folder, without the speed-change lines the recording kept."""
    rt4k.replies['ls /screenshots'] = [line for line in rt4k.replies['ls /screenshots'] if 'baud' not in line]


def _reply(wire: str, lines: list[str]) -> Setup:
    """A setup that changes what the unit answers to one line."""

    def setup(rt4k: FakeRT4K, _patch: pytest.MonkeyPatch) -> None:
        rt4k.replies[wire] = lines

    return setup


def _unplugged(_rt4k: FakeRT4K, _patch: pytest.MonkeyPatch) -> None:
    """No unit: the node the package looks for is not there."""
    os.remove(os.path.join(port.DEV, 'rt4k-serial'))


def _unsticky(rt4k: FakeRT4K, _patch: pytest.MonkeyPatch) -> None:
    """A unit that says it took a write and keeps the old value."""
    rt4k.faults.poke_sticks = False


# What each example needs of the fake, by its arguments and the error code its JSON shows (None for a success).
SETUPS: dict[tuple[str, Optional[str]], Setup] = {
    ('ver', None): _plain,
    ('profile', None): _plain,
    ('input', None): _plain,
    ('output', None): _plain,
    ('status', None): _plain,
    ('struct', None): _plain,
    ('osd', None): _plain,
    ('ls /screenshots', None): _quiet_listing,
    ('stat /profile/DV1/MENU.rt4', None): _plain,
    ('get /profile/DV1/MENU.rt4', None): _file,
    ('set list', None): _plain,
    ('set get advanced.crt_effects.bezel.zoom', None): _plain,
    ('set advanced.crt_effects.bezel.zoom -5', None): _plain,
    ('shot output', None): _plain,
    ('load DV1/MENU.rt4', None): _reply('prof load DV1/MENU.rt4', ['[COM] prof load ok']),
    ('remote menu', None): _reply('remote menu', ['[COM] Serial Remote: menu']),
    ('wake', None): _reply('pwr on', ['[COM] Bad Command: pwr on']),
    ('output', 'busy'): _held,
    ('stat /a/../b', 'invalid_argument'): _plain,
    ('ver', 'io'): _fault('eio'),
    ('ver', 'no_reply'): _fault('silent'),
    ('ver', 'not_found'): _unplugged,
    ('ver', 'protocol'): _fault('babble'),
    ('input', 'refused'): _reply('input', ['[COM] Bad Command: input']),
    ('ver', 'unsupported'): _old,
    ('set advanced.crt_effects.bezel.zoom -5', 'verify_failed'): _unsticky,
}


def shape(value: Any) -> Any:
    """What a JSON value is made of: the keys of its objects, and the type of every leaf.

    A list is the set of the shapes of its items, so that its length does not matter.
    """
    found: Any = type(value).__name__
    if isinstance(value, dict):
        found = {key: shape(item) for key, item in value.items()}
    elif isinstance(value, list):
        found = sorted({json.dumps(shape(item), sort_keys=True) for item in value})
    return found


def examples() -> list[tuple[str, Optional[str], str]]:
    """Every example in docs/api.md: its arguments, the error code it shows (None for a success) and its JSON."""
    text = (ROOT / 'docs' / 'api.md').read_text(encoding='utf-8')
    return [
        (found['args'], (json.loads(found['json'])['error'] or {}).get('code'), found['json'])
        for found in _EXAMPLE.finditer(text)
    ]


def replay(
    args: str, code: Optional[str], rt4k: FakeRT4K, patch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> tuple[int, str]:
    """Run an example against the fake, set up as the example needs; its exit status and what it printed."""
    assert (args, code) in SETUPS, f'no setup for the example `rt4k --json {args}` ({code})'
    SETUPS[(args, code)](rt4k, patch)
    status = cli.main(['--json', *shlex.split(args)])
    return status, capsys.readouterr().out.rstrip('\n')


def _ids(found: list[tuple[str, Optional[str], str]]) -> list[str]:
    """A readable name for each example."""
    return [f'{args}-{code}' if code else args for args, code, _ in found]


_found = examples()
_shape_cases = {
    'the_same_shape': ({'a': 1, 'b': [1, 2]}, {'a': 5, 'b': [3]}, True),
    'a_new_key': ({'a': 1}, {'a': 1, 'b': 2}, False),
    'a_missing_key': ({'a': 1, 'b': 2}, {'a': 1}, False),
    'a_changed_type': ({'a': 1}, {'a': '1'}, False),
    'null_is_not_a_string': ({'a': None}, {'a': 'x'}, False),
    'a_list_of_another_type': ({'a': ['x']}, {'a': [1]}, False),
    'an_empty_list_has_no_shape_to_match': ({'a': []}, {'a': [1]}, False),
}


@pytest.mark.parametrize('case', _shape_cases.values(), ids=list(_shape_cases))
def test_the_shape_check_sees_a_key_or_a_type_that_differs(case: tuple[Any, Any, bool]) -> None:
    """The replay below is only worth running if it fails when a key, or the type of a value, is not the same."""
    first, second, same = case
    assert (shape(first) == shape(second)) is same


@pytest.mark.parametrize('case', _found, ids=_ids(_found))
def test_every_example_in_the_api_document_is_what_the_command_prints(
    rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], case: tuple[str, Any, str]
) -> None:
    """Replayed against the fake, each example has the same keys, value types, `ok`, `command` and error code."""
    args, code, text = case
    status, printed = replay(args, code, rt4k, monkeypatch, capsys)
    shown, real = json.loads(text), json.loads(printed)
    assert '\n' not in printed
    assert shape(real) == shape(shown)
    assert [real[key] for key in ('schema', 'ok', 'command')] == [shown[key] for key in ('schema', 'ok', 'command')]
    assert real['schema'] == api.SCHEMA
    assert (real['error'] or {}).get('code') == code
    assert status == (0 if code is None else cli.EXIT_CODES[code])


def test_there_are_examples() -> None:
    """A document with no example would pass every check above."""
    assert len(_found) >= len(SETUPS)


def test_every_error_code_has_an_example() -> None:
    """Each code the API can give, and no other, is shown in the document."""
    codes = {value for name, value in vars(api).items() if name.isupper() and isinstance(value, str)}
    assert codes == set(cli.EXIT_CODES)
    assert {code for _, code, _ in _found if code} == codes


def test_every_subcommand_with_a_result_has_a_successful_example() -> None:
    """Each subcommand but the watcher, which prints nothing, is shown at least once with `ok` true."""
    shown = {json.loads(text)['command'].split()[0] for _, code, text in _found if code is None}
    assert shown == subcommands() - _NO_RESULT
    assert 'rt4k watch --once' in (ROOT / 'docs' / 'api.md').read_text(encoding='utf-8')


def test_the_exit_codes_in_the_api_document_are_the_command_lines() -> None:
    """The table of codes and statuses is the one `cli` uses."""
    text = (ROOT / 'docs' / 'api.md').read_text(encoding='utf-8')
    assert {found['code']: int(found['exit']) for found in _EXIT_ROW.finditer(text)} == cli.EXIT_CODES


_FENCED = re.compile(r'```.*?```', re.DOTALL)
_HEADING = re.compile(r'^#{1,6} (.+)$', re.MULTILINE)
_LINK = re.compile(r'\]\(([^)\s]+)\)')
_PYTEST_LINE = re.compile(r'^\.venv\d*/bin/pytest\b.*\btests/\S+')


def documents() -> list[Path]:
    """Every Markdown document in the tree."""
    return sorted([*ROOT.glob('*.md'), *(ROOT / 'docs').glob('*.md')])


def slug(title: str) -> str:
    """The anchor GitHub gives a heading."""
    return ''.join(char for char in title.lower() if char.isalnum() or char in ' -_').replace(' ', '-')


def broken_links(path: Path) -> list[str]:
    """What is wrong with the relative links of one document: a file that is not there, or a heading that is not."""
    text = _FENCED.sub('', path.read_text(encoding='utf-8'))
    problems = []
    for target in _LINK.findall(text):
        name, _, anchor = target.partition('#')
        where = (path.parent / name).resolve() if name else path
        if re.match(r'[a-z]+:', target):
            continue
        if not where.exists():
            problems.append(f'{path.name}: {target} is not there')
        elif anchor and where.suffix == '.md':
            titles = {slug(title) for title in _HEADING.findall(_FENCED.sub('', where.read_text(encoding='utf-8')))}
            if anchor not in titles:
                problems.append(f'{path.name}: {target} has no such heading')
    return problems


def coverage_gated(text: str) -> list[str]:
    """The command lines in code blocks that run pytest on named test files and do not turn the coverage gate off."""
    lines = [line for block in _FENCED.findall(text) for line in block.splitlines()]
    return [line for line in lines if _PYTEST_LINE.match(line) and '--no-cov' not in line]


_link_cases = {
    'a_file_and_a_heading': ({'a.md': '[x](b.md#the-b)', 'b.md': '## The b\n'}, 0),
    'a_heading_in_the_same_file': ({'a.md': '[x](#top)\n# Top\n'}, 0),
    'a_file_that_is_not_there': ({'a.md': '[x](nope.md)'}, 1),
    'a_heading_that_is_not_there': ({'a.md': '[x](b.md#other)', 'b.md': '## The b\n'}, 1),
    'a_web_address_is_not_followed': ({'a.md': '[x](https://example.com/y)'}, 0),
    'a_link_in_a_code_block_is_not_read': ({'a.md': '```\n[x](nope.md)\n```\n'}, 0),
    'a_heading_in_a_code_block_is_not_one': ({'a.md': '[x](#c)\n```\n# c\n```\n'}, 1),
}


@pytest.mark.parametrize('case', _link_cases.values(), ids=list(_link_cases))
def test_the_link_check_finds_a_link_that_does_not_resolve(tmp_path: Path, case: tuple[dict[str, str], int]) -> None:
    """The check below is only worth running if it fails on a missing file or heading and passes the rest."""
    files, problems = case
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding='utf-8')
    assert len(broken_links(tmp_path / 'a.md')) == problems


def test_every_relative_link_resolves() -> None:
    """Every relative link in every document goes to a file, and a heading, that is there."""
    assert documents()
    assert [problem for path in documents() for problem in broken_links(path)] == []
