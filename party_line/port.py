"""The RT4K's serial port: find it, open it, set its speed, and take the lock that keeps two tools off it.

Only what the OS can tell us is used: sysfs for the unit's FT232R, termios for the line settings.
"""

from __future__ import annotations

import os
import stat
import termios
import time
from typing import Callable
from typing import Optional

DEV = '/dev'
LOCK = '/tmp/rt4k-serial.lock'
LOCK_EMPTY_GRACE_S = 5.0
LOCK_POLL_S = 0.25
PROC = '/proc'
RENAMED_NODE = 'rt4k-serial'
SYS_TTY = '/sys/class/tty'
USB_ID = ('0403', '6001')

_BAUDS = {
    500000: termios.B500000,
    1000000: termios.B1000000,
    2000000: termios.B2000000,
}


class PortError(RuntimeError):
    """The port could not be configured."""


class NotFoundError(PortError):
    """The unit's port is not there."""


def _age(path: str) -> float:
    """Seconds since path was last changed; 0 if it cannot be examined, so it is never taken for old."""
    try:
        return time.time() - os.stat(path).st_mtime
    except OSError:
        return 0.0


def _aside(kind: str) -> str:
    """A name beside the lock, unique to this process and moment, for a lock directory about to be deleted."""
    return f'{LOCK}.{os.getpid()}.{time.monotonic_ns()}.{kind}'


def _beside() -> str:
    """The file beside the lock that says when its holder started.

    It is not in the lock's directory: a tool that shares the lock clears a stale one with a bare rmdir, which a file it
    does not know would block for good. It names the claim it is about, so one left behind says nothing about the next.
    """
    return f'{LOCK}-holder'


def _claim(stage: str) -> bool:
    """One attempt to rename the staged lock into place, stealing a stale lock first."""
    observed = _read_pid(LOCK)
    identity = _identity(LOCK)
    if os.path.lexists(LOCK) and _is_stale(observed, identity):
        _steal(observed, identity)
    claimed = False
    # rename(2) replaces an empty target directory without complaint, so the target must be looked at first.
    # What happens between that look and the rename is a known limit: two tools can still both rename.
    if not os.path.lexists(LOCK):
        try:
            os.rename(stage, LOCK)
            claimed = True
        except OSError:
            pass
    return claimed


def _identity(path: str) -> Optional[tuple[int, int]]:
    """Which directory path is: its device and inode, which a rename keeps. None if it cannot be examined."""
    try:
        info = os.stat(path)
    except OSError:
        return None
    return info.st_dev, info.st_ino


def _is_alive(pid: int) -> bool:
    """Whether a process with this pid exists."""
    return os.path.isdir(os.path.join(PROC, str(pid)))


def _is_holding(pid: int, identity: Optional[tuple[int, int]]) -> bool:
    """Whether the process that made the lock is still there: its pid exists and was not given to a later process.

    The second is known only for a lock this package made, from the note `_note_start` left; any other lock, or a note
    or start time that cannot be read, is judged by the pid alone.
    """
    try:
        noted, _, made = _read(_beside()).partition(' ')
    except (OSError, ValueError):
        noted = made = ''
    now = _started(pid)
    reused = now is not None and identity is not None and made == _lock_name(pid, identity) and noted != now
    return _is_alive(pid) and not reused


def _is_judged(aside: str, moved: Optional[int], observed: Optional[int], identity: Optional[tuple[int, int]]) -> bool:
    """Whether the moved-aside lock is the one that was judged stale: same directory, same pid, still gone.

    A copy with no pid must also be older than LOCK_EMPTY_GRACE_S, as a lock judged stale for being empty was.
    """
    same = _identity(aside) == identity and moved == observed
    dead = moved is None and _age(aside) > LOCK_EMPTY_GRACE_S or moved is not None and not _is_holding(moved, identity)
    return same and dead


def _is_stale(pid: Optional[int], identity: Optional[tuple[int, int]]) -> bool:
    """Whether the lock's holder, whose pid was read from it, is gone.

    That is: the pid is not in /proc or is known to be another process's now, or there is no pid and the directory has had time to get one.
    """
    if pid is None:
        return _age(LOCK) > LOCK_EMPTY_GRACE_S
    return not _is_holding(pid, identity)


def _lock_name(pid: int, identity: tuple[int, int]) -> str:
    """One claim of the lock, as the note beside it names it: the holder's pid and which directory the lock is."""
    return f'{pid} {identity[0]} {identity[1]}'


