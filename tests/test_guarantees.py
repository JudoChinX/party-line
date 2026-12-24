"""The audit guarantees in docs/technical-audit.md, as tests."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

import party_line
from party_line import api
from party_line import cli
from party_line import commands
from party_line import port
from party_line import rtl1
from party_line import session
from party_line import watch
from party_line import writes
from tests.fake_rt4k import FakeRT4K
from tests.on_card import on_card
from tests.test_cli import subcommands

WIRE_WORDS = {
    'ver',
    'prof',
    'input',
    'output',
    'osd',
    'osd2',
    'ls',
    'stat',
    'get',
    'sget',
    'remote',
    'pwr',
    'baud',
    'struct',
    'peek',
    'poke',
    'apply',
    'snap',
    'rm',
    'vmeas',
    'status',
    'put',
    'mv',
    'mkdir',
    'fwup',
}


def test_wire_words_are_the_audited_set() -> None:
    """Guarantee 2: the first words are exactly what docs/technical-audit.md lists."""
    assert commands.wire_words() == WIRE_WORDS


ALLOWED_IMPORTS = frozenset(
    'argparse base64 binascii configparser dataclasses hashlib json os re select stat string struct sys termios time typing zlib'.split()
    + ['__future__', 'party_line']
)
BANNED_CALLS = frozenset(['eval', 'exec', 'compile', '__import__'])
BANNED_OS = re.compile(r'system|popen|environb?|getenvb?|putenv|unsetenv|exec\w*|spawn\w*|fork\w*|posix_spawnp?')
LAUNCHER = Path(party_line.__file__).resolve().parent.parent / 'mister' / 'rt4k.py'
MENU = '/profile/DV1/MENU.rt4'


def violations(source: str) -> list[str]:
    """What in this source breaks the audit's first guarantee: an import outside the list, a banned call or os use."""
    found = []
    tree = ast.parse(source)
    names = {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
        if alias.name == 'os'
    } | {'os'}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [f'import {alias.name}' for alias in node.names if alias.name.split('.')[0] not in ALLOWED_IMPORTS]
        elif isinstance(node, ast.ImportFrom):
            if node.level or (node.module or '').split('.')[0] not in ALLOWED_IMPORTS:
                found.append(f'from {"." * node.level}{node.module} import ...')
            if node.module == 'os':
                found += [
                    f'from os import {alias.name}'
                    for alias in node.names
                    if alias.name == '*' or BANNED_OS.fullmatch(alias.name)
                ]
        elif isinstance(node, ast.Name) and node.id in BANNED_CALLS:
            found.append(node.id)
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in names:
            found += [f'os.{node.attr}'] if BANNED_OS.fullmatch(node.attr) else []
    return found


_banned_sources = {
    'subprocess': 'import subprocess',
    'socket': 'import socket',
    'a_dotted_import': 'import urllib.request',
    'from_subprocess': 'from subprocess import run',
    'a_relative_import': 'from . import session',
    'eval': 'eval("1")',
    'exec': 'exec("x = 1")',
    'compile': 'compile("x", "f", "exec")',
    'dunder_import': '__import__("os")',
    'os_system': 'import os\nos.system("ls")',
    'os_popen': 'import os\nos.popen("ls")',
    'os_exec': 'import os\nos.execv("/bin/ls", [])',
    'os_spawn': 'import os\nos.spawnl(0, "/bin/ls")',
    'os_fork': 'import os\nos.fork()',
    'os_environ': 'import os\nx = os.environ',
    'os_getenv': 'import os\nx = os.getenv("HOME")',
    'from_os_environ': 'from os import environ',
    'os_putenv': 'import os\nos.putenv("A", "b")',
    'os_unsetenv': 'import os\nos.unsetenv("A")',
    'an_alias_of_os': 'import os as o\no.system("ls")',
    'an_alias_reading_the_environment': 'import os as o\nx = o.environ',
    'a_star_import_from_os': 'from os import *',
    'from_os_putenv': 'from os import putenv',
}
_clean_sources = {
    'listed_imports': 'import os\nimport re\nfrom typing import Any\nfrom party_line import port',
    're_compile': 'import re\nre.compile("x")',
    'os_files': 'import os\nos.replace("a", "b")\nos.getpid()',
    'an_alias_of_os_used_harmlessly': 'import os as o\no.replace("a", "b")',
    'a_name_that_is_not_os': 'import re as o\no.compile("x")',
}


