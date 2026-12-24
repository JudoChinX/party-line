"""What the lines the unit sends say. Pure: no I/O.

The session reads the lines; these say what one means.
"""

from __future__ import annotations

import re
from typing import Callable
from typing import Optional

from party_line import commands
from party_line import rtl1

BAD_COMMAND = 'Bad Command'
MISSING = re.compile(r'stat err=\d+ NOSUCH|get err: cannot open .*')
READY = re.compile(r'(\w+) ready .*')
REPLY_PREFIXES = ('[COM] ', '[MCU] ')

_ERROR = re.compile(r'busy|error|err\b|bad command', re.I)
_PUT_REFUSED = re.compile(r'Bad Command.*|put(?::| err:| fail:) .*')
# A NAK frame's bytes may stand before the prefix, with no line break between them.
_UPLOAD = re.compile(r'(?:.*\[(?:COM|MCU)\] )?(put .*)')
# The lines the unit is known to end an upload with when it did not store the file.
_UPLOAD_END = re.compile(r'(?:.*\[(?:COM|MCU)\] )?(put(?:(?::| err:| fail:) .*| timeout| aborted))')
# A write of one line that has a refusal of its own; `mv`, `rm` and `mkdir` refuse with `<word> err=<number> <NAME>`.
_OWN_REFUSALS = {'prof save': 'prof save fail'}
# What is known of the cause of a refusal line, said after it where the line means that nothing was done.
REFUSAL_NOTES = {'prof save fail': ' (seen when the folder is not there)'}


def clean(raw: bytes) -> str:
    """One reply line as the parsers see it: no carriage return, no prefix, no trailing spaces.

    Args:
        raw: The line's bytes, without its line feed.

    Returns:
        The text, as latin-1.
    """
    text = raw.replace(b'\r', b'').decode('latin-1')
    for prefix in REPLY_PREFIXES:
        if text.startswith(prefix):
            text = text[len(prefix) :]
            break
    return text.rstrip(' ')


def ends(command: commands.Command) -> Callable[[str], bool]:
    """Which line is the last of a command's reply, when a line can say so.

    No line of a `stat` reply is taken for the last because it says a file is missing: a write judges that reply
    whole, so it is read until the unit goes quiet. No line of the reply to `fwup go` is taken for the last at all,
    as only a whole reply of one line is a refusal.

    Args:
        command: The row whose reply is read.

    Returns:
        A test of a line: True for the one that ends the reply.
    """

    def is_last(text: str) -> bool:
        return command.name not in commands.WHOLE_REPLY and (
            text.startswith(BAD_COMMAND)
            or bool(command.expect and text.startswith(command.expect))
            or (command.name != 'stat' and MISSING.fullmatch(text) is not None)
        )

    return is_last


def is_abort_echo(text: str) -> bool:
    """Whether a line is the unit's refusal of a late abort frame: `Bad Command: ` and the frame's bytes.

    The unit says it as its answer to the command written after an abort that came when no transfer was running (it
    took the frame for the start of a command line); the line is cut at the frame's first NUL, and it says nothing
    about the command that drew it, which was lost with the frame.

    Args:
        text: A reply line, its prefix stripped.

    Returns:
        True for that refusal.
    """
    return text.startswith(BAD_COMMAND + ': ' + rtl1.MAGIC.decode('latin-1'))


def is_ready(text: str) -> bool:
    """Whether a line is one that settles what a transfer command did: its ready line, or a refusal.

    Args:
        text: A reply line, its prefix stripped.

    Returns:
        True for a line that ends the wait.
    """
    return READY.fullmatch(text) is not None or MISSING.fullmatch(text) is not None or _ERROR.search(text) is not None


def refuses_put(text: str) -> bool:
    """Whether a line is a known refusal of a `put` line, one after which no upload is open.

    Args:
        text: A reply line, its prefix stripped.

    Returns:
        True for `Bad Command...`, `put: ...`, `put err: ...` and `put fail: ...`, matched from the start of the line.
    """
    return _PUT_REFUSED.fullmatch(text) is not None


def refuses_write(text: str, word: str) -> bool:
    """Whether a line is a known refusal of a write that is one line of text.

    Nothing was done after one, except that an error line after a forced write (`mv -f`, or `prof save` over a
    profile) does not say so: the target may be gone or damaged.

    Args:
        text: A reply line, its prefix stripped.
        word: The command's first word, or `prof save`.

    Returns:
        True for `Bad Command...` and the word's own refusal, `prof save fail` for `prof save` and
        `<word> err=<number> <NAME>` for the others, matched from the start of the line to its end.
    """
    own = _OWN_REFUSALS.get(word, word + r' err=\d+ [A-Z_]+')
    return re.fullmatch(f'{BAD_COMMAND}.*|{own}', text) is not None


def says(lines: list[str], pattern: re.Pattern[str], rate: int) -> bool:
    """Whether the last of the lines matches the pattern and names this rate.

    Args:
        lines: The reply lines; there may be none.
        pattern: What the last line must match, up to any ` --`; its first group is a rate.
        rate: The rate it must name.

    Returns:
        True when it does.
    """
    found = pattern.fullmatch(lines[-1].split(' --')[0]) if lines else None
    return found is not None and int(found.group(1)) == rate


def upload_end(text: str) -> Optional[str]:
    """The unit's word that it ended an upload without storing the file, if a line holds one it is known to give.

    Args:
        text: A reply line, its prefix stripped if it began with one.

    Returns:
        `put: ...`, `put err: ...`, `put fail: ...`, `put timeout` or `put aborted`, whether it is the whole line or
        follows a prefix that other bytes stand before; else None.
    """
    found = _UPLOAD_END.fullmatch(text)
    return found.group(1) if found else None


def upload_line(text: str) -> Optional[str]:
    """The unit's word on an upload, if a line holds it.

    Args:
        text: A reply line, its prefix stripped if it began with one.

    Returns:
        The `put ...` line, whether it is the whole line or follows a prefix that other bytes stand before; else None.
    """
    found = _UPLOAD.fullmatch(text)
    return found.group(1) if found else None
