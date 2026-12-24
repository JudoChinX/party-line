"""The commands that change the unit's card, and those about the firmware staged on it.

Each write reads first, keeps a copy of the file it would replace or remove, and sends nothing that changes the card
without `apply`. Nor is the unit flashed without it.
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
from party_line import firmware
from party_line import port
from party_line import session
from party_line import wording

# The wait after `fwup go`, in seconds: from the end of the wait for its reply to the first look for the unit; from
# the sending, how long it may still answer with the version it ran before (it was back within 45 s of the one flash
# made with the package); between two looks; and from the sending, in all.
FLASH_FIRST_S = 10.0
FLASH_OLD_S = 60.0
FLASH_POLL_S = 5.0
FLASH_WAIT_S = 300.0
# How long `fwup` lines wait for the unit's first line: `fwup check` took 3.2 s. It is under `session.MAX_REPLY_S`, so
# that silence is `no_reply` and not a reply that never ended.
FWUP_FIRST_S = 29.0
KEPT = '/media/fat/party-line/replaced'
# How long `mv`, `rm`, `mkdir` and `save` wait for the unit's line. A delete of a large file was not timed, and silence
# leaves it unknown whether the write was done; a reply ends the wait at once.
WRITE_FIRST_S = 5.0

_FAILURES = (commands.ValidationError, port.PortError, session.SessionError, OSError)
# The first folder of one time has no number; the others are numbered up to this.
_MAX_RUN_FOLDERS = 99
# The one line `stat` answers with for a path that holds nothing.
_NOSUCH = re.compile(r'stat err=\d+ NOSUCH')
# A path of these alone can be pasted into a shell as it stands.
_SHELL_SAFE = re.compile(r'[A-Za-z0-9_./-]+')
# What a message says when whether the unit was flashed is not known. Cutting the power comes last.
_UNKNOWN_FLASH = (
    'the unit may still be working, so give it a few minutes with its power on and then ask rt4k ver; a blinking red '
    'LED means that the install failed, and then: unplug the power, hold the blue reset button and plug it in again'
)


class _OtherVersion(session.SessionError):
    """After a flash the unit answers on a version that is not the staged one."""


def _answering() -> str:
    """The firmware of a unit that can be found now, on a session of its own that is closed again; empty for none.

    Raises:
        session.UnsupportedError: If it gave a version that is older than the package talks to.
    """
    version = ''
    try:
        link, _ = session.connect()
        version = link.firmware
        link.close()
    except session.UnreadableVersionError:
        pass
    except session.UnsupportedError:
        raise
    except (port.PortError, session.SessionError, OSError):
        pass
    return version


def _asked(link: session.Session, path: str) -> list[str]:
    """The whole reply to one `stat` of a path, the one that says it is missing included."""
    try:
        lines = link.send(commands.BY_NAME['stat'], path).lines
    except session.MissingError as error:
        lines = error.lines
    return lines


def _came_back(data: commands.Data, sent: float) -> None:
    """Look for the unit after `fwup go` until it answers on the staged version, and put what it answers in the data.

    A unit that has not restarted yet answers with the version it ran before, so that one counts as no answer for
    FLASH_OLD_S after the sending. When the staged version is that one too, the first answer is taken, and it does not
    show that the unit has restarted.

    Args:
        data: The result's data, with `running` and `staged`.
        sent: When `fwup go` was sent.

    Raises:
        session.NoReplyError: If it has not answered FLASH_WAIT_S after the sending.
        session.UnsupportedError: If it answers with a version older than the package talks to.
        _OtherVersion: If it answers with another version than the staged one.
    """
    version = ''
    _sleep(FLASH_FIRST_S)
    while not version:
        try:
            version = _answering()
        except session.UnsupportedError as error:
            data['firmware'] = error.version
            raise
        if version == data['running'] != data['staged'] and _now() - sent < FLASH_OLD_S:
            version = ''
        if not version:
            if _now() - sent >= FLASH_WAIT_S:
                raise session.NoReplyError(f'the unit did not answer within {FLASH_WAIT_S:g} s of fwup go')
            _sleep(FLASH_POLL_S)
    data['firmware'] = version
    if version != data['staged']:
        raise _OtherVersion(
            f'the unit answers on {version}, not on the staged {data["staged"]} (it ran {data["running"]})'
        )
    data['applied'] = True


def _carried(name: str, data: commands.Data, settles: Callable[[], str], work: Callable[[], list[str]]) -> api.Result:
    """Run a write's work and give its Result; a failure keeps the data as the work has filled it so far.

    The message of a failure says so when whether the write was done is not known (`applied` is None), with what
    `settles` gives, the clause that names what tells, and where the old file is once a copy was made.
    """
    try:
        result = api.Result(name, True, data, work())
    except _FAILURES as error:
        result = api.failure(name, error)
        if isinstance(error, _OtherVersion):
            result.error = {'code': api.VERIFY, 'message': ''}
        message = str(error)
        if data.get('applied', False) is None:
            message += f'; whether it was done is not known: {settles()}'
        if data.get('kept'):
            message += f'; the old file is kept in {data["kept"]}'
        result.data = data
        result.error = {**(result.error or {}), 'message': message}
    return result


def _check_named(apply: bool, version: Optional[str]) -> None:
    """Refuse to flash without the version that is to be flashed.

    Raises:
        commands.ValidationError: If a flash is asked for and no version is named.
    """
    if apply and version is None:
        raise commands.ValidationError('to flash, name the staged version, which rt4k fwup check says')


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


def _flash(link: session.Session, apply: bool, token: str, data: commands.Data, said: list[str]) -> None:
    """Send `fwup go` through the gate, at the transfer speed, and leave the port to a unit that may be flashing.

    A unit that took it printed one line, `fwup: flashing ...`, and then NUL bytes. What it prints when it refuses is not
    recorded: the one reply that is taken for a refusal is a whole reply of one `Bad Command...` line. After every other end, silence, a lost port and Ctrl-C included, the line counts as sent:
    the session is closed inside the stay, so that no speed change follows it on this session. What was read of the
    reply goes into `said` however it ended.

    Raises:
        session.RefusedError: If the unit refuses the line.
        session.SessionError: If it will not switch speed, in which case nothing was sent.
    """
    with link.transfer():
        data['applied'] = None
        try:
            _send(link, apply, 'fwup-go', token, first=FWUP_FIRST_S)
        except session.RefusedError as error:
            if len(error.lines) == 1 and error.lines[0].startswith(wording.BAD_COMMAND):
                data['applied'] = False
                # The unit echoes the line it refuses, token and all, so its words are left to `raw`.
                raise session.RefusedError('the unit refused fwup go: Bad Command', []) from None
        except (OSError, session.SessionError):
            pass
        finally:
            said.extend(link.heard)
            if data['applied'] is not False:
                try:
                    link.close()
                except OSError:
                    pass  # the descriptor is released, and the unit must still be waited for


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


def _may_replace(path: str, found: dict[str, str], replace: bool) -> None:
    """Refuse to write over what is at a path unless it is a file, `replace` is given and a copy of it can be kept.

    Args:
        path: The target.
        found: What `_stat` said is there.
        replace: Whether --replace was given.

    Raises:
        session.RefusedError: For a folder, a file without `replace`, or a file too large to keep.
        session.SessionError: If the unit gave no usable size for the file.
    """
    if found['t'] == 'D':
        raise session.RefusedError(f'{path} is a folder, which is never replaced', [])
    if not replace:
        raise session.RefusedError(f'{path} is there: --replace replaces it', [])
    _size(path, found.get('sz', ''))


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


def _now() -> float:
    """The monotonic clock the wait for a flashed unit reads; replaced in tests."""
    return time.monotonic()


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


def _settle(data: commands.Data, word: str, send: Callable[[], list[str]], forced: bool = False) -> list[str]:
    """Send a write that is one line of text, and set `applied` from the whole reply to it.

    The session takes any line it did not expect for a refusal, so a damaged `ok` line would read as "not done" for
    a write that was. So `applied` is False only when the whole reply is one line the unit is known to refuse with,
    True only when it is the one `<word> ok`, and None for anything else, silence included. A forced write may
    have damaged or deleted its target before the step that failed, so after one only `Bad Command...` makes it False.

    Args:
        data: The result's data.
        word: The command's first word, or `prof save`.
        send: Sends the line through the gate and gives the reply.
        forced: Whether the line is one that writes over a file, as `mv -f` does, and `prof save` onto a profile.

    Raises:
        session.RefusedError: For a known refusal, or an error line after a forced write.
        session.NoReplyError: If the unit says nothing.
        session.SessionError: For any other reply.
    """
    data['applied'] = None
    try:
        lines = send()
    except session.NoReplyError:
        raise session.NoReplyError(f'no reply to {word}') from None
    except (session.MissingError, session.RefusedError) as error:
        lines = error.lines
    if lines != [f'{word} ok']:
        if len(lines) == 1 and wording.refuses_write(lines[0], word):
            if forced and not lines[0].startswith(wording.BAD_COMMAND):
                raise session.RefusedError(f'the unit answered {word} with an error: {lines[0]}', lines)
            data['applied'] = False
            note = wording.REFUSAL_NOTES.get(lines[0], '')
            raise session.RefusedError(f'the unit refused {word}: {lines[0]}{note}', lines)
        raise session.SessionError(f"the unit's answer to {word} cannot be read: {lines!r}")
    data['applied'] = True
    return lines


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
            f'{path} is {size} bytes, over the {session.MAX_FILE} that can be kept, so it is left as it is', []
        )
    return int(size)


def _sleep(seconds: float) -> None:
    """Wait; replaced in tests."""
    time.sleep(seconds)


def _staged(link: session.Session, data: commands.Data, said: list[str]) -> str:
    """Ask which firmware is staged: put its version in the data and the unit's lines in `said`, and give the token.

    Raises:
        session.NoReplyError: If the unit says nothing.
        session.RefusedError: If it does not answer `fwup ok`.
        session.SessionError: If that line gives no version and token that can be used.
    """
    try:
        said.extend(_send(link, False, 'fwup-check', first=FWUP_FIRST_S))
    except session.NoReplyError:
        raise session.NoReplyError('no reply to fwup check') from None
    except session.RefusedError as error:
        # Only a refusal the unit is known to print is quoted. Any other line may be a damaged `fwup ok`, holding
        # the token where no pattern finds it, so it is left to `raw`.
        line = error.lines[-1]
        if line.startswith(('fwup fail', wording.BAD_COMMAND)):
            message = f'the unit refused fwup check: {line}'
        else:
            message = "the unit's answer to fwup check is not one rt4k knows"
        raise session.RefusedError(message, error.lines) from None
    found = commands.parse_fwup(said)
    if not found:
        # The lines are not quoted: one may hold a token. They are in the Result's raw.
        raise session.SessionError("the unit's fwup line gives no version and token that can be used")
    data['staged'] = found['version']
    return found['token']


def _stat(link: session.Session, path: str) -> Optional[dict[str, str]]:
    """What is at a path of the card: None for nothing, else the fields of the unit's line, `t` being F or D.

    Each whole reply is judged, and it must be one line. An earlier `stat`'s late NOSUCH can arrive alone, ahead of
    this one's answer, so a NOSUCH is not believed once: the path is asked again, and it is None only when that
    second whole reply is the one NOSUCH line too. A path that is there is asked for once. A line that says something
    is there must name the path asked, in any case of letters, and be F, or D with `sz` exactly `0`, as every folder
    line measured had: a damaged `t` must not make a file pass for a folder, which is removed without a copy.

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
        known = fields.get('t') == 'F' or (fields.get('t'), fields.get('sz')) == ('D', '0')
        if not head.startswith('stat ') or not known or name.lower() != path.lower():
            raise session.RefusedError(f'the unit did not say what {path} is: {lines[-1]}', lines)
    return fields


