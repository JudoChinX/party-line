"""Tests for the MiSTer-side scripts: the rt4k wrapper and the installer, run in real shells."""

from __future__ import annotations

import os
import re
import shutil
import subprocess  # nosec B404
import time
from pathlib import Path
from typing import Callable
from typing import Optional

import pytest

from party_line import __version__

ROOT = Path(__file__).resolve().parent.parent
SHELLS = {'sh': ['sh'], 'dash': ['dash'], 'busybox': ['busybox', 'sh']}
SHEBANG = '#!/bin/sh\n'
ZAPAROO = '[[ -e /media/fat/Scripts/zaparoo.sh ]] && /media/fat/Scripts/zaparoo.sh -service $1\n'
STOCK = SHEBANG + '# stock\n' + ZAPAROO
UDEV_OPEN = '# >>> party-line: udev >>>'
UDEV_CLOSE = '# <<< party-line: udev <<<'
WATCH_OPEN = '# >>> party-line: watch >>>'
WATCH_CLOSE = '# <<< party-line: watch <<<'
V1_UDEV = [
    '# >>> retrothink: rt4k-serial udev rule >>>',
    'old udev body',
    '# <<< retrothink: rt4k-serial udev rule <<<',
]
V1_WATCH = [
    '# >>> retrothink: DV1 fallback watcher >>>',
    'old watch body',
    '# <<< retrothink: DV1 fallback watcher <<<',
]

Install = Callable[..., 'subprocess.CompletedProcess[str]']


@pytest.fixture(name='shell', params=sorted(SHELLS))
def _shell(request: pytest.FixtureRequest) -> list[str]:
    """The shell to run a script with; one that is not installed is skipped."""
    argv = SHELLS[request.param]
    if shutil.which(argv[0]) is None:
        pytest.skip(f'{argv[0]} is not installed')
    return argv


@pytest.fixture(name='bin_dir')
def _bin_dir(shell: list[str], tmp_path: Path) -> Optional[str]:
    """For BusyBox, a PATH holding only its applets, so the installer is tried against BusyBox's own tools."""
    if shell[0] != 'busybox':
        return None
    folder = tmp_path / 'busybox-bin'
    folder.mkdir()
    binary = shutil.which('busybox')
    assert binary is not None
    listing = subprocess.run([binary, '--list'], capture_output=True, text=True, check=True)  # nosec B603
    for applet in listing.stdout.split():
        (folder / applet).symlink_to(binary)
    return str(folder)


@pytest.fixture(name='stub')
def _stub(tmp_path: Path) -> Callable[[str, str], None]:
    """Put a command first on the installer's PATH: stub(name, body) writes it as a shell script."""
    (tmp_path / 'stubs').mkdir(exist_ok=True)

    def make(name: str, body: str) -> None:
        path = tmp_path / 'stubs' / name
        path.write_text('#!/bin/sh\n' + body)
        path.chmod(0o755)

    return make


@pytest.fixture(name='repo')
def _repo(tmp_path: Path) -> Path:
    """A copy of the repository's installable files, with a stray bytecode folder in the package."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    shutil.copy(ROOT / 'install.sh', repo)
    shutil.copytree(ROOT / 'mister', repo / 'mister')
    shutil.copytree(ROOT / 'party_line', repo / 'party_line', ignore=shutil.ignore_patterns('__pycache__'))
    (repo / 'party_line' / '__pycache__').mkdir()
    (repo / 'party_line' / '__pycache__' / 'api.cpython-313.pyc').write_bytes(b'junk')
    return repo


@pytest.fixture(name='card')
def _card(tmp_path: Path) -> Path:
    """A fake /media/fat with a stock user-startup.sh."""
    (tmp_path / 'fat' / 'linux').mkdir(parents=True)
    startup = tmp_path / 'fat' / 'linux' / 'user-startup.sh'
    startup.write_bytes(STOCK.encode())
    return tmp_path / 'fat'


@pytest.fixture(name='install')
def _install(shell: list[str], bin_dir: Optional[str], repo: Path, card: Path, tmp_path: Path) -> Install:
    """Run the installer against the fake card, from a working directory that is not the repository."""

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        (tmp_path / 'stubs').mkdir(exist_ok=True)
        env = {'PARTY_LINE_FAT': str(card), 'PATH': f'{tmp_path / "stubs"}:{bin_dir or "/usr/bin:/bin"}'}
        return subprocess.run(  # nosec B603
            [*shell, str(repo / 'install.sh'), *args],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )

    return run


WRAPPER_TEXT = '#!/bin/sh\nPYTHONDONTWRITEBYTECODE=1 exec python3 /media/fat/party-line/rt4k.py "$@"\n'
LAUNCHER_TEXT = (
    '"""Run the rt4k command line, importing the package from the folder this file is in."""\n\n'
    'import sys\n\n'
    'from party_line.cli import main\n\n'
    'sys.exit(main())\n'
)


def test_wrapper_and_launcher_are_the_documented_files() -> None:
    """The wrapper is two lines naming the installed launcher, and the launcher is its three statements."""
    wrapper = ROOT / 'mister' / 'rt4k'
    assert wrapper.read_text(encoding='utf-8') == WRAPPER_TEXT
    assert wrapper.stat().st_mode & 0o111 == 0o111
    assert (ROOT / 'mister' / 'rt4k.py').read_text(encoding='utf-8') == LAUNCHER_TEXT


def test_wrapper_ignores_the_working_directory(shell: list[str], tmp_path: Path) -> None:
    """A package, `json.py` or `sitecustomize.py` in the folder it is run from is never imported; the installed ones are."""
    install = tmp_path / 'install'
    work = tmp_path / 'work'
    work.mkdir()
    shutil.copytree(ROOT / 'party_line', install / 'party_line', ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copy(ROOT / 'mister' / 'rt4k.py', install)
    (work / 'party_line').mkdir()
    (work / 'party_line' / '__init__.py').write_text('raise SystemExit("decoy package imported")\n')
    (work / 'json.py').write_text('raise SystemExit("decoy json imported")\n')
    (work / 'sitecustomize.py').write_text('raise SystemExit("decoy sitecustomize imported")\n')
    script = tmp_path / 'rt4k'
    script.write_text(WRAPPER_TEXT.replace('/media/fat/party-line', str(install)))
    control = subprocess.run(  # nosec B603
        ['python3', '-c', 'import json'],
        cwd=work,
        env={'PATH': '/usr/bin:/bin', 'PYTHONDONTWRITEBYTECODE': '1'},
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert control.returncode != 0  # the decoys do shadow what a bare `python3 -c` would import
    for args, code, where, text in (
        (['set', 'list'], 0, 'stdout', 'advanced.crt_effects.tube.shape'),
        (['--help'], 0, 'stdout', 'usage: rt4k '),
        (['--bogus'], 2, 'stderr', 'rt4k: error: '),
    ):
        done = subprocess.run(  # nosec B603
            [*shell, str(script), *args], cwd=work, capture_output=True, text=True, check=False, timeout=60
        )
        assert done.returncode == code, done.stderr
        assert text in (done.stdout if where == 'stdout' else done.stderr)
    assert not list(tmp_path.rglob('__pycache__'))


def startup_bytes(card: Path) -> bytes:
    """What user-startup.sh holds."""
    return (card / 'linux' / 'user-startup.sh').read_bytes()


def test_installs_the_layout(install: Install, card: Path, repo: Path) -> None:
    """The package, the wrapper and the rules file land in the folder; bytecode and the map do not."""
    done = install()
    assert done.returncode == 0, done.stderr
    dest = card / 'party-line'
    assert sorted(path.name for path in dest.iterdir()) == ['party_line', 'rt4k', 'rt4k-serial.rules', 'rt4k.py']
    assert sorted(path.name for path in (dest / 'party_line').iterdir()) == sorted(
        path.name for path in (repo / 'party_line').glob('*.py')
    )
    assert (dest / 'rt4k').read_bytes() == (ROOT / 'mister' / 'rt4k').read_bytes()
    assert (dest / 'rt4k.py').read_bytes() == (ROOT / 'mister' / 'rt4k.py').read_bytes()
    assert (dest / 'rt4k-serial.rules').read_bytes() == (ROOT / 'mister' / 'rt4k-serial.rules').read_bytes()
    assert not list(card.rglob('__pycache__'))


def test_removes_a_module_the_package_no_longer_has(install: Install, card: Path) -> None:
    """An upgrade leaves no module behind that the new package lacks."""
    (card / 'party-line' / 'party_line').mkdir(parents=True)
    (card / 'party-line' / 'party_line' / 'gone.py').write_text('x = 1\n')
    assert install().returncode == 0
    assert not (card / 'party-line' / 'party_line' / 'gone.py').exists()


def test_udev_block_is_after_the_shebang_and_before_zaparoo(install: Install, card: Path) -> None:
    """The rename runs before Zaparoo's line can open the port; the watcher block is absent without the flag."""
    assert install().returncode == 0
    lines = startup_bytes(card).decode().splitlines()
    assert lines[0] == '#!/bin/sh'
    assert lines[1] == UDEV_OPEN
    assert lines.index(UDEV_OPEN) < lines.index(ZAPAROO.rstrip('\n'))
    assert '# stock' in lines
    assert WATCH_OPEN not in lines
    assert (card / 'linux' / 'user-startup.sh.party-line-bak').read_bytes() == STOCK.encode()


