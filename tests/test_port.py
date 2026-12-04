"""Tests for finding, opening and locking the serial port."""

from __future__ import annotations

import errno
import os
import pty
import termios
import time
from pathlib import Path
from typing import Callable
from typing import Iterator

import pytest

from party_line import port

_NULL = '1:3'  # /dev/null: a character device every Linux box has, so a symlink to it passes the node check.

Builder = Callable[..., None]


@pytest.fixture(name='sysfs')
def _sysfs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Builder:
    """Point the module at an empty fake /dev and /sys/class/tty; return a function that adds a tty to them."""
    dev = tmp_path / 'dev'
    sys_tty = tmp_path / 'sys-tty'
    usb = tmp_path / 'usb'
    dev.mkdir()
    sys_tty.mkdir()
    usb.mkdir()
    monkeypatch.setattr(port, 'DEV', str(dev))
    monkeypatch.setattr(port, 'SYS_TTY', str(sys_tty))

    def add(name: str, vid: str = '0403', pid: str = '6001', majmin: str = _NULL, nodes: tuple = ()) -> None:
        """Add a tty to the fake sysfs; make a /dev symlink to /dev/null for each name in nodes."""
        device = usb / name / 'interface' / name
        device.mkdir(parents=True)
        (usb / name / 'idVendor').write_text(vid + '\n')
        (usb / name / 'idProduct').write_text(pid + '\n')
        entry = sys_tty / name
        entry.mkdir()
        (entry / 'dev').write_text(majmin + '\n')
        (entry / 'device').symlink_to(device)
        for node in nodes:
            (dev / node).symlink_to('/dev/null')

    return add


def test_find_tty_prefers_the_renamed_node(sysfs: Builder) -> None:
    """The renamed node wins over the kernel name, without a warning."""
    sysfs('ttyUSB0', nodes=('ttyUSB0', 'rt4k-serial'))
    assert port.find_tty() == (os.path.join(port.DEV, 'rt4k-serial'), None)


def test_find_tty_warns_when_only_the_kernel_name_exists(sysfs: Builder) -> None:
    """Only the kernel name: it is returned, with a warning that names it."""
    sysfs('ttyUSB0', nodes=('ttyUSB0',))
    path, warning = port.find_tty()
    assert path == os.path.join(port.DEV, 'ttyUSB0')
    assert warning is not None
    assert 'ttyUSB0' in warning


_ignored_cases = {
    'other_vendor': {'vid': '0404', 'pid': '6001', 'majmin': _NULL},
    'other_product': {'vid': '0403', 'pid': '6014', 'majmin': _NULL},
    'other_major_minor': {'vid': '0403', 'pid': '6001', 'majmin': '1:5'},
}


@pytest.mark.parametrize('case', _ignored_cases.values(), ids=_ignored_cases.keys())
def test_find_tty_ignores_a_tty_that_is_not_the_unit(sysfs: Builder, case: dict) -> None:
    """Another vendor, another product, or a node with another major:minor is not the unit."""
    sysfs('ttyUSB0', nodes=('ttyUSB0', 'rt4k-serial'), **case)
    assert port.find_tty() == (None, None)


def test_find_tty_skips_a_tty_it_cannot_read(sysfs: Builder, tmp_path: Path) -> None:
    """A tty whose dev file is not major:minor is skipped."""
    sysfs('ttyUSB0', nodes=('ttyUSB0',))
    (tmp_path / 'sys-tty' / 'ttyUSB0' / 'dev').write_text('garbage\n')
    assert port.find_tty() == (None, None)


def test_find_tty_ignores_other_kinds_of_tty(sysfs: Builder) -> None:
    """Only ttyUSB* names are looked at."""
    sysfs('tty0', nodes=('tty0',))
    assert port.find_tty() == (None, None)


@pytest.mark.usefixtures('sysfs')
def test_find_tty_with_no_ttys_finds_nothing() -> None:
    """An empty sysfs finds nothing."""
    assert port.find_tty() == (None, None)


def test_find_tty_with_a_missing_dev_node_finds_nothing(sysfs: Builder) -> None:
    """A tty with no node in /dev finds nothing."""
    sysfs('ttyUSB0')
    assert port.find_tty() == (None, None)


