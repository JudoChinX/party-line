"""Tests for finding, opening and locking the serial port."""

from __future__ import annotations

import os
import pty
import termios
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