def _node_for(name: str, major: int, minor: int) -> tuple[Optional[str], Optional[str]]:
    """The /dev node for a tty sysfs described, and a warning when it is the kernel name; (None, None) if neither is it."""
    path = None
    warning = None
    renamed = os.path.join(DEV, RENAMED_NODE)
    kernel = os.path.join(DEV, name)
    if _node_is(renamed, major, minor):
        path = renamed
    elif _node_is(kernel, major, minor):
        path = kernel
        warning = (
            f'{kernel} is the kernel name: the udev rule that renames it to {renamed} is not active, '
            'so a tool that scans ttyUSB* ports can change the line settings under a running command'
        )
    return path, warning


def _node_is(path: str, major: int, minor: int) -> bool:
    """Whether path is a character device with this major and minor number."""
    try:
        info = os.stat(path)
    except OSError:
        return False
    return stat.S_ISCHR(info.st_mode) and os.major(info.st_rdev) == major and os.minor(info.st_rdev) == minor


def _note_start() -> None:
    """Note beside the lock this process just took when the process started; without it the pid alone is judged."""
    started = _started(os.getpid())
    identity = _identity(LOCK)
    if started is not None and identity is not None:
        try:
            with open(_beside(), 'w', encoding='ascii') as handle:
                handle.write(f'{started} {_lock_name(os.getpid(), identity)}')
        except OSError:
            pass


def _read(path: str) -> str:
    """Read a small sysfs file."""
    with open(path, encoding='ascii') as handle:
        return handle.read().strip()


def _read_pid(directory: str) -> Optional[int]:
    """The pid in a lock directory, or None if there is no readable one."""
    try:
        return int(_read(os.path.join(directory, 'pid')))
    except (OSError, ValueError):
        return None


def _remove(directory: str) -> None:
    """Delete a lock directory and its pid file; what cannot be deleted is left behind."""
    try:
        os.remove(os.path.join(directory, 'pid'))
    except OSError:
        pass
    try:
        os.rmdir(directory)
    except OSError:
        pass


def _stage() -> str:
    """Build this process's lock directory, pid written, beside the lock where it can be renamed into place.

    Raises:
        OSError: If it cannot be built; whatever was made is removed first.
    """
    stage = f'{LOCK}.{os.getpid()}.new'
    _remove(stage)
    try:
        os.mkdir(stage)
        with open(os.path.join(stage, 'pid'), 'w', encoding='ascii') as handle:
            handle.write(str(os.getpid()))
    except OSError:
        _remove(stage)
        raise
    return stage


def _started(pid: int) -> Optional[str]:
    """When a process started, in clock ticks since boot, or None if that cannot be read."""
    try:
        # The name, in parentheses, may hold spaces and parentheses; the start time is the 20th field after it.
        return _read(os.path.join(PROC, str(pid), 'stat')).rpartition(')')[2].split()[19]
    except (OSError, ValueError, IndexError):
        return None


def _steal(observed: Optional[int], identity: Optional[tuple[int, int]]) -> None:
    """Move a stale lock aside and delete the copy, unless the copy is not the lock that was judged stale.

    Another tool may have stolen the same stale lock and claimed the port between the caller's check and
    this rename, in which case a live lock is what moved. The copy is the one judged stale only if it has
    the same device and inode (a rename keeps them) and still holds the observed pid, whose process is gone.
    If it is not, it is renamed back, unless the lock path has been taken meanwhile, even by an empty
    directory that rename(2) would silently replace: then the copy is left under its aside name, never
    deleted. A lock already gone is the same result. A copy with no pid is also the one judged stale only
    if it is older than LOCK_EMPTY_GRACE_S, which a rename keeps: a filesystem can reuse a freed inode, and
    that alone must not make a fresh claim look like the old one.

    Known limit: from moving the lock aside until it is moved back (and the instant between the check that the
    lock path is still free and the rename back) the lock path is free, so another
    process can claim it and two holders can then coexist, and a crash in that span leaves a live lock
    stranded at its aside name. It takes a holder that died, a second stealer or claimant, and an
    interleaving within a few system calls. A directory lock shared with a mkdir-style claimant has no
    atomic compare-and-swap, which is why the window is narrowed and not closed.

    Args:
        observed: The pid the caller read from the stale lock, None if it had none.
        identity: The device and inode the caller saw at the lock path.
    """
    aside = _aside('stale')
    try:
        os.rename(LOCK, aside)
    except OSError:
        return
    moved = _read_pid(aside)
    if not _is_judged(aside, moved, observed, identity):
        if not os.path.lexists(LOCK):
            try:
                os.rename(aside, LOCK)
            except OSError:
                pass
    else:
        _remove(aside)


def _usb_tty(name: str) -> Optional[tuple[int, int]]:
    """The major and minor number of a tty that is the unit's FT232R, or None for any other tty."""
    entry = os.path.join(SYS_TTY, name)
    usb = os.path.join(entry, 'device', '..', '..')
    try:
        ids = (_read(os.path.join(usb, 'idVendor')), _read(os.path.join(usb, 'idProduct')))
        major, minor = (int(part) for part in _read(os.path.join(entry, 'dev')).split(':'))
    except (OSError, ValueError):
        return None
    return (major, minor) if ids == USB_ID else None