@pytest.mark.parametrize('source', _banned_sources.values(), ids=list(_banned_sources))
def test_the_checker_finds_what_it_forbids(source: str) -> None:
    """The walk is only worth running if it fails on each thing the guarantee forbids."""
    assert violations(source)


@pytest.mark.parametrize('source', _clean_sources.values(), ids=list(_clean_sources))
def test_the_checker_passes_what_is_allowed(source: str) -> None:
    """Allowed imports and look-alikes (`re.compile`, `os.replace`) are not flagged."""
    assert not violations(source)


def test_no_module_imports_or_calls_what_the_audit_forbids() -> None:
    """Guarantee 1: every module of the package uses only the listed imports and none of the banned calls."""
    modules = [*sorted(Path(party_line.__file__).parent.glob('*.py')), LAUNCHER]
    assert {module.stem for module in modules} >= {'api', 'cli', 'commands', 'port', 'rtl1', 'session', 'rt4k'}
    assert {module.name: violations(module.read_text(encoding='utf-8')) for module in modules} == {
        module.name: [] for module in modules
    }


_driven = {
    'ver': [],
    'profile': [],
    'input': [],
    'output': [],
    'osd': [],
    'osd2': [],
    'ls': ['/'],
    'stat': [MENU],
    'get': [MENU],
    'sget': [],
    'dv1': [],
    'struct': [],
    'counters': [],
    'remote': ['menu'],
    'load': ['DV1/MENU.rt4'],
    'wake': [],
    'status': [],
    'shot': ['output'],
    'vmeas': [],
    'mode': [],
    'put': [str(LAUNCHER), '/x.bin', '--apply'],
    'mv': ['/x.bin', '/y.bin', '--apply'],
    'rm': ['/y.bin', '--apply'],
    'mkdir': ['/d', '--apply'],
    'save': ['saved.rt4', '--apply'],
    'fwup': ['check'],
    'set': ['get', 'bezel.style'],
    'watch': ['--once'],
}
_also_driven = [
    ['set', 'list'],
    ['set', 'bezel.style', 'pvm', 'bezel.zoom', '-5'],
    ['set', 'get', 'bezel.zoom'],
    ['set', 'get', '--all'],
    ['osd', '--cursor'],
    ['vmeas', '--source', '3'],
    ['fwup', 'go'],
]


_scanned_talk = {
    'only_the_probe': (['ver', 'baud 1000000', 'baud ok'], False),
    'a_command_after_the_probe': (['ver', 'prof', 'baud ok'], True),
    'the_probe_and_ver_again': (['ver', 'ver'], True),
    'nothing_at_all': ([], False),
}


@pytest.mark.parametrize('case', _scanned_talk.values(), ids=list(_scanned_talk))
def test_a_conversation_is_told_from_its_probe(case: tuple[list[str], bool]) -> None:
    """The check below is only worth running if a bare connection does not look like a command."""
    lines, talked = case
    assert _talked(lines) is talked


def test_every_subcommand_is_driven_below() -> None:
    """A subcommand added to the parser must be added to the table that drives it."""
    assert set(_driven) == subcommands()


def _talked(lines: list[str]) -> bool:
    """Whether a conversation held more than finding the unit: a line other than its `ver` probe and baud changes."""
    words = [line.split()[0] for line in lines if line.strip()]
    return any(word not in ('ver', 'baud') for word in words) or words.count('ver') > 1