def _there(link: session.Session, path: str) -> dict[str, str]:
    """What is at a path that must hold something, as `_stat` gives it.

    Raises:
        session.RefusedError: If nothing is there, or the unit does not say what is.
    """
    found = _stat(link, path)
    if found is None:
        raise session.RefusedError(f'{path} is not there on the card', [])
    return found


def fwup_check(link: session.Session) -> api.Result:
    """Say which firmware is staged on the card and which the unit runs, on an open session. Nothing is changed.

    Args:
        link: The open session.

    Returns:
        A Result whose data has `running` and `staged` (None when the unit did not give it). A staged version older
        than `rt4k` talks to is reported like any other.
    """
    data: commands.Data = {'running': link.firmware, 'staged': None}
    said: list[str] = []

    def work() -> list[str]:
        _staged(link, data, said)
        return said

    result = _carried('fwup check', data, lambda: '', work)
    result.raw = result.raw or said
    return result


def fwup_go(
    link: session.Session, apply: bool, told: Optional[Callable[[str], None]] = None, version: Optional[str] = None
) -> api.Result:
    """Flash the staged firmware, on an open session, and wait for the unit to come back.

    A staged version older than `rt4k` talks to, or other than the one named, is refused, with or without `apply`. The
    file on the card may have changed since the caller looked, so nothing is flashed unnamed. The session is closed once
    `fwup go` has gone, unless the unit refused it; the caller holds the port's lock until this returns.

    Args:
        link: The open session.
        apply: Whether to do it; without it the unit is only asked what is staged.
        told: Given one notice, that the unit is being flashed, before `fwup go` is sent.
        version: The version that is to be flashed, exactly as `fwup_check` gives it; needed with `apply`.

    Returns:
        A Result whose data has `applied` (True when the unit answers on the staged version after `fwup go`, None when
        that is not known), `running` (the version before), `staged` and `firmware` (the version after, or None). When
        the staged version is the one it ran before, an answer on it does not show that a flash took place.
    """
    data: commands.Data = {'applied': False, 'running': link.firmware, 'staged': None, 'firmware': None}
    said: list[str] = []

    def work() -> list[str]:
        _check_named(apply, version)
        token = _staged(link, data, said)
        if not firmware.supports_reads(data['staged']):
            raise session.RefusedError(
                f'the staged firmware {data["staged"]} is older than 1.99.0, which rt4k does not talk to, so it is '
                'not flashed',
                [],
            )
        if version not in (None, data['staged']):
            raise session.RefusedError(
                f'the staged firmware is {data["staged"]}, not {version}, so it is not flashed', []
            )
        if apply:
            if told is not None:
                told(f"flashing {data['running']} to {data['staged']}: do not cut the unit's power")
            sent = _now()
            _flash(link, apply, token, data, said)
            _came_back(data, sent)
        return said

    result = _carried('fwup go', data, lambda: _UNKNOWN_FLASH, work)
    if not result.ok:
        result.raw = [*said, *result.raw]
    return result