def test_find_tty_without_sysfs_finds_nothing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A missing sysfs directory finds nothing."""
    monkeypatch.setattr(port, 'SYS_TTY', str(tmp_path / 'absent'))
    assert port.find_tty() == (None, None)


@pytest.fixture(name='tty')
def _tty() -> Iterator[int]:
    """A descriptor for the slave side of a pty, opened as the package opens the port."""
    master, slave = pty.openpty()
    fd = port.open_tty(os.ttyname(slave))
    yield fd
    os.close(fd)
    os.close(slave)
    os.close(master)


_baud_cases = {
    'run': {'rate': 2000000, 'speed': termios.B2000000},
    'transfer': {'rate': 1000000, 'speed': termios.B1000000},
    'fallback': {'rate': 500000, 'speed': termios.B500000},
    'initial': {'rate': 115200, 'speed': termios.B115200},
}


def test_open_tty_returns_a_non_blocking_descriptor(tty: int) -> None:
    """The descriptor is non-blocking read/write."""
    assert os.get_blocking(tty) is False


@pytest.mark.parametrize('case', _baud_cases.values(), ids=_baud_cases.keys())
def test_set_baud_sets_the_speed_and_8n1_with_hardware_flow_control(tty: int, case: dict) -> None:
    """Each rate the package uses is applied, 8N1, CRTSCTS, no HUPCL, reads that do not wait."""
    port.set_baud(tty, case['rate'])
    iflag, oflag, cflag, lflag, ispeed, ospeed, cc = termios.tcgetattr(tty)
    assert (iflag, oflag, lflag) == (0, 0, 0)
    assert (ispeed, ospeed) == (case['speed'], case['speed'])
    assert cflag & termios.CSIZE == termios.CS8
    assert cflag & (termios.PARENB | termios.CSTOPB | termios.HUPCL) == 0
    assert cflag & termios.CRTSCTS
    assert (cc[termios.VMIN], cc[termios.VTIME]) == (0, 0)


def test_set_baud_refuses_a_rate_it_has_no_constant_for(tty: int) -> None:
    """An unsupported rate is a PortError, not a KeyError."""
    with pytest.raises(port.PortError, match='123456'):
        port.set_baud(tty, 123456)


def test_set_baud_turns_a_termios_error_into_a_port_error() -> None:
    """A descriptor termios rejects (here a closed one) is a PortError."""
    master, slave = pty.openpty()
    os.close(master)
    os.close(slave)
    with pytest.raises(port.PortError, match='Bad file descriptor'):
        port.set_baud(slave, 2000000)


class Clock:
    """A clock whose sleep advances it, so waits cost no time."""

    def __init__(self) -> None:
        """Start at zero, with nothing to do on a sleep."""
        self.now = 0.0
        self.on_sleep: Callable[[], None] = lambda: None

    def monotonic(self) -> float:
        """The current time."""
        return self.now

    def sleep(self, seconds: float) -> None:
        """Advance the clock, then run the test's hook."""
        self.now += seconds
        self.on_sleep()


@pytest.fixture(name='clock')
def _clock() -> Clock:
    return Clock()


@pytest.fixture(name='locks')
def _locks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the lock at a temporary path and /proc at a directory that lists only this process."""
    proc = tmp_path / 'proc'
    proc.mkdir()
    (proc / str(os.getpid())).mkdir()
    monkeypatch.setattr(port, 'PROC', str(proc))
    monkeypatch.setattr(port, 'LOCK', str(tmp_path / 'rt4k-serial.lock'))
    return tmp_path


def _hold(locks: Path, pid: int, alive: bool = True) -> Path:
    """Make another process's lock: a directory holding its pid, and a /proc entry if it is alive."""
    lock = Path(port.LOCK)
    lock.mkdir()
    (lock / 'pid').write_text(str(pid))
    if alive:
        (locks / 'proc' / str(pid)).mkdir()
    return lock


def _leftovers(locks: Path) -> list:
    """Anything beside the lock itself that the lock code left in the directory."""
    return sorted(entry.name for entry in locks.iterdir() if entry.name.startswith('rt4k-serial.lock.'))


def test_take_lock_claims_the_port_and_drop_lock_frees_it(locks: Path) -> None:
    """Taking writes this process's pid and leaves nothing else; dropping removes the directory."""
    assert port.take_lock(0) is True
    assert port.lock_holder() == os.getpid()
    assert (Path(port.LOCK) / 'pid').read_text() == str(os.getpid())
    assert _leftovers(locks) == []
    port.drop_lock()
    assert not os.path.lexists(port.LOCK)
    assert port.lock_holder() is None


def test_take_lock_leaves_a_live_holder_alone(locks: Path) -> None:
    """A second taker with no wait gets False, and the first holder's lock is untouched."""
    lock = _hold(locks, 4242)
    assert port.take_lock(0) is False
    assert port.lock_holder() == 4242
    assert (lock / 'pid').read_text() == '4242'
    assert _leftovers(locks) == []


def test_take_lock_steals_the_lock_of_a_pid_that_is_gone(locks: Path) -> None:
    """A holder with no /proc entry is stale: its lock is replaced and the copy deleted."""
    _hold(locks, 4242, alive=False)
    assert port.lock_holder() is None
    assert port.take_lock(0) is True
    assert port.lock_holder() == os.getpid()
    assert _leftovers(locks) == []


