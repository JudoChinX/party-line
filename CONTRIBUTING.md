# Contributing

## The most useful contribution


**Reports from other setups.** The package has been run on one RT4K Pro, everything now tested on firmware 1.99.26
(1.99.21 was recorded before the unit was updated), with one DE10-Nano MiSTer. Whether it works on another firmware
from 1.99.0 on (an older one is refused as `unsupported`), on an RT4K CE, or on a MiSTer with the stock menu is not
known. If you try it, tell us what happened, working or not, in an issue. Please include:

- `rt4k --json ver` and `rt4k --json struct` (the unit and its settings layout);
- the MiSTer's Python version (`python3 -V`) and whether Zaparoo runs;
- for a failure, the whole JSON result or the line on stderr, and what you ran.

Recordings made with the unit contain the names of files on its card and of its profiles; look before you share one.

## Set up

You need Python 3.13 and 3.9, and `shellcheck` from your system's package manager (not from `pip`). The tools are
pinned by hash.

```sh
python3.13 -m venv .venv && .venv/bin/pip install --require-hashes -r requirements-dev.txt
python3.9 -m venv .venv39 && .venv39/bin/pip install --require-hashes -r requirements-test.txt
ln -s ../../utils/pre-push.sh .git/hooks/pre-push
```

`requirements-dev.txt` and `requirements-test.txt` are generated from the `.in` files beside them, with the command in
each header (`uv pip compile --generate-hashes ...`). After changing a `.in` file, regenerate and commit both.

## Checks

```sh
sh utils/pre-push.sh        # ruff, ruff format, pylint, mypy, bandit, yamllint, shellcheck, pytest on 3.13
.venv39/bin/pytest          # the tests on Python 3.9, which is what the MiSTer runs
```

`utils/pre-push.sh` runs the same tools CI runs (CI runs them as separate steps, and also runs the tests on Python
3.9), and it also refuses a push that contains a file inside a subfolder of `docs/`.
Everything must pass, and judge each tool by its exit status, not its score. Coverage must stay above 95 %; it is at
100 %.

The conventions are in [docs/style-guide.md](docs/style-guide.md); how the package is built and what it promises is in
[docs/technical-audit.md](docs/technical-audit.md).

## What a change needs

- **A test that fails without it.** A tool that talks to hardware is only as good as the test that stands in for the
  hardware: use the fake RT4K (`tests/fake_rt4k.py`), and make a fault in it, not a patch in the code. Tests never
  sleep to decide an outcome.
- **No new runtime import.** The list of imports is pinned by a test and written in the audit. A change that needs
  another module needs a reason that the audit can state.
- **No new word on the wire without a row in `commands.COMMANDS`**, and for one that changes the unit, the fence and the
  test that pins where its word may appear. A command that is made of several rows is a function of its own, not a row;
  [adding a command](docs/style-guide.md#adding-a-command) says what each kind needs.
- **The documents stay true.** `tests/test_docs.py` replays the examples in `docs/api.md` and checks the audit's lists.
  Change a document in the same commit as the behaviour it describes.
- **No secrets, no private paths**, in code, tests, fixtures or messages.

## Commits and pull requests

- Subject: `new:`, `chg:` or `fix:`, a sentence in sentence case, a full stop, under 72 characters. The body says why.
- One logical change with its test in each commit; every commit passes the checks on its own.
- No `Co-Authored-By` and no "Generated with" line.
- Open a pull request from a branch. It will be **rebase-merged, not squashed**, so each commit should stand alone.
  Describe the change in the pull request in your own words and list the commits.

## Bugs

Open an issue with what you ran, what you expected and what happened; the JSON from `rt4k --json` is the best thing to
paste. A security problem goes through [SECURITY.md](SECURITY.md) instead.