def mkdir(link: session.Session, path: str, apply: bool) -> api.Result:
    """Make a folder on the card, on an open session. Its parents are not made.

    Args:
        link: The open session.
        path: The folder to make.
        apply: Whether to do it; without it the card is only read.

    Returns:
        A Result whose data has `applied` (None when it is not known) and `path`.
    """
    data: commands.Data = {'applied': False, 'path': path}

    def work() -> list[str]:
        commands.validate_write_path(path)
        if _stat(link, path) is not None:
            raise session.RefusedError(f'{path} is there already', [])
        lines: list[str] = []
        if apply:
            lines = _settle(data, 'mkdir', lambda: _send(link, apply, 'card-mkdir', path, first=WRITE_FIRST_S))
        return lines

    return _carried('mkdir', data, lambda: f'rt4k stat {_pasteable(path)} says', work)


def mv(link: session.Session, source: str, target: str, replace: bool, apply: bool) -> api.Result:
    """Move or rename a file or a folder on the card, on an open session.

    Args:
        link: The open session.
        source: The name to move.
        target: Its new path.
        replace: Whether a file at the target may be replaced; its content is kept under KEPT first.
        apply: Whether to do it; without it the card is only read.

    Returns:
        A Result whose data has `applied` (None when it is not known), `from`, `to`, `replaced` (whether there is a
        file at the target that the move replaces or would) and `kept` (the copy of that file, or None).
    """
    data: commands.Data = {'applied': False, 'from': source, 'to': target, 'replaced': False, 'kept': None}

    def work() -> list[str]:
        commands.check_mv(source, target, replace)
        _there(link, source)
        found = _stat(link, target)
        if found is not None:
            _may_replace(target, found, replace)
        data['replaced'] = found is not None

        def send() -> list[str]:
            # `-f` only for the file that was found and kept: without it the unit refuses a name that has appeared.
            if found is None:
                said = _send(link, apply, 'card-mv', source, first=WRITE_FIRST_S, target=target)
            else:
                said = _send(link, apply, 'card-mv-force', source, first=WRITE_FIRST_S, target=target)
            return said

        lines: list[str] = []
        if apply:
            if found is not None:
                data['kept'] = _keep(link, target, found['sz'])
            lines = _settle(data, 'mv', send, found is not None)
        return lines

    def settles() -> str:
        clause = f'rt4k stat {_pasteable(source)} says, as the name is gone once it was moved'
        if data['replaced']:
            # The source alone does not tell: `mv -f` may have deleted the target and moved nothing.
            old = _pasteable(target)
            clause += f'; the old file at {old} may be gone either way, which rt4k stat {old} says'
        return clause

    return _carried('mv', data, settles, work)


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
        else:
            _may_replace(path, found, replace)
        data['replaced'] = found is not None
        lines: list[str] = []
        if apply:
            with link.transfer():
                if found is not None:
                    data['kept'] = _keep(link, path, found['sz'])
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

    def settles() -> str:
        # `stat` gives only type, size and a time the unit does not set, so a replaced file is told by its content.
        pasted = _pasteable(path)
        told = f'the sha256 that rt4k --json get {pasted} gives' if data['replaced'] else f'rt4k stat {pasted}'
        return f'{told} says'

    return _carried('put', data, settles, work)


