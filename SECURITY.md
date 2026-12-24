# Security policy

## What the package does

`party_line` controls a RetroTINK 4K from the MiSTer it scales, over the unit's USB serial port, as root. It sends a
short fixed list of commands to the unit, reads what comes back, and writes a few files on the MiSTer. It opens no
network connection and starts no process. The details, and the tests that hold each claim, are in
[docs/technical-audit.md](docs/technical-audit.md).

## Verify it yourself

```sh
sh utils/pre-push.sh                                   # the tools CI runs; ends "All checks passed."
.venv/bin/pytest --no-cov tests/test_guarantees.py tests/test_docs.py
grep -nE "socket|subprocess|urllib|http|eval|exec" party_line/*.py   # prints nothing
```

The first words the package can send are listed in the audit and pinned by `test_wire_words_are_the_audited_set`. The
imports are listed and pinned by `test_no_module_imports_or_calls_what_the_audit_forbids`.

## What is in scope

A report is in scope if it shows that the package, `install.sh` or the files in `mister/` can be made to:

- send the unit a word, a frame type or a field that is not in the audit's list, or write to its card other than through
  `shot` and, with `--apply`, `put`, `mv`, `rm`, `mkdir` and `save`, or replace a file there without `--replace`, or
  replace or remove one (but for the capture `shot --rm` took) without a copy of it kept first, or flash the unit other
  than through `fwup go --apply`, or with a staged version older than 1.99.0 or other than the one named (button presses sent with `remote` do
  whatever the unit's menu does, and are not a card-write bug in the package);
- delete or damage something on the MiSTer other than what the audit says it writes, including a way for the installer
  to damage `/media/fat/linux/user-startup.sh` or leave it unbootable;
- run a command, open a network connection or read the environment;
- hang, crash, or use unbounded time or memory on bytes the unit, the map file or the command line can supply;
- skip the port lock, or leave it held;
- write outside the folder a `-o` names and the places
  [the audit lists](docs/technical-audit.md#everything-it-writes-on-the-mister), such as the copies under
  `/media/fat/party-line/replaced/`.

## What is not

- The RT4K's firmware, the MiSTer's Linux, Zaparoo or any other software.
- Anything that needs a shell or write access to the MiSTer's card. Everything there runs as root and the card has no
  permissions, so such a person can already do all of it.
- A second device with the FT232R's USB id, which the udev rule and the port finder cannot tell from the RT4K. This is
  a documented limit ([the udev rule](docs/technical-audit.md#the-udev-rule)). A report of what a particular device
  does with the two lines it is sent is welcome as a bug, not a vulnerability.
- The lock's two known limits ([the lock](docs/technical-audit.md#the-lock)).

## Reporting a vulnerability

Please do not open a public issue for one.

Use GitHub's private vulnerability reporting for this repository: the **Security** tab, then **Report a
vulnerability**. If that is not offered, open an issue that says only that you have a security report and asks for a
private way to send it, with no details.

Say which version (the package's, from `rt4k --version`; and `rt4k ver` for the unit's firmware), what
you did, and what happened. A failing test is the best report. This is a project with one maintainer: there is no service level, but a report is read, answered,
and, if it holds, fixed in the next release, and credited if you want to be.

## Supported versions

The latest release only.