def test_only_audited_words_and_frames_reach_the_unit(
    rt4k: FakeRT4K, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Guarantee 2: the first word of every line sent is a wire word; frames are data, acknowledgements or aborts."""
    (tmp_path / 'CORENAME').write_text('SNES', encoding='ascii')
    (tmp_path / 'map.ini').write_text('[cores]\nSNES = DV1/MENU.rt4\n', encoding='ascii')
    monkeypatch.setattr(watch, 'CORENAME', str(tmp_path / 'CORENAME'))
    monkeypatch.setattr(watch, 'MAP', str(tmp_path / 'map.ini'))
    monkeypatch.setattr(watch, 'LOG', str(tmp_path / 'logs' / 'watch.log'))
    rt4k.firmware = '1.99.26'
    rt4k.replies['ls /'] = [line for line in rt4k.replies['ls /'] if 'baud' not in line]
    rt4k.files[MENU] = bytes(range(256)) * 12
    rt4k.faults.stall_after = 1
    runs = [[name, *args] for name, args in _driven.items()]
    runs += [
        ['sget', '-o', str(tmp_path / 'block.bin')],
        ['get', MENU, '-o', str(tmp_path / 'out.bin')],
        ['shot', 'input', '-o', str(tmp_path / 'shot.png')],
    ]
    runs += [['shot', 'output', '-o', str(tmp_path / 'shot2.png'), '--rm'], ['shot', 'output']]
    rt4k.faults.snap.hdr = True
    runs += [['shot', 'output', '-o', str(tmp_path / 'hdr.png'), '--sdr']]
    runs += [['get', '/screenshots/snap 0.png', '-o', str(tmp_path / 'band.png'), '--rows', '0:2', '--step', '2']]
    runs += _also_driven
    for args in runs:
        before = len(rt4k.lines)
        assert cli.main(args) in (0, 1), args
        assert args == ['set', 'list'] or _talked(rt4k.lines[before:]), args
    words = {line.split()[0] for line in rt4k.lines if line.strip()}
    assert words and words <= commands.wire_words()
    kinds = {frame.kind for frame in rt4k.frames}
    assert {rtl1.TYPE_DATA, rtl1.TYPE_ACK} <= kinds <= {rtl1.TYPE_DATA, rtl1.TYPE_ACK, rtl1.TYPE_ABORT}
    assert port.lock_holder() is None


def test_a_sleeping_unit_is_sent_only_audited_words_and_one_pwr_on(rt4k: FakeRT4K) -> None:
    """Guarantee 2, for the one command that is sent without the unit having answered: `wake` on a unit asleep."""
    rt4k.sleep()
    assert cli.main(['wake']) == 0
    words = {line.split()[0] for line in rt4k.lines if line.strip()}
    assert words <= commands.wire_words()
    assert rt4k.lines == ['ver', 'pwr on']
    assert rt4k.written == b'\r\nver\r' * len(session.LADDER) + b'\r\n' + b'pwr on\r'
    assert not rt4k.frames
    assert port.lock_holder() is None


def test_the_cursor_is_a_row_of_the_screen() -> None:
    """Guarantee 5: a colour row past the 256 rows a screen can have gives no cursor."""
    ready = {'rows': '300', 'width': '1', 'stride': '1', 'cells': '300'}
    for marked, cursor in ((270, None), (255, 255)):
        colours = bytearray(300)
        colours[marked] = 0x40
        result = commands.parse_osd(b'A' * 300 + colours, ready)
        assert (len(result['rows']), result['cursor']) == (256, cursor)


MEMORY_WORDS = frozenset(['peek', 'poke', 'apply'])
MEMORY_MODULES = frozenset(['commands.py', 'settings.py'])
CAPTURE_WORDS = frozenset(['snap', 'snap-status', 'snap-take'])
CAPTURE_MODULES = frozenset(['commands.py', 'shot.py'])


def string_constants(source: str) -> set[str]:
    """Every string literal in a source but its docstrings, f-string parts included."""
    tree = ast.parse(source)
    docstrings = {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and node.body
        and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant)
    }
    return {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings
    }


def names_a_word(source: str, words: frozenset[str]) -> bool:
    """Whether any string in the source, a docstring aside, is or starts with one of the words."""
    return any((text.split() or [''])[0] in words for text in string_constants(source))


def names_a_memory_word(source: str) -> bool:
    """Whether any string in the source, a docstring aside, is or starts with one of the memory words."""
    return names_a_word(source, MEMORY_WORDS)


def names_a_capture_word(source: str) -> bool:
    """Whether any string in the source, a docstring aside, is or starts with one of the capture words."""
    return names_a_word(source, CAPTURE_WORDS)


_scanned = {
    'a_bare_word': ('x = f("poke")', True),
    'a_subscript': ('y = z["apply"]', True),
    'a_wire_line': ('x = "apply full"', True),
    'a_wire_line_with_fields': ('x = "poke 0x{offset:x} {data}"', True),
    'an_f_string_part': ('x = f"peek 0x{offset:x} 4"', True),
    'a_word_later_in_a_string': ('x = "do not poke it"', False),
    'a_docstring': ('"""peek the block."""\ndef f():\n    """poke it."""\n    return 1', False),
    'an_empty_string': ('x = ""', False),
}


@pytest.mark.parametrize('case', _scanned.values(), ids=list(_scanned))
def test_the_scan_sees_a_memory_word_however_it_is_quoted(case: tuple[str, bool]) -> None:
    """The scan below is only worth running if it sees a word in a call, a subscript or a wire line, and no docstring."""
    source, found = case
    assert names_a_memory_word(source) is found


def test_only_the_commands_table_and_the_settings_module_name_the_memory_commands() -> None:
    """The words that reach the unit's memory are the string constants of two modules and no other."""
    modules = sorted(Path(party_line.__file__).parent.glob('*.py'))
    named = {module.name for module in modules if names_a_memory_word(module.read_text(encoding='utf-8'))}
    assert named == MEMORY_MODULES


_capture_scanned = {
    'a_row_name': ('x = BY_NAME["snap-take"]', True),
    'the_delete': ('x = BY_NAME["rm"]', False),
    'a_wire_line': ('x = f"rm {path}"', False),
    'a_snap_wire_line': ('x = "snap 2"', True),
    'the_status_row': ('x = "snap-status"', True),
    'a_word_later_in_a_string': ('x = "do not rm it"', False),
    'a_docstring': ('"""rm the capture."""\ndef f():\n    """snap it."""\n    return 1', False),
}


@pytest.mark.parametrize('case', _capture_scanned.values(), ids=list(_capture_scanned))
def test_the_scan_sees_a_capture_word_however_it_is_quoted(case: tuple[str, bool]) -> None:
    """The scan below is only worth running if it sees a word in a subscript or a wire line, and no docstring."""
    source, found = case
    assert names_a_capture_word(source) is found


def test_only_the_commands_table_and_the_shot_module_name_the_capture_commands() -> None:
    """The words that make the unit capture to its card are the strings of two modules and no other."""
    modules = sorted(Path(party_line.__file__).parent.glob('*.py'))
    named = {module.name for module in modules if names_a_capture_word(module.read_text(encoding='utf-8'))}
    assert named == CAPTURE_MODULES


# The functions that look a row up by a variable, which the scan cannot read, and why none of them sends the row `rm`.
GUARDED_LOOKUPS = {
    # `test_the_write_rows_go_through_the_gate` lets only the rows in WRITE_ROWS, written out, be passed to it.
    'writes.py': ('_send',),
    # `run` refuses an internal row, which `rm` is, before it sends anything. `_wake` is called by `run` after that,
    # and takes the row only to parse a reply with it. `status` takes the names in `api._STATUS`.
    'api.py': ('run', '_wake', 'status'),
}


def _is_the_table(node: ast.AST) -> bool:
    """Whether a node is the table of rows, `BY_NAME`, through its module or by its name alone."""
    return getattr(node, 'attr', getattr(node, 'id', '')) == 'BY_NAME'


def _looked_up(tree: ast.AST) -> list[ast.expr]:
    """What each `BY_NAME[...]` and `BY_NAME.get(...)` in the tree looks up."""
    keys = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Subscript) and _is_the_table(node.value):
            keys.append(node.slice)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'get':
            keys += node.args[:1] if _is_the_table(node.func.value) else []
    return keys