def rm(link: session.Session, path: str, apply: bool) -> api.Result:
    """Remove a file or an empty folder from the card, on an open session; a file is kept under KEPT first.

    Args:
        link: The open session.
        path: What to remove.
        apply: Whether to do it; without it the card is only read.

    Returns:
        A Result whose data has `applied` (None when it is not known), `path`, `type` (`F` or `D`, as `stat` says),
        `size` (a file's bytes, None for a folder) and `kept` (the copy of the file, or None).
    """
    data: commands.Data = {'applied': False, 'path': path, 'type': None, 'size': None, 'kept': None}

    def work() -> list[str]:
        commands.validate_write_path(path)
        found = _there(link, path)
        data['type'] = found['t']
        if found['t'] == 'F':
            data['size'] = _size(path, found.get('sz', ''))
        lines: list[str] = []
        if apply:
            if found['t'] == 'F':
                data['kept'] = _keep(link, path, found['sz'])
            lines = _settle(data, 'rm', lambda: _send(link, apply, 'card-rm', path, first=WRITE_FIRST_S))
        return lines

    return _carried('rm', data, lambda: f'rt4k stat {_pasteable(path)} says', work)


def run_fwup_check(wait_s: float = api.LOCK_WAIT_S) -> api.Result:
    """Say which firmware is staged: take the lock, find the unit, and do as `fwup_check` does.

    Args:
        wait_s: How long to wait for another tool to finish with the port.

    Returns:
        The Result of `fwup_check`.
    """
    return api.with_session('fwup check', wait_s, fwup_check)


