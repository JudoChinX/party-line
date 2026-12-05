# Style guide

The conventions of this repository, taken from its code. Most are enforced by a tool in CI and in
`utils/pre-push.sh`; where one is not, this page says so. When this page and a tool disagree, the tool is right and
this page is a bug.

## Table of contents

- [Python version](#python-version)
- [Layout of a module](#layout-of-a-module)
- [Formatting and names](#formatting-and-names)
- [Docstrings](#docstrings)
- [Errors](#errors)
- [Tests](#tests)
- [Adding a command](#adding-a-command)
- [Commits and pull requests](#commits-and-pull-requests)

## Python version

The code runs on Python 3.9 (what stock MiSTer Linux ships) and is tested on 3.9 and 3.13. So:

- Every module but the one-line `__init__.py` starts, after its docstring, with `from __future__ import annotations`.
- No `match`, no `type` statements, no `X | None` outside annotations. Where a type is evaluated when the module
  loads (an alias, a dataclass field), write `Optional[X]`, as `api.Result` does.
- Built-in generics (`dict[str, Any]`, `list[str]`, `tuple[int, int]`) are fine, including in aliases.
- Ruff's `target-version` is `py39`, and mypy runs as 3.10 only because mypy 2 cannot target 3.9; the 3.9 test run is
  the real syntax check.

## Layout of a module

In this order, with one blank line between groups:

1. The module docstring, one or two sentences.
2. `from __future__ import annotations`, then imports. **One import per line**, sorted (ruff's `force-single-line`):
   `from typing import Any` and `from typing import Optional`, never `from typing import Any, Optional`. The package
   imports its own modules as `from party_line import port`, not names out of them (`catalog` takes `ValidationError`
   from `commands`, the one exception).
3. Public constants, alphabetical, then type aliases, then private constants (`_NAME`), alphabetical.
4. Exceptions, then data classes.
5. Private functions, then public functions, each group in alphabetical order. (A convention; no tool checks it, and
   `api.py` and `cli.py` depart from it in places.)
6. The main class last, if the module has one.

```python
LOCK = '/tmp/rt4k-serial.lock'
LOCK_EMPTY_GRACE_S = 5.0
LOCK_POLL_S = 0.25
PROC = '/proc'
```

## Formatting and names

- `ruff format` with **single quotes**, 120 columns. Lint rules are `I`, `E`, `W` and `D`.
- f-strings for messages. The wire text of a command keeps `{}` for `Command.render` to fill, and a pattern with braces
  of its own is built with `%` (`commands._HEX_DATA`).
- **At most two `return` statements in a function** (pylint `max-returns = 2`). Compute into a variable and return
  once, or return early once.
- No magic numbers or strings: a limit is a named constant with its unit in the name (`LOCK_EMPTY_GRACE_S`,
  `MAX_REPLY_LINES`, `WINDOW`), so that a test can name it too.
- Pylint is at 10.00 with four checks switched off (`line-too-long`, `duplicate-code`,
  `too-few-public-methods`, `redefined-outer-name`), and `# pylint: disable` is used only where a broad `except` is
  the point (`watch._act`).
- Comments say why, not what. A function or a line that needs a comment about the platform or the firmware has it.
- Every function and method has full type annotations (mypy `disallow_untyped_defs`).
- No runtime dependency. The imports of the package are the list in
  [technical-audit.md](technical-audit.md#dependencies), and a test fails on any other.

## Docstrings

Google style, enforced by ruff's `D` rules.

- A **public** function or method has a summary line and, when they apply, `Args:`, `Returns:` and `Raises:`.
- A **private** function has a sentence or two, and `Args:` or `Raises:` only where a parameter or an exception is not
  obvious.
- A test has a one-line docstring that says what it shows.
- A summary ends in a full stop and is in the imperative or states what the function returns.

```python
def _check_path(path: str) -> None:
    """Reject anything but short printable ASCII without a '..' segment (either separator)."""
```

## Errors

- Validate where something enters: argv, the map file, a device's bytes. Inside, trust the types.
- Catch the specific exception. A function that can fail in a way a caller must tell apart raises its own exception
  class (`session.NoReplyError`, `session.RefusedError`, `commands.ValidationError`), and `api` turns each into one
  error code.
- Nothing the device or the user can send raises out of `api.run`; it returns a failed `Result`. A bug in the program
  (an unknown command name) raises `KeyError`.
- A parser of device bytes never trusts a size or a count it reads, is linear in its input and never loops without a
  deadline.
- Never print a secret or a whole config. (The package has none; the rule stays for a change that adds one.)

## Tests

- `pytest` runs with warnings as errors, from `tests/`, with coverage on `party_line` and a gate of 95 %. The suite is
  at 100 %. A new line of code comes with a test that fails without it.
- **A case dict and `parametrize`** for anything with several inputs:

  ```python
  _parse_cases = {
      'three_parts': {'text': '1.99.21', 'expected': (1, 99, 21)},
      'two_parts': {'text': '1.75', 'expected': (1, 75)},
      'empty': {'text': '', 'expected': None},
  }
  ```

  The keys are the test ids; they read as sentences or nouns.
- **Test names are sentences**: `test_a_stalled_window_is_aborted_once_and_asked_for_again`. A reader should learn the
  behaviour from the list of names.
- **The fake RT4K** (`tests/fake_rt4k.py`) is a unit on a pty. Its replies come from `tests/fixtures/`, recorded from an
  RT4K Pro on firmware 1.99.21. A test that needs a fault turns on one of `fake.faults`. Where the fake cannot make the
  failure, a test patches the code under test (`port.find_tty`, `port.take_lock`, `session.Session.close`), and says so.
- **No test sleeps to decide an outcome.** A clock is injected (`session._now`, `shot._now`, the `_sleep` hooks) and
  `tests/conftest.py` runs it as a **virtual clock**: time passes only when the fake has nothing more to say. A test waits
  on a condition, never on a number of milliseconds.
- Tests reach paths through module constants they monkeypatch (`port.LOCK`, `port.DEV`, `watch.LOG`); the package
  reads no environment variable.
- Leak nothing: no thread, no file descriptor, no lock directory. `tests/conftest.py` points the port module at empty
  folders under `tmp_path`, and tests assert the lock is gone.
- A test that guards a property does not pass vacuously: give the check a case that must fail (see
  `test_the_checker_finds_what_it_forbids` and `test_the_shape_check_sees_a_key_or_a_type_that_differs`).
- Shell scripts are tested by running them, in `sh`, `dash` and BusyBox `sh` where installed, against a copy of a card.

## Adding a command

A command is one row of `commands.COMMANDS`; nothing else can put a word on the wire. A new subcommand needs:

1. **One row** in `commands.COMMANDS`: name, wire text, kind, help, parser and, if it takes an argument, its validator.
   If its first word is new, add it to `WIRE_WORDS` in `tests/test_guarantees.py` and to the table in
   [technical-audit.md](technical-audit.md#everything-it-can-send), and add the subcommand to `SUBCOMMANDS` in
   `tests/test_cli.py` and to `_driven` in `tests/test_guarantees.py`.
2. **One fake reply**: in `tests/fake_rt4k.py`, from a capture added to `tests/fixtures/` where the unit has been
   recorded, otherwise a reply the fake builds, with the gap noted in [protocol.md](protocol.md#not-confirmed-on-19921).
3. **Its place in the README**, wherever the README lists the commands.
4. **One example in [api.md](api.md)**, a `$ rt4k --json ...` line and its JSON, and its entry in `SETUPS` in
   `tests/test_docs.py`. The test replays it against the fake.

A command that changes the unit (writes) is not added to the table lightly: it needs the fence, and the test that
pins where its word may appear, that `peek`, `poke`, `apply`, `snap` and `rm` already have.

## Commits and pull requests

- **Subject**: starts with `new:`, `chg:` or `fix:`, then a sentence in sentence case, ending in a full stop, under 72
  characters: `fix: Bound a ranged read by its total size and range count.`
- **Body**: says why. Wrapped at about 72 columns.
- **One logical change with its test** in each commit, and every commit leaves `sh utils/pre-push.sh` green. A bug found
  on the way is its own `fix:` commit, never folded into another.
- A commit says what is true at that commit, and nothing about work to come, except as a plain statement that it is
  to come.
- **No `Co-Authored-By` line and no "Generated with" line.**
- Work happens on a branch and goes in by pull request, **rebase-merged, never squashed**, so that the history keeps
  one commit for each change.