def _may_be_the_delete(key: ast.expr) -> bool:
    """Whether a key is `'rm'`, or is not written out and so could be; of an `a if b else c`, whether `a` or `c` is."""
    if isinstance(key, ast.IfExp):
        return _may_be_the_delete(key.body) or _may_be_the_delete(key.orelse)
    return not isinstance(key, ast.Constant) or key.value == 'rm'


def takes_the_delete_row(source: str, guarded: tuple[str, ...] = ()) -> bool:
    """Whether the source takes the screenshot delete from the table, or looks up a row that could be it.

    It sees `BY_NAME['rm']`, `BY_NAME.get('rm')` and either with a key that is not written out. The first lookup by a
    plain variable in each function named in `guarded` is let through. It does not see the table under another name, or
    a row found by going through the table.
    """
    tree = ast.parse(source)
    let_through = set()
    for function in ast.walk(tree):
        if isinstance(function, ast.FunctionDef) and function.name in guarded:
            let_through.update([id(key) for key in _looked_up(function) if isinstance(key, ast.Name)][:1])
    return any(_may_be_the_delete(key) and id(key) not in let_through for key in _looked_up(tree))


_delete_cases = {
    'the_row_through_its_module': ('x = commands.BY_NAME["rm"]', True),
    'the_row_by_its_name_alone': ('x = BY_NAME["rm"]', True),
    'another_row': ('x = commands.BY_NAME["card-rm"]', False),
    'another_table': ('x = DONE["rm"]', False),
    'the_bare_word': ('x = "rm"', False),
    'the_row_by_get': ('x = commands.BY_NAME.get("rm")', True),
    'the_row_by_get_with_a_default': ('x = BY_NAME.get("rm", None)', True),
    'a_row_by_a_variable': ('x = commands.BY_NAME[row]', True),
    'a_row_by_get_and_a_variable': ('x = BY_NAME.get(row)', True),
    'a_row_by_a_name_put_together': ('x = BY_NAME["r" + "m"]', True),
    'the_row_as_one_of_two': ('x = BY_NAME["ls" if there else "rm"]', True),
    'two_other_rows': ('x = BY_NAME["ls" if there else "stat"]', False),
    'another_row_by_get': ('x = commands.BY_NAME.get("card-rm")', False),
    'another_table_by_get': ('x = DONE.get("rm")', False),
    'another_table_by_a_variable': ('x = DONE[row]', False),
}


