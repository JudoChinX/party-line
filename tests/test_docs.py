"""Tests that keep the documents true: their examples, lists, names and links are the package's own."""

from __future__ import annotations

import ast
import json
import os
import re
import shlex
from pathlib import Path
from typing import Any
from typing import Callable
from typing import Optional

import pytest

import party_line
from party_line import api
from party_line import cli
from party_line import commands
from party_line import port
from party_line import rtl1
from party_line import writes
from tests import fake_rt4k
from tests.fake_rt4k import FakeRT4K
from tests.test_cli import subcommands
from tests.test_guarantees import ALLOWED_IMPORTS
from tests.test_guarantees import string_constants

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


def _block(rt4k: FakeRT4K, _patch: pytest.MonkeyPatch) -> None:
    """A unit on the firmware `sget` was measured on, holding a short invented block."""
    rt4k.firmware = '1.99.26'
    rt4k.block = bytearray(b'settings block')


def _measured(rt4k: FakeRT4K, _patch: pytest.MonkeyPatch) -> None:
    """A unit on the firmware `vmeas` and `osd2` were measured on; it answers as recorded there."""
    rt4k.firmware = '1.99.26'


def _dv1_on(rt4k: FakeRT4K, _patch: pytest.MonkeyPatch) -> None:
    """A unit on the firmware Auto Load DV1 was measured on, with the setting On."""
    rt4k.firmware = '1.99.26'
    rt4k.block[0x1EAC] = 1


def _menu_open(rt4k: FakeRT4K, _patch: pytest.MonkeyPatch) -> None:
    """A unit on the firmware `mode` was measured on, with a menu page on its screen."""
    rt4k.firmware = '1.99.26'
    rt4k.osd = getattr(fake_rt4k, '_osd_capture')('osd-menu-open')


def _held(_rt4k: FakeRT4K, patch: pytest.MonkeyPatch) -> None:
    """Another tool holds the port, and the command does not wait for it."""
    patch.setattr(api, 'LOCK_WAIT_S', 0.0)
    os.mkdir(port.LOCK)


def _old(rt4k: FakeRT4K, _patch: pytest.MonkeyPatch) -> None:
    """A unit whose firmware is older than the package reads."""
    rt4k.firmware = '1.98.0'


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


def _new_file(rt4k: FakeRT4K, patch: pytest.MonkeyPatch) -> None:
    """A folder on the card for a file to go into, and fixed bytes for the file named on the command line."""
    rt4k.files['/profile/DV1/'] = b''
    patch.setattr(writes, 'read_file', lambda _source: b'profile bytes')


def _old_file(rt4k: FakeRT4K, patch: pytest.MonkeyPatch) -> None:
    """The same, with a file there already."""
    _new_file(rt4k, patch)
    rt4k.files['/profile/DV1/SNES.rt4'] = b'the old bytes'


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
    ('counters', None): _plain,
    ('osd', None): _plain,
    ('osd --cursor', None): _menu_open,
    ('osd2', None): _measured,
    ('ls /screenshots', None): _quiet_listing,
    ('stat /profile/DV1/MENU.rt4', None): _plain,
    ('get /profile/DV1/MENU.rt4', None): _file,
    ('sget', None): _block,
    ('dv1', None): _dv1_on,
    ('vmeas', None): _measured,
    ('mode', None): _menu_open,
    ('set list', None): _plain,
    ('set get advanced.crt_effects.bezel.zoom', None): _plain,
    ('set get --all', None): _plain,
    ('set advanced.crt_effects.bezel.zoom -5', None): _plain,
    ('shot output', None): _plain,
    ('load DV1/MENU.rt4', None): _reply('prof load DV1/MENU.rt4', ['[COM] prof load ok']),
    ('remote menu', None): _reply('remote menu', ['[COM] Serial Remote: menu']),
    ('wake', None): _reply('pwr on', ['[COM] Bad Command: pwr on']),
    ('put SNES.rt4 /profile/DV1/SNES.rt4', None): _new_file,
    ('put SNES.rt4 /profile/DV1/SNES.rt4 --replace --apply', None): _old_file,
    ('mv /profile/DV1/SNES.rt4 /profile/DV1/OLD.rt4', None): _old_file,
    ('rm /profile/DV1/SNES.rt4 --apply', None): _old_file,
    ('mkdir /profile/DV1/mine --apply', None): _new_file,
    ('save DV1/SNES.rt4 --replace --apply', None): _old_file,
    ('fwup check', None): _plain,
    ('fwup go 1.99.27 --apply', None): _plain,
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
_PYTEST_LINE = re.compile(r'^(?:\.venv\d*/bin/)?pytest\b.*\btests/\S+')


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