def drop_lock() -> None:
    """Release the port, if this process holds it; another process's lock is never touched."""
    if _read_pid(LOCK) == os.getpid():
        # Renamed away first: an empty directory left at the lock path would count as another tool's
        # half-made lock, and be replaced by its own, which the deletion would then remove.
        aside = _aside('drop')
        try:
            os.rename(LOCK, aside)
        except OSError:
            return
        _remove(aside)


def find_tty() -> tuple[Optional[str], Optional[str]]:
    """Find the unit's tty through sysfs, by its USB vendor and product id.

    The renamed node is preferred: a udev rule makes it so that tools that scan the kernel names
    (ttyUSB*) leave the port alone. Either way the node must be the device sysfs described.

    Returns:
        (path, warning). The warning is set when only the kernel name exists. (None, None) when the
        unit is not there.
    """
    try:
        names = sorted(name for name in os.listdir(SYS_TTY) if name.startswith('ttyUSB'))
    except OSError:
        names = []
    for name in names:
        numbers = _usb_tty(name)
        path, warning = _node_for(name, *numbers) if numbers is not None else (None, None)
        if path is not None:
            return path, warning
    return None, None


def lock_holder() -> Optional[int]:
    """The pid of the process holding the lock.

    Returns:
        The pid, or None when nobody holds the lock, the holder is gone, or the lock has no readable pid
        yet (held, owner unknown: take_lock still treats it as held for LOCK_EMPTY_GRACE_S).
    """
    pid = _read_pid(LOCK)
    return pid if pid is not None and _is_holding(pid, _identity(LOCK)) else None


def open_tty(path: str) -> int:
    """Open the port for reading and writing without making it the controlling terminal.

    Args:
        path: The tty, as find_tty returned it.

    Returns:
        A non-blocking file descriptor; the caller closes it.

    Raises:
        OSError: If the node cannot be opened.
    """
    return os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)


def set_baud(fd: int, rate: int) -> None:
    """Put the line at rate: 8N1, hardware flow control, raw, and reads that return at once.

    HUPCL is left off so closing the port does not drop the unit's modem lines. Only unread input is
    discarded: a command written just before the switch is still sent, at the old speed.

    Args:
        fd: A descriptor from open_tty.
        rate: One of 500000, 1000000 or 2000000.

    Raises:
        PortError: If the rate is not one the package uses or the line refuses the settings.
    """
    if rate not in _BAUDS:
        raise PortError(f'unsupported baud rate {rate}')
    try:
        control = termios.tcgetattr(fd)[6]
        control[termios.VMIN] = 0
        control[termios.VTIME] = 0
        cflag = termios.CS8 | termios.CLOCAL | termios.CREAD | termios.CRTSCTS
        termios.tcsetattr(fd, termios.TCSANOW, [0, 0, cflag, 0, _BAUDS[rate], _BAUDS[rate], control])
        termios.tcflush(fd, termios.TCIFLUSH)
    except termios.error as error:
        raise PortError(f'cannot set {rate} baud: {error}') from error


def take_lock(
    wait_s: float,
    *,
    _sleep: Callable[[float], None] = time.sleep,
    _now: Callable[[], float] = time.monotonic,
) -> bool:
    """Claim the port, waiting up to wait_s seconds for its holder to finish.

    The lock is a directory holding the owner's pid. It is built under a private name and renamed into
    place, so a lock never exists without its pid. A holder whose pid is not in /proc is stale and is
    replaced, and so is one of this package whose pid has since been given to another process. A directory with no readable pid is another tool part-way through claiming it, and counts
    as held for LOCK_EMPTY_GRACE_S. Anything at the lock path that cannot be examined (a dangling symlink,
    say) is never judged old, so it is held until someone removes it by hand.

    Args:
        wait_s: How long to keep trying; 0 tries once.
        _sleep: Waits; replaced in tests.
        _now: A monotonic clock; replaced in tests.

    Returns:
        True if this process now holds the lock; False if another tool holds it for the whole wait.

    Raises:
        PortError: If the lock cannot be created at all (the folder is not writable, say), which is not the same
            as another tool holding it.
    """
    deadline = _now() + wait_s
    try:
        stage = _stage()
    except OSError as error:
        raise PortError(f'the lock {LOCK} could not be created: {error}') from error
    claimed = False
    try:
        claimed = _claim(stage)
        remaining = deadline - _now()
        while not claimed and remaining > 0:
            _sleep(min(LOCK_POLL_S, remaining))
            claimed = _claim(stage)
            remaining = deadline - _now()
    finally:
        if claimed:
            _note_start()
        else:
            _remove(stage)
    return claimed
