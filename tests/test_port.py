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
from typing import Optional

import pytest

from party_line import port

_NULL = '1:3'  # /dev/null: a character device every Linux box has, so a symlink to it passes the node check.

Builder = Callable[..., None]


@pytest.fixture(name='sysfs')
def _sysfs(tmp_path: Path) -> Builder:
    """Return a function that adds a tty to the empty fake /dev and /sys/class/tty the isolation fixture made."""
    dev = Path(port.DEV)
    sys_tty = Path(port.SYS_TTY)
    usb = tmp_path / 'usb'
    usb.mkdir()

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


@pytest.mark.parametrize('rate', [123456, 115200])
def test_set_baud_refuses_a_rate_the_package_does_not_use(tty: int, rate: int) -> None:
    """An unsupported rate is a PortError, not a KeyError."""
    with pytest.raises(port.PortError, match=str(rate)):
        port.set_baud(tty, rate)


def test_set_baud_discards_input_but_not_output(tty: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """A command written just before the switch must still go out at the old speed."""
    flushed = []
    monkeypatch.setattr(port.termios, 'tcflush', lambda fd, queue: flushed.append(queue))
    port.set_baud(tty, 1000000)
    assert flushed == [termios.TCIFLUSH]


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
    """Point /proc at a directory that lists only this process; the lock is already under tmp_path."""
    proc = tmp_path / 'proc'
    proc.mkdir()
    (proc / str(os.getpid())).mkdir()
    monkeypatch.setattr(port, 'PROC', str(proc))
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
    """A staging directory left by an earlier crash of this pid does not block the claim."""
    _hold(locks, 4242, alive=False)
    leftover = locks / f'rt4k-serial.lock.{os.getpid()}.new'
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
    assert len(_leftovers(locks)) == 1
    assert _leftovers(locks)[0].endswith('.stale')


def test_take_lock_steals_twice_though_the_first_copy_could_not_be_deleted(locks: Path) -> None:
    """Each steal moves the lock to a name of its own, so an undeletable copy never blocks the next one."""
    lock = _hold(locks, 4242, alive=False)
    (lock / 'junk').write_text('x')
    assert port.take_lock(0) is True
    port.drop_lock()
    _hold(locks, 4343, alive=False)
    assert port.take_lock(0) is True
    assert port.lock_holder() == os.getpid()
    assert len(_leftovers(locks)) == 1


def test_take_lock_puts_back_a_live_lock_it_moved_by_mistake(locks: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Another tool replaced the stale lock between the check and the steal: its live lock goes back."""
    lock = _hold(locks, 4242, alive=False)
    real_rename = os.rename
    calls = []

    def rename(source: str, target: str) -> None:
        calls.append((source, target))
        if len(calls) == 1:
            (lock / 'pid').unlink()
            lock.rmdir()
            _hold(locks, 4343)
        real_rename(source, target)

    monkeypatch.setattr(port.os, 'rename', rename)
    assert port.take_lock(0) is False
    assert port.lock_holder() == 4343
    assert calls[1] == (calls[0][1], calls[0][0])
    assert _leftovers(locks) == []


_swap_cases = {
    'same_pid_text': {'pid': 4242, 'old_age': 0},
    'empty_directory': {'pid': None, 'old_age': 60},
}


@pytest.mark.parametrize('case', _swap_cases.values(), ids=_swap_cases.keys())
def test_take_lock_puts_back_a_fresh_lock_that_looks_like_the_stale_one(
    locks: Path, monkeypatch: pytest.MonkeyPatch, case: dict
) -> None:
    """A different directory with the same pid text (or none) is not the one judged stale: it is put back."""
    if case['pid'] is None:
        Path(port.LOCK).mkdir()
        stamp = time.time() - case['old_age']
        os.utime(port.LOCK, (stamp, stamp))
    else:
        _hold(locks, case['pid'], alive=False)
    real_rename = os.rename
    calls = []

    def rename(source: str, target: str) -> None:
        calls.append((source, target))
        if len(calls) == 1:
            real_rename(port.LOCK, str(locks / 'moved-by-the-other-tool'))
            if case['pid'] is None:
                Path(port.LOCK).mkdir()
            else:
                _hold(locks, case['pid'], alive=False)
        real_rename(source, target)

    monkeypatch.setattr(port.os, 'rename', rename)
    assert port.take_lock(0) is False
    assert os.path.isdir(port.LOCK)
    assert calls[1] == (calls[0][1], calls[0][0])
    assert _leftovers(locks) == []


def test_take_lock_puts_back_an_empty_lock_that_is_fresh_though_it_has_the_inode_judged_stale(
    locks: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A filesystem that reuses an inode could show a new empty claim as the old one: its age gives it away."""
    Path(port.LOCK).mkdir()
    stamp = time.time() - 60
    os.utime(port.LOCK, (stamp, stamp))
    real_rename = os.rename
    calls = []

    def rename(source: str, target: str) -> None:
        calls.append((source, target))
        if len(calls) == 1:
            os.utime(port.LOCK)
        real_rename(source, target)

    monkeypatch.setattr(port.os, 'rename', rename)
    assert port.take_lock(0) is False
    assert os.path.isdir(port.LOCK)
    assert calls[1] == (calls[0][1], calls[0][0])
    assert _leftovers(locks) == []


def test_take_lock_does_not_rename_over_an_empty_directory_that_took_the_path(
    locks: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """rename(2) would replace an empty directory, so a claimant's fresh mkdir is never renamed over."""
    lock = _hold(locks, 4242, alive=False)
    real_rename = os.rename
    calls = []

    def rename(source: str, target: str) -> None:
        calls.append(source)
        if len(calls) == 1:
            (lock / 'pid').unlink()
            lock.rmdir()
            _hold(locks, 4343)
            real_rename(source, target)
            Path(port.LOCK).mkdir()
        else:
            real_rename(source, target)

    monkeypatch.setattr(port.os, 'rename', rename)
    assert port.take_lock(0) is False
    assert os.listdir(port.LOCK) == []
    (kept,) = _leftovers(locks)
    assert (locks / kept / 'pid').read_text() == '4343'
    assert len(calls) == 1


def test_take_lock_leaves_a_live_lock_it_cannot_put_back(locks: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """If the lock path was taken again meanwhile, the moved live lock is kept, never deleted."""
    lock = _hold(locks, 4242, alive=False)
    real_rename = os.rename
    calls = []

    def rename(source: str, target: str) -> None:
        calls.append(source)
        if len(calls) == 1:
            (lock / 'pid').unlink()
            lock.rmdir()
            _hold(locks, 4343)
            real_rename(source, target)
            _hold(locks, 4444)
        else:
            real_rename(source, target)

    monkeypatch.setattr(port.os, 'rename', rename)
    assert port.take_lock(0) is False
    assert port.lock_holder() == 4444
    (kept,) = _leftovers(locks)
    assert (locks / kept / 'pid').read_text() == '4343'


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


def _start(locks: Path, pid: int, ticks: str) -> None:
    """Say in /proc that a process, whose name holds a space and a parenthesis, started so many ticks after boot."""
    fields = ['S', *(['0'] * 18), ticks, '0']
    (locks / 'proc' / str(pid)).mkdir(exist_ok=True)
    (locks / 'proc' / str(pid) / 'stat').write_text(f'{pid} (a) b) {" ".join(fields)}\n')


def _claimed_by(locks: Path, monkeypatch: pytest.MonkeyPatch, pid: int, ticks: str) -> None:
    """Take the lock as a process with this pid and start time, and leave it held."""
    _start(locks, pid, ticks)
    with monkeypatch.context() as patch:
        patch.setattr(port.os, 'getpid', lambda: pid)
        assert port.take_lock(0) is True


def test_a_lock_whose_pid_was_given_to_another_process_is_stale(locks: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A killed run leaves its lock, and its pid goes to another process: the lock is held until then, and then taken."""
    _claimed_by(locks, monkeypatch, 4242, '100')
    assert port.lock_holder() == 4242
    assert port.take_lock(0) is False
    _start(locks, 4242, '200')
    assert port.lock_holder() is None
    assert port.take_lock(0) is True
    assert port.lock_holder() == os.getpid()
    assert _leftovers(locks) == []


@pytest.mark.parametrize('stat', [None, '', '4242 (a) S 0'], ids=['missing', 'empty', 'short'])
def test_a_holder_whose_start_cannot_be_read_is_left_alone(
    locks: Path, monkeypatch: pytest.MonkeyPatch, stat: Optional[str]
) -> None:
    """Not knowing when the holder started is no reason to take its lock."""
    _claimed_by(locks, monkeypatch, 4242, '100')
    path = locks / 'proc' / '4242' / 'stat'
    path.unlink()
    if stat is not None:
        path.write_text(stat)
    assert port.take_lock(0) is False
    assert port.lock_holder() == 4242


def test_a_note_about_another_lock_says_nothing_about_this_one(locks: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Another tool, which leaves no note, claims with a pid a killed run of this package had: its lock is live."""
    _claimed_by(locks, monkeypatch, 4242, '100')
    os.rename(port.LOCK, locks / 'the-old-lock')  # kept, so that its inode is not given to the new one
    _start(locks, 4242, '200')
    _hold(locks, 4242, alive=False)
    assert port.take_lock(0) is False
    assert port.lock_holder() == 4242


def test_the_lock_holds_only_its_pid(locks: Path) -> None:
    """A tool that shares the lock clears a stale one with rmdir, so nothing but `pid` may be in it."""
    _start(locks, os.getpid(), '100')
    assert port.take_lock(0) is True
    assert os.listdir(port.LOCK) == ['pid']
    assert (Path(port.LOCK) / 'pid').read_text() == str(os.getpid())
    assert Path(f'{port.LOCK}-holder').exists()
    port.drop_lock()
    assert not Path(port.LOCK).exists()


def test_a_note_that_cannot_be_written_does_not_stop_the_claim(locks: Path) -> None:
    """The lock is taken all the same, and judged by its pid alone."""
    _start(locks, os.getpid(), '100')
    Path(f'{port.LOCK}-holder').mkdir()
    assert port.take_lock(0) is True
    assert port.lock_holder() == os.getpid()
    port.drop_lock()
    assert not Path(port.LOCK).exists()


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


def test_take_lock_survives_a_clock_that_crosses_the_deadline_between_reads(locks: Path) -> None:
    """The time left is read once per turn, so sleep never gets a negative value."""
    _hold(locks, 4242)
    ticks = iter(x / 10 for x in range(100))

    def sleep(seconds: float) -> None:
        assert seconds > 0

    assert port.take_lock(0.15, _sleep=sleep, _now=lambda: next(ticks)) is False
    assert _leftovers(locks) == []


def test_take_lock_raises_when_it_cannot_stage_its_directory(locks: Path) -> None:
    """A lock that cannot be built is an error that says why, not a lock someone else holds."""
    stage = locks / f'rt4k-serial.lock.{os.getpid()}.new'
    stage.mkdir()
    (stage / 'junk').write_text('x')
    with pytest.raises(port.PortError, match='could not be created'):
        port.take_lock(0)
    assert not os.path.lexists(port.LOCK)


def test_take_lock_waits_no_longer_than_asked(locks: Path, clock: Clock) -> None:
    """With a live holder the wait ends at wait_s, to within one poll."""
    _hold(locks, 4242)
    assert port.take_lock(2.0, _sleep=clock.sleep, _now=clock.monotonic) is False
    assert 2.0 <= clock.now <= 2.5
    assert _leftovers(locks) == []


def test_take_lock_waiting_interrupted_leaves_no_staging_folder(locks: Path) -> None:
    """Ctrl-C during the wait passes through, and the folder the lock was built in is removed."""
    _hold(locks, 4242)

    def interrupted(_seconds: float) -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        port.take_lock(90.0, _sleep=interrupted)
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
def test_drop_lock_frees_the_path_before_deleting(locks: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The lock is renamed away first, so no empty lock directory is ever visible at the lock path."""
    assert port.take_lock(0) is True
    real_remove = os.remove
    seen = []

    def remove(path: str) -> None:
        seen.append(os.path.lexists(port.LOCK))
        real_remove(path)

    monkeypatch.setattr(port.os, 'remove', remove)
    port.drop_lock()
    assert seen == [False]
    assert _leftovers(locks) == []


@pytest.mark.usefixtures('locks')
def test_lock_holder_is_none_for_a_lock_whose_owner_is_unknown() -> None:
    """A fresh directory with no pid is held (take_lock refuses it) but has no pid to report."""
    Path(port.LOCK).mkdir()
    assert port.lock_holder() is None
    assert port.take_lock(0) is False


@pytest.mark.usefixtures('locks')
def test_drop_lock_without_a_lock_does_nothing() -> None:
    """Dropping a lock that was never taken is not an error."""
    port.drop_lock()
    assert not os.path.lexists(port.LOCK)


def test_drop_lock_leaves_the_lock_when_it_cannot_move_it(locks: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed rename leaves the lock where it was, and drop_lock does not raise."""
    assert port.take_lock(0) is True

    def rename(source: str, target: str) -> None:
        raise OSError(errno.EACCES, 'Permission denied', source, None, target)

    monkeypatch.setattr(port.os, 'rename', rename)
    port.drop_lock()
    assert port.lock_holder() == os.getpid()
    assert _leftovers(locks) == []


def test_take_lock_keeps_a_live_lock_when_the_rename_back_fails(locks: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """If putting the moved lock back fails, the copy stays under its aside name and nothing raises."""
    lock = _hold(locks, 4242, alive=False)
    real_rename = os.rename
    calls = []

    def rename(source: str, target: str) -> None:
        calls.append(source)
        if len(calls) == 1:
            (lock / 'pid').unlink()
            lock.rmdir()
            _hold(locks, 4343)
            real_rename(source, target)
        else:
            raise OSError(errno.EIO, 'Input/output error')

    monkeypatch.setattr(port.os, 'rename', rename)
    assert port.take_lock(0) is False
    (kept,) = _leftovers(locks)
    assert (locks / kept / 'pid').read_text() == '4343'
