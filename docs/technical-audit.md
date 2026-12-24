# Technical audit

This is for someone who is deciding whether to run `party_line` on a MiSTer as root, next to a RetroTINK 4K they
own. It says what the package can do to the unit and to the MiSTer, by what code, and which test fails if that
changes. Every claim below can be checked against the tree; the commands are in [Verification](#verification).

The package is a client for one device. It is not affiliated with RetroTINK LLC, and the interface it speaks is
undocumented upstream (see [protocol.md](protocol.md)).

## Table of contents

- [Why it exists](#why-it-exists)
- [What it does not do](#what-it-does-not-do)
- [Threat model](#threat-model)
- [Architecture](#architecture)
- [Everything it can send](#everything-it-can-send)
- [Everything it writes on the MiSTer](#everything-it-writes-on-the-mister)
- [The five guarantees](#the-five-guarantees)
- [Security-critical code paths](#security-critical-code-paths)
- [Firmware](#firmware)
- [Design decisions](#design-decisions)
- [Testing strategy](#testing-strategy)
- [Dependencies](#dependencies)
- [File sizes](#file-sizes)
- [Verification](#verification)

## Why it exists

The RT4K takes commands over its USB serial port. A MiSTer has a USB port and runs Python 3, so it can control the
scaler it feeds without another computer: load a profile when the core changes, press a button, read the unit's
menu as text, take a screenshot. Doing that safely on a machine where everything runs as root, and next to
software that also opens serial ports (Zaparoo), needs a client that sends a short, fixed set of commands, does not
trust what comes back, and does not fight other tools for the port.

## What it does not do

- It opens no network connection and starts no process. There is no `socket`, `subprocess`, `urllib` or `http` in
  the package, and no `eval`, `exec`, `compile` or `__import__` (guarantee 1).
- It reads no environment variable. The paths that tests change are module constants, and the clocks are module
  functions or parameters.
- It flashes only what is staged on the card, and the one command for it is `fwup go --apply`; it does not stage an
  updater by itself, and no command sends `i2cr`, `i2crb`, `i2cw` or `fpga`, or any word not in the table below. (A
  `put` or a `mv` to `/rt4kup.bin` does put an updater on the card. The unit installs it when its menu is told to check
  the card, which a sequence of `remote` presses can do too, or when it is plugged in with its blue reset button held.)
- File content, renames, deletes, folder creation, profile saves and flashing are sent only by `put`, `mv`, `rm`,
  `mkdir`, `save` and `fwup go`, only with `--apply`. The one other delete is `shot --rm`, of the capture the same run
  took, after it was fetched and saved. By themselves, only `shot` (the unit saves a capture), `shot --rm`, `put`, `mv`,
  `rm`, `mkdir` and `save` are meant to change the unit's card. `remote` presses buttons as the physical remote does, so
  a sequence of presses can do whatever the unit's menu can, including saving a profile. `rm` of a path that holds a
  space was accepted by firmware 1.99.26 and the file was gone afterwards; `apply full` answered `apply full ok` there.
- It stores settings only on request: `save`, with `--apply`, has the unit save its live settings as a profile on the
  card. On firmware 1.99.26 a saved profile held the whole live block. A `set` by itself changes the unit's live
  settings block, which is expected to be discarded by a profile load: observed on firmware 1.99.8, and on 1.99.26
  loading the profile again put a changed Tube Shape back to Flat.
- Nothing of the package runs at boot unless the user installs the watcher with `--with-watcher`; without it, the
  startup block only copies the udev rule, reloads udev and re-triggers the device.
- It never opens the unit's menu and presses no key to read something. `mode` reads the mode number from the unit's
  measurement and the screen as it is, and gives no screen text (`shown` is `null`) when no menu page or status overlay
  is up; `dv1` reads one word of the settings block and cannot change it.
- It collects nothing and sends nothing anywhere.
- It does not hold the serial port between commands. Each command takes the port, does its work and gives it back.

## Threat model

The setting is a single-user MiSTer: everything on it runs as root, and the SD card is FAT, with no file
permissions. Anyone with a shell on it can already do anything this package can, and more, so the package does not
defend against a local attacker. What it does defend against is **mistakes and malformed input** from these places:

| Untrusted input | Why it can be wrong | What the package does |
|---|---|---|
| `argv` | A script, a launcher or a typo | Every argument is validated before the lock is taken or the port opened, with two exceptions: `--rows` past a capture's height is found after the picture's header is read (for `shot`, after the capture was taken), and a setting past the layout's poke limit, read or written, is found after `struct`. A name that is not on the list is refused by the parser. |
| The watcher's map file (`dv1-map.ini`) | Edited by hand, on Windows | Read as plain text with no interpolation; a line or a profile path that is not safe is logged and skipped; the loop never exits because of it. |
| The file `put` sends | A typo, a FIFO, a device, a file of any size | Only a regular file of 64 MiB at most is opened, read whole before the port is opened; the path on the card is validated, and a file there is replaced only with `--replace`, after its copy is on disk. |
| The paths `mv`, `rm` and `mkdir` take, and the name `save` takes | A typo, a second command in a path, a folder moved below itself, a name that starts with `-` | The path rule of `put` for each (for `save` on `/profile/<name>`, after the rule of `prof load`, and no leading `-`), the length of the line checked before the port is opened, a move onto or below itself refused, and nothing that changes the card sent without `--apply`; a file that is moved over, saved over or removed is copied first. |
| Every byte from the RT4K | A unit that is off, asleep, unplugged mid-transfer, power-cycled, on other firmware or damaged | Every reply has a deadline and a size cap, every count is bounded by the data it describes, and nothing it sends is used as a command, a path or a format, with two exceptions: the file name the unit reports for a capture, which is checked against a strict pattern before it is used as the path for `get` and `rm`, and the token of `fwup check`, which must be 1 to 16 hex digits before it is sent back in `fwup go`. The line that closes a download is waited for before the next command is written, 1 s at most and at most 8 lines, and not at all once a window has ended without it; a leftover one is never taken for a reply. The `put done` of an upload is waited for 10 s, or 1 s for each 100,000 bytes if that is longer. |

Not defended: someone who can write to the card (they can change the package, `user-startup.sh` or the map); a
second USB device that presents the FT232R's USB id (it would be sent the probe, a bare line ending and `ver` at up to three speeds, and nothing else unless it answers like
an RT4K, except that one that does not answer `ver` as an RT4K does would be sent a single `pwr on` by `rt4k wake` only; see [the udev rule](#the-udev-rule)); two tools that both ignore the lock.

## Architecture

Fifteen modules do the work. Dependencies run one way, as this shows (a module imports only what is named beside it):

```
rtl1  firmware  port  answers  errors (no package imports)
commands <- firmware
wording  <- commands, rtl1
catalog  <- commands
session  <- answers, commands, errors, firmware, port, rtl1, wording
api      <- commands, firmware, port, session
settings <- api, catalog, commands, firmware, port, session
shot     <- api, commands, firmware, port, session
watch    <- api, commands
writes   <- api, commands, firmware, port, session, wording
cli      <- api, commands, settings, shot, watch, writes
__main__ <- cli
```

**Only `session` writes to the tty.** Everything else that touches the port configures it (`port`) or asks `session`
to talk.

| Module | What it is |
|---|---|
| `rtl1` | The RTL1 frame format: encode, decode a byte stream, the CRC. Pure; no I/O. |
| `commands` | The allowlist. `COMMANDS` is the table of everything that can be sent; the wire text and the tests are derived from it, and so are the command line's subcommands, except `status`, `vmeas`, `mode`, `dv1`, `shot`, `set`, `watch`, `fwup` and the card commands, which the command line builds by hand. Of these, `status`, `vmeas`, `mode`, `dv1`, `shot` and `set` are functions of their own that send several rows of the table (`vmeas` its two internal rows, `dv1` the `struct` and `peek` rows), and `watch` loops over `load`. Validators and the parsers of replies, among them the decoder of the input timing and the reader of the mode text on screen. Pure. |
| `firmware` | Version parsing, the minimum versions (reads 1.99.0, screenshots 1.99.9), the table of measured settings layouts, the exact firmware that `osd2`, `sget`, `vmeas`, `mode` and `dv1` were measured on (`MEASURED_READS`), the layout of the input measurement (`vmeas`) measured on 1.99.26, and the names of the four input modes measured there with their numbers. Pure. |
| `port` | Finds the unit's tty through sysfs by USB id, opens it, sets the speed, and takes and drops the lock. |
| `wording` | What a line from the unit says: its prefix and trailing spaces taken off, whether it ends a reply, answers a transfer command, confirms a speed or echoes a late abort, gives the unit's word on an upload, or refuses a `put` line or a write of one line. Pure. |
| `answers` | The shapes of what the unit answered, `Reply` and `Ranged`, which `session` gives out under the same names. Pure. |
| `errors` | The errors of a conversation with the unit, `SessionError` and the kinds of it that a caller tells apart, which `session` gives out under the same names. |
| `session` | The conversation: finds the unit's speed, sends one allowlisted line at a time, reads replies under deadlines, runs acknowledged transfers, ranged reads and uploads, and runs a run of text requests at the transfer speed (any text row whose wire text takes an offset and a length; it reads the wire's fields with `string.Formatter().parse`, the parser `str.format` itself uses, so that the check cannot disagree with how the wire is rendered, which is why `string` is among the imports). |
| `api` | `Result`, the failure codes, `run`, `status`, `save` (which writes a download to a file on the MiSTer; the command `save` is in `writes`), `check_measured` (the check that a gated command runs on the firmware it was measured on, before anything is sent past the probe), `mode`, `vmeas`, and `with_session`, which takes the lock, connects and cleans up. |
| `catalog` | The 59 named settings: where each is in the settings block and how it is stored. Pure. |
| `settings` | `set list`, `set get` (of the names given or, with `--all`, of every setting) and `set`, and `dv1`, which reads one word of the block with `peek` and never writes it; all but `set list`, which does not touch the unit, with the layout gate. |
| `shot` | Screenshots: take, wait, read the PNG by rows, remove, and make the viewing copy of an HDR capture. |
| `writes` | The commands that change the unit's card, today `put`, `mv`, `rm`, `mkdir` and `save`: the one gate that sends their rows, the `stat` guards, the kept copy under `replaced/`, and the functions on an open session and with a session of their own; also `fwup check`, which only reads, and `fwup go`, which flashes the staged firmware and waits for the unit. |
| `watch` | The optional watcher: a loop that loads the profile a map names for the running core. |
| `cli` | The `rt4k` command. |

## Everything it can send

The first word of every line a command sends is one of these 25, which is `commands.wire_words()`: the first
word of each row of the table in `commands.py`, plus the word the session sends for itself (`baud`).

| First word | What is sent | What it does to the unit |
|---|---|---|
| `ver` | `ver` | Reads the firmware version. Also the probe that finds the unit's speed. |
| `prof` | `prof get`; `prof load <path>`; `prof save <path>` | Reads the loaded profile; loads a profile from the card; saves the live settings as a profile on it. Only `writes.py` sends `prof save`, only with `--apply`, and over a file that is there only with `--replace`, after keeping a copy of it. |
| `input` | `input` | Reads the selected input. |
| `output` | `output` | Reads the selected output. |
| `osd` | `osd -a` | Reads the on-screen menu, as an acknowledged transfer. `rt4k mode` also sends it, after its `vmeas` reads, only on firmware 1.99.26 and 1.99.34. |
| `osd2` | `osd2 -a` | Reads the unit's second text plane, as an acknowledged transfer. Offered only on firmware 1.99.26 and 1.99.34; any other firmware is `unsupported` and nothing is sent after the probe. |
| `ls` | `ls <dir>` | Lists a folder on the card. |
| `stat` | `stat <path>` | Reads what is at a path: whether it is a file or a folder, its size and its time. `put`, `mv`, `rm`, `mkdir` and `save` send it first, with or without `--apply`. |
| `get` | `get -a -o <offset> -l <length> -- <path>` | Reads a window of a file on the card. |
| `sget` | `sget -a` | Reads the live settings block, whole, as an acknowledged transfer. Offered only on firmware 1.99.26 and 1.99.34; any other firmware is `unsupported` and nothing is sent after the probe. |
| `put` | `put <size> <sha256> <path>`, then data frames | Writes a file on the card. Only `writes.py` sends it, only with `--apply`, and over a file that is there only with `--replace`, after keeping a copy of it. |
| `fwup` | `fwup check`; `fwup go <token>` | `check` says which firmware is staged on the card and gives a token; it changes nothing. `go` flashes it, after which the unit restarts. Only `writes.py` sends `fwup go`, only with `--apply`, only if the staged version is the one named with it, and not for one older than 1.99.0. |
| `remote` | `remote <key>` | Presses one button of the remote. The keys are a fixed list. |
| `pwr` | `pwr on` | Wakes the unit. `rt4k wake` alone sends it to a unit that has answered nothing to `ver`, once, at 2,000,000 baud, after a bare line ending. |
| `baud` | `baud <n>`; `baud ok` | Changes the line speed: `baud 1000000` and `baud 2000000` only. (500,000 is a speed the connect probe listens at, never one it asks for.) |
| `struct` | `struct` | Reads the layout of the settings block. |
| `status` | `status` | Reads the unit's own counters and the loaded profile, for `rt4k counters`, at 1,000,000 baud. Reading it starts the `loop_*` figures again. |
| `peek` | `peek 0x<offset> <length>` | Reads the settings block, for `set` and for `dv1` (one word, 4 bytes at `0x1eac`). Only `settings.py` sends it. |
| `poke` | `poke 0x<offset> <bytes>` | Writes at most 64 bytes of the settings block. Only `settings.py` sends it. |
| `apply` | `apply full` | Applies the settings block. Only `settings.py` sends it. |
| `snap` | `snap`; `snap 1`; `snap 2` | Reads the capture's state; starts a capture of the input or output. Only `shot.py` sends it. |
| `rm` | `rm <path>` | Deletes a file or an empty folder. `shot.py` sends it for `/screenshots/<name>.png` and only the capture that run took; `writes.py` sends it for `rt4k rm`, only with `--apply`, after keeping a copy of a file. |
| `mv` | `mv <from>\|<to>`; `mv -f <from>\|<to>` | Moves or renames on the card. Only `writes.py` sends it, only with `--apply`; `-f` only over a file, with `--replace`, after keeping a copy of it. |
| `mkdir` | `mkdir <path>` | Makes a folder on the card. Only `writes.py` sends it, only with `--apply`. |
| `vmeas` | `vmeas -s <source>`; `vmeas -s <source> <offset> <length>` | Reads the unit's measurement of an input: a one-line header, then its block, in requests of at most 256 bytes. The source is one digit from 0 to 3. Offered only on firmware 1.99.26 and 1.99.34; any other firmware is `unsupported` and nothing is sent after the probe. `rt4k mode` reads source 0 with it, for the byte that holds the input mode number. |

Besides these, the session writes the two bytes `\r\n` once for each speed it tries at connect, to clear a
half-received line (and once more, at 2,000,000 baud, before the `pwr on` that `wake` sends to a unit that answered
nothing, and once after an upload that was open, or may have been, and did not succeed, when the unit has been left 6 s
to give it up), and the terminator `\r` after each line.

Every argument is checked before it is formatted into a line: a card path is printable ASCII, up to 200 characters, with
no `..` segment (`ls` takes no space in it); a path that is written also has no `|`, backslash, empty name, trailing `/`
or space at either end of a name, and is not `/`, and `mv` does not move a name onto or below itself (compared without
case, `.` segments or the dots that end a name); a line is 255 characters at most; a profile path (`prof load`) has the
same characters, length and `..` rule, is relative to `/profile`, ends in `.rt4` and may hold spaces (the name `save`
takes is such a path that does not start with `-` and, as `/profile/<name>`, also passes the rule for a path that is
written, so it is 191 characters at most); a field is an
integer in `0..0x4000000`, 2 to 128 lower-case hex characters or a digest of exactly 64; the slot of `snap` is `1` or
`2`, the source of `vmeas` one digit from 0 to 3 and the token of `fwup go` 1 to 16 hex digits; a button is on the list.
A string with a `\r` in it cannot get through any of them.

**The only binary frames it writes** are three types of RTL1 frame:

| Type | Name | When |
|---|---|---|
| 3 | data | A piece of a file, at most 2,048 bytes, in an upload; an empty one ends it. Only `Session.upload()` writes it, and only `put` calls that, through the gate. |
| 4 | acknowledgement | After each data or response frame it has checked, in a download. |
| 6 | abort | To stop a transfer that stalled, was damaged, exceeded its bounds or was interrupted, or after an upload that failed past a usable ready line, unless the unit had ended it itself or the port had failed. |

Only a data frame carries file content from the MiSTer, and only `put` writes one. The tests that pin the words and the
frame types are named in [guarantee 2](#the-five-guarantees).

## Everything it writes on the MiSTer

While running (`rt4k`, `python3 -m party_line`):

| Where | What | When |
|---|---|---|
| `/tmp/rt4k-serial.lock/` (a folder holding `pid`) | The port lock. Made by renaming `/tmp/rt4k-serial.lock.<pid>.new` into place; a stale one is moved to `/tmp/rt4k-serial.lock.<pid>.<n>.stale` and deleted; dropped through `.<pid>.<n>.drop`. | Every command that opens the port. |
| The file named by `-o` | The downloaded bytes, written to `<file>.<pid>.part` first and renamed over `<file>` once they are whole and flushed; the folder is synced after. A leftover `<file>.<pid>.part` is refused, and so is an existing `<file>` that is not a regular file (a device, FIFO or symlink), before the port is opened. With `--sdr`, `shot` also writes the viewing copy of an HDR capture, `<file>` with a final `.png` replaced by `-sdr.png` (or `-sdr.png` added), the same way; that name is checked before the port too. | `get -o`, `shot -o`, `sget -o`. |
| `/media/fat/party-line/replaced/<time>/<card path>` | A copy of a file on the unit's card, made before `put`, `mv --replace` or `save --replace` replaces it or `rm` removes it, written as a download to `-o` is (to a part file, flushed, renamed); the folders are made first, one for each run, and everything is synced to disk before the write is sent. Nothing removes them. | `put`, `mv` or `save` with `--replace --apply` over a file that is there, and `rm --apply` of a file. |
| `/tmp/party-line/watch.log` | One line per event: a time stamp, then at most 512 characters, with the control characters below a space, and DEL, replaced; emptied when it passes 256 KiB. | `rt4k watch`. |
| `/tmp/rt4k-serial.lock-holder` | When the process that holds the lock started. It is written over by the next claim, and never removed. | Every command that opens the port. |
| `/tmp/rt4k-serial.lock.<pid>.new` | The staging folder of a claim; one is left behind if the process is killed between making it and renaming it. | Every command that opens the port. |
| stdout, stderr | The result. | Always. |

The installer (`sh install.sh`, run by the user on the MiSTer). A release packs it and what it installs into one file,
`party-line.sh`, built by `utils/build-installer.sh`. That file downloads nothing: it unpacks itself into a new folder
under `/tmp`, runs `install.sh` with the options it was given, and removes the folder. A file that is cut short is
refused before anything is unpacked (`test_a_cut_short_installer_is_refused`). On a console of the MiSTer's own screen
(`/dev/tty<n>`) it then waits 15 seconds, as the menu closes the console when the script ends
(`test_the_menus_console_is_held`, `test_nothing_waits_over_ssh`).

| Where | What |
|---|---|
| `/media/fat/party-line/` | `party_line/*.py`, the wrapper `rt4k`, its launcher `rt4k.py`, `rt4k-serial.rules`, and with the watcher `dv1-map.ini` (kept if it exists). A module left from an older install that the package no longer has is removed. |
| `/media/fat/linux/user-startup.sh` | Marked blocks: the udev rename right after the shebang and, with `--with-watcher`, the watcher at the end. A later run keeps the watcher unless it is given `--no-watcher`. Replaced as a whole on every run, and so are the blocks an earlier version of the installer wrote. The file is built beside the original and moved into place, the card synced before and after. |
| `/media/fat/linux/user-startup.sh.party-line-bak` | A copy of whatever `user-startup.sh` was there, made once, on the first install. Not made by `--uninstall`, not restored by it. |
| `/media/fat/linux/user-startup.sh.party-line-tmp1.<pid>` to `tmp4` | Scratch files, removed on exit and cleared on the next run. |
| `/media/fat/linux/` | Created if it does not exist. |
| `/media/fat/linux/user-startup.sh` | Created, with a bare shebang, if it does not exist. |
| `/run/udev/rules.d/99-rt4k-serial.rules` | A copy of the rule, on tmpfs, made by the installer now and by the startup block at each boot. Removed by `--uninstall`. |

The udev rule (not the package) renames the unit's `/dev/ttyUSB<n>` node to `/dev/rt4k-serial` whenever the unit is
plugged in.

At boot, the startup block copies the rule, reloads udev and re-triggers a matching device; with the watcher it also
starts the watcher (`rt4k watch`) in the background if none is running. The installer does not wait for a boot: it runs
the same udev steps at once, then stops a watcher that is running, an earlier version's included, and, if the
watcher is on, starts the new one once the old one is gone. The new one gets a session of its own (`setsid`), as
whatever a script leaves running in its own session is killed when the Scripts menu's console closes
(`test_the_watcher_starts_in_a_session_of_its_own`).

The wrapper sets
`PYTHONDONTWRITEBYTECODE=1`, so no `__pycache__` is written to the card, and it runs
`python3 /media/fat/party-line/rt4k.py`, the launcher: `import sys`, `from party_line.cli import main`,
`sys.exit(main())`. A script puts its own folder first on `sys.path`, never the current directory, so as root it
imports the installed package and never a `party_line/`, `json.py` or `sitecustomize.py` in the folder it is run from.
The command line stays short (`python3 /media/fat/party-line/rt4k.py watch`) because the installer and the startup
block find the running watcher by it in `ps` output, which BusyBox truncates.
Tests: `test_wrapper_and_launcher_are_the_documented_files`, `test_wrapper_ignores_the_working_directory`,
`test_the_watcher_is_found_only_as_the_wrapper_starts_it` and `test_the_launcher_imports_only_sys_and_the_command_line`.

`--uninstall` removes the blocks, the rule copy and the files the installer put in `/media/fat/party-line/` (including
the map, saying so), and stops the watcher. The folder goes too if nothing else is in it. Whatever else is there stays and
is named, such as `/media/fat/party-line/replaced/`, the folder for copies of files replaced or removed on the unit's card
(`test_uninstall_keeps_what_it_did_not_install`, `test_uninstall_keeps_the_old_copies`,
`test_an_upgrade_leaves_the_old_copies`). A `/media/fat/party-line/` that holds an `install.sh` is a copy of the
repository: `--uninstall` leaves all of it, and an install is refused before anything is changed
(`test_a_copy_of_the_repository_in_the_folder_is_never_touched`). It leaves the backup `user-startup.sh.party-line-bak`, if one was made, on the card, and the unit's tty
keeps the name `/dev/rt4k-serial` until a reboot; everything else is as the user had it. Installing and then
uninstalling gives back every byte of `user-startup.sh` if it existed before the install; if the installer created it,
it is left with its shebang.

## The five guarantees

Each is enforced by a test that fails if it stops being true. The test names are the tests' own; every one is
checked to exist by `tests/test_docs.py`.

**1. No network, no subprocesses, no dynamic code.** The package's imports are exactly the list in
[Dependencies](#dependencies), and no module calls `eval`, `exec`, `compile` or `__import__`, or any `os` function
that starts a process or reads the environment (`system`, `popen`, `exec*`, `spawn*`, `fork*`, `environ`, `getenv`,
`putenv`, `unsetenv`), however `os` is imported, under its own name or another. The scan reads names and attribute
syntax; an attribute looked up by name at run time (`getattr`), or `os` given another name by an assignment
(`o = os`), would not be caught.
- `test_no_module_imports_or_calls_what_the_audit_forbids` walks every module's syntax tree, and that of the
  short launcher `mister/rt4k.py`, which imports only `sys` and `party_line.cli`.
- `test_the_checker_finds_what_it_forbids` and `test_the_checker_passes_what_is_allowed` show that the walk fails on
  each forbidden thing, and passes the look-alikes (`re.compile`, `os.replace`).
- `bandit -r party_line/ -lll` runs in CI as well.

**2. Only audited words and frame types reach the unit, and a file is written only on request.** File content, renames,
deletes, folder creation, profile saves and flashing are sent only by `put`, `mv`, `rm`, `mkdir`, `save` and `fwup go`,
only with `--apply`, never over an existing file without `--replace`, and the old copy is kept first. The one other
delete is `shot --rm`, of the capture it just took. The first word of every line a command sends is in the table above,
and the only frames a command writes are data frames (from `put`), acknowledgements and aborts. `snap` is named in
`commands.py` and `shot.py` and nowhere else, and the screenshot delete's row `rm` is taken from the table by `shot.py`
alone; the rows `put`, `mv`, `rm`, `mkdir`, `save` and `fwup go` send are named in `commands.py` and, as arguments of
the gate `writes._send()`, in `writes.py`, and only `writes.py` calls `Session.upload()`. The row of `fwup check` goes
through the same gate, which lets it pass without `apply` as it only reads (`commands.UNGATED`). (`remote` presses
buttons as the physical remote does, so a sequence of presses can do whatever the unit's menu can, including saving a
profile.)
- `test_wire_words_are_the_audited_set` pins the set of words.
- `test_the_write_rows_go_through_the_gate` scans the modules for the write rows and for `.upload(`,
  `test_the_gate_scan_sees_each_way_around_it` shows that the scan finds each forbidden form, and
  `test_the_gate_raises_without_apply` that the gate itself refuses without `apply`. The scan reads the source, so a
  row's name or `upload` reached by a name built at run time (`getattr`) is not seen.
- `test_a_stat_reply_is_judged_whole` shows that nothing is written unless `stat` answers with one line, either
  `NOSUCH` or a file or folder at the path asked, and `test_one_nosuch_is_not_believed` and
  `test_a_damaged_second_reply_is_refused` that a path is taken for free only after two replies that are each the one
  `NOSUCH` line.
- `test_a_dry_run_changes_nothing` runs every write without `--apply` against the fake unit,
  `test_a_replace_without_the_flag_changes_nothing` those that can replace a file, and
  `test_no_write_goes_out_without_its_copy` and `test_the_old_file_is_kept_before_the_first_write` those that replace or
  remove one. `test_a_write_is_never_sent_twice` shows that a failed `put` is not tried again; the tests of silence and
  of noise named below show it for the others.
- `test_a_staged_version_other_than_the_one_named_is_never_flashed` and `test_a_flash_without_a_version_sends_nothing`
  show that only the version named with `--apply` is flashed.
- `test_a_version_below_the_floor_is_never_flashed` shows that a staged version older than 1.99.0 draws no `fwup go`,
  `test_a_refused_fwup_go_is_refused_and_the_speed_comes_back` what is taken for a refusal, and
  `test_noise_from_a_restarting_unit_is_not_a_failure` and `test_ctrl_c_right_after_fwup_go_sends_nothing_more` that
  after anything else the line is not sent again, and after Ctrl-C that no speed change follows it.
- `test_only_audited_words_and_frames_reach_the_unit` runs every subcommand and its variants, with a stall on, against
  the fake unit, and checks what it received: words, frame types, that the port was released. Left out are the card
  writes without `--apply` (run by `test_a_dry_run_changes_nothing`) and with `--replace` (run by
  `test_the_old_file_is_kept_before_the_first_write`), `fwup go --apply` (run by
  `test_a_flash_is_waited_for_no_longer_than_its_limit`), `watch` without `--once`, which repeats the same load, and
  `shot --rows` and `--step`, which read the picture as `get --rows` and `--step` do, and those are run.
- `test_only_the_commands_table_and_the_shot_module_name_the_capture_commands` pins where `snap` is named, and
  `test_only_the_shot_module_sends_the_screenshot_delete` which module takes the row `rm`;
  `test_the_scan_sees_the_screenshot_delete` shows that this scan finds it.
- `test_a_reply_that_is_not_the_units_word_leaves_it_unknown`, `test_silence_after_a_write_leaves_it_unknown` and
  `test_a_known_refusal_was_not_applied` show that `mv`, `rm` and `mkdir` report a write as done or not done only in the
  unit's own words. `test_an_error_after_a_forced_mv_leaves_it_unknown` shows that an error line after `mv -f` is not
  taken to mean "not done", and `test_a_folder_line_without_a_size_of_zero_is_not_believed` that a `stat` line that
  names a folder without `sz=0` is refused and nothing that changes the card is sent.
- `test_a_save_answered_by_another_line_is_not_known`, `test_a_save_the_unit_does_not_answer_is_not_known` and
  `test_only_the_units_known_lines_refuse_a_save` show the same for `save`, and
  `test_a_failed_save_over_a_profile_is_not_called_undone` that `prof save fail` over a profile is not taken to mean
  that the old one is whole.
- `test_the_scan_sees_a_capture_word_however_it_is_quoted` shows that the scan finds a word however it is quoted.
- `test_a_conversation_is_told_from_its_probe` shows that the traffic check does not mistake a bare connection for a
  command.
- The five reads offered only on the firmware they were measured on send nothing past the connect probe on any
  other: `test_osd2_on_unmeasured_firmware_is_unsupported_and_sends_nothing_past_ver`,
  `test_sget_on_unmeasured_firmware_is_unsupported_and_sends_nothing_past_ver`,
  `test_vmeas_on_unmeasured_firmware_is_unsupported_and_sends_nothing_past_ver`,
  `test_mode_on_unmeasured_firmware_is_unsupported_and_sends_nothing_past_ver` and
  `test_dv1_on_unmeasured_firmware_is_unsupported_and_sends_nothing_past_ver`, with
  `test_check_measured_lets_only_the_measured_firmware_through`,
  `test_the_measured_reads_gate_names_only_the_firmware_it_was_measured_on` and `test_gates`, which pin the gate itself:
  the exact string `1.99.26`, so a later patch release, a fourth part or a garbled version is not let through.
- `test_a_sleeping_unit_is_sent_only_audited_words_and_one_pwr_on`, `test_wake_reaches_a_sleeping_unit_that_answers_nothing_to_ver`
  and `test_only_wake_sends_to_a_unit_that_did_not_answer_ver` show that `wake` alone sends past a silent probe, with one `pwr on`.

**3. The live state is written in three ways only**: loading a profile (`prof load`), pressing a button (`remote`,
and `pwr on` for `wake`), and the catalogued settings (`poke`, then `apply full`). `peek`, `poke` and `apply` are named
only by `commands.py` and `settings.py`. (`fwup go` also ends the live state: the unit restarts, and is expected to load
its start-up profile, as it does when it is woken; which profile it is on after a flash was not recorded.)
- `test_only_the_commands_table_and_the_settings_module_name_the_memory_commands`.
- `test_the_scan_sees_a_memory_word_however_it_is_quoted`.
- `test_internal_rows_are_the_settings_and_screenshot_helpers` pins which rows are helpers, the two rows `vmeas` is made
  of and the rows of `writes.py` among them, and `test_every_subcommand_is_driven_below` pins the subcommands: no helper
  has the name of one but the screenshot delete `rm`, and `rt4k rm` does not send that row but `card-rm`.
- `test_dv1_on_an_unknown_layout_sends_no_peek` and `test_dv1_offset_is_below_every_layouts_poke_limit` show that
  `dv1`, which reads, goes through the same layout gate as a write and reads only below the poke limit.
- `test_a_write_on_an_unknown_layout_pokes_nothing`, `test_a_write_past_the_layouts_poke_limit_pokes_nothing` and
  `test_a_pair_that_does_not_fit_sends_nothing_at_all` show what the settings gate refuses.

**4. One process on the port.** Each command that talks to the unit takes `/tmp/rt4k-serial.lock` first and gives it
back whatever happens (`set list` does not touch the unit; the watcher takes it for each load only). A
holder whose process is gone from `/proc`, or whose process id another process has since been given, is stale and is replaced. The command line waits up to 90 s for the lock;
the watcher does not wait. There is no way to skip it from the command line or the `api` module. The lock has two known limits, in
[the lock](#the-lock).
- `test_take_lock_claims_the_port_and_drop_lock_frees_it`, `test_take_lock_leaves_a_live_holder_alone` and
  `test_take_lock_steals_the_lock_of_a_pid_that_is_gone`.
- `test_take_lock_waits_no_longer_than_asked` and `test_take_lock_takes_the_port_the_moment_it_is_freed`.
- `test_drop_lock_never_removes_another_processs_lock`.
- `test_a_port_in_use_is_busy_and_is_left_alone` and `test_a_busy_port_is_exit_2` show that a busy port sends nothing.
- `test_ctrl_c_passes_through_and_the_lock_goes` and `test_every_failure_is_a_result_and_leaves_nothing_behind` show the
  lock is released on interrupt and on every failure.

SIGTERM and SIGHUP are not handled (the package may not import `signal`): a process ended that way, such as by the
installer stopping the watcher or by a closed SSH session, sends no abort frame, does not return the unit to 2,000,000
baud and does not release the lock. The next run recovers: a dead holder's lock is taken over, and the speed ladder
finds the unit wherever it is. A run started at once after a `put` that was ended while it was sending may be
`no_reply`, though: the unit swallows the lines it is sent until it has given the upload up, about 4.5 s after the last
byte (measured on 1.99.26).

**5. Device bytes are untrusted.** Every reply and every transfer has a deadline and a size cap; every count is
bounded by the data it describes; parsers are linear in their input; and `api.run` never raises for anything the
device or the user can send. The limits are: a reply 30 s and 1,024 lines, a line 4,096 bytes, a capture 900 s from its
start until the unit says it is done (`test_a_capture_that_never_ends_is_given_up_on_at_the_real_deadline`), a window
262,144 bytes, 30 s and a stop after 2 s without a byte, 4 attempts per window, no window short of one frame (2,048
bytes) unless it is the last of its range, at most ceil(length / 2,048) + 1 windows per range, a file 64 MiB, a menu 256
rows, a number 9 digits, 16,384 ranges. These commands, and an upload, have limits of their own:
- **`counters`** takes at most 64 keys, and without all of `oerr`, `ring_drop`, `queue_drop` and `linedrop` the reply
  is a `protocol` failure. `test_more_counters_than_the_cap_are_nothing`,
  `test_counters_without_a_loss_counter_are_nothing` and `test_counters_that_cannot_be_used_are_a_protocol_error`.
  Only what follows `status ` on a line is read: `test_counters_are_read_only_from_status_lines`.
- **`sget`** takes a block no larger than the window (262,144 bytes) and of exactly the size its ready line gives, read
  before any data is taken: a size that is missing, not a plain number of at most 9 digits or over the window is aborted
  before a byte is accepted. `test_a_sized_download_over_a_window_is_aborted_before_any_data`,
  `test_a_sized_download_of_a_size_with_too_many_digits_is_refused_as_too_big`,
  `test_a_sized_download_without_a_usable_size_is_an_error`,
  `test_a_sized_download_of_another_length_than_its_ready_line_is_an_error` and
  `test_sget_of_a_block_over_the_window_is_refused`.
- **The cursor of `osd`** is the number of one of the rows returned, so below 256: only the first colour byte of each
  of those rows is looked at, and none unless the ready line's `cells` is `rows` × `stride`.
  `test_the_cursor_is_a_row_of_the_screen` and `test_osd_whose_colours_cannot_be_placed_has_no_cursor`.
- **`osd2`** is one acknowledged transfer of one window, cut into at most 256 rows, and takes from the ready line
  `on` and `osk`, as text, and `rows`, `cols` and `stride`, as numbers of at most 9 digits; without an `on` and an
  `osk`, at least one row and `cols` from 1 to `stride` it is a `protocol` failure.
  `test_osd2_has_at_most_256_rows` and `test_osd2_without_usable_fields_is_a_protocol_error`.
- **`vmeas`** reads at most 4,096 bytes, in requests of at most 256 (one request of 224 on 1.99.26), from a source 0 to
  3; its header must give a plain size from 1 to 4,096 for the source asked, else no block is requested. The
  requests of a block are bounded by that size (at most 16, of at most 256 bytes) and are all sent in one stay; every
  reply must then start at its offset and be exactly the bytes asked for, else the read is a `protocol` failure. A run
  of text requests is also bounded by 16,384.
  `test_vmeas_of_the_largest_block_is_read_in_16_requests_in_one_stay`,
  `test_vmeas_of_a_block_over_256_bytes_is_read_in_requests_of_256_in_one_stay`,
  `test_vmeas_header_that_cannot_be_used_is_a_protocol_error`,
  `test_vmeas_block_that_is_short_misplaced_or_refused_is_a_protocol_error`,
  `test_parse_vmeas_chunk_refuses_what_is_not_a_block`, `test_vmeas_source_is_one_digit_from_0_to_3`,
  `test_more_text_requests_than_max_ranges_send_nothing` and `test_only_text_commands_that_take_a_range_run_in_a_stay`.
  The timing is decoded only from a block of the size and layout version measured, and a rate whose divisor is 0 is
  `null`: `test_parse_timing_of_an_idle_source_has_no_frequencies` and `test_vmeas_on_an_unmeasured_layout_has_no_timing`.
- **`mode`** reads one screen, the `osd` transfer with its 256 rows and its window, and looks in it for one of two row
  forms in linear time; a screen whose ready line gives no layout of rows fails the whole command, and so does a
  failed read. `test_parse_shown_mode_of_many_long_rows_is_quick`,
  `test_mode_whose_screen_cannot_be_laid_out_fails_whole`, `test_mode_whose_screen_read_fails_fails_whole` and
  `test_mode_whose_measurement_fails_is_a_protocol_error_and_reads_no_screen`. A number the layout holds that is not
  one of the four measured has no name and no slot: `test_mode_of_an_unmeasured_number_has_no_slot_or_name`.
- **`dv1`** takes four bytes at `0x1eac` and nothing else: a `peek` answered for another offset or length, or a word
  that is neither 0 nor 1, is a `protocol` failure. `test_dv1_whose_peek_answers_another_offset_or_length_is_a_protocol_error`
  and `test_dv1_of_a_value_other_than_0_or_1_is_a_protocol_error`.
- **`shot --sdr`** expands the picture's data to at most one byte past height × (1 + 3 × width), with sides of at most
  8,192, and needs exactly that many bytes, the end of the stream and rows that use no filter; a picture that gives less
  or more is a `protocol` failure. It takes one `IDAT` chunk and refuses a second as it is met, so a file of many cannot
  fill the memory either. `test_a_stream_that_expands_past_its_picture_is_cut_off`,
  `test_a_picture_of_many_data_chunks_is_refused_without_keeping_them`,
  `test_a_stream_that_is_not_the_rows_its_header_gives_is_refused`, `test_a_damaged_stream_is_a_zlib_error` and
  `test_a_copy_that_cannot_be_made_is_a_protocol_error`.
- **An upload** (`Session.upload()`) sends at most 64 MiB, waits for `put done` for 10 s, or 1 s for each 100,000 bytes
  if that is longer, and counts at most 1,024 other lines in all. One that did not succeed after it began, or may have
  begun, is followed by 6 s of reading and throwing away (there is no such wait when the unit refused the `put` line or
  the port has failed), and nothing is sent a second time. Sending the frames has no deadline of its own: it is
  bounded by the file's size and by 30 s for each wait for the port to take more. `test_render_refuses_unsafe_fields`,
  `test_the_wait_for_the_end_grows_with_the_size`, `test_silence_after_the_last_frame_is_no_reply`,
  `test_a_unit_that_babbles_during_an_upload_is_cut_off`, `test_a_ready_line_without_a_nonce_sends_no_frame`,
  `test_a_damaged_ready_line_is_waited_out` and
  `test_a_refusal_behind_the_bytes_of_a_nak_ends_the_upload`.
- **`mv`, `rm`, `mkdir` and `save`** wait 5 s for the unit's line and take only its exact `ok` or refusal; `rm`,
  `mv --replace` and `save --replace` remove or write over no file larger than 64 MiB.
  `test_a_write_of_one_line_waits_longer_for_its_first`, `test_save_waits_as_long_as_the_unit_takes`,
  `test_rm_of_a_file_over_the_limit_is_refused`, `test_save_onto_a_file_over_the_limit_is_refused`,
  `test_rm_of_a_file_without_a_usable_size_sends_nothing` and
  `test_a_mv_line_over_255_characters_is_refused_before_the_port`.
- **`fwup check`** waits 29 s for the unit's first line, under the 30 s a reply may take, and takes a version and a
  token of 1 to 16 hex digits from its `fwup ok` line. Such a line without them is a `protocol` failure, and a reply
  without such a line is `refused`. `test_a_silent_fwup_check_is_no_reply`,
  `test_a_fwup_line_that_cannot_be_used_is_a_protocol_error` and `test_fwup_check_with_nothing_staged_is_refused`.
- **`fwup go`** waits 29 s at most for a first line, and then looks for the unit: first 10 s after the end of that wait,
  then with 5 s between two looks, until one ends 300 s or more after the sending. Until 60 s after the sending an
  answer on the version the unit ran before counts as none, unless the staged version is the same one.
  `test_a_flash_is_waited_for_no_longer_than_its_limit`,
  `test_a_unit_that_never_comes_back_says_how_to_recover` and
  `test_a_unit_that_comes_back_on_the_old_version_is_verify_failed`.
- **`put`** sends a file of at most 64 MiB, keeps no file larger than that, and trusts no size from `stat`: it must be a
  plain number, and agree with the size the download gave and the bytes that arrived. A command line is at most 255
  characters. `test_a_size_that_does_not_agree_writes_nothing`, `test_a_file_on_the_card_over_the_limit_is_not_fetched`
  and `test_a_line_over_255_characters_is_refused_before_the_port`.
- `test_a_babbling_unit_is_cut_off_by_the_line_cap`, `test_a_babbling_unit_is_cut_off_by_the_clock` and
  `test_a_line_that_is_far_too_long_is_an_error`.
- `test_a_unit_that_stops_sending_is_an_error`, `test_a_unit_that_trickles_bytes_is_cut_off_at_the_window_deadline`
  and `test_a_unit_that_sends_more_than_a_window_is_cut_off`.
- `test_a_file_over_the_cap_is_refused_before_any_data` and `test_a_window_that_keeps_failing_gives_up_after_four_attempts`.
- `test_a_unit_that_serves_one_byte_windows_fails_the_read`, `test_a_unit_that_serves_4096_byte_windows_is_read_whole`
  and `test_a_range_never_takes_more_windows_than_its_length_needs`.
- `test_osd_has_at_most_256_rows`, `test_parse_fields_is_linear_on_a_long_line`,
  `test_decoder_is_linear_on_a_long_run_of_magic_bytes` and `test_decoder_is_linear_on_many_frames_in_one_read`.
- `test_every_failure_is_a_result_and_leaves_nothing_behind` runs a unit that is unplugged, silent, too old, babbling,
  refusing and corrupting, and checks a result, no lock and no open descriptor are left.
- `test_a_unit_unplugged_mid_command_is_an_os_error` and `test_a_unit_unplugged_mid_transfer_is_an_os_error_and_the_port_can_still_be_closed`.
- `test_a_name_that_is_not_a_command_is_a_programmer_error` pins the one exception: an unknown or internal command
  name given to `api.run` raises `KeyError`, which argv and the unit cannot cause.

## Security-critical code paths

### Finding the port

`port.find_tty` lists `ttyUSB*` in `/sys/class/tty`, reads the USB vendor and product id two levels above each, and
accepts only `0403:6001`. It then checks that the node in `/dev` (`rt4k-serial`, else the kernel name) is a character
device with the major and minor number sysfs gave, so a name that has been replaced by something else is not used.
It warns when it had to use the kernel name, because the udev rename is then not active.
Tests: `test_find_tty_prefers_the_renamed_node`, `test_find_tty_warns_when_only_the_kernel_name_exists`,
`test_find_tty_ignores_a_tty_that_is_not_the_unit`.

### The lock

The lock is a folder that holds the owner's process id. It is built under a private name and renamed into place, so it
never exists without its pid. A pid can be given to another process once its own has died, so when the process that took
the lock started is noted beside it, in `/tmp/rt4k-serial.lock-holder`, with its pid and the lock's device and inode. A
lock whose pid now belongs to a process that started at another time is stale. The note is not in the lock's folder,
which a tool that shares the lock clears with a bare `rmdir`. A lock without a note of its own is judged by its pid alone. A stale lock is renamed aside, checked to be the one that was judged stale (same device and inode, same pid, still
gone, and for one with no pid, older than 5 s) and deleted; if it was not, it is put back, provided the lock path is still free (if it has been taken meanwhile, the copy
is left under its aside name).

**Two known limits**, both stated in `port._claim` and `port._steal` (a code comment in the first, the docstring of the second).

(a) `rename(2)` replaces an empty target folder without complaint, so `_claim` looks before it renames. Between that
look and the rename, an empty folder made by a tool that claims the lock with a bare `mkdir` can be replaced, and two
tools can both believe they hold the port.

(b) In a steal, the lock path is free from the moment the stale lock is moved aside until it is moved back. Another
claimant can take it in that time; the moved copy is then left under its aside name, not put back, and two holders can
coexist. A crash in that span leaves a live lock stranded at its aside name. It takes a holder that died, a second
stealer or claimant, and an interleaving within a few system calls. A directory lock shared with a bare-`mkdir` claimant
has no atomic compare-and-swap, so the windows are narrowed, not closed.
Tests: `test_a_lock_whose_pid_was_given_to_another_process_is_stale`,
`test_a_holder_whose_start_cannot_be_read_is_left_alone`,
`test_a_note_about_another_lock_says_nothing_about_this_one`,
`test_the_lock_holds_only_its_pid`,
`test_take_lock_puts_back_a_live_lock_it_moved_by_mistake`,
`test_take_lock_does_not_rename_over_an_empty_directory_that_took_the_path`,
`test_take_lock_keeps_a_live_lock_when_the_rename_back_fails`.

### Path and field validation

Paths, buttons, slots, and the named fields of a line are validated in `commands.py` before a line is formatted; the
rules are in [Everything it can send](#everything-it-can-send). `stat`, `get`, `put`, `mv`, `rm`, `mkdir` and `save`
take spaces inside names, which the unit took whole on 1.99.26; `ls` still refuses one (the package's rule). A line over
255 characters is refused for every row, as the unit drops it without a word (measured on 1.99.26 with `put` and `mv`).
A refused argument never opens the port. Tests: `test_render_refuses`, `test_render_refuses_unsafe_fields`,
`test_poke_refuses_data_that_carries_a_second_command`, `test_card_paths_still_refuse_spaces`,
`test_screenshot_paths_refused`, `test_write_paths_refused`,
`test_a_line_of_255_characters_is_rendered_and_one_of_256_is_refused`, `test_a_target_is_held_to_the_rows_path_rule`,
`test_mv_onto_itself_is_an_invalid_argument`, `test_save_names_refused`, `test_a_refused_argument_never_opens_the_port`.

### Writing settings

`set` resolves every name and encodes every value before the port is opened; a name that fits no setting or several, a
value out of range, or a setting named twice sends nothing. It then, in one conversation, sends `struct`, and goes on
only if the firmware **and** the whole `struct` line equal a row of `firmware.LAYOUTS`. A number is writable only where
its menu range is known (today 19 of the 35 numbers, their ranges measured on firmware 1.99.26 only; the sixteen Input
Crop trims, one row for each edge of each of four input modes, are read-only). Each setting is poked in turn, then
`apply full` is sent once, then each is read back with `peek` and compared with what was written. A setting that does
not read back as written is `verify_failed`. If a poke fails part way, nothing is applied, and the result names the
settings already in the block and the values they read back as; so does a refusal of `apply` itself. `apply` waits 2 s
for its first reply line, so a late one cannot be read as the answer to the next `peek`. A read-back that fails after
the apply keeps its code, and the message starts "applied; could not read back" and still names a setting that read
back as something else. An offset past the layout's `poke_limit` is never sent: the catalog is tested against
every layout, and `settings` checks again before the first poke. Tests:
`test_a_write_pokes_applies_and_reads_back_in_that_order`,
`test_a_write_that_does_not_stick_is_verify_failed_naming_the_settings`,
`test_a_refused_poke_ends_the_write_before_apply_and_names_what_was_already_poked`,
`test_a_refused_apply_is_refused_and_names_what_was_left_poked`, `test_apply_waits_two_seconds_for_its_first_line`,
`test_a_read_back_that_fails_after_apply_says_the_settings_were_applied`,
`test_a_read_back_that_fails_for_one_setting_still_names_another_that_was_not_kept`, `test_catalog_fits_every_layout`.

### The `rm` fence

This fence is about the screenshot delete, the row `rm`, which is reachable only through `shot --rm`. It is sent only if
`-o` was given, only after the picture was fetched and saved, only for the path the unit named for the capture that same
run took, and only if that path is `/screenshots/<name>.png` with a plain name (1 to 64 letters, digits, spaces, dots,
dashes, underscores). The function that sends it refuses to run without a saved picture, so the fence is not only in its
caller. Tests: `test_the_capture_just_taken_is_removed_after_it_is_saved`,
`test_only_the_capture_this_run_took_is_removed`, `test_a_failed_fetch_sends_no_rm_and_leaves_the_capture`,
`test_a_failed_save_sends_no_rm_and_leaves_the_capture`, `test_the_rm_itself_refuses_to_go_without_a_saved_picture`,
`test_an_odd_capture_name_is_a_protocol_error_and_nothing_is_fetched_or_removed`.

`rt4k rm` sends the same word for any path, through a row of its own, and is fenced differently: by the gate
(`--apply`) and by the copy kept of a file before it is deleted.

### The installer's edit of `user-startup.sh`

The installer edits a file on a FAT card that the MiSTer runs as root at every boot. It treats the file as untrusted:
it refuses a file with a NUL byte; it finds its own blocks by exact marker lines (one trailing `\r` allowed) in one pass
that also checks that blocks do not nest, overlap or stay open, and refuses to touch a file where they do; it builds
the new file beside the old one and moves it in, with the card synced before and after; it copies whatever `user-startup.sh` is there to the backup name once, on the first install; and uninstalling restores every byte, including a last line that had no newline.
Tests: `test_install_then_uninstall_restores_every_byte`, `test_a_broken_block_is_refused_and_nothing_changes`,
`test_overlapping_blocks_are_refused_untouched`, `test_a_file_with_a_nul_byte_is_refused_untouched`,
`test_the_card_is_flushed_around_the_rename`, `test_uninstall_never_writes_a_backup`.

### The udev rule

`mister/rt4k-serial.rules`:

```
ACTION=="add", SUBSYSTEM=="tty", SUBSYSTEMS=="usb", ATTRS{idVendor}=="0403", ATTRS{idProduct}=="6001", RUN+="/bin/mv /dev/%k /dev/rt4k-serial"
```

It renames the unit's tty so that Zaparoo's reader scan (which re-programs every `/dev/ttyUSB*` once a second) leaves it
alone; see [zaparoo.md](zaparoo.md). **Its limit:** it matches FTDI's generic FT232R id, not anything specific to the
RT4K. A second FT232R on the MiSTer (another serial adapter) would match too, and the two would fight over the name
`/dev/rt4k-serial`; the one that appears later replaces the other's node. The installer warns if it sees two
(`test_a_second_adapter_with_the_same_chip_is_warned_about`). The package then finds the unit by the id and the node's device
numbers, so it may open the wrong FT232R; it sends that device `\r\n` and `ver`, and sends nothing more unless the
device answers `ver` as an RT4K does (`rt4k wake` alone sends a device that does not answer `ver` as an RT4K does one `pwr on`). If a second FT232R is needed, the rule has to be narrowed by hand (for
example with the device's serial number) before it is used.

## Firmware

| Firmware | What the package does | Tested |
|---|---|---|
| Older than 1.99.0, or not a version | `unsupported`; nothing after the probe `ver` is sent. A staged version like this is not flashed. | Against the fake only. |
| 1.99.0 up to 1.99.8 | Reads work, expected. `shot`, `osd2`, `sget`, `vmeas`, `mode`, `dv1` and `set` are `unsupported`. | **Not run** on this firmware. |
| 1.99.9 up to 1.99.20, and 1.99.22 up to 1.99.25 | Reads and `shot` pass the version gate. `osd2`, `sget`, `vmeas`, `mode`, `dv1` and `set` are `unsupported`. | **Not run** on this firmware. |
| 1.99.21 | Everything but `osd2`, `sget`, `vmeas`, `mode` and `dv1`, which are `unsupported`. `set` only if `struct` says `size=22876 poke_limit=22504 pad0=9696 ver=109`. | One RT4K Pro, recorded on 2026-12-04, before the unit was updated; the reads but `counters`, whose reply was recorded on 1.99.26 only, and the `snap` status line. |
| 1.99.26 | Everything, `osd2`, `sget`, `vmeas`, `mode` and `dv1` included. `set` and `dv1` only if `struct` says the same line. | One RT4K Pro, build `b1203d`, the same `struct` line as 1.99.21: `load`, `wake`, `set NAME VALUE` (poke, `apply full ok`, read-back and the unit's menu), `shot --rm`, `remote menu`, `down` and `pwr`, and all the reads ([protocol.md](protocol.md#seen-on-19926)). Fourteen rows of the Advanced CRT Effects page were checked against the unit's own menu, which corrected Bezel Brightness's scale, and later the menu was stepped to both ends of seventeen numbers, which gave their ranges and corrected Refl. Inset's base (no trim, of the four edges in the four input modes read, has a range found). Those ranges and the base were measured on 1.99.26 only; 1.99.21 gets them because its layout line is the same, an inference. All 45 rows the catalog then held decode identically from the live block and from a loaded profile. `sget -a` and `vmeas` were seen with another serial client, and so was the text a menu page and the status overlay show; the word `rt4k dv1` reads was seen to read On, Off, still Off after a profile was loaded, and On again, the first, second and fourth as the unit's menu changed; `rt4k sget`, `rt4k vmeas`, `rt4k mode`, `rt4k dv1` and the trim rows were then run on the unit through the installed package, with the menu core and with the SNES core loaded, and agreed with that client and with the unit's menu ([protocol.md](protocol.md#seen-on-19926)). `osd2 -a`, the reply to `status`, the upload of `put` and the replies to `mv`, `rm`, `mkdir`, `prof save` and `fwup check` were first seen with a separate probe. Then, through the installed package, `set get --all`, `osd --cursor`, `osd2` and `shot --sdr` were run on the unit ([protocol.md](protocol.md#seen-on-19926)). On 2026-12-24 `counters`, `put`, `mv`, `rm`, `mkdir`, `save`, `fwup check` and `fwup go` without `--apply` were run through it too. `fwup go --apply` was run once, from this firmware to 1.99.34. |
| 1.99.27 up to 1.99.33 | Reads and `shot` pass the gate. `osd2`, `sget`, `vmeas`, `mode`, `dv1` and `set` are `unsupported`. | **Not run**. |
| 1.99.34 | As on 1.99.26. | The same RT4K Pro, build `b1222b`, the same `struct` line ([protocol.md](protocol.md#seen-on-19934)). |
| Later than 1.99.34 | Reads and `shot` pass the gate. `osd2`, `sget`, `vmeas`, `mode`, `dv1` and `set` are `unsupported` until the firmware is measured and a layout is added. | **Not run**. |

`osd2`, `sget`, `vmeas`, `mode` and `dv1` are offered only on a firmware named in `firmware.MEASURED_READS`, which holds `1.99.26` and
`1.99.34` and is matched exactly. 1.99.21, which reports the same settings layout line, gets `unsupported` for all five, because what each
reads was measured on 1.99.26 and a layout line does not say the rest is the same. The `cursor` of `osd` is not held
back in this way: it is given on every firmware the package accepts, by a colour byte that was read only on 1.75.0 and
1.99.26, so on any other, 1.99.21 included, it may be `null` or wrong.

`load`, `remote`, `wake`, `put`, `mv`, `rm`, `mkdir`, `save` and `fwup` have no gate of their own: they are offered on
every firmware from 1.99.0 on, though the replies the package reads were seen on 1.99.26 and 1.99.34 only, and what the unit
prints for `fwup go` on 1.99.26 only.

The unit that was used is one RT4K Pro; the RT4K CE has not been tried. The three listed layouts are the rows of
`firmware.LAYOUTS`; a new firmware needs a measured row, not a guess. Not confirmed, among other things (the longer list
is in [protocol.md](protocol.md#not-confirmed)): a flash that fails, a
`set` change saved with `save` and loaded again, a card with no space left, reads on any firmware but 1.99.21,
1.99.26 and 1.99.34, the remote keys other than `menu`, `down` and `pwr`, the installer's rename of a port that is still
`/dev/ttyUSB<n>`, and the installer on a MiSTer with the stock menu. Which settings'
offsets were checked against the unit's menu, and which only against a loaded profile, is in the header of `catalog.py`.

## Design decisions

- **A table, not a shell.** Everything that can be sent is a row of `commands.COMMANDS`, except the speed change
  (`baud <n>` and `baud ok`), which `session` sends itself and `commands.SESSION_WORDS` names; there is no other way for a
  command to put a word on the wire (a program that imports the package can bring a row of its own). A command is a row,
  a fake reply, a line wherever the [user guide](user-guide.md) lists the commands and an example in [api.md](api.md); one that is made of
  several rows (`status`, `vmeas`, `mode`, `dv1`, `shot`, `set`, `put`, `mv`, `rm`, `mkdir`, `save`, `fwup`; `watch`
  loops over `load`) is a function of its own that sends them, and also adds its parser, its help constant and its text
  output (see the [style guide](style-guide.md#adding-a-command)).
- **One result shape.** The command line and the Python API give the same `Result`; the command line is a printer
  over it.
- **Windows, not whole files.** A file is read 262,144 bytes at a time, each window acknowledged, checked against the
  SHA-256, bounded in time and retried, so a stall costs a window, not a file.
- **2,000,000 baud for commands, 1,000,000 for transfers and long replies.** The unit's serial chip overruns at
  2,000,000 on long replies (measured on firmware 1.75.0 to 1.86.0, not repeated). The package finds the speed at
  connect, since a run that died leaves the unit at the transfer speed. A long text reply needs the transfer speed too:
  the seven-row reply of `vmeas` lost bytes in 16 of 20 reads at 2,000,000 baud and in none of 40 at 1,000,000, seen on
  firmware 1.99.26 with another serial client, so `vmeas` reads its block at 1,000,000 baud, in one stay, and its
  one-line header at 2,000,000, where it was never short. The five-line reply to `status` lost bytes in one of four
  readings at 2,000,000 baud on 1.99.26, so `counters` reads it at 1,000,000 too.
- **Settings are pinned to a measured layout.** `set` writes the unit's memory only where the layout has been measured
  exactly; on any other firmware or layout it neither reads nor writes a setting, by refusal, not by guess.
- **No standing process.** There is no daemon. The watcher is optional, polls a file twice a second, and takes the port
  per load with no wait.
- **Python 3.9 and the standard library.** 3.9 is what the MiSTer's Linux ships and what CI tests alongside 3.13.
- **Failures are results.** A caller never has to catch an exception to learn what the unit did.
- **Flashing is the unit's own.** It is the one operation that can leave the unit needing recovery by hand, so the
  package does no more than have the unit install what is already staged (`fwup go`, only with `--apply`), refuses a
  version it could not talk to afterwards, and waits. It has flashed one unit once.

## Testing strategy

- **A fake RT4K on a pty** (`tests/fake_rt4k.py`). It answers lines from replies **recorded from an RT4K Pro on firmware
  1.99.21** (`tests/fixtures/`) and, for what was only seen later, from an RT4K Pro on firmware 1.99.26: the `vmeas`
  headers and 224-byte blocks (`vmeas-*.raw`, with the menu core loaded and, for source 0, three other cores), the menu
  planes of `osd` with a menu page open and with the status overlay up (`osd-menu-open*.raw`, `osd-status.raw`), the
  second text plane (`osd2.raw`), the reply to `status` (`text17-status.raw`), and a sleeping unit's `Power On
  Requested`, `poke ok 1 @ 9652`, `apply full ok`, `peek 025B4 01`. What `sget` returns and the word `dv1` reads come
  from the fake's own settings block, and its `sget` ready line has the form seen on 1.99.26; it serves frames for
  acknowledged transfers, keeps a settings block and a card, on which the pictures a capture makes, HDR ones included,
  are drawn by `tests/pngs.py` in the unit's layout (no recorded capture is in the tree), and can be made to fail:
  silent, babbling, stalling, corrupting, unplugged, sending bad nonces or sizes. It takes an upload's frames, checks
  their order, size and digest, and can give up, refuse or fall silent part way; it keeps folders and answers `stat`,
  `mv`, `rm`, `mkdir` and `prof save` from its card. It answers `fwup check` in the words the unit used on 1.99.26, with
  a version a test can set and a token it makes up. On `fwup go` it restarts as a new pty under the same names, which
  is invented; what a unit printed for that line, on a port that stayed, is a case of
  `tests/test_writes_fwup.py`. The package runs against it through a real tty, termios and `select`.
- **A virtual clock** (`tests/conftest.py`). It moves by the whole of a wait that ends in silence, and of a pause of
  `shot` or of a flash, and by 5 ms for a read that brings something, so deadlines and stalls are decided by what the
  unit does, never by how fast the machine is; no test sleeps to decide an outcome.
- **One case-dict and `parametrize`** for tests with many inputs.
- **The installer is run, not read**: its tests run it in `sh`, `dash` and BusyBox `sh` against a copy of a card
  (`PARTY_LINE_FAT=<dir>`), with stub tools, and compare bytes. A shell that is not installed is skipped.
- **Documents are tested**: `tests/test_docs.py` replays every example in `docs/api.md`, and checks that this
  page's list of words and of imports, and every test it names, are the real ones.
- **Gates**: ruff, pylint, mypy, bandit, yamllint, shellcheck and pytest with coverage (the gate is 95 %; the suite
  is at 100 %), on Python 3.13, in CI and in `utils/pre-push.sh`. CI runs the tests on 3.9 as well;
  `utils/pre-push.sh` does not, so run `.venv39/bin/pytest` for that.
- Not covered by any test: the real unit. The tests show the package does what it says against recorded replies and
  injected faults; they cannot show that the firmware does.

## Dependencies

None at runtime: `dependencies = []` in `pyproject.toml`, Python 3.9 or later. The runtime imports of the package are
exactly these (`tests/test_docs.py` fails if a module imports anything else, or one of these goes unused):

```
__future__ argparse base64 binascii configparser dataclasses hashlib json os re select stat string struct sys termios time typing zlib
```

The tools for development (ruff, pylint, mypy, bandit, yamllint, pytest, pytest-cov) are pinned by hash in
`requirements-dev.txt` and `requirements-test.txt`.

## File sizes

Re-measured at the last commit that changed a module's size. `Lines` is `wc -l party_line/*.py`; `Statements` is the
`Stmts` column of `pytest --cov-report=term` on Python 3.13 (2,898 in all on 3.9). Every statement is covered.

| Module | Lines | Statements |
|---|---|---|
| `__init__.py` | 3 | 1 |
| `__main__.py` | 10 | 5 |
| `answers.py` | 34 | 12 |
| `api.py` | 531 | 234 |
| `catalog.py` | 770 | 94 |
| `cli.py` | 475 | 255 |
| `commands.py` | 1,003 | 295 |
| `errors.py` | 56 | 17 |
| `firmware.py` | 175 | 54 |
| `port.py` | 406 | 202 |
| `rtl1.py` | 151 | 62 |
| `session.py` | 1,194 | 607 |
| `settings.py` | 436 | 195 |
| `shot.py` | 724 | 316 |
| `watch.py` | 193 | 105 |
| `wording.py` | 170 | 45 |
| `writes.py` | 881 | 400 |
| **Total** | **7,212** | **2,899** |

## Verification

From a clone, with the two virtual environments of [CONTRIBUTING.md](../CONTRIBUTING.md#set-up):

```sh
sh utils/pre-push.sh                                    # the tools CI runs; ends "All checks passed."
.venv/bin/pytest --no-cov tests/test_guarantees.py tests/test_docs.py   # the guarantees and these documents
.venv39/bin/pytest                                      # the whole suite on Python 3.9
grep -nE "socket|subprocess|urllib|http|eval|exec" party_line/*.py   # prints nothing: no import or call of any of them
grep -n "os\.write" party_line/*.py                     # the one place bytes go to the tty: session.py
grep -hE "^(import|from) " party_line/*.py | sort -u    # the imports, to compare with the list above
python3 -c "from party_line import commands; print(sorted(commands.wire_words()))"
wc -l party_line/*.py                                    # the file sizes
.venv/bin/pytest --cov-report=term                      # the statements
```