def test_rerun_changes_nothing_and_leaves_no_temp_files(install: Install, card: Path) -> None:
    """A second run is byte-identical, keeps the first backup and leaves nothing beside the file."""
    install('--with-watcher')
    first = startup_bytes(card)
    (card / 'linux' / 'user-startup.sh.party-line-bak').write_bytes(b'first backup\n')
    assert install('--with-watcher').returncode == 0
    assert startup_bytes(card) == first
    assert (card / 'linux' / 'user-startup.sh.party-line-bak').read_bytes() == b'first backup\n'
    assert sorted(path.name for path in (card / 'linux').iterdir()) == [
        'user-startup.sh',
        'user-startup.sh.party-line-bak',
    ]


def test_with_watcher_adds_the_block_last_and_the_map(install: Install, card: Path) -> None:
    """The flag adds the watcher block at the bottom and an example map whose one entry is commented out."""
    assert install('--with-watcher').returncode == 0
    lines = startup_bytes(card).decode().splitlines()
    assert lines[-1] == WATCH_CLOSE
    assert lines.count(WATCH_OPEN) == 1
    assert '/media/fat/party-line/rt4k watch' in startup_bytes(card).decode()
    assert (card / 'party-line' / 'dv1-map.ini').read_text().splitlines()[-1] == '#MENU = DV1/MENU.rt4'


def test_an_update_keeps_the_watcher_until_told_not_to(install: Install, card: Path) -> None:
    """A run with no option leaves the watcher on or off as it was, `--no-watcher` takes it off, and the map stays."""
    install('--with-watcher')
    (card / 'party-line' / 'dv1-map.ini').write_text('[cores]\nMENU = mine.rt4\n')
    on = startup_bytes(card)
    assert install().returncode == 0
    assert startup_bytes(card) == on
    assert install('--no-watcher').returncode == 0
    off = startup_bytes(card)
    assert WATCH_OPEN not in off.decode()
    assert off.decode().count(UDEV_OPEN) == 1
    assert install().returncode == 0
    assert startup_bytes(card) == off
    assert (card / 'party-line' / 'dv1-map.ini').read_text() == '[cores]\nMENU = mine.rt4\n'


def test_an_update_keeps_the_watcher_in_a_file_saved_on_windows(install: Install, card: Path) -> None:
    """The watcher's marker is recognised when its line ends in CR."""
    install('--with-watcher')
    path = card / 'linux' / 'user-startup.sh'
    path.write_bytes(path.read_bytes().replace(b'\n', b'\r\n'))
    assert install().returncode == 0
    assert startup_bytes(card).decode().count(WATCH_OPEN) == 1


def test_creates_user_startup_when_absent(install: Install, card: Path) -> None:
    """A card with no user-startup.sh gets one with a shebang, the block and no backup."""
    (card / 'linux' / 'user-startup.sh').unlink()
    assert install().returncode == 0
    lines = startup_bytes(card).decode().splitlines()
    assert lines[:2] == ['#!/bin/sh', UDEV_OPEN]
    assert not (card / 'linux' / 'user-startup.sh.party-line-bak').exists()


def test_v1_blocks_are_replaced(install: Install, card: Path) -> None:
    """A file holding v1's blocks ends with only the new ones, and the user's own lines in order."""
    original = '\n'.join(['#!/bin/sh', 'first', *V1_UDEV, 'between', *V1_WATCH, 'last', ''])
    (card / 'linux' / 'user-startup.sh').write_text(original)
    assert install('--with-watcher').returncode == 0
    text = startup_bytes(card).decode()
    assert 'retrothink' not in text
    assert 'old udev body' not in text
    assert 'old watch body' not in text
    own = [line for line in text.splitlines() if line in ('first', 'between', 'last')]
    assert own == ['first', 'between', 'last']
    assert text.count(UDEV_OPEN) == 1
    assert text.count(WATCH_OPEN) == 1
    assert text.splitlines()[-1] == WATCH_CLOSE