def run_fwup_go(
    apply: bool,
    told: Optional[Callable[[str], None]] = None,
    wait_s: float = api.LOCK_WAIT_S,
    version: Optional[str] = None,
) -> api.Result:
    """Flash the staged firmware: take the lock, find the unit, and do as `fwup_go` does, the lock held throughout.

    Args:
        apply: Whether to do it.
        told: Given one notice before `fwup go` is sent.
        wait_s: How long to wait for another tool to finish with the port.
        version: The version that is to be flashed; needed with `apply`.

    Returns:
        The Result of `fwup_go`; a flash without a version is `invalid_argument` and nothing is sent.
    """
    try:
        _check_named(apply, version)
    except commands.ValidationError as error:
        return api.failure('fwup go', error)
    return api.with_session('fwup go', wait_s, lambda link: fwup_go(link, apply, told, version))


def run_mkdir(path: str, apply: bool, wait_s: float = api.LOCK_WAIT_S) -> api.Result:
    """Make a folder on the card: take the lock, find the unit, and do as `mkdir` does.

    Args:
        path: The folder to make.
        apply: Whether to do it.
        wait_s: How long to wait for another tool to finish with the port.

    Returns:
        The Result of `mkdir`; a path that cannot be used is `invalid_argument` and nothing is sent.
    """
    try:
        commands.validate_write_path(path)
    except commands.ValidationError as error:
        return api.failure('mkdir', error)
    return api.with_session('mkdir', wait_s, lambda link: mkdir(link, path, apply))


