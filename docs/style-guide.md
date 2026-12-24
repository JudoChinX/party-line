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

- Every module but `__init__.py`, which holds only the version, starts, after its docstring, with `from __future__ import annotations`.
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
  RT4K Pro, most on firmware 1.99.21 and, for what was seen later (`vmeas`, the `osd` planes of a menu page and of
  the status overlay, the `osd2` plane and the reply to `status`), on 1.99.26. A test that needs a fault turns on one of
  `fake.faults`. Where the fake cannot make the failure, a test patches the code under test (`port.find_tty`,
  `port.take_lock`, `session.Session.close`), and says so.
- **No test sleeps to decide an outcome.** A clock is injected (`session._now`, `shot._now`, the `_sleep` hooks) and
  `tests/conftest.py` runs it as a **virtual clock**: it moves by the whole of a wait that ends in silence, and of a
  pause of `shot` or of a flash, and by 5 ms for a read that brings something. A test waits on a condition, never on a
  number of milliseconds.
- Tests reach paths through module constants they monkeypatch (`port.LOCK`, `port.DEV`, `watch.LOG`); the package
  reads no environment variable.
- Leak nothing: no thread, no file descriptor, no lock directory. `tests/conftest.py` points the port module at empty
  folders under `tmp_path`, and tests assert the lock is gone.
- A test that guards a property does not pass vacuously: give the check a case that must fail (see
  `test_the_checker_finds_what_it_forbids` and `test_the_shape_check_sees_a_key_or_a_type_that_differs`).
- Shell scripts are tested by running them, in `sh`, `dash` and BusyBox `sh` where installed, against a copy of a card.

## Adding a command

No command can put a word on the wire except through a row of `commands.COMMANDS` and the speed change (`baud`),
which `session` sends itself. A command is **either** a row of that table **or** a function of its own with a
subcommand built by hand, and the difference is what its result is made of:

- **A row** when the command sends one line, or runs one transfer, and its result is that reply parsed. `ver`,
  `stat`, `get` and `sget` are rows, and the command line, `api.run(name)` and the tests are derived from the row.
- **A function of its own** when the result is made of several rows or of a reading of them, which no single row
  parses. `status` (four rows), `vmeas` (its two internal rows, `vmeas-info` and `vmeas-chunk`), `mode` (the `vmeas`
  reads and the screen `osd` reads) and `dv1` (`struct` and a `peek` of one word) are of this kind. It sends only
  rows of the table, `api.run(name)` raises `KeyError` for it, and its subcommand is added to the parser by hand.

A row needs:

1. **One row** in `commands.COMMANDS`: name, wire text, kind, help, parser and, if it takes an argument, its validator.
   If its first word is new, add it to `WIRE_WORDS` in `tests/test_guarantees.py` and to the table in
   [technical-audit.md](technical-audit.md#everything-it-can-send), and add the subcommand to `SUBCOMMANDS` in
   `tests/test_cli.py` and to `_driven` in `tests/test_guarantees.py`. A row only the package itself sends
   (`internal=True`) has no subcommand and is added to the list in
   `test_internal_rows_are_the_settings_and_screenshot_helpers`.
2. **One fake reply**: in `tests/fake_rt4k.py`, from a capture added to `tests/fixtures/` where the unit has been
   recorded, otherwise a reply the fake builds, with the gap noted in [protocol.md](protocol.md#not-confirmed).
3. **Its place in the [user guide](user-guide.md#commands)**, wherever it lists the commands.
4. **One example in [api.md](api.md)**, a `$ rt4k --json ...` line and its JSON, and its entry in `SETUPS` in
   `tests/test_docs.py`. The test replays it against the fake.

A function of its own needs, for any row it sends that is new, the row and its fake reply (items 1 and 2 above), and
for the command itself:

1. **The function**, in `api.py` (or `settings.py` or `shot.py` when it belongs there), run through
   `api.with_session` so that it takes the lock and gives back a `Result`; a reply it cannot use is a `protocol`
   failure, never an exception. A row in the Python API table of [api.md](api.md#the-python-api) and its name in the
   list of calls that talk to the unit.
2. **A subcommand** in `cli.build_parser()` with its own help constant (`MODE_HELP`), which joins the list of help texts
   that `tests/test_docs.py` checks, and its name in `SUBCOMMANDS` in `tests/test_cli.py` and `_driven` in
   `tests/test_guarantees.py`.
3. **Its route** in `cli._plain()`, in the table of own commands there (the function is at `max-returns = 2`, so a
   new entry in the table, not another `return`), and **its text output** in `cli._lines()`, or a helper called from
   `cli._emit()` for one that prints more than lines (`_vmeas_lines`, as `shot` has `_shot_line`), never another nested
   `if` in `_emit`.
4. **Its own row in the user guide's Commands table**, and **its own `$ rt4k --json <name>` success example in
   [api.md](api.md#examples)** with its line in `data`'s table and its entry in `SETUPS` in `tests/test_docs.py`, for
   the subcommand itself: the rows it sends are not enough. Without them
   `test_the_user_guides_commands_are_the_command_lines` and
   `test_every_subcommand_with_a_result_has_a_successful_example` fail.
5. **Its row in the audit's Architecture table**, its import line if it adds one, and its words and tests in the
   places the audit's guarantees name.

A read that was measured on one firmware only is **gated**: its action calls `api.check_measured(link, name)` before it
sends anything but the connect probe, so that any other firmware is `unsupported` and nothing is sent after `ver`
(and no `baud 1000000`, which is what a gate that let one speed change through would send). Its tests run the gate on
the fake's default firmware, 1.99.21, and assert exit status 2, a message that names the firmware, that `rt4k.lines`
holds nothing but `ver` and `baud` lines and that `rt4k.frames` is empty; every other test of the command sets
`rt4k.firmware = '1.99.26'`. A gated command is also named in `firmware.py`'s docstring and in each row of the audit's
Firmware table that lists the gated commands.

A command that writes to the unit's card is an internal row that only `writes._send()` sends, named in `commands.py`
and as that call's argument in `writes.py`, with its row in the guarantee tests' `WRITE_ROWS` and `_writes`.

A command that changes the unit (writes) is not added to the table lightly: it needs the fence, and the test that
pins where its word may appear, that `peek`, `poke`, `apply`, `snap` and the screenshot delete (row `rm`) already have.

## Commits and pull requests

- **Subject**: starts with `new:`, `chg:` or `fix:`, then a sentence in sentence case, ending in a full stop, under 72
  characters: `fix: Bound a ranged read by its total size and range count.`
- **Body**: says why. Wrapped at about 72 columns.
- **One logical change with its test** in each pull request, which leaves `sh utils/pre-push.sh` green. An unrelated bug
  found on the way gets its own pull request.
- A commit says what is true at that commit, and nothing about work to come, except as a plain statement that it is
  to come.
- **No `Co-Authored-By` line and no "Generated with" line.**
- Work happens on a branch and goes in by pull request, which adds **at most one commit to `main`**. Squash the
  branch before it is merged.