@pytest.mark.parametrize('case', _delete_cases.values(), ids=list(_delete_cases))
def test_the_scan_sees_the_screenshot_delete(case: tuple[str, bool]) -> None:
    """The scan below is only worth running if it sees the row taken, and nothing else."""
    source, found = case
    assert takes_the_delete_row(source) is found


_guarded_cases = {
    'the_lookup_let_through': ('def _send():\n    BY_NAME[row]', False),
    'a_second_one_beside_it': ('def _send():\n    BY_NAME[row]\n    BY_NAME[other]', True),
    'one_in_another_function': ('def _send():\n    BY_NAME[row]\ndef put():\n    BY_NAME[row]', True),
    'one_outside_a_function': ('BY_NAME[row]', True),
    'the_delete_written_out': ('def _send():\n    BY_NAME["rm"]', True),
    'the_delete_written_out_beside_it': ('def _send():\n    BY_NAME[row]\n    BY_NAME.get("rm")', True),
}


@pytest.mark.parametrize('case', _guarded_cases.values(), ids=list(_guarded_cases))
def test_a_guarded_function_is_let_through_one_lookup(case: tuple[str, bool]) -> None:
    """Naming a function in GUARDED_LOOKUPS lets through one lookup by a variable there, and nothing else."""
    source, found = case
    assert takes_the_delete_row(source, ('_send',)) is found


def test_the_guarded_lookups_cannot_reach_the_screenshot_delete() -> None:
    """What the reasons beside GUARDED_LOOKUPS rest on, and that each function named there still needs its place."""
    assert 'rm' not in WRITE_ROWS
    assert commands.BY_NAME['rm'].internal
    assert 'rm' not in getattr(api, '_STATUS')
    for module, functions in GUARDED_LOOKUPS.items():
        source = (Path(party_line.__file__).parent / module).read_text(encoding='utf-8')
        for function in functions:
            assert takes_the_delete_row(source, tuple(name for name in functions if name != function)), function


def test_only_the_shot_module_sends_the_screenshot_delete() -> None:
    """The delete that keeps no copy is taken from the table by one module."""
    modules = Path(party_line.__file__).parent.glob('*.py')
    named = {
        module.name
        for module in modules
        if takes_the_delete_row(module.read_text(encoding='utf-8'), GUARDED_LOOKUPS.get(module.name, ()))
    }
    assert named == {'shot.py'}


WRITE_ROWS = frozenset([
    'card-put',
    'card-mv',
    'card-mv-force',
    'card-rm',
    'card-mkdir',
    'prof-save',
    'fwup-check',
    'fwup-go',
])
GATE_MODULE = 'writes.py'
ROW_MODULES = frozenset(['commands.py', GATE_MODULE])


def _sends_another_row(node: ast.AST) -> bool:
    """Whether a node is a call of `_send` whose row is not one of the write rows, written out."""
    called = isinstance(node, ast.Call) and getattr(node.func, 'id', '') == '_send'
    row = node.args[2] if called and len(node.args) > 2 else None  # type: ignore[attr-defined]
    return called and not (isinstance(row, ast.Constant) and row.value in WRITE_ROWS)