def test_both_generations_present_at_once(install: Install, card: Path) -> None:
    """New and v1 blocks together leave one of each new block."""
    install('--with-watcher')
    new = startup_bytes(card).decode()
    (card / 'linux' / 'user-startup.sh').write_text(new + '\n'.join(V1_UDEV + V1_WATCH) + '\n')
    assert install('--with-watcher').returncode == 0
    assert startup_bytes(card).decode() == new


ORIGINALS = {
    'crlf': b'#!/bin/sh\r\nfirst\r\necho last\r\n',
    'no-trailing-newline': b'#!/bin/sh\nfirst\necho no newline',
    'shebang-only': b'#!/bin/sh',
    'shebang-only-newline': b'#!/bin/sh\n',
    'no-shebang': b'echo no shebang\n',
    'no-shebang-no-newline': b'echo no shebang',
    'empty': b'',
    'shell-characters': b'#!/bin/sh\nback\\slash $HOME `x` & %s \\n\ttab   \n  trailing   \n',
    'utf8': '#!/bin/sh\necho h\u00e9llo \u2603\n'.encode(),
    'invalid-bytes': b'#!/bin/sh\n\xff\xfe\x80 raw\n',
    'indented-marker': b'#!/bin/sh\n  ' + UDEV_OPEN.encode() + b'\nx\n  ' + UDEV_CLOSE.encode() + b'\n',
    'marker-with-text': b'#!/bin/sh\n' + UDEV_OPEN.encode() + b' extra\nx\n' + WATCH_CLOSE.encode() + b' more\n',
    'marker-in-echo': b'#!/bin/sh\necho "' + WATCH_OPEN.encode() + b'"\n',
    'marker-text-last': b'#!/bin/sh\necho "x"\n# a comment, no newline',
}


@pytest.mark.parametrize('original', ORIGINALS.values(), ids=ORIGINALS.keys())
@pytest.mark.parametrize('flag', [[], ['--with-watcher']], ids=['plain', 'watcher'])
def test_install_then_uninstall_restores_every_byte(
    install: Install, card: Path, original: bytes, flag: list[str]
) -> None:
    """Whatever the user's file holds, install then uninstall gives it back exactly, and a re-run is stable."""
    (card / 'linux' / 'user-startup.sh').write_bytes(original)
    assert install(*flag).returncode == 0
    once = startup_bytes(card)
    assert once.startswith(original.split(b'\n')[0] if original.startswith(b'#!') else UDEV_OPEN.encode())
    assert install(*flag).returncode == 0
    assert startup_bytes(card) == once
    assert install('--uninstall').returncode == 0
    assert startup_bytes(card) == original


def test_crlf_blocks_are_stripped(install: Install, card: Path) -> None:
    """Blocks whose marker lines ended in CR (a file saved on Windows) are still recognised."""
    text = '\r\n'.join(['#!/bin/sh', 'keep', *V1_UDEV, *V1_WATCH, ''])
    (card / 'linux' / 'user-startup.sh').write_bytes(text.encode())
    assert install('--uninstall').returncode == 0
    assert startup_bytes(card) == b'#!/bin/sh\r\nkeep\r\n'


@pytest.mark.parametrize(
    'lines',
    [
        ['first', V1_UDEV[0], 'unterminated', 'last'],
        ['first', V1_UDEV[2], V1_UDEV[0], 'last'],
        ['first', UDEV_OPEN, UDEV_OPEN, '# <<< party-line: udev <<<', 'last'],
    ],
    ids=['no-close', 'close-first', 'doubled-open'],
)
@pytest.mark.parametrize('args', [[], ['--uninstall']])
def test_a_broken_block_is_refused_and_nothing_changes(
    install: Install, card: Path, lines: list[str], args: list[str]
) -> None:
    """A marker without its partner stops the run, leaving user-startup.sh, the folder and the directory as they were."""
    original = ('#!/bin/sh\n' + '\n'.join(lines) + '\n').encode()
    (card / 'linux' / 'user-startup.sh').write_bytes(original)
    done = install(*args)
    assert done.returncode == 1
    assert re.search(r'line \d+', done.stderr)
    assert startup_bytes(card) == original
    assert [path.name for path in (card / 'linux').iterdir()] == ['user-startup.sh']


def test_uninstall_strips_both_spellings_and_the_folder(install: Install, card: Path) -> None:
    """Uninstall removes new and v1 blocks and the folder, keeps the user's lines and the first backup."""
    install('--with-watcher')
    path = card / 'linux' / 'user-startup.sh'
    path.write_text(path.read_text() + '\n'.join(V1_UDEV + V1_WATCH) + '\nafter\n')
    done = install('--uninstall')
    assert done.returncode == 0, done.stderr
    assert startup_bytes(card).decode() == STOCK + 'after\n'
    assert not (card / 'party-line').exists()
    assert (card / 'linux' / 'user-startup.sh.party-line-bak').read_bytes() == STOCK.encode()


def _old_copy(card: Path) -> Path:
    """A file kept from the unit's card, as a write that replaced it would have left it."""
    path = card / 'party-line' / 'replaced' / '20261224T101500Z' / 'profile' / 'DV1' / 'MENU.rt4'
    path.parent.mkdir(parents=True)
    path.write_bytes(b'the only copy\x00\r\n')
    return path


def test_uninstall_keeps_the_old_copies(install: Install, card: Path) -> None:
    """What was replaced on the unit's card may be nowhere else: the copies stay, what was installed goes."""
    install('--with-watcher')
    copy = _old_copy(card)
    done = install('--uninstall')
    assert done.returncode == 0, done.stderr
    assert sorted(path.name for path in (card / 'party-line').iterdir()) == ['replaced']
    assert copy.read_bytes() == b'the only copy\x00\r\n'
    assert f'kept {card}/party-line/replaced: it holds files that were replaced or removed' in done.stdout
    assert startup_bytes(card) == STOCK.encode()