def _section(text: str, heading: str) -> str:
    """The part of a document under a `## heading`, up to the next one."""
    found = re.search(rf'^## {re.escape(heading)}\n(.*?)(?=^## |\Z)', text, re.MULTILINE | re.DOTALL)
    assert found, f'no section {heading!r}'
    return found.group(1)


def _audit() -> str:
    """The text of docs/technical-audit.md."""
    return (ROOT / 'docs' / 'technical-audit.md').read_text(encoding='utf-8')


def _modules() -> list[Path]:
    """The package's modules."""
    return sorted(Path(party_line.__file__).parent.glob('*.py'))


_section_cases = {
    'the_body_of_a_section': ('## A\nbody\n## B\nmore\n', 'A', 'body\n'),
    'the_last_section': ('## A\nbody\n## B\nmore\n', 'B', 'more\n'),
    'a_sub_heading_does_not_end_it': ('## A\nx\n### Deep\ny\n## B\n', 'A', 'x\n### Deep\ny\n'),
}


@pytest.mark.parametrize('case', _section_cases.values(), ids=list(_section_cases))
def test_a_section_is_found_whole(case: tuple[str, str, str]) -> None:
    """The checks below read their lists from a section, so the section must be cut where it begins and ends."""
    text, heading, body = case
    assert _section(text, heading) == body


def test_the_audits_words_are_the_words_the_package_can_send() -> None:
    """The first column of the table of what can be sent is `commands.wire_words()`, the session's own word included."""
    listed = set(re.findall(r'^\| `([a-z0-9]+)` \|', _section(_audit(), 'Everything it can send'), re.MULTILINE))
    own = {word for word in commands.SESSION_WORDS if any(text.startswith(word) for text in _session_strings())}
    assert own == commands.SESSION_WORDS
    assert listed == commands.wire_words() == {row.wire.split()[0] for row in commands.COMMANDS} | own


def _session_strings() -> set[str]:
    """The string constants of the session module, which sends the words the table of commands does not hold."""
    return string_constants((Path(party_line.__file__).parent / 'session.py').read_text(encoding='utf-8'))