def gate_violations(module: str, source: str) -> list[str]:
    """Where a module names a write row, or uploads, other than the gate allows.

    It reports a row's name in any module but commands.py and writes.py, and in writes.py anywhere but as the third
    argument of a call of `_send`; a call of `_send` there whose third argument is not such a name written out; and
    every `.upload`, called or not, but the first one inside `_send` of writes.py. It does not see a name reached by
    `getattr`.
    """
    tree = ast.parse(source)
    gated = {
        id(node.args[2])
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and getattr(node.func, 'id', '') == '_send' and len(node.args) > 2
    }
    inside = [
        id(node)
        for function in ast.walk(tree)
        if module == GATE_MODULE and isinstance(function, ast.FunctionDef) and function.name == '_send'
        for node in ast.walk(function)
        if isinstance(node, ast.Attribute) and node.attr == 'upload'
    ]
    found = ['sends another row' for node in ast.walk(tree) if module == GATE_MODULE and _sends_another_row(node)]
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and node.value in WRITE_ROWS:
            allowed = module in ROW_MODULES and (module != GATE_MODULE or id(node) in gated)
            found += [] if allowed else [f'names {node.value}']
        elif isinstance(node, ast.Attribute) and node.attr == 'upload' and id(node) not in inside[:1]:
            found.append('takes upload')
    return found


_gate_cases = {
    'a_row_named_elsewhere': ('cli.py', 'x = BY_NAME["card-put"]', True),
    'a_row_sent_around_the_gate': ('writes.py', 'link.send(BY_NAME["card-put"])', True),
    'a_row_in_another_argument': ('writes.py', '_send(link, "card-put", row)', True),
    'a_row_in_another_call': ('writes.py', 'send(link, apply, "card-put")', True),
    'the_screenshot_delete_through_the_gate': ('writes.py', '_send(link, apply, "rm", path)', True),
    'a_row_the_scan_cannot_read': ('writes.py', '_send(link, apply, row, path)', True),
    'an_upload_elsewhere': ('api.py', 'link.upload(command, path, content)', True),
    'a_row_through_the_gate': ('writes.py', '_send(link, apply, "card-put", path)', False),
    'an_upload_in_the_gate': ('writes.py', 'def _send():\n    link.upload(command, path, content)', False),
    'an_upload_outside_the_gate': ('writes.py', 'link.upload(command, path, content)', True),
    'a_second_upload_beside_the_gate': (
        'writes.py',
        'def _send():\n    link.upload(a)\ndef put():\n    link.upload(b)',
        True,
    ),
    'a_second_upload_in_the_gate': ('writes.py', 'def _send():\n    link.upload(a)\n    link.upload(b)', True),
    'an_upload_under_another_name': ('api.py', 'send = link.upload', True),
    'an_upload_passed_on': ('api.py', 'map(link.upload, rows)', True),
    'the_table': ('commands.py', 'Command("card-put", "put {}")', False),
    'the_upload_defined': ('session.py', 'def upload(self):\n    pass', False),
}


@pytest.mark.parametrize('case', _gate_cases.values(), ids=list(_gate_cases))
def test_the_gate_scan_sees_each_way_around_it(case: tuple[str, str, bool]) -> None:
    """The scan below is only worth running if it fails on each forbidden form and passes the allowed ones."""
    module, source, wrong = case
    assert bool(gate_violations(module, source)) is wrong


def test_the_write_rows_go_through_the_gate() -> None:
    """Guarantee 2: no module sends a write row or a file but through `writes._send()`."""
    modules = {path.name: path.read_text(encoding='utf-8') for path in Path(party_line.__file__).parent.glob('*.py')}
    assert {name: gate_violations(name, source) for name, source in modules.items()} == {name: [] for name in modules}
    assert all(row in string_constants(modules[GATE_MODULE]) for row in WRITE_ROWS)
    assert {command.name for command in commands.COMMANDS if command.kind == commands.KIND_UPLOAD} <= WRITE_ROWS


@pytest.mark.parametrize('row', sorted(WRITE_ROWS - commands.UNGATED))
def test_the_gate_raises_without_apply(rt4k: FakeRT4K, row: str) -> None:
    """Guarantee 2: without `apply` the gate raises before it touches the session, so nothing is written."""
    with pytest.raises(ValueError, match='apply'):
        getattr(writes, '_send')(None, False, row, '/a')
    assert rt4k.written == b''