def test_uninstall_keeps_the_old_copies_with_no_tr_and_no_basename(
    shell: list[str], install: Install, card: Path, stub: Callable[[str, str], None]
) -> None:
    """Telling the folder of copies from the rest takes no program that could be missing and delete them."""
    if Path(shell[0]).name == 'busybox':
        pytest.skip('busybox sh runs its own tr and basename, so stubs cannot stand in for them')
    install()
    copy = _old_copy(card)
    # Editing user-startup.sh needs tr, so there is none to edit here.
    (card / 'linux' / 'user-startup.sh').unlink()
    stub('tr', 'exit 1\n')
    stub('basename', 'exit 1\n')
    done = install('--uninstall')
    assert done.returncode == 0, done.stderr
    assert sorted(path.name for path in (card / 'party-line').iterdir()) == ['replaced']
    assert copy.read_bytes() == b'the only copy\x00\r\n'


def test_uninstall_tells_the_folder_of_copies_in_any_case(install: Install, card: Path) -> None:
    """The MiSTer's card does not tell case apart, so the name on it may be spelled in any."""
    install()
    _old_copy(card)
    other = card / 'party-line' / 'Replaced'
    other.mkdir()
    (other / 'copy').write_bytes(b'x')
    done = install('--uninstall')
    assert done.returncode == 0, done.stderr
    assert sorted(path.name for path in (card / 'party-line').iterdir()) == ['Replaced', 'replaced']
    assert (other / 'copy').read_bytes() == b'x'


@pytest.mark.parametrize('empty', [True, False], ids=['empty', 'missing'])
def test_uninstall_removes_the_folder_with_no_old_copies(install: Install, card: Path, empty: bool) -> None:
    """An empty folder of copies is nothing to keep."""
    install()
    if empty:
        (card / 'party-line' / 'replaced').mkdir()
    done = install('--uninstall')
    assert done.returncode == 0, done.stderr
    assert not (card / 'party-line').exists()
    assert 'kept' not in done.stdout


def test_uninstall_keeps_what_it_did_not_install(install: Install, card: Path) -> None:
    """A file the user put in the folder, or in the package's folder, stays and is named; the installed files go."""
    install('--with-watcher')
    folder = card / 'party-line'
    mine = [folder / name for name in ('.hidden', '..odd', 'my capture.png', 'party_line/notes.txt')]
    for path in mine:
        path.write_bytes(b'mine')
    done = install('--uninstall')
    assert done.returncode == 0, done.stderr
    assert sorted(path for path in folder.rglob('*') if path.is_file()) == sorted(mine)
    for name in ('.hidden', '..odd', 'my capture.png', 'party_line'):
        assert f'kept {folder}/{name}: the installer did not put it there' in done.stdout
    assert startup_bytes(card) == STOCK.encode()


@pytest.mark.parametrize('args', [[], ['--with-watcher'], ['--uninstall']])
def test_a_copy_of_the_repository_in_the_folder_is_never_touched(
    install: Install, repo: Path, card: Path, args: list[str]
) -> None:
    """A clone at /media/fat/party-line is where the package would go: an install is refused, and nothing deletes it."""
    install()
    shutil.rmtree(card / 'party-line')
    clone = card / 'party-line'
    shutil.copytree(repo, clone)
    (clone / '.git').mkdir()
    (clone / '.git' / 'HEAD').write_text('ref: refs/heads/main\n')
    before = {path: path.read_bytes() for path in clone.rglob('*') if path.is_file()}
    installed = startup_bytes(card)
    done = install(*args)
    assert {path: path.read_bytes() for path in clone.rglob('*') if path.is_file()} == before
    if args == ['--uninstall']:
        assert done.returncode == 0, done.stderr
        assert f'kept {clone}: it is a copy of the repository' in done.stdout
        assert startup_bytes(card) == STOCK.encode()
    else:
        assert done.returncode == 1
        assert f'mv {clone} {clone}-src && sh {clone}-src/install.sh' in done.stderr
        assert startup_bytes(card) == installed


def test_an_upgrade_leaves_the_old_copies(install: Install, card: Path) -> None:
    """A second install does not touch what was kept."""
    install()
    copy = _old_copy(card)
    assert install('--with-watcher').returncode == 0
    assert copy.read_bytes() == b'the only copy\x00\r\n'


def test_uninstall_on_a_card_without_it(install: Install, card: Path) -> None:
    """Nothing installed, nothing to strip: it succeeds and changes nothing."""
    done = install('--uninstall')
    assert done.returncode == 0
    assert startup_bytes(card) == STOCK.encode()
    (card / 'linux' / 'user-startup.sh').unlink()
    assert install('--uninstall').returncode == 0
    assert not (card / 'linux' / 'user-startup.sh').exists()


@pytest.mark.parametrize(
    'args',
    [['--nope'], ['--uninstall', '--with-watcher'], ['--uninstall', '--no-watcher']],
    ids=['unknown', 'both', 'both-off'],
)
def test_bad_arguments_print_usage(install: Install, card: Path, args: list[str]) -> None:
    """Unknown or contradictory arguments print the usage and change nothing."""
    done = install(*args)
    assert done.returncode == 2
    assert 'sh install.sh --with-watcher' in done.stdout
    assert startup_bytes(card) == STOCK.encode()
    assert not (card / 'party-line').exists()


def test_a_missing_card_is_an_error(install: Install, card: Path) -> None:
    """Without the card's folder the installer says so and creates nothing."""
    shutil.rmtree(card)
    done = install()
    assert done.returncode == 1
    assert 'is this a MiSTer' in done.stderr
    assert not card.exists()


def test_must_run_from_the_repository(install: Install, repo: Path, card: Path) -> None:
    """A copy of install.sh alone, without the package beside it, is refused."""
    shutil.rmtree(repo / 'party_line')
    done = install()
    assert done.returncode == 1
    assert 'copy of the party-line repository' in done.stderr
    assert not (card / 'party-line').exists()


WATCH_V1_OPEN, WATCH_V1_CLOSE = V1_WATCH[0], V1_WATCH[2]
USER_TAIL = ['user line A', 'user line B', 'zaparoo start']


@pytest.mark.parametrize(
    'lines',
    [
        ['keep1', WATCH_OPEN, UDEV_OPEN, WATCH_CLOSE, UDEV_CLOSE, *USER_TAIL],
        [V1_UDEV[0], UDEV_OPEN, V1_UDEV[2], UDEV_CLOSE, *USER_TAIL],
        ['keep1', UDEV_OPEN, WATCH_OPEN, WATCH_CLOSE, UDEV_CLOSE, *USER_TAIL],
        ['keep1', WATCH_CLOSE, *USER_TAIL],
        ['keep1', UDEV_OPEN, WATCH_CLOSE, *USER_TAIL],
        ['keep1', UDEV_OPEN, UDEV_CLOSE, UDEV_CLOSE, *USER_TAIL],
    ],
    ids=['interleaved', 'interleaved-v1', 'nested', 'stray-close', 'wrong-close', 'double-close'],
)
@pytest.mark.parametrize('args', [[], ['--with-watcher'], ['--uninstall']])
def test_overlapping_blocks_are_refused_untouched(
    install: Install, card: Path, lines: list[str], args: list[str]
) -> None:
    """Blocks that overlap, nest or close wrongly stop the run, naming the line, with the file byte-identical."""
    original = ('#!/bin/sh\n' + '\n'.join(lines) + '\n').encode()
    (card / 'linux' / 'user-startup.sh').write_bytes(original)
    done = install(*args)
    assert done.returncode != 0
    assert re.search(r'line \d+', done.stderr)
    assert startup_bytes(card) == original
    assert 'user-startup.sh updated' not in done.stdout