def test_the_audits_frame_types_are_the_only_ones_written() -> None:
    """The types in the audit's table are those every `encode_frame` call in the package names, and those only."""
    written = set()
    for module in _modules():
        for node in ast.walk(ast.parse(module.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Call) and getattr(node.func, 'attr', '') == 'encode_frame' and len(node.args) > 1:
                kind = node.args[1]
                assert isinstance(kind, ast.Attribute), f'{module.name} writes a frame of a type that is not a name'
                written.add(getattr(rtl1, kind.attr))
    listed = {
        int(number) for number in re.findall(r'^\| (\d+) \| ', _section(_audit(), 'Everything it can send'), re.M)
    }
    assert written == {rtl1.TYPE_DATA, rtl1.TYPE_ACK, rtl1.TYPE_ABORT} == listed


def test_the_audits_imports_are_the_imports_of_the_package() -> None:
    """The list under Dependencies is what the guarantee test allows and what the modules use, no more and no fewer."""
    block = re.search(r'```\n(.*?)\n```', _section(_audit(), 'Dependencies'), re.DOTALL)
    assert block
    used = set()
    for module in _modules():
        for node in ast.walk(ast.parse(module.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                used |= {alias.name.split('.')[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                used.add((node.module or '').split('.')[0])
    assert set(block.group(1).split()) == ALLOWED_IMPORTS - {'party_line'} == used - {'party_line'}


def test_every_test_the_audit_names_exists() -> None:
    """A name in backticks that starts `test_` is a function in the tests folder."""
    defined = set()
    for path in (ROOT / 'tests').glob('*.py'):
        defined |= set(re.findall(r'^(?:async )?def (test_\w+)\(', path.read_text(encoding='utf-8'), re.MULTILINE))
    named = set(re.findall(r'`(test_\w+)`', _audit()))
    assert len(named) >= 50
    assert named <= defined, sorted(named - defined)


def test_each_guarantee_names_a_test() -> None:
    """The five guarantees are all there, and each says which tests enforce it."""
    parts = re.split(r'^\*\*(\d)\. ', _section(_audit(), 'The five guarantees'), flags=re.MULTILINE)
    guarantees = dict(zip(parts[1::2], parts[2::2]))
    assert sorted(guarantees) == ['1', '2', '3', '4', '5']
    assert all(re.search(r'`test_\w+`', body) for body in guarantees.values())


_cov_cases = {
    'a_named_test_file_without_the_flag': ('```sh\n.venv/bin/pytest tests/test_x.py\n```', 1),
    'a_named_test_file_with_it': ('```sh\n.venv/bin/pytest --no-cov tests/test_x.py\n```', 0),
    'a_bare_pytest_command': ('```sh\npytest tests/test_x.py\n```', 1),
    'the_whole_suite': ('```sh\n.venv39/bin/pytest\n```', 0),
    'a_line_outside_a_code_block': ('.venv/bin/pytest tests/test_x.py', 0),
}


@pytest.mark.parametrize('case', _cov_cases.values(), ids=list(_cov_cases))
def test_the_coverage_check_sees_a_missing_flag(case: tuple[str, int]) -> None:
    """The check below is only worth running if it fails on a named test file run with the coverage gate on."""
    text, wrong = case
    assert len(coverage_gated(text)) == wrong


def test_a_documented_pytest_command_on_named_files_turns_the_coverage_gate_off() -> None:
    """Running a few test files covers little of the package, so the 95 % gate would fail the command."""
    texts = [path.read_text(encoding='utf-8') for path in documents()]
    named = [
        line
        for text in texts
        for block in _FENCED.findall(text)
        for line in block.splitlines()
        if _PYTEST_LINE.match(line)
    ]
    assert named
    assert [line for text in texts for line in coverage_gated(text)] == []


def names_in_a_table(section: str) -> list[str]:
    """The first column of a markdown table whose first cells are each one name in backticks."""
    return re.findall(r'^\| `([a-z0-9]+)` \|', section, re.MULTILINE)


_table_cases = {
    'a_name_in_each_row': ('| Command | What |\n|---|---|\n| `ver` | x |\n| `get` | y |\n', ['ver', 'get']),
    'the_header_is_not_a_name': ('| Command | What |\n|---|---|\n', []),
    'a_name_with_a_digit': ('| `dv1` | x |\n', ['dv1']),
    'a_usage_is_not_a_name': ('| `get PATH` | x |\n', []),
    'a_second_column_is_not_the_first': ('| x | `ver` |\n', []),
}


@pytest.mark.parametrize('case', _table_cases.values(), ids=list(_table_cases))
def test_the_table_reader_takes_only_the_first_column_names(case: tuple[str, list[str]]) -> None:
    """The check below compares what this reads with the parser, so it must read the names and nothing else."""
    text, names = case
    assert names_in_a_table(text) == names


def test_the_user_guides_commands_are_the_command_lines() -> None:
    """Each row of the user guide's table of commands is a subcommand the parser takes, and each subcommand has a row."""
    text = (ROOT / 'docs' / 'user-guide.md').read_text(encoding='utf-8')
    names = names_in_a_table(_section(text, 'Commands'))
    assert len(names) == len(set(names))
    assert set(names) == subcommands()


def test_nothing_is_marked_experimental() -> None:
    """No help text, document or table row marks a command experimental."""
    helps = [command.help for command in commands.COMMANDS if not command.internal] + [
        cli.DV1_HELP,
        cli.FWUP_HELP,
        cli.MKDIR_HELP,
        cli.MODE_HELP,
        cli.MV_HELP,
        cli.PUT_HELP,
        cli.RM_HELP,
        cli.SAVE_HELP,
        cli.SET_HELP,
        cli.SHOT_HELP,
        cli.STATUS_HELP,
        cli.VMEAS_HELP,
        cli.WATCH_HELP,
    ]
    assert not [text for text in helps if 'experimental' in text.lower()]
    parser = ' '.join(cli.build_parser().format_help().split())
    assert 'experimental' not in parser.lower()
    assert [path.name for path in documents() if 'experimental' in path.read_text(encoding='utf-8').lower()] == []
