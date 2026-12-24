"""The audit guarantees in docs/technical-audit.md, as tests."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

import party_line
from party_line import cli
from party_line import commands
from party_line import port
from party_line import rtl1
from party_line import session
from party_line import watch
from tests.fake_rt4k import FakeRT4K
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
    """Guarantee 2: the first word of every line sent is a wire word, and frames are acknowledgements or aborts."""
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
    assert rtl1.TYPE_ACK in kinds and kinds <= {rtl1.TYPE_ACK, rtl1.TYPE_ABORT}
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
CAPTURE_WORDS = frozenset(['rm', 'snap', 'snap-status', 'snap-take'])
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
    'the_delete': ('x = BY_NAME["rm"]', True),
    'a_wire_line': ('x = f"rm {path}"', True),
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
    """The words that make the unit write to or delete from its card are the strings of two modules and no other."""
    modules = sorted(Path(party_line.__file__).parent.glob('*.py'))
    named = {module.name for module in modules if names_a_capture_word(module.read_text(encoding='utf-8'))}
    assert named == CAPTURE_MODULES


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