def test_take_lock_clears_the_leftovers_of_an_earlier_steal(locks: Path) -> None:
    """A stale copy and a staging directory left by an earlier crash of this pid do not block the steal."""
    _hold(locks, 4242, alive=False)
    for suffix in ('stale', 'new'):
        leftover = locks / f'rt4k-serial.lock.{os.getpid()}.{suffix}'
        leftover.mkdir()
        (leftover / 'pid').write_text('1')
    assert port.take_lock(0) is True
    assert _leftovers(locks) == []


def test_take_lock_survives_junk_inside_a_stale_lock(locks: Path) -> None:
    """The copy of a stale lock that cannot be fully deleted is left behind, and the port is still claimed."""
    lock = _hold(locks, 4242, alive=False)
    (lock / 'junk').write_text('x')
    assert port.take_lock(0) is True
    assert port.lock_holder() == os.getpid()
    assert _leftovers(locks) == [f'rt4k-serial.lock.{os.getpid()}.stale']


_empty_cases = {
    'one_second_old_is_held': {'age': 1, 'taken': False},
    'just_inside_the_grace_is_held': {'age': 4, 'taken': False},
    'six_seconds_old_is_stolen': {'age': 6, 'taken': True},
}


@pytest.mark.parametrize('case', _empty_cases.values(), ids=_empty_cases.keys())
def test_take_lock_gives_an_empty_lock_directory_a_grace_period(locks: Path, case: dict) -> None:
    """A directory with no pid yet may be another tool between mkdir and writing its pid."""
    lock = Path(port.LOCK)
    lock.mkdir()
    stamp = time.time() - case['age']
    os.utime(lock, (stamp, stamp))
    assert port.take_lock(0) is case['taken']
    assert port.lock_holder() == (os.getpid() if case['taken'] else None)
    assert _leftovers(locks) == []


@pytest.mark.usefixtures('locks')
def test_take_lock_treats_an_unreadable_pid_file_as_empty() -> None:
    """A pid file that is not a number is held while fresh, like a missing one."""
    lock = Path(port.LOCK)
    lock.mkdir()
    (lock / 'pid').write_text('not a pid')
    assert port.take_lock(0) is False


def test_take_lock_treats_a_dangling_symlink_as_held(locks: Path) -> None:
    """Something that cannot be inspected at the lock path is never stolen."""
    os.symlink(str(locks / 'nowhere'), port.LOCK)
    assert port.take_lock(0) is False
    assert port.lock_holder() is None


def test_take_lock_gives_way_when_it_loses_the_rename(locks: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Another tool claims the port between the look and the rename: this one reports it busy."""

    def rename(source: str, target: str) -> None:
        assert (source, target) == (f'{port.LOCK}.{os.getpid()}.new', port.LOCK)
        _hold(locks, 4242)
        raise OSError(errno.ENOTEMPTY, 'Directory not empty')

    monkeypatch.setattr(port.os, 'rename', rename)
    assert port.take_lock(0) is False
    assert port.lock_holder() == 4242
    assert _leftovers(locks) == []


def test_take_lock_claims_after_losing_the_steal(locks: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Another tool steals the same stale lock first: its removal is the same result, so this one claims."""
    lock = _hold(locks, 4242, alive=False)
    real_rename = os.rename
    calls = []

    def rename(source: str, target: str) -> None:
        calls.append(source)
        if len(calls) == 1:
            (lock / 'pid').unlink()
            lock.rmdir()
            raise FileNotFoundError(errno.ENOENT, 'No such file or directory')
        real_rename(source, target)

    monkeypatch.setattr(port.os, 'rename', rename)
    assert port.take_lock(0) is True
    assert port.lock_holder() == os.getpid()


def test_take_lock_waits_no_longer_than_asked(locks: Path, clock: Clock) -> None:
    """With a live holder the wait ends at wait_s, to within one poll."""
    _hold(locks, 4242)
    assert port.take_lock(2.0, _sleep=clock.sleep, _now=clock.monotonic) is False
    assert 2.0 <= clock.now <= 2.5
    assert _leftovers(locks) == []


def test_take_lock_takes_the_port_the_moment_it_is_freed(locks: Path, clock: Clock) -> None:
    """A holder that lets go during the wait is replaced at the next poll."""
    lock = _hold(locks, 4242)

    def release() -> None:
        if lock.exists():
            (lock / 'pid').unlink()
            lock.rmdir()

    clock.on_sleep = release
    assert port.take_lock(90.0, _sleep=clock.sleep, _now=clock.monotonic) is True
    assert clock.now <= 0.5
    assert port.lock_holder() == os.getpid()


def test_drop_lock_never_removes_another_processs_lock(locks: Path) -> None:
    """Only the holder's own pid lets drop_lock delete the directory."""
    lock = _hold(locks, 4242)
    port.drop_lock()
    assert (lock / 'pid').read_text() == '4242'


@pytest.mark.usefixtures('locks')
def test_drop_lock_without_a_lock_does_nothing() -> None:
    """Dropping a lock that was never taken is not an error."""
    port.drop_lock()
    assert not os.path.lexists(port.LOCK)