def test_a_marker_with_two_carriage_returns_is_an_ordinary_line(install: Install, card: Path) -> None:
    """A marker is its text and at most one CR; with two, it is not a marker, so everything is kept."""
    lines = ['#!/bin/sh', UDEV_OPEN + '\r\r', 'body', UDEV_CLOSE, 'last']
    original = ('\n'.join(lines) + '\n').encode()
    (card / 'linux' / 'user-startup.sh').write_bytes(original)
    assert install('--uninstall').returncode != 0
    assert startup_bytes(card) == original
    (card / 'linux' / 'user-startup.sh').write_bytes(original.replace(UDEV_CLOSE.encode(), b'tail text'))
    assert install('--uninstall').returncode == 0
    assert startup_bytes(card) == original.replace(UDEV_CLOSE.encode(), b'tail text')


def test_a_refusal_leaves_the_install_folder_alone(install: Install, card: Path) -> None:
    """Nothing is copied before user-startup.sh is accepted: no folder on a first run, no changed file on an upgrade."""
    broken = ('#!/bin/sh\n' + UDEV_OPEN + '\nnever closed\n').encode()
    (card / 'linux' / 'user-startup.sh').write_bytes(broken)
    assert install('--with-watcher').returncode != 0
    assert not (card / 'party-line').exists()
    (card / 'linux' / 'user-startup.sh').write_bytes(STOCK.encode())
    assert install('--with-watcher').returncode == 0
    before = {path: path.read_bytes() for path in (card / 'party-line').rglob('*') if path.is_file()}
    (card / 'party-line' / 'rt4k').write_bytes(b'sentinel')
    before[card / 'party-line' / 'rt4k'] = b'sentinel'
    (card / 'party-line' / 'dv1-map.ini').unlink()
    (card / 'linux' / 'user-startup.sh').write_bytes(broken)
    assert install('--with-watcher').returncode != 0
    after = {path: path.read_bytes() for path in (card / 'party-line').rglob('*') if path.is_file()}
    assert after == {path: data for path, data in before.items() if path.name != 'dv1-map.ini'}


def test_uninstall_never_writes_a_backup(install: Install, card: Path) -> None:
    """The backup is of the file as it was before the first install; uninstall neither makes nor touches one."""
    (card / 'linux' / 'user-startup.sh').unlink()
    install()
    assert install('--uninstall').returncode == 0
    assert not (card / 'linux' / 'user-startup.sh.party-line-bak').exists()
    (card / 'linux' / 'user-startup.sh').write_bytes(STOCK.encode())
    (card / 'linux' / 'user-startup.sh.party-line-bak').write_bytes(b'mine\n')
    install()
    assert install('--uninstall').returncode == 0
    assert (card / 'linux' / 'user-startup.sh.party-line-bak').read_bytes() == b'mine\n'
    (card / 'linux' / 'user-startup.sh.party-line-bak').unlink()
    assert install('--uninstall').returncode == 0
    assert not (card / 'linux' / 'user-startup.sh.party-line-bak').exists()


def test_a_failed_backup_leaves_none_behind(
    shell: list[str], install: Install, card: Path, stub: Callable[[str, str], None]
) -> None:
    """A copy that fails midway on a full card must not stay as the backup, which is never rewritten."""
    if shell[0] == 'busybox':
        pytest.skip('busybox sh runs its own cp, so a stub cannot stand in for it')
    stub(
        'cp',
        'case "$*" in *party-line-tmp*) head -c 5 "$1" >"$2"; exit 1;; esac\nexec /bin/cp "$@"\n',
    )
    done = install()
    assert done.returncode != 0
    assert not (card / 'linux' / 'user-startup.sh.party-line-bak').exists()
    assert startup_bytes(card) == STOCK.encode()
    assert sorted(path.name for path in (card / 'linux').iterdir()) == ['user-startup.sh']
    assert not (card / 'party-line').exists()


@pytest.mark.parametrize('uninstall', [False, True], ids=['install', 'uninstall'])
def test_the_card_is_flushed_around_the_rename(
    shell: list[str], install: Install, card: Path, tmp_path: Path, stub: Callable[[str, str], None], uninstall: bool
) -> None:
    """FAT has no journal, so the new file and the backup are flushed before the rename, and the rename after it."""
    if shell[0] == 'busybox':
        pytest.skip('busybox sh runs its own sync, so a stub cannot stand in for it')
    startup = card / 'linux' / 'user-startup.sh'
    if uninstall:
        install()
    log = tmp_path / 'sync.log'
    stub('sync', f'echo "$(grep -c "^# >>> party-line: udev" {startup}) $(ls {card}/linux | grep -c "bak$")" >>{log}\n')
    assert install('--uninstall' if uninstall else '--with-watcher').returncode == 0
    calls = [line.split() for line in log.read_text().splitlines()]
    assert len(calls) >= 2
    assert [calls[0][0], calls[-1][0]] == (['1', '0'] if uninstall else ['0', '1'])
    assert uninstall or calls[0][1] == '1'


@pytest.mark.parametrize('flag', ['-h', '--help'])
def test_help_prints_usage_and_succeeds(install: Install, card: Path, flag: str) -> None:
    """Asking for help is not an error: the usage goes to stdout, exit status 0, nothing is changed."""
    done = install(flag)
    assert done.returncode == 0
    assert 'sh install.sh --with-watcher' in done.stdout
    assert startup_bytes(card) == STOCK.encode()
    assert not (card / 'party-line').exists()


def test_uninstall_says_when_it_removes_the_map(install: Install) -> None:
    """The map the user may have edited goes with the folder, and the output says so."""
    install('--with-watcher')
    assert 'dv1-map.ini' in install('--uninstall').stdout
    install()
    assert 'dv1-map.ini' not in install('--uninstall').stdout


