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
- It reads no environment variable. Paths and clocks that tests change are module constants.
- It does not flash firmware, and it does not upload files. `fwup`, `put`, `mv`, `i2cr`, `i2cw` and `fpga`
  are never sent, and neither is any word not in the table below.
- No command it sends carries file content or a rename. By themselves, only `snap` (the unit saves a capture) and `rm`
  (sent only for the capture the same run took, after it was fetched and saved) are meant to change the unit's card.
  `remote` presses buttons as the physical remote does, so a sequence of presses can do whatever the unit's menu can,
  including saving a profile. `rm` of a path that holds a space was accepted by firmware 1.99.26 and the file was gone
  afterwards; `apply full` answered `apply full ok` there.
- It sends nothing meant to store settings. A `set` changes the unit's live settings block, which is expected to be
  discarded by a profile load: observed on firmware 1.99.8, and on 1.99.26 loading the profile again put a changed Tube Shape back
  to Flat.
- Nothing of the package runs at boot unless the user installs the watcher with `--with-watcher`; without it, the
  startup block only copies the udev rule, reloads udev and re-triggers the device.
- It collects nothing and sends nothing anywhere.
- It does not hold the serial port between commands. Each command takes the port, does its work and gives it back.

## Threat model

The setting is a single-user MiSTer: everything on it runs as root, and the SD card is FAT, with no file
permissions. Anyone with a shell on it can already do anything this package can, and more, so the package does not
defend against a local attacker. What it does defend against is **mistakes and malformed input** from three places:

| Untrusted input | Why it can be wrong | What the package does |
|---|---|---|
| `argv` | A script, a launcher or a typo | Every argument is validated before the lock is taken or the port opened, with two exceptions: `--rows` past a capture's height is found after the picture's header is read (for `shot`, after the capture was taken), and a setting past the layout's poke limit, read or written, is found after `struct`. A name that is not on the list is refused by the parser. |
| The watcher's map file (`dv1-map.ini`) | Edited by hand, on Windows | Read as plain text with no interpolation; a line or a profile path that is not safe is logged and skipped; the loop never exits because of it. |
| Every byte from the RT4K | A unit that is off, asleep, unplugged mid-transfer, power-cycled, on other firmware or damaged | Every reply has a deadline and a size cap, every count is bounded by the data it describes, and nothing it sends is used as a command, a path or a format, except the file name the unit reports for a capture, which is checked against a strict pattern before it is used as the path for `get` and `rm`. The line that closes a transfer is waited for before the next command is written, 1 s at most and at most 8 lines, and not at all once a window has ended without it; a leftover one is never taken for a reply. |