def run_mv(source: str, target: str, replace: bool, apply: bool, wait_s: float = api.LOCK_WAIT_S) -> api.Result:
    """Move or rename on the card: take the lock, find the unit, and do as `mv` does.

    Args:
        source: The name to move.
        target: Its new path.
        replace: Whether a file at the target may be replaced.
        apply: Whether to do it.
        wait_s: How long to wait for another tool to finish with the port.

    Returns:
        The Result of `mv`; paths that cannot be used are `invalid_argument` and nothing is sent.
    """
    try:
        commands.check_mv(source, target, replace)
    except commands.ValidationError as error:
        return api.failure('mv', error)
    return api.with_session('mv', wait_s, lambda link: mv(link, source, target, replace, apply))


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


def run_rm(path: str, apply: bool, wait_s: float = api.LOCK_WAIT_S) -> api.Result:
    """Remove a file or an empty folder from the card: take the lock, find the unit, and do as `rm` does.

    Args:
        path: What to remove.
        apply: Whether to do it.
        wait_s: How long to wait for another tool to finish with the port.

    Returns:
        The Result of `rm`; a path that cannot be used is `invalid_argument` and nothing is sent.
    """
    try:
        commands.validate_write_path(path)
    except commands.ValidationError as error:
        return api.failure('rm', error)
    return api.with_session('rm', wait_s, lambda link: rm(link, path, apply))


def run_save(name: str, replace: bool, apply: bool, wait_s: float = api.LOCK_WAIT_S) -> api.Result:
    """Save the live settings as a profile: take the lock, find the unit, and do as `save` does.

    Args:
        name: The profile's path, relative to /profile.
        replace: Whether a profile that is there may be replaced.
        apply: Whether to do it.
        wait_s: How long to wait for another tool to finish with the port.

    Returns:
        The Result of `save`; a name that cannot be used is `invalid_argument` and nothing is sent.
    """
    try:
        commands.validate_save_name(name)
    except commands.ValidationError as error:
        return api.failure('save', error)
    return api.with_session('save', wait_s, lambda link: save(link, name, replace, apply))


def save(link: session.Session, name: str, replace: bool, apply: bool) -> api.Result:
    """Save the unit's live settings as a profile, on an open session.

    The unit writes its whole live settings block, not the loaded profile (seen on firmware 1.99.26). A folder that is
    not there is not asked for first: the unit refuses the line at once and makes nothing.

    Args:
        link: The open session.
        name: The profile's path, relative to /profile.
        replace: Whether a profile that is there may be replaced; its old content is kept under KEPT first.
        apply: Whether to do it; without it the card is only read.

    Returns:
        A Result whose data has `applied` (None when it is not known), `path` (`/profile/<name>`), `replaced` (whether
        there is a profile at the path that the save replaces or would) and `kept` (the copy of the old one, or None).
    """
    path = commands.PROFILE_DIR + name
    data: commands.Data = {'applied': False, 'path': path, 'replaced': False, 'kept': None}

    def work() -> list[str]:
        commands.validate_save_name(name)
        found = _stat(link, path)
        if found is not None:
            _may_replace(path, found, replace)
        data['replaced'] = found is not None
        lines: list[str] = []
        if apply:
            if found is not None:
                data['kept'] = _keep(link, path, found['sz'])
            lines = _settle(
                data,
                'prof save',
                lambda: _send(link, apply, 'prof-save', name, first=WRITE_FIRST_S),
                found is not None,
            )
        return lines

    def settles() -> str:
        # `stat` cannot tell a replaced profile from the old one, and a saved profile is not the bytes `sget` gives.
        pasted = _pasteable(path)
        told = f'rt4k stat {pasted} says'
        if data['replaced']:
            told = (
                f'compare the sha256 that rt4k --json get {pasted} gives with that of the kept copy: if they are the '
                'same, the old profile is still there, or the live settings were the same as it; if they differ, the '
                'file was written, and may be cut short after an error (a whole profile was 23004 bytes on firmware '
                '1.99.26)'
            )
        return told

    return _carried('save', data, settles, work)
