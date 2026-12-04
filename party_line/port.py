"""The RT4K's serial port: find it, open it, set its speed, and take the lock that keeps two tools off it.

Only what the OS can tell us is used: sysfs for the unit's FT232R, termios for the line settings.
"""

from __future__ import annotations

import os
import stat
import termios
from typing import Optional

DEV = '/dev'
RENAMED_NODE = 'rt4k-serial'
SYS_TTY = '/sys/class/tty'
USB_ID = ('0403', '6001')

_BAUDS = {
    115200: termios.B115200,
    500000: termios.B500000,
    1000000: termios.B1000000,
    2000000: termios.B2000000,
}


class PortError(RuntimeError):
    """The port could not be configured."""


class NotFoundError(PortError):
    """The unit's port is not there."""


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


def _read(path: str) -> str:
    """Read a small sysfs file."""
    with open(path, encoding='ascii') as handle:
        return handle.read().strip()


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

    HUPCL is left off so closing the port does not drop the unit's modem lines.

    Args:
        fd: A descriptor from open_tty.
        rate: One of 115200, 500000, 1000000 or 2000000.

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
        termios.tcflush(fd, termios.TCIOFLUSH)
    except termios.error as error:
        raise PortError(f'cannot set {rate} baud: {error}') from error
