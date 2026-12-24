"""What can go wrong in a conversation with the unit."""

from __future__ import annotations

from typing import Optional


class SessionError(RuntimeError):
    """The conversation with the unit failed."""


class NoReplyError(SessionError):
    """The unit answered nothing at any speed."""


class MissingError(SessionError):
    """The unit says the file or folder is not on its card.

    Attributes:
        lines: What the unit said, prefixes stripped, where the whole reply was read.
    """

    def __init__(self, message: str, lines: Optional[list[str]] = None) -> None:
        """Keep what the unit said with the message."""
        super().__init__(message)
        self.lines = lines or []


class RefusedError(SessionError):
    """The unit refused a command, or answered it with something else.

    Attributes:
        lines: What the unit said, prefixes stripped.
    """

    def __init__(self, message: str, lines: list[str]) -> None:
        """Keep what the unit said with the message."""
        super().__init__(message)
        self.lines = lines


class UnsupportedError(SessionError):
    """The unit's firmware is too old to talk to, or did not say what it is."""
