"""Run a function of `writes` on a session of its own, as the command line does."""

from __future__ import annotations

from typing import Any
from typing import Callable

from party_line import api


def on_card(write: Callable[..., api.Result], *args: Any, **options: Any) -> api.Result:
    """Take the lock, find the unit and run the write on it; the Result is named after the function."""
    return api.with_session(write.__name__.replace('_', ' '), 0.0, lambda link: write(link, *args, **options))