# Each write: its arguments with `{file}` for the file to send; the path it changes, ending in `/` for a folder; what
# its line begins with; `flags`, what lets it replace a file; and `refused`, whether the target being there (True) or not
# being there (False) stops it.
_writes = {
    'put': {
        'args': ['put', '{file}', '/scratch/a.bin'],
        'target': '/scratch/a.bin',
        'wire': 'put ',
        'flags': ['--replace'],
        'refused': None,
    },
    'mv_onto_an_existing_name': {
        'args': ['mv', '/scratch/src.bin', '/scratch/a.bin'],
        'target': '/scratch/a.bin',
        'wire': 'mv ',
        'flags': ['--replace'],
        'refused': None,
    },
    'mv_to_a_new_name': {
        'args': ['mv', '/scratch/src.bin', '/scratch/new.bin'],
        'target': '/scratch/new.bin',
        'wire': 'mv ',
        'flags': ['--replace'],
        'refused': None,
    },
    'rm_a_file': {
        'args': ['rm', '/scratch/a.bin'],
        'target': '/scratch/a.bin',
        'wire': 'rm ',
        'flags': [],
        'refused': False,
    },
    'rm_a_folder': {
        'args': ['rm', '/scratch/dir'],
        'target': '/scratch/dir/',
        'wire': 'rm ',
        'flags': [],
        'refused': False,
    },
    'mkdir': {
        'args': ['mkdir', '/scratch/dir'],
        'target': '/scratch/dir/',
        'wire': 'mkdir ',
        'flags': [],
        'refused': True,
    },
    'save': {
        'args': ['save', 'a.rt4'],
        'target': '/profile/a.rt4',
        'wire': 'prof save ',
        'flags': ['--replace'],
        'refused': None,
    },
    'fwup go': {
        'args': ['fwup', 'go'],
        'target': '/rt4kup.bin',
        'wire': 'fwup go ',
        'flags': [],
        'refused': None,
    },
}
# The writes that need a flag to replace a file, and the writes that destroy one and so must keep it first.
_replacing = {name: _writes[name] for name in ('put', 'mv_onto_an_existing_name', 'save')}
_keeping = {name: _writes[name] for name in ('put', 'mv_onto_an_existing_name', 'rm_a_file', 'save')}


def _card_for(rt4k: FakeRT4K, tmp_path: Path, case: dict, there: bool) -> list[str]:
    """Set up the card for a write, with or without its target, and give the arguments that run it."""
    source = tmp_path / 'source'
    source.write_bytes(b'new')
    rt4k.files['/profile/'] = b''
    rt4k.files['/scratch/'] = b''
    rt4k.files['/scratch/src.bin'] = b'new'
    if there:
        rt4k.files[case['target']] = b'' if case['target'].endswith('/') else b'old'
    return [str(source) if word == '{file}' else word for word in case['args']]


@pytest.mark.parametrize('there', [False, True], ids=['not_there', 'there'])
@pytest.mark.parametrize('case', _writes.values(), ids=list(_writes))
def test_a_dry_run_changes_nothing(rt4k: FakeRT4K, tmp_path: Path, case: dict, there: bool) -> None:
    """Guarantee 2: without --apply only reads go out, no data frame, and the card is as it was."""
    args = _card_for(rt4k, tmp_path, case, there)
    before = dict(rt4k.files)
    assert cli.main([*args, *case['flags']]) == (1 if there is case['refused'] else 0)
    lines = [line for line in rt4k.lines if line.split()[0] not in ('ver', 'baud', 'stat')]
    assert [line for line in lines if line != 'fwup check'] == []
    assert rtl1.TYPE_DATA not in [frame.kind for frame in rt4k.frames]
    assert rt4k.files == before


@pytest.mark.parametrize('case', _replacing.values(), ids=list(_replacing))
def test_a_replace_without_the_flag_changes_nothing(rt4k: FakeRT4K, tmp_path: Path, case: dict) -> None:
    """Guarantee 2: a file that is there is not written over without --replace."""
    args = _card_for(rt4k, tmp_path, case, True)
    before = dict(rt4k.files)
    assert cli.main([*args, '--apply']) == 1
    assert not [line for line in rt4k.lines if line.startswith(case['wire'])]
    assert rt4k.files == before