def test_stale_temporary_files_are_cleared(install: Install, card: Path) -> None:
    """Temporary files an interrupted run left beside user-startup.sh are removed at the next run."""
    for name in ('tmp1.4242', 'tmp2.4242', 'tmp3.77', 'tmp4.1'):
        (card / 'linux' / f'user-startup.sh.party-line-{name}').write_bytes(b'half')
    (card / 'linux' / 'other.party-line-tmp1.1').write_bytes(b'keep')
    assert install().returncode == 0
    assert sorted(path.name for path in (card / 'linux').iterdir()) == [
        'other.party-line-tmp1.1',
        'user-startup.sh',
        'user-startup.sh.party-line-bak',
    ]
    for name in ('tmp1.4242', 'tmp3.77'):
        (card / 'linux' / f'user-startup.sh.party-line-{name}').write_bytes(b'half')
    assert install('--uninstall').returncode == 0
    assert sorted(path.name for path in (card / 'linux').iterdir()) == [
        'other.party-line-tmp1.1',
        'user-startup.sh',
        'user-startup.sh.party-line-bak',
    ]


def test_the_installer_is_executable() -> None:
    """install.sh keeps its executable bit, as it had before."""
    assert (ROOT / 'install.sh').stat().st_mode & 0o111 == 0o111


def test_the_documents_describe_this_installer() -> None:
    """The user guide names the folder, the map and every option, and no document names the earlier layout."""
    guide = (ROOT / 'docs' / 'user-guide.md').read_text(encoding='utf-8')
    for text in ('/media/fat/party-line/', 'dv1-map.ini', '--with-watcher', '--no-watcher', '--uninstall'):
        assert text in guide
    assert 'retrothink' not in guide + (ROOT / 'README.md').read_text(encoding='utf-8')


PS_MATCHING_UNTIL = """n=$(cat {count} 2>/dev/null || echo 0)
echo $((n + 1)) >{count}
if [ "$n" -lt {until} ]; then echo "  123 root 9000 S    python3 /media/fat/party-line/rt4k.py watch"; fi
echo "    1 root  100 S    init"
"""
Live = Callable[[str], 'subprocess.CompletedProcess[str]']


@pytest.fixture(name='live')
def _live(shell: list[str], bin_dir: Optional[str], repo: Path, tmp_path: Path) -> Live:
    """Run a snippet in a shell that has the installer's live-path functions and constants, stubs first on PATH."""
    if shell[0] == 'busybox':
        pytest.skip('busybox sh runs its own ps and sleep, so stubs cannot stand in for them')
    text = (ROOT / 'install.sh').read_text(encoding='utf-8')
    names = [
        'is_running',
        'stop_process',
        'wait_gone',
        'stop_watcher',
        'stop_v1_watcher',
        'warn_second_adapter',
        'go_live',
    ]
    functions = [re.search(rf'^{name}\(\) \{{\n.*?^\}}\n', text, re.S | re.M) for name in names]
    constants = re.findall(r'^(?:WATCH_RUNNING|V1_WATCH_RUNNING|V1_INOTIFY_RUNNING)=.*$', text, re.M)
    assert all(functions), names
    (tmp_path / 'stubs').mkdir(exist_ok=True)

    def run(body: str) -> subprocess.CompletedProcess[str]:
        script = tmp_path / 'live.sh'
        script.write_text(
            'set -eu\n'
            + '\n'.join(constants)
            + f'\nHERE={repo}\nDEST={tmp_path}/dest\nWITH_WATCHER=1\nV1_WATCHER=0\nSYS_TTY={tmp_path}/tty\n'
            + ''.join(match.group(0) for match in functions if match)
            + body
        )
        env = {'PATH': f'{tmp_path / "stubs"}:{bin_dir or "/usr/bin:/bin"}'}
        return subprocess.run(  # nosec B603
            [*shell, str(script)], cwd=tmp_path, env=env, capture_output=True, text=True, check=False, timeout=60
        )

    return run


@pytest.mark.parametrize(('until', 'calls', 'status'), [(0, 1, 0), (2, 3, 0), (99, 6, 1)])
def test_waiting_for_the_old_watcher_to_exit(
    live: Live, tmp_path: Path, stub: Callable[[str, str], None], until: int, calls: int, status: int
) -> None:
    """It polls once a second, up to 5 times, for the old watcher to be gone, and says whether it is."""
    count = tmp_path / 'ps.count'
    stub('ps', PS_MATCHING_UNTIL.format(count=count, until=until))
    stub('sleep', 'exit 0\n')
    done = live(
        'wait_gone "$WATCH_RUNNING"\necho "status=$?"\n'
        if status == 0
        else 'wait_gone "$WATCH_RUNNING" || echo "status=1"\n'
    )
    assert done.returncode == 0, done.stderr
    assert f'status={status}' in done.stdout
    assert int(count.read_text()) == calls