Not defended: someone who can write to the card (they can change the package, `user-startup.sh` or the map); a
second USB device that presents the FT232R's USB id (it would be sent the probe, a bare line ending and `ver` at up to three speeds, and nothing else unless it answers like
an RT4K, except that one that does not answer `ver` as an RT4K does would be sent a single `pwr on` by `rt4k wake` only; see [the udev rule](#the-udev-rule)); two tools that both ignore the lock.

## Architecture

Eleven modules do the work. Dependencies run one way, as this shows (a module imports only what is named beside it):

```
rtl1  firmware  port                (no package imports)
commands <- firmware
catalog  <- commands
session  <- commands, firmware, port, rtl1
api      <- commands, firmware, port, session
settings <- api, catalog, commands, firmware, port, session
shot     <- api, commands, firmware, port, session
watch    <- api, commands
cli      <- api, commands, settings, shot, watch
__main__ <- cli
```

**Only `session` writes to the tty.** Everything else that touches the port configures it (`port`) or asks `session`
to talk.

| Module | What it is |
|---|---|
| `rtl1` | The RTL1 frame format: encode, decode a byte stream, the CRC. Pure; no I/O. |
| `commands` | The allowlist. `COMMANDS` is the table of everything that can be sent; the command line, the wire text and the tests are derived from it. Validators and the parsers of replies. Pure. |
| `firmware` | Version parsing, the minimum versions (reads 1.75.0, screenshots 1.99.9), the table of measured settings layouts, the exact firmware that `sget`, `vmeas` and `mode` were measured on, and the layout of the input measurement (`vmeas`) measured on 1.99.26, and the names of the four input modes measured there with their numbers. Pure. |
| `port` | Finds the unit's tty through sysfs by USB id, opens it, sets the speed, and takes and drops the lock. |
| `session` | The conversation: finds the unit's speed, sends one allowlisted line at a time, reads replies under deadlines, runs acknowledged transfers and ranged reads, and runs a run of text requests at the transfer speed (any text row whose wire text takes an offset and a length). |
| `api` | `Result`, the failure codes, `run`, `status`, `save`, `check_measured` (the check that a gated command runs on the firmware it was measured on), `mode`, `vmeas`, and `with_session`, which takes the lock, connects and cleans up. |
| `catalog` | The 59 named settings: where each is in the settings block and how it is stored. Pure. |
| `settings` | `set list`, `set get` and `set`, and `dv1`, which reads one word of the block; all with the layout gate. |
| `shot` | Screenshots: take, wait, read the PNG by rows, remove. |
| `watch` | The optional watcher: a loop that loads the profile a map names for the running core. |
| `cli` | The `rt4k` command. |

## Everything it can send

The first word of every line that can reach the unit is one of these 19, which is `commands.wire_words()`: the first
word of each row of the table in `commands.py`, plus the word the session sends for itself (`baud`).

| First word | What is sent | What it does to the unit |
|---|---|---|
| `ver` | `ver` | Reads the firmware version. Also the probe that finds the unit's speed. |
| `prof` | `prof get`; `prof load <path>` | Reads the loaded profile; loads a profile from the card. |
| `input` | `input` | Reads the selected input. |
| `output` | `output` | Reads the selected output. |
| `osd` | `osd -a` | Reads the on-screen menu, as an acknowledged transfer. `rt4k mode` also sends it, after its `vmeas` reads, only on firmware 1.99.26. |
| `ls` | `ls <dir>` | Lists a folder on the card. |
| `stat` | `stat <path>` | Reads a file's size and time. |
| `get` | `get -a -o <offset> -l <length> -- <path>` | Reads a window of a file on the card. |
| `sget` | `sget -a` | Reads the live settings block, whole, as an acknowledged transfer. Offered only on firmware 1.99.26; any other firmware is `unsupported` and nothing is sent after the probe. |
| `remote` | `remote <key>` | Presses one button of the remote. The keys are a fixed list. |
| `pwr` | `pwr on` | Wakes the unit. `rt4k wake` alone sends it to a unit that has answered nothing to `ver`, once, at 2,000,000 baud, after a bare line ending. |
| `baud` | `baud <n>`; `baud ok` | Changes the line speed: `baud 1000000` and `baud 2000000` only. (500,000 is a speed the connect probe listens at, never one it asks for.) |
| `struct` | `struct` | Reads the layout of the settings block. |
| `peek` | `peek 0x<offset> <length>` | Reads the settings block. Only `settings.py` sends it. |
| `poke` | `poke 0x<offset> <bytes>` | Writes at most 64 bytes of the settings block. Only `settings.py` sends it. |
| `apply` | `apply full` | Applies the settings block. Only `settings.py` sends it. |
| `snap` | `snap`; `snap 1`; `snap 2` | Reads the capture's state; starts a capture of the input or output. Only `shot.py` sends it. |
| `rm` | `rm <path>` | Deletes a screenshot. Only `shot.py` sends it, for `/screenshots/<name>.png` and only the capture that run took. |
| `vmeas` | `vmeas -s <source>`; `vmeas -s <source> <offset> <length>` | Reads the unit's measurement of an input: a one-line header, then its block, in requests of at most 256 bytes. The source is one digit from 0 to 3. Offered only on firmware 1.99.26; any other firmware is `unsupported` and nothing is sent after the probe. `rt4k mode` reads source 0 with it, for the byte that holds the input mode number. |

Besides these, the session writes the two bytes `\r\n` once for each speed it tries at connect, to clear a
half-received line (and once more, at 2,000,000 baud, before the `pwr on` that `wake` sends to a unit that answered nothing), and the terminator `\r` after each line.

Every argument is checked before it is formatted into a line: a card path is printable ASCII, up to 200 characters,
with no `..` segment and, except under `/screenshots/`, no space; a field is an integer in `0..0x4000000` or 2 to 128
lower-case hex characters; a button is on the list. A string with a `\r` in it cannot get through any of them.

**The only binary frames it writes** are two types of RTL1 frame:

| Type | Name | When |
|---|---|---|
| 4 | acknowledgement | After each data or response frame it has checked, in a download. |
| 6 | abort | To stop a transfer that stalled, was damaged, exceeded its bounds or was interrupted. |

A frame carries no file content from the MiSTer: nothing is ever uploaded. The tests that pin the words and the frame
types are named in [guarantee 2](#the-five-guarantees).

## Everything it writes on the MiSTer

While running (`rt4k`, `python3 -m party_line`):

| Where | What | When |
|---|---|---|
| `/tmp/rt4k-serial.lock/` (a folder holding `pid`) | The port lock. Made by renaming `/tmp/rt4k-serial.lock.<pid>.new` into place; a stale one is moved to `/tmp/rt4k-serial.lock.<pid>.<n>.stale` and deleted; dropped through `.<pid>.<n>.drop`. | Every command that opens the port. |
| The file named by `-o` | The downloaded bytes, written to `<file>.<pid>.part` first and renamed over `<file>` once they are whole and flushed; the folder is synced after. A leftover `<file>.<pid>.part` is refused, and so is an existing `<file>` that is not a regular file (a device, FIFO or symlink), before the port is opened. | `get -o`, `shot -o`, `sget -o`. |
| `/tmp/party-line/watch.log` | One line per event, each at most 512 characters, with control characters replaced; emptied when it passes 256 KiB. | `rt4k watch`. |
| `/tmp/rt4k-serial.lock.<pid>.new` | The staging folder of a claim; one is left behind if the process is killed between making it and renaming it. | Every command that opens the port. |
| stdout, stderr | The result. | Always. |

The installer (`sh install.sh`, run by the user on the MiSTer):

| Where | What |
|---|---|
| `/media/fat/party-line/` | `party_line/*.py`, the wrapper `rt4k`, its launcher `rt4k.py`, `rt4k-serial.rules`, and with `--with-watcher` `dv1-map.ini` (kept if it exists). A module left from an older install that the package no longer has is removed. |
| `/media/fat/linux/user-startup.sh` | Marked blocks: the udev rename right after the shebang and, with `--with-watcher`, the watcher at the end. Replaced as a whole on every run, and so are the blocks an earlier version of the installer wrote. The file is built beside the original and moved into place, the card synced before and after. |
| `/media/fat/linux/user-startup.sh.party-line-bak` | A copy of whatever `user-startup.sh` was there, made once, on the first install. Not made by `--uninstall`, not restored by it. |
| `/media/fat/linux/user-startup.sh.party-line-tmp1.<pid>` to `tmp4` | Scratch files, removed on exit and cleared on the next run. |
| `/media/fat/linux/` | Created if it does not exist. |
| `/media/fat/linux/user-startup.sh` | Created, with a bare shebang, if it does not exist. |
| `/run/udev/rules.d/99-rt4k-serial.rules` | A copy of the rule, on tmpfs, made by the installer now and by the startup block at each boot. Removed by `--uninstall`. |

The udev rule (not the package) renames the unit's `/dev/ttyUSB<n>` node to `/dev/rt4k-serial` whenever the unit is
plugged in.

At boot, the startup block copies the rule, reloads udev and re-triggers a matching device; with the watcher it also
starts the watcher (`rt4k watch`) in the background if none is running. The wrapper sets
`PYTHONDONTWRITEBYTECODE=1`, so no `__pycache__` is written to the card, and it runs
`python3 /media/fat/party-line/rt4k.py`, the launcher: `import sys`, `from party_line.cli import main`,
`sys.exit(main())`. A script puts its own folder first on `sys.path`, never the current directory, so as root it
imports the installed package and never a `party_line/`, `json.py` or `sitecustomize.py` in the folder it is run from.
The command line stays short (`python3 /media/fat/party-line/rt4k.py watch`) because the installer and the startup
block find the running watcher by it in `ps` output, which BusyBox truncates.
Tests: `test_wrapper_and_launcher_are_the_documented_files`, `test_wrapper_ignores_the_working_directory`,
`test_the_watcher_is_found_only_as_the_wrapper_starts_it` and `test_the_launcher_imports_only_sys_and_the_command_line`.

`--uninstall` removes the blocks, the rule copy and `/media/fat/party-line/` (including the map, saying so), stops the
watcher, and leaves everything else as the user had it. Installing and then uninstalling gives back every byte of
`user-startup.sh` if it existed before the install; if the installer created it, it is left with its shebang.

## The five guarantees

Each is enforced by a test that fails if it stops being true. The test names are the tests' own; every one is
checked to exist by `tests/test_docs.py`.

**1. No network, no subprocesses, no dynamic code.** The package's imports are exactly the list in
[Dependencies](#dependencies), and no module calls `eval`, `exec`, `compile` or `__import__`, or any `os` function
that starts a process or reads the environment (`system`, `popen`, `exec*`, `spawn*`, `fork*`, `environ`, `getenv`,
`putenv`, `unsetenv`), however `os` is imported or aliased. The scan reads names and attribute syntax; an attribute looked up by name at run
time (`getattr`) would not be caught.
- `test_no_module_imports_or_calls_what_the_audit_forbids` walks every module's syntax tree, and that of the
  short launcher `mister/rt4k.py`, which imports only `sys` and `party_line.cli`.
- `test_the_checker_finds_what_it_forbids` and `test_the_checker_passes_what_is_allowed` show that the walk fails on
  each forbidden thing, and passes the look-alikes (`re.compile`, `os.replace`).
- `bandit -r party_line/ -lll` runs in CI as well.

**2. Only audited words and frame types reach the unit; it never sends file content, a rename or a delete outside its own
screenshots.** The first word of every line sent is in the table above, and the only frames written are
acknowledgements and aborts. By themselves, only `snap` and `rm` are meant to change the unit's card, and both are named in `commands.py` and
`shot.py` and nowhere else. (`remote` presses buttons as the physical remote does, so a sequence of presses can do
whatever the unit's menu can, including saving a profile.)
- `test_wire_words_are_the_audited_set` pins the set of words.
- `test_only_audited_words_and_frames_reach_the_unit` runs every subcommand and its variants, with a stall on, against
  the fake unit, and checks what it received: words, frame types, that the port was released.
- `test_only_the_commands_table_and_the_shot_module_name_the_capture_commands` pins where `snap` and `rm` are named.
- `test_the_scan_sees_a_capture_word_however_it_is_quoted` shows that the scan finds a word however it is quoted.
- `test_a_conversation_is_told_from_its_probe` shows that the traffic check does not mistake a bare connection for a
  command.
- `test_a_sleeping_unit_is_sent_only_audited_words_and_one_pwr_on`, `test_wake_reaches_a_sleeping_unit_that_answers_nothing_to_ver`
  and `test_only_wake_sends_to_a_unit_that_did_not_answer_ver` show that `wake` alone sends past a silent probe, with one `pwr on`.

**3. The live state is written in three ways only**: loading a profile (`prof load`), pressing a button (`remote`,
and `pwr on` for `wake`), and the catalogued settings (`poke`, then `apply full`). `peek`, `poke` and `apply` are named
only by `commands.py` and `settings.py`.
- `test_only_the_commands_table_and_the_settings_module_name_the_memory_commands`.
- `test_the_scan_sees_a_memory_word_however_it_is_quoted`.
- `test_internal_rows_are_the_settings_and_screenshot_helpers` shows the helper rows have no subcommand.
- `test_a_write_on_an_unknown_layout_pokes_nothing`, `test_a_write_past_the_layouts_poke_limit_pokes_nothing` and
  `test_a_pair_that_does_not_fit_sends_nothing_at_all` show what the settings gate refuses.

**4. One process on the port.** Each command that talks to the unit takes `/tmp/rt4k-serial.lock` first and gives it
back whatever happens (`set list` does not touch the unit; the watcher takes it for each load only). A
holder whose process is gone from `/proc` is stale and is replaced. The command line waits up to 90 s for the lock;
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
finds the unit wherever it is.

**5. Device bytes are untrusted.** Every reply and every transfer has a deadline and a size cap; every count is
bounded by the data it describes; parsers are linear in their input; and `api.run` never raises for anything the
device or the user can send. The limits are: a reply 30 s and 1,024 lines, a line 4,096 bytes, a window 262,144 bytes,
30 s and a stop after 2 s without a byte, 4 attempts per window, no window short of one frame (2,048 bytes) unless it is the last of its range, at most ceil(length / 2,048) + 1 windows per range, a file 64 MiB, a menu 256 rows, a number 9 digits, 16,384 ranges.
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
never exists without its pid. A stale lock is renamed aside, checked to be the one that was judged stale (same device and inode, same pid, still
dead, and for one with no pid, older than 5 s) and deleted; if it was not, it is put back, provided the lock path is still free (if it has been taken meanwhile, the copy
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
Tests: `test_take_lock_puts_back_a_live_lock_it_moved_by_mistake`,
`test_take_lock_does_not_rename_over_an_empty_directory_that_took_the_path`,
`test_take_lock_keeps_a_live_lock_when_the_rename_back_fails`.

### Path and field validation

Paths, buttons, slots, and the named fields of a line are validated in `commands.py` before a line is formatted; the
rules are in [Everything it can send](#everything-it-can-send). A card path with a space is refused (the package's rule; a recorded `stat` of a spaced screenshot path worked, so this is not
known firmware behaviour), except `/screenshots/<flat name>.png`. A refused argument never opens the port.
Tests: `test_render_refuses`, `test_render_refuses_unsafe_fields`, `test_poke_refuses_data_that_carries_a_second_command`,
`test_card_paths_still_refuse_spaces`, `test_screenshot_paths_refused`,
`test_a_refused_argument_never_opens_the_port`.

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

`rm` is reachable only through `shot --rm`. It is sent only if `-o` was given, only after the picture was fetched and
saved, only for the path the unit named for the capture that same run took, and only if that path is
`/screenshots/<name>.png` with a plain name (1 to 64 letters, digits, spaces, dots, dashes, underscores). The function
that sends it refuses to run without a saved picture, so the fence is not only in its caller.
Tests: `test_the_capture_just_taken_is_removed_after_it_is_saved`, `test_only_the_capture_this_run_took_is_removed`,
`test_a_failed_fetch_sends_no_rm_and_leaves_the_capture`, `test_a_failed_save_sends_no_rm_and_leaves_the_capture`,
`test_the_rm_itself_refuses_to_go_without_a_saved_picture`,
`test_an_odd_capture_name_is_a_protocol_error_and_nothing_is_fetched_or_removed`.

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
`/dev/rt4k-serial`; the one that appears later replaces the other's node. The package then finds the unit by the id and the node's device
numbers, so it may open the wrong FT232R; it sends that device `\r\n` and `ver`, and sends nothing more unless the
device answers `ver` as an RT4K does (`rt4k wake` alone sends a device that does not answer `ver` as an RT4K does one `pwr on`). If a second FT232R is needed, the rule has to be narrowed by hand (for
example with the device's serial number) before it is used.

## Firmware

| Firmware | What the package does | Tested |
|---|---|---|
| Older than 1.75.0, or not a version | `unsupported`; nothing after the probe `ver` is sent. | Against the fake only. |
| 1.75.0 up to 1.99.8 | Reads work, expected. `shot`, `sget`, `vmeas`, `mode`, `dv1` and `set` are `unsupported`. | **Not run** on this firmware. |
| 1.99.9 up to 1.99.20 | Reads and `shot` pass the version gate. `sget`, `vmeas`, `mode`, `dv1` and `set` are `unsupported`. | **Not run** on this firmware. |
| 1.99.21 | Everything but `sget`, `vmeas`, `mode` and `dv1`, which are `unsupported`. `set` only if `struct` says `size=22876 poke_limit=22504 pad0=9696 ver=109`. | One RT4K Pro, recorded on 2026-12-04, before the unit was updated; the reads and the `snap` status line. |
| 1.99.26 | Everything, `sget`, `vmeas`, `mode` and `dv1` included. `set` only if `struct` says the same line. | One RT4K Pro, build `b1203d`, the same `struct` line as 1.99.21: everything now tested, `wake`, `set NAME VALUE` (poke, `apply full ok`, read-back and the unit's menu), `shot --rm`, `remote menu`, `down` and `pwr` ([protocol.md](protocol.md#seen-on-19926)). Fourteen rows of the Advanced CRT Effects page were checked against the unit's own menu, which corrected Bezel Brightness's scale, and later the menu was stepped to both ends of seventeen numbers, which gave their ranges and corrected Refl. Inset's base (no trim, of the four edges in the four input modes read, has a range found). Those ranges and the base were measured on 1.99.26 only; 1.99.21 gets them because its layout line is the same, an inference. All 45 rows the catalog then held decode identically from the live block and from a loaded profile. `sget -a` and `vmeas` were seen with another serial client, and so was the text a menu page and the status overlay show; the word `rt4k dv1` reads was seen to read On, Off, Off and On as the unit's menu changed; `rt4k sget`, `rt4k vmeas`, `rt4k mode` and `rt4k dv1` have not yet been run on the unit. |
| Later than 1.99.26 | Reads and `shot` pass the gate. `sget`, `vmeas`, `mode`, `dv1` and `set` are `unsupported` until the firmware is measured and a layout is added. | **Not run**. |

The unit that was used is one RT4K Pro; the RT4K CE has not been tried. The two listed layouts are the rows of
`firmware.LAYOUTS`; a new firmware needs a measured row, not a guess. Not confirmed (see
[protocol.md](protocol.md#not-confirmed)): reads on firmware before 1.99.21, the remote keys other than `menu`, `down`
and `pwr`, and the installer's live steps (reloading udev, starting and stopping the watcher) on a real MiSTer, which
are tested only against a fake card and through stubs. Which settings' offsets were checked against the unit's menu,
and which only against a loaded profile, is in the header of `catalog.py`.

## Design decisions

- **A table, not a shell.** Everything that can be sent is a row of `commands.COMMANDS`. Adding a command is adding a
  row, a fake reply, a line wherever the README lists the commands and an example in [api.md](api.md); there is no other way to put a word on the wire.
- **One result shape.** The command line and the Python API give the same `Result`; the command line is a printer
  over it.
- **Windows, not whole files.** A file is read 262,144 bytes at a time, each window acknowledged, checked against the
  SHA-256, bounded in time and retried, so a stall costs a window, not a file.
- **2,000,000 baud for commands, 1,000,000 for transfers.** The unit's serial chip overruns at 2,000,000 on long
  replies (measured on firmware 1.75.0 to 1.86.0, not repeated). The package finds the speed at connect, since a run that died leaves the unit at the transfer speed.
- **Settings are pinned to a measured layout.** Writing the unit's memory is only done where the layout has been
  measured exactly; an unknown firmware is read-only by refusal, not by guess.
- **No standing process.** There is no daemon. The watcher is optional, polls a file twice a second, and takes the port
  per load with no wait.
- **Python 3.9 and the standard library.** 3.9 is what the MiSTer's Linux ships and what CI tests alongside 3.13.
- **Failures are results.** A caller never has to catch an exception to learn what the unit did.
- **No flashing.** Not because it cannot be done but because it is the one operation that can brick the unit, and it
  has not been tried on more than one.

## Testing strategy

- **A fake RT4K on a pty** (`tests/fake_rt4k.py`). It answers lines from replies **recorded from an RT4K Pro on
  firmware 1.99.21** (`tests/fixtures/`) and, for what was only seen later, from an RT4K Pro on firmware 1.99.26 (a
  sleeping unit's `Power On Requested`, `poke ok 1 @ 9652`, `apply full ok`, `peek 025B4 01`), serves frames for acknowledged transfers, keeps a settings block and a card,
  and can be made to fail: silent, babbling, stalling, corrupting, unplugged, sending bad nonces or sizes. The
  package runs against it through a real tty, termios and `select`.
- **A virtual clock** (`tests/conftest.py`). Time passes only when the fake has nothing more to say, so deadlines and
  stalls are decided by what the unit does, never by how fast the machine is; no test sleeps to decide an outcome.
- **One case-dict and `parametrize`** for tests with many inputs.
- **The installer is run, not read**: its tests run it in `sh`, `dash` and BusyBox `sh` against a copy of a card
  (`PARTY_LINE_FAT=<dir>`), with stub tools, and compare bytes. A shell that is not installed is skipped.
- **Documents are tested**: `tests/test_docs.py` replays every example in `docs/api.md`, and checks that this
  page's list of words and of imports, and every test it names, are the real ones.
- **Gates**: ruff, pylint, mypy, bandit, yamllint, shellcheck and pytest with coverage (the gate is 95 %; the suite
  is at 100 %), on Python 3.13 and, for the tests, 3.9, in CI and in `utils/pre-push.sh`.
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
`Stmts` column of `pytest --cov-report=term` on Python 3.13 (2,103 in all on 3.9). Every statement is covered.

| Module | Lines | Statements |
|---|---|---|
| `__init__.py` | 1 | 0 |
| `__main__.py` | 10 | 5 |
| `api.py` | 518 | 226 |
| `catalog.py` | 769 | 94 |
| `cli.py` | 327 | 182 |
| `commands.py` | 709 | 226 |
| `firmware.py` | 174 | 54 |
| `port.py` | 354 | 175 |
| `rtl1.py` | 151 | 62 |
| `session.py` | 1,104 | 537 |
| `settings.py` | 421 | 193 |
| `shot.py` | 560 | 245 |
| `watch.py` | 193 | 105 |
| **Total** | **5,291** | **2,104** |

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
