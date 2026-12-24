"""The shapes of what the unit answered. Pure: no I/O."""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field


@dataclass
class Reply:
    """What the unit answered.

    Attributes:
        lines: The reply lines, prefixes stripped; for a download, those before the data.
        content: The bytes of a download; empty for a text command.
        ready: The fields of a download's ready line.
    """

    lines: list[str]
    content: bytes = b''
    ready: dict[str, str] = field(default_factory=dict)


@dataclass
class Ranged:
    """What several ranges of a file came to.

    Attributes:
        parts: The bytes of each range, in the order they were asked for.
        total: The file's size as the unit wrote it; empty if nothing was read.
    """

    parts: list[bytes]
    total: str