def test_stopping_a_process_kills_only_the_matches(live: Live, stub: Callable[[str, str], None]) -> None:
    """The ps scan kills the processes whose line matches the pattern and leaves the rest."""
    stub(
        'ps',
        'echo "  $(cat victim) root 9000 S    python3 /media/fat/party-line/rt4k.py watch"\n'
        'echo "  $(cat bystander) root 100 S    sleep 30"\n',
    )
    done = live(
        'sleep 30 &\necho $! >victim\nsleep 30 &\necho $! >bystander\n'
        'stop_process "$WATCH_RUNNING"\nwait "$(cat victim)" 2>/dev/null || true\n'
        'kill -0 "$(cat victim)" 2>/dev/null && echo victim-alive || echo victim-dead\n'
        'kill -0 "$(cat bystander)" 2>/dev/null && echo bystander-alive || echo bystander-dead\n'
        'kill "$(cat bystander)"\n'
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == ['victim-dead', 'bystander-alive']


WATCH_LINE = 'python3 /media/fat/party-line/rt4k.py watch'


def test_the_watcher_is_found_only_as_the_wrapper_starts_it(live: Live, stub: Callable[[str, str], None]) -> None:
    """The launcher's own command line is the watcher; a once-only run, an editor and a truncated line are not."""
    stub(
        'ps',
        f'echo "  123 root 9000 S    {WATCH_LINE}"\n'
        f'echo "  124 root 9000 S    {WATCH_LINE} --once"\n'
        'echo "  125 root 9000 S    vi /media/fat/party-line/rt4k.py"\n'
        f'echo "  126 root 9000 S    {WATCH_LINE[:-6]}"\n'
        'echo "  127 root 9000 S    sh install.sh --with-watcher python3 /media/fat/party-line/rt4k.py watch x"\n'
        'echo "  128 root 9000 S    python3 -m party_line watch"\n',
    )
    done = live('ps w | grep "$WATCH_RUNNING" | while read -r pid _; do echo "$pid"; done\n')
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == ['123']


def test_the_startup_block_looks_for_the_same_watcher_as_the_installer() -> None:
    """The boot-time check and the installer's stop use one pattern."""
    pattern = re.search(r"^WATCH_RUNNING='(.*)'$", (ROOT / 'install.sh').read_text(encoding='utf-8'), re.M)
    assert pattern is not None
    block = (ROOT / 'mister' / 'user-startup.watch.sh').read_text(encoding='utf-8')
    assert f"grep -q '{pattern.group(1)}'" in block


def test_going_live_waits_before_starting_the_new_watcher(
    live: Live, tmp_path: Path, stub: Callable[[str, str], None]
) -> None:
    """The new watcher starts once the old one is gone, and not while it is still exiting."""
    (tmp_path / 'dest').mkdir()
    (tmp_path / 'dest' / 'rt4k').write_text(f'echo started >>{tmp_path}/started\n')
    stub('sleep', 'exit 0\n')
    stub('udevadm', 'exit 0\n')
    stub('ps', PS_MATCHING_UNTIL.format(count=tmp_path / 'ps.count', until=2))
    done = live('go_live\n')
    assert done.returncode == 0, done.stderr
    assert 'not starting another' not in done.stdout
    deadline = time.monotonic() + 10
    while not (tmp_path / 'started').exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert (tmp_path / 'started').exists()


def test_the_watcher_starts_in_a_session_of_its_own(
    live: Live, tmp_path: Path, stub: Callable[[str, str], None]
) -> None:
    """The Scripts menu's console takes the session of the script with it, so the watcher must not be in that one."""
    (tmp_path / 'dest').mkdir()
    (tmp_path / 'dest' / 'rt4k').write_text(
        f'read -r _ _ _ _ _ sid _ </proc/$$/stat\necho "$sid" >{tmp_path}/sid.new\nmv {tmp_path}/sid.new {tmp_path}/sid\n'
    )
    stub('udevadm', 'exit 0\n')
    stub('ps', 'exit 0\n')
    done = live('go_live\n')
    assert done.returncode == 0, done.stderr
    deadline = time.monotonic() + 10
    while not (tmp_path / 'sid').exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert int((tmp_path / 'sid').read_text()) != os.getsid(0)


def test_going_live_will_not_start_a_second_watcher(
    live: Live, tmp_path: Path, stub: Callable[[str, str], None]
) -> None:
    """If the old watcher is still there after the wait, the new one is not started, and it says so."""
    (tmp_path / 'dest').mkdir()
    (tmp_path / 'dest' / 'rt4k').write_text(f'echo started >>{tmp_path}/started\n')
    stub('sleep', 'exit 0\n')
    stub('ps', PS_MATCHING_UNTIL.format(count=tmp_path / 'ps.count', until=999))
    done = live('go_live\n')
    assert done.returncode == 0, done.stderr
    assert 'still running; not starting another' in done.stdout
    assert not (tmp_path / 'started').exists()


def test_going_live_stops_a_v1_watcher_and_its_helper(
    live: Live, tmp_path: Path, stub: Callable[[str, str], None]
) -> None:
    """When v1's watcher block was removed, its still-running shell and inotifywait are stopped too."""
    (tmp_path / 'dest').mkdir()
    (tmp_path / 'dest' / 'rt4k').write_text('exit 0\n')
    stub('sleep', 'exit 0\n')
    stub(
        'ps',
        'echo "  $(cat v1) root 100 S    /bin/sh /media/fat/retrothink/rt4k-dv1-watch.sh"\n'
        'echo "  $(cat editor) root 100 S    vi /media/fat/retrothink/rt4k-dv1-watch.sh"\n'
        'echo "  $(cat editors) root 100 S    vi a.sh /media/fat/retrothink/rt4k-dv1-watch.sh"\n'
        'echo "  $(cat bare) root 100 S    sh /media/fat/retrothink/rt4k-dv1-watch.sh"\n'
        'echo "  $(cat helper) root 100 S    inotifywait -q -m -e close_write --format %f /tmp"\n'
        'echo "  $(cat other) root 100 S    inotifywait -m /somewhere/else"\n',
    )
    done = live(
        'tail -f /dev/null >/dev/null 2>&1 &\necho $! >editors\ntail -f /dev/null >/dev/null 2>&1 &\necho $! >bare\n'
        'tail -f /dev/null >/dev/null 2>&1 &\necho $! >editor\ntail -f /dev/null >/dev/null 2>&1 &\necho $! >v1\ntail -f /dev/null >/dev/null 2>&1 &\necho $! >helper\ntail -f /dev/null >/dev/null 2>&1 &\necho $! >other\n'
        'V1_WATCHER=1\nWITH_WATCHER=0\ngo_live\n'
        'for name in v1 bare helper; do wait "$(cat $name)" 2>/dev/null || true; done\n'
        'for name in v1 bare helper other editor editors; do kill -0 "$(cat $name)" 2>/dev/null && echo "$name-alive" || echo "$name-dead"; done\n'
        'kill "$(cat other)" "$(cat editor)" "$(cat editors)" 2>/dev/null || true\n'
    )
    assert done.returncode == 0, done.stderr
    assert 'earlier version' in done.stdout
    assert done.stdout.split()[-6:] == [
        'v1-dead',
        'bare-dead',
        'helper-dead',
        'other-alive',
        'editor-alive',
        'editors-alive',
    ]


@pytest.mark.parametrize('args', [[], ['--with-watcher'], ['--uninstall']])
def test_a_file_with_a_nul_byte_is_refused_untouched(install: Install, card: Path, args: list[str]) -> None:
    """Shells' tools disagree about where a line ends at a NUL, so such a file is refused, not edited."""
    original = (
        b'#!/bin/sh\na\x00b\n'
        + UDEV_OPEN.encode()
        + b'\nbody\n'
        + UDEV_CLOSE.encode()
        + b'\nuser line\nzaparoo start\n'
    )
    (card / 'linux' / 'user-startup.sh').write_bytes(original)
    done = install(*args)
    assert done.returncode != 0
    assert 'NUL' in done.stderr
    assert startup_bytes(card) == original
    assert [path.name for path in (card / 'linux').iterdir()] == ['user-startup.sh']
    assert not (card / 'party-line').exists()


@pytest.mark.parametrize(('ids', 'warned'), [(['6001'], False), (['6001', '7523'], False), (['6001', '6001'], True)])
def test_a_second_adapter_with_the_same_chip_is_warned_about(
    live: Live, tmp_path: Path, ids: list[str], warned: bool
) -> None:
    """Two FT232R devices are warned about; one, or one beside another kind of adapter, is not."""
    for number, product in enumerate(ids):
        usb = tmp_path / 'usb' / str(number)
        (usb / 'interface' / 'port').mkdir(parents=True)
        (usb / 'idVendor').write_text('0403\n')
        (usb / 'idProduct').write_text(f'{product}\n')
        entry = tmp_path / 'tty' / f'ttyUSB{number}'
        entry.mkdir(parents=True)
        (entry / 'device').symlink_to(usb / 'interface' / 'port')
    done = live('warn_second_adapter\n')
    assert done.returncode == 0, done.stderr
    assert ('WARNING: 2 USB serial devices' in done.stdout) == warned


@pytest.fixture(name='packed', scope='module')
def _packed(tmp_path_factory: pytest.TempPathFactory) -> bytes:
    """The one-file installer, built from a copy of the tree."""
    tree = tmp_path_factory.mktemp('tree')
    for name in ('install.sh', 'LICENSE'):
        shutil.copy(ROOT / name, tree)
    for name in ('mister', 'party_line', 'utils'):
        shutil.copytree(ROOT / name, tree / name, ignore=shutil.ignore_patterns('__pycache__'))
    subprocess.run(['sh', str(tree / 'utils' / 'build-installer.sh')], check=True, capture_output=True)  # nosec B603 B607
    return (tree / 'dist' / 'party-line.sh').read_bytes()


@pytest.fixture(name='menu')
def _menu(shell: list[str], bin_dir: Optional[str], packed: bytes, card: Path, tmp_path: Path) -> Install:
    """Run the one-file installer from the card's Scripts folder, all of it or its first `size` bytes."""

    def run(*args: str, size: Optional[int] = None) -> subprocess.CompletedProcess[str]:
        script = card / 'Scripts' / 'party-line.sh'
        script.parent.mkdir(exist_ok=True)
        script.write_bytes(packed[:size])
        (tmp_path / 'tmp').mkdir(exist_ok=True)
        env = {'PARTY_LINE_FAT': str(card), 'PATH': bin_dir or '/usr/bin:/bin', 'TMPDIR': str(tmp_path / 'tmp')}
        return subprocess.run(  # nosec B603
            [*shell, str(script), *args], env=env, capture_output=True, text=True, check=False, timeout=60
        )

    return run


def test_the_one_file_installer_installs_what_the_repository_does(
    menu: Install, install: Install, card: Path, tmp_path: Path
) -> None:
    """It gives the same files as install.sh, passes options on, and leaves nothing in the temporary folder."""

    def files() -> dict[str, bytes]:
        return {
            str(path.relative_to(card)): path.read_bytes()
            for path in card.rglob('*')
            if path.is_file() and path.parent.name != 'Scripts'
        }

    done = menu('--with-watcher')
    assert done.returncode == 0, done.stderr
    assert f'installed Party Line {__version__} to ' in done.stdout
    packed = files()
    assert menu('--uninstall').returncode == 0
    assert startup_bytes(card) == STOCK.encode()
    assert install('--with-watcher').returncode == 0
    assert files() == packed
    assert not list((tmp_path / 'tmp').iterdir())


def test_the_one_file_installer_passes_a_failure_on(menu: Install, tmp_path: Path) -> None:
    """An option install.sh refuses gives its exit status, and the temporary folder is still emptied."""
    assert menu('--nope').returncode == 2
    assert not list((tmp_path / 'tmp').iterdir())


@pytest.mark.parametrize('left', [0.0, 0.5, 0.99])
def test_a_cut_short_installer_is_refused(menu: Install, packed: bytes, card: Path, left: float) -> None:
    """A download that stopped part way through its payload changes nothing and says to download it again."""
    start = packed.index(b'\n__PAYLOAD__\n') + len(b'\n__PAYLOAD__\n')
    done = menu(size=start + int((len(packed) - start) * left))
    assert done.returncode == 1
    assert 'download it again' in done.stderr
    assert startup_bytes(card) == STOCK.encode()
    assert not (card / 'party-line').exists()


@pytest.fixture(name='on_terminal')
def _on_terminal(
    shell: list[str], packed: bytes, card: Path, tmp_path: Path, stub: Callable[[str, str], None]
) -> Install:
    """Run the one-file installer where `tty` says `name`; its waits only leave a line on stdout."""
    if shell[0] == 'busybox':
        pytest.skip('busybox sh runs its own tty and sleep, so stubs cannot stand in for them')

    def run(*args: str, name: str, cut: int = 0) -> subprocess.CompletedProcess[str]:
        script = tmp_path / 'party-line.sh'
        script.write_bytes(packed[: len(packed) - cut])
        stub('tty', f'echo {name}\n')
        stub('sleep', 'echo "waited $1 s"\n')
        env = {'PARTY_LINE_FAT': str(card), 'PATH': f'{tmp_path / "stubs"}:/usr/bin:/bin'}
        return subprocess.run(  # nosec B603
            [*shell, str(script), *args], env=env, capture_output=True, text=True, check=False, timeout=60
        )

    return run


HELD = '\nThis closes in 15 seconds.\nwaited 15 s\n'


def test_the_menus_console_is_held(on_terminal: Install) -> None:
    """On a console the messages stay up for a while after the last one."""
    done = on_terminal(name='/dev/tty2')
    assert done.returncode == 0, done.stderr
    assert 'installed Party Line' in done.stdout
    assert done.stdout.endswith(HELD)


def test_a_failure_is_held_on_the_console_too(on_terminal: Install) -> None:
    """A refused option and a damaged file are shown as long, and keep their exit status."""
    refused = on_terminal('--nope', name='/dev/tty2')
    assert (refused.returncode, refused.stdout.endswith(HELD)) == (2, True)
    damaged = on_terminal(name='/dev/tty2', cut=1000)
    assert (damaged.returncode, damaged.stdout.endswith(HELD)) == (1, True)
    assert 'download it again' in damaged.stderr


@pytest.mark.parametrize('name', ['/dev/pts/0', '/dev/ttyS0', 'not a tty'])
def test_nothing_waits_over_ssh(on_terminal: Install, name: str) -> None:
    """Only a console of the MiSTer's own screen closes with the script."""
    done = on_terminal(name=name)
    assert done.returncode == 0, done.stderr
    assert 'waited' not in done.stdout
