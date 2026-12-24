"""The commands that change the unit's card.

Each reads first, keeps a copy of what it would replace, and sends nothing that changes the card without `apply`.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
import time
from typing import Callable
from typing import Optional

from party_line import api
from party_line import commands
from party_line import port
from party_line import session

KEPT = '/media/fat/party-line/replaced'

_FAILURES = (commands.ValidationError, port.PortError, session.SessionError, OSError)
# The first folder of one time has no number; the others are numbered up to this.
_MAX_RUN_FOLDERS = 99
# The one line `stat` answers with for a path that holds nothing.
_NOSUCH = re.compile(r'stat err=\d+ NOSUCH')
# A path of these alone can be pasted into a shell as it stands.
_SHELL_SAFE = re.compile(r'[A-Za-z0-9_./-]+')


def _asked(link: session.Session, path: str) -> list[str]:
    """The whole reply to one `stat` of a path, the one that says it is missing included."""
    try:
        lines = link.send(commands.BY_NAME['stat'], path).lines
    except session.MissingError as error:
        lines = error.lines
    return lines


def _carried(name: str, data: commands.Data, work: Callable[[], list[str]]) -> api.Result:
    """Run a write's work and give its Result; a failure keeps the data as the work has filled it so far.

    The message of a failure says so when whether the write was done is not known (`applied` is None), with the
    command that settles it, and where the old file is once a copy was made. `stat` gives only type, size and a time
    the unit does not set, so for a file that was replaced the command is the one that gives the content's sha256.
    """
    try:
        result = api.Result(name, True, data, work())
    except _FAILURES as error:
        result = api.failure(name, error)
        message = str(error)
        if data['applied'] is None:
            path = _pasteable(str(data['path']))
            check = f'the sha256 that rt4k --json get {path} gives' if data.get('replaced') else f'rt4k stat {path}'
            message += f'; whether it was done is not known: {check} says'
        if data.get('kept'):
            message += f'; the old file is kept in {data["kept"]}'
        result.data = data
        result.error = {**(result.error or {}), 'message': message}
    return result


def _content(source: str) -> bytes:
    """The bytes of the file to send, which must be a regular file of MAX_FILE bytes at most.

    Its kind and size are looked at before it is opened, so that a FIFO or a device never is.

    Raises:
        commands.ValidationError: If it is not there, is not such a file or cannot be read.
    """
    too_big = f'{source} is over the {session.MAX_FILE} bytes a file may be'
    try:
        found = os.stat(source)
        if not stat.S_ISREG(found.st_mode):
            raise commands.ValidationError(f'not a regular file: {source}')
        if found.st_size > session.MAX_FILE:
            raise commands.ValidationError(too_big)
        with open(source, 'rb') as handle:
            content = handle.read(session.MAX_FILE + 1)
    except OSError as error:
        raise commands.ValidationError(f'cannot read {source}: {error}') from None
    if len(content) > session.MAX_FILE:
        raise commands.ValidationError(too_big)
    return content


def _keep(link: session.Session, path: str, size: str) -> str:
    """Copy a file of the card under KEPT, in a folder of this run's own, and give the copy's path.

    Args:
        link: The open session.
        path: The file on the card.
        size: The size `stat` gave for it.

    Raises:
        session.SessionError: If that size, the download's and the bytes that arrived are not one number.
        session.RefusedError: If the file is over MAX_FILE bytes, or the unit refuses to give it.
        OSError: If the copy or its folder cannot be written.
    """
    expected = _size(path, size)
    reply = link.fetch(commands.BY_NAME['get'], path)
    total = reply.ready.get('total', '')
    if total != str(expected) or len(reply.content) != expected:
        raise session.SessionError(
            f'the size of {path} does not agree: stat gave {size}, the download {total!r} and {len(reply.content)} bytes'
        )
    target = os.path.join(_run_folder(), path.lstrip('/'))
    os.makedirs(os.path.dirname(target), exist_ok=True)
    api.save(target, reply.content)
    # save() flushes the copy and its own folder, not the new folders above it.
    os.sync()
    return target


def _need_folder(link: session.Session, path: str) -> None:
    """Refuse a target that is not there when its folder is not either.

    The unit finds that out only after it has taken a whole upload. The card's root is always there, and `stat` of
    it was never measured, so it is not asked for.

    Raises:
        session.RefusedError: If the folder is not a folder of the card.
    """
    folder = path.rsplit('/', 1)[0]
    if folder:
        found = _stat(link, folder)
        if found is None or found['t'] != 'D':
            raise session.RefusedError(f'the folder is not there on the card: {folder}', [])


def _nothing(lines: list[str]) -> bool:
    """Whether a whole reply to `stat` is the one line that says nothing is there."""
    return len(lines) == 1 and _NOSUCH.fullmatch(lines[0]) is not None


def _pasteable(path: str) -> str:
    """A path as it can be pasted after a command, in single quotes if a shell would read it otherwise."""
    quoted = "'" + path.replace("'", "'\\''") + "'"
    return path if _SHELL_SAFE.fullmatch(path) else quoted


def _run_folder() -> str:
    """Make this run's folder under KEPT, named for the time in UTC, with `-2` and so on if it is there already.

    Raises:
        OSError: If it cannot be made, or _MAX_RUN_FOLDERS of that time are there.
    """
    os.makedirs(KEPT, exist_ok=True)
    moment = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())
    made = ''
    for name in (moment, *(f'{moment}-{number}' for number in range(2, _MAX_RUN_FOLDERS + 1))):
        if not made:
            try:
                os.mkdir(os.path.join(KEPT, name))
                made = os.path.join(KEPT, name)
            except FileExistsError:
                pass
    if not made:
        raise OSError(f'{_MAX_RUN_FOLDERS} folders named {moment} are already in {KEPT}')
    return made


def _send(
    link: session.Session,
    apply: bool,
    row: str,
    value: Optional[str] = None,
    content: Optional[bytes] = None,
    first: float = session.REPLY_FIRST_S,
    **fields: object,
) -> list[str]:
    """The gate: the one place a row that changes the card is sent, and the one call of `Session.upload()`.

    Raises:
        ValueError: Without `apply`, for a row that is not in `commands.UNGATED`; nothing is sent.
    """
    if not apply and row not in commands.UNGATED:
        raise ValueError(f'{row} is not sent without apply')
    command = commands.BY_NAME[row]
    if content is None:
        reply = link.send(command, value, first=first, **fields)
    else:
        reply = link.upload(command, str(value), content)
    return reply.lines


def _size(path: str, size: str) -> int:
    """The size `stat` gave for a file that is to be kept, as a number.

    Raises:
        session.SessionError: If it is not a plain decimal number.
        session.RefusedError: If the file is over MAX_FILE bytes, so that it cannot be kept.
    """
    if not (size.isascii() and size.isdecimal() and len(size) <= commands.MAX_NUMBER_DIGITS):
        raise session.SessionError(f'the unit gave no usable size for {path}: {size!r}')
    if int(size) > session.MAX_FILE:
        raise session.RefusedError(
            f'{path} is {size} bytes, over the {session.MAX_FILE} that can be kept, so it is not replaced', []
        )
    return int(size)


def _stat(link: session.Session, path: str) -> Optional[dict[str, str]]:
    """What is at a path of the card: None for nothing, else the fields of the unit's line, `t` being F or D.

    Each whole reply is judged, and it must be one line. An earlier `stat`'s late NOSUCH can arrive alone, ahead of
    this one's answer, so a NOSUCH is not believed once: the path is asked again, and it is None only when that
    second whole reply is the one NOSUCH line too. A path that is there is asked for once. A line that says something
    is there must be F or D and name the path asked, in any case of letters.

    Raises:
        session.RefusedError: If the unit says neither.
    """
    lines = _asked(link, path)
    if _nothing(lines):
        lines = _asked(link, path)
    fields = None
    if not _nothing(lines):
        line = lines[0] if len(lines) == 1 else ''
        # The path is cut off first: a name may hold what looks like a field.
        head, _, name = line.partition(' nm=')
        fields = commands.parse_fields([head])
        # The card does not tell case apart.
        if not head.startswith('stat ') or fields.get('t') not in ('F', 'D') or name.lower() != path.lower():
            raise session.RefusedError(f'the unit did not say what {path} is: {lines[-1]}', lines)
    return fields


def put(link: session.Session, content: bytes, path: str, replace: bool, apply: bool) -> api.Result:
    """Put a file on the card, on an open session.

    Args:
        link: The open session.
        content: The whole file.
        path: Where on the card.
        replace: Whether a file that is there may be replaced; its old content is kept under KEPT first.
        apply: Whether to do it; without it the card is only read.

    Returns:
        A Result whose data has `applied` (None when it is not known), `path`, `size`, `sha256`, `replaced` (whether
        there is a file at the path that the write replaces or would) and `kept` (the copy of the old one, or None).
        Its failures are those of the unit, the path and the copy's folder.
    """
    data: commands.Data = {
        'applied': False,
        'path': path,
        'size': len(content),
        'sha256': hashlib.sha256(content).hexdigest(),
        'replaced': False,
        'kept': None,
    }

    def work() -> list[str]:
        commands.check_put(path, content)
        found = _stat(link, path)
        if found is None:
            _need_folder(link, path)
        elif found['t'] == 'D':
            raise session.RefusedError(f'{path} is a folder, which is never replaced', [])
        elif not replace:
            raise session.RefusedError(f'{path} is there: --replace replaces it', [])
        else:
            _size(path, found.get('sz', ''))
        data['replaced'] = found is not None
        lines: list[str] = []
        if apply:
            with link.transfer():
                if found is not None:
                    data['kept'] = _keep(link, path, found.get('sz', ''))
                data['applied'] = None
                try:
                    lines = _send(link, apply, 'card-put', path, content)
                except session.RefusedError as error:
                    # To replace a file the unit may delete it and then fail to rename the upload (inferred).
                    last = error.lines[-1] if error.lines else ''
                    if not (data['replaced'] and last.startswith('put err: ')):
                        data['applied'] = False
                    raise
                data['applied'] = True
        return lines

    return _carried('put', data, work)


def run_put(source: str, path: str, replace: bool, apply: bool, wait_s: float = api.LOCK_WAIT_S) -> api.Result:
    """Put a file on the card: take the lock, find the unit, and do as `put` does.

    Args:
        source: The file to send, a regular file of 64 MiB at most; it is read whole before the port is touched.
        path: Where on the card.
        replace: Whether a file that is there may be replaced.
        apply: Whether to do it.
        wait_s: How long to wait for another tool to finish with the port.

    Returns:
        The Result of `put`; a source or path that cannot be used is `invalid_argument` and nothing is sent.
    """
    try:
        content = _content(source)
        commands.check_put(path, content)
    except commands.ValidationError as error:
        return api.failure('put', error)
    return api.with_session('put', wait_s, lambda link: put(link, content, path, replace, apply))