@pytest.mark.parametrize('case', _keeping.values(), ids=list(_keeping))
def test_no_write_goes_out_without_its_copy(
    rt4k: FakeRT4K, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: dict
) -> None:
    """Guarantee 2: a copy that cannot be written stops the write."""
    (tmp_path / 'file').write_bytes(b'')
    monkeypatch.setattr(writes, 'KEPT', str(tmp_path / 'file' / 'replaced'))
    args = _card_for(rt4k, tmp_path, case, True)
    before = dict(rt4k.files)
    assert cli.main([*args, *case['flags'], '--apply']) == cli.EXIT_CODES['io']
    assert not [line for line in rt4k.lines if line.startswith(case['wire'])]
    assert rt4k.files == before


@pytest.mark.parametrize('case', _keeping.values(), ids=list(_keeping))
def test_the_old_file_is_kept_before_the_first_write(
    rt4k: FakeRT4K, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: dict
) -> None:
    """Guarantee 2: the copy is whole on disk when the first write reaches the session."""
    seen: list[list[bytes]] = []
    upload, send = session.Session.upload, session.Session.send

    def note() -> None:
        seen.append([path.read_bytes() for path in (tmp_path / 'replaced').rglob('*') if path.is_file()])

    def noted_upload(link: session.Session, *args: object) -> session.Reply:
        note()
        return upload(link, *args)  # type: ignore[arg-type]

    def noted_send(link: session.Session, command: commands.Command, *args: object, **kwargs: object) -> session.Reply:
        if command.name in WRITE_ROWS:
            note()
        return send(link, command, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(session.Session, 'upload', noted_upload)
    monkeypatch.setattr(session.Session, 'send', noted_send)
    args = _card_for(rt4k, tmp_path, case, True)
    assert cli.main([*args, *case['flags'], '--apply']) == 0
    assert seen[0] == [b'old']


def test_the_launcher_imports_only_sys_and_the_command_line() -> None:
    """The one script outside the package runs the command line and nothing else."""
    tree = ast.parse(LAUNCHER.read_text(encoding='utf-8'))
    imported = sorted(
        alias.name if isinstance(node, ast.Import) else f'{node.module}.{alias.name}'
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    )
    assert imported == ['party_line.cli.main', 'sys']


def test_all_python_in_the_repository_is_the_package_its_tests_or_the_launcher() -> None:
    """The scans cover every Python file there is: no `scripts/` directory, no stray module, one launcher."""
    root = Path(party_line.__file__).resolve().parent.parent
    assert not (root / 'scripts').exists()
    found = {
        path.relative_to(root).parts[0]
        for path in root.rglob('*.py')
        if not any(part.startswith('.') or part == '__pycache__' for part in path.relative_to(root).parts)
    }
    assert found == {'party_line', 'tests', 'mister'}
    assert [path.name for path in (root / 'mister').rglob('*.py')] == ['rt4k.py']


@pytest.mark.parametrize('apply', [[], ['1.98.0', '--apply']], ids=['dry', 'applied'])
def test_a_version_below_the_floor_is_never_flashed(rt4k: FakeRT4K, apply: list[str]) -> None:
    """Guarantee 2: a unit flashed below the floor would be out of `rt4k`'s reach."""
    rt4k.faults.writes.staged = '1.98.0'
    assert cli.main(['fwup', 'go', *apply]) == cli.EXIT_CODES['refused']
    assert not [line for line in rt4k.lines if line.startswith('fwup go')]
    result = on_card(writes.fwup_go, bool(apply), version='1.98.0')
    assert result.error == {
        'code': 'refused',
        'message': 'the staged firmware 1.98.0 is older than 1.99.0, which rt4k does not talk to, so it is not flashed',
    }
    assert result.data['applied'] is False and result.data['staged'] == '1.98.0'
    assert not [line for line in rt4k.lines if line.startswith('fwup go')]


def test_a_flash_is_waited_for_no_longer_than_its_limit(rt4k: FakeRT4K, clock: SimpleNamespace) -> None:
    """Guarantee 5: a unit that never comes back is given up on five minutes after `fwup go`."""
    rt4k.faults.writes.never_back = True
    started = clock.now[0]
    assert cli.main(['fwup', 'go', '1.99.27', '--apply']) == cli.EXIT_CODES['no_reply']
    assert writes.FLASH_WAIT_S == 300.0
    assert writes.FLASH_WAIT_S <= clock.now[0] - started < writes.FLASH_WAIT_S + 20
