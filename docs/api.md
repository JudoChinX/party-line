# The result and the Python API

Every command the package runs gives one result, in one shape. `rt4k --json COMMAND ...` prints it as one line of
JSON; `party_line.api` and the modules beside it return it as a `Result` object whose `to_json()` is that same line.

This page is checked by a test. Every example below is replayed through `party_line.cli.main` against the test
suite's fake RT4K, and the test fails if the JSON it prints has other keys, other value types, another `ok`,
`command` or error code than the example shows (`tests/test_docs.py`).

The fake answers the text commands with replies recorded from an RT4K Pro on firmware 1.99.21 where there is a
recording: `ver`, `prof get`, `input`, `output`, `struct`, `ls`, `stat`, `get`, `osd`, `snap` (the status form) and
`peek`. It answers `load`, `remote`, `wake`, `sget`, the writes of `set` and the capture of `shot` in the form the unit
gave on firmware 1.99.26 (see [protocol.md](protocol.md#seen-on-19926)), and `vmeas` with the replies recorded on
1.99.26. `dv1` is answered with a `peek` of the fake's block, in which the example sets the word to 1. `mode` is
answered with the recorded `vmeas` block and the screen text recorded on 1.99.26 with a menu page open (and, in the
tests, with the status overlay up). `osd2` is answered with the second text plane recorded on 1.99.26. The
`osd --cursor` example reads that recorded menu page too. `counters` is answered with the unit's `status` reply recorded
on 1.99.26. `stat` of a path that has no recording, the upload of `put`, and `mv`, `rm`, `mkdir` and `save`, are
answered by the fake's own card, in the words the unit used on 1.99.26. The file in the examples of the card commands is
invented. The file in the `get` example is invented; a real profile is 23,004 bytes. So is the block in the `sget`
example: the real one is 22,876 bytes. The `vmeas` example is the recorded block of an input showing 1080p, and the
`mode` example reads that block with the recorded menu page up. The values in the `set get` examples are those of the
fake's block, which is all zeros; they are not a unit's.

## Contents

- [The shape](#the-shape)
- [Schema version](#schema-version)
- [Error codes and exit statuses](#error-codes-and-exit-statuses)
- [Commands that change the card](#commands-that-change-the-card)
- [The staged firmware](#the-staged-firmware)
- [What `data` holds, per command](#what-data-holds-per-command)
- [Text output](#text-output)
- [Examples](#examples)
- [Reading the trims of the mode on screen](#reading-the-trims-of-the-mode-on-screen)
- [The Python API](#the-python-api)
- [Appendix: the whole of `set list`](#appendix-the-whole-of-set-list)
- [Appendix: the whole of `set get --all`](#appendix-the-whole-of-set-get---all)

## The shape

```
{"schema": 1, "command": "ver", "ok": true, "data": {...}, "raw": [...], "error": null}
```

| Field | Type | Meaning |
|---|---|---|
| `schema` | number | The version of this shape; today `1`. |
| `command` | string | The command's name as the command line spells it: `ver`, `get`, `shot`, `status`, for `set` one of `set list`, `set get` or `set`, and for `fwup` either `fwup check` or `fwup go`. |
| `ok` | boolean | True only if the command did what it says. |
| `data` | object | The reply parsed into fields. Its keys and their types are fixed for each command; see below. A failed result may carry what is known (the fields of a refusal, the settings a stopped write left, the path of a capture). |
| `raw` | list of strings | What the unit said, a line each, with its `[COM] ` or `[MCU] ` prefix and trailing spaces removed. For a download it holds the unit's ready line, for a file read nothing, and for `shot` the path of the capture, and for `set list`, `set get`, `set` and `dv1` the package's own lines (`name = value`, or one line a setting for `set list`, or `Auto Load DV1: On` for `dv1`). For `mode` it holds the `vmeas` header line, the `osd` ready line and, only when one was found, the row of the screen the shown text came from, which the package decoded from the screen and the unit did not say as a line. |
| `error` | null or object | `null` on success; else `{"code": ..., "message": ...}`, one of the codes below and a sentence for a person. |

The keys come in this order. A `Result` also has `warning` (something that did not fail the command, such as a
port found under its kernel name) and `content` (the bytes of a download). Neither is in the JSON: the command line
prints the warning on stderr as `rt4k: warning: ...`, and a file's bytes are in `data.content_base64`, made only when the JSON is (a Python caller has the bytes
in `Result.content`, and `data` holds only `size` and `sha256`).

A `key=value` field copied from the unit's reply is a string, as the unit wrote it, so that nothing is lost to a guess.
A number the package has worked out or checked (`count`, the `size` of `get`, `sget` and `vmeas`, `width`, `height`, the
`size` of `put` and of `rm`, the decoded `timing` of `vmeas`, the `number` and `slot` of `mode`, and the `cursor` of
`osd`) is a JSON number, or `null` where the table below says so. `rows` of `osd` and `osd2` is a list of strings.

## Schema version

`schema` is `api.SCHEMA`, `1` today. It changes when a field is removed or renamed, when a field or a `data` key
changes its JSON type, when a `data` key is removed, or when an error code or its meaning is removed or changed. It
does not change when a command gains a `data` key or the package gains a command or an error code, so a reader
should ignore keys it does not know. Setting names are catalog data, not part of the shape: a name can be added,
removed or replaced, as the two Input Crop trim names of 0.3.0 were, without a new number.

## Error codes and exit statuses

Success exits 0. A failure exits with the status of its code. Every code the API can give is in this table, and a
test fails if the table and the command line's own table (`cli.EXIT_CODES`) differ.

| Code | Exit | Meaning |
|---|---|---|
| `busy` | 2 | Another tool holds the port's lock. The command line waits 90 s for it; the watcher does not wait. Nothing was sent. |
| `invalid_argument` | 2 | An argument, range, name or value that is not safe or not allowed to send, such as a `vmeas` source that is not 0 to 3. It is found before the lock is taken or the port opened, so nothing was sent (for a [card command](#commands-that-change-the-card), a path that may not be written or a line over 255 characters; for `put` also a `FILE` that is not a readable regular file of 64 MiB at most; for `mv` also a new path that is the old one or lies below it, compared without case, `.` segments and the dots that end a name; for `save` a `NAME` that does not end in `.rt4`, is not relative to `/profile`, starts with `-` or is over 191 characters), with two exceptions: `--rows` past a capture's height is found only once the picture's header has been read (for `shot`, after the capture was taken, and its path is in the message), and a setting past the layout's poke limit is found after `struct` (it cannot happen for a listed layout). Also an output file that could not be written, found before the port is opened. |
| `io` | 2 | The operating system or the port failed: the port could not be opened, set to a speed, written, or read to the end, the unit was unplugged mid-command, the lock could not be created, or an output file could not be written. For a [card command](#commands-that-change-the-card), the copy of the file it would replace or remove, or its folder under `replaced/`, cannot be written; nothing was sent to change the card. If the port fails once the write has begun, `applied` is `null`. For the viewing copy of `shot --sdr`, the message says the picture is saved, and `data` is kept. |
| `no_reply` | 1 | The unit said nothing: at any speed to the first `ver` (it is off, asleep or not connected), or to a command. After the write of a [card command](#commands-that-change-the-card) has begun, `applied` is `null`. Also a `fwup go` after which the unit does not answer within 300 s (see [The staged firmware](#the-staged-firmware)); `applied` is `null`. |
| `not_found` | 2 | No serial port of an FT232R (USB id `0403:6001`) is present. |
| `protocol` | 1 | The unit's answer cannot be used: a reply that never ends or runs past 1,024 lines or 30 s, a line longer than 4,096 bytes, a transfer that failed in all 4 attempts at a window, a size or a capture name that is not what was asked for, a block whose length is not the size its ready line gave, a capture that lost rows or never ended; for `vmeas` and `mode`, a header that gives no size from 1 to 4,096 bytes or is for another source than the one asked, or a block reply that is not exactly the bytes asked for; for `fwup check` and `fwup go`, a `fwup ok` line without a version and a token of 1 to 16 hex digits; for `mode`, also a screen whose ready line gives no usable layout of rows; for `counters`, a reply without all of `oerr`, `ring_drop`, `queue_drop` and `linedrop`, or with more than 64 keys (the message quotes what the unit sent); for `osd2`, a ready line without an `on`, an `osk`, at least one row and a `cols` from 1 to its `stride`; for `dv1`, a `peek` answer for another offset or length than the one asked for, or a stored value that is neither 0 nor 1; for `put`, `mv`, `rm` and `save`, a `stat` that gives no usable size for the file to be kept, or a size that does not agree with what the download said and gave; for `put`, an end of the upload that cannot be read, and for `mv`, `rm`, `mkdir` and `save`, an answer to the write that is neither its `ok` line nor a known refusal (`applied` is `null`); for `shot --sdr`, a saved picture that no viewing copy can be made from, because its data is damaged or is not the rows its header gives (the message says the picture is saved, and `data` is kept). |
| `refused` | 1 | The unit refused the command (`Bad Command`), said the file or folder is not on its card, answered with something other than the reply the command expects, would send a file over 64 MiB or, for `sget`, a block over 262,144 bytes, or, for `shot`, is already capturing. What it said is in `raw`, and its `key=value` fields in `data`. For a [card command](#commands-that-change-the-card) also: a file at the target of `put`, `mv` or `save` without `--replace`, or a folder there; a folder for a new `put` that is not there; a name `mv` or `rm` needs that is not there; a name `mkdir` would make that is there; a file over 64 MiB that would have to be kept; a `stat` that says neither a file, a folder nor nothing; or a write the unit refuses; `data` then holds the command's own keys. For `fwup go` also: a staged version older than 1.99.0, or a whole reply of one `Bad Command...` line to `fwup go`. An upload over a file that the unit ends with `put err: ...` leaves `applied` `null`, as the unit may delete the old file before a rename that fails (inferred, not measured); the message then names what settles it, as for `no_reply`, and the copy at `kept`. A `prof save fail` over a profile leaves `applied` `null` too: its folder is there, so the unit failed for a reason that was not measured (a full card, for one) and may have damaged the old file. |
| `unsupported` | 2 | The firmware is older than 1.99.0 or not a version; or, for `shot`, older than 1.99.9; or, for `osd2`, `sget`, `vmeas`, `mode` and `dv1`, a firmware they were not measured on; or, for `set` and `dv1`, its settings layout is not one the package has measured. Or after `fwup go` the unit answers with a version older than 1.99.0; `applied` is `null`. |
| `verify_failed` | 1 | A write of `set` did not read back as written, or the unit acknowledged a poke with other bytes than were sent. Or after `fwup go` the unit answers on another version than the staged one; `applied` is `null`. |

Other statuses: 2 for arguments the parser rejects (usage on stderr, nothing sent); 130 after Ctrl-C; 1 when whatever
reads the output has gone away. `rt4k watch` exits 0, also when interrupted.

## Commands that change the card

`put`, `mv`, `rm`, `mkdir` and `save` take `--apply` (so does `fwup go`, under [The staged
firmware](#the-staged-firmware)). Without it they only read the card and make the checks that come before the first
write: `ok` is true and `applied` false, or the failure is the real run's. A file that is replaced (`put`, `mv` or
`save` with `--replace`) or removed (`rm`) is first copied to the MiSTer, and `data.kept` names the copy, also in a
failure that came after it was made. A write is never sent twice.

`applied` is true once the unit said it did it, and false when nothing was sent to change the card or the unit said it
did not do it. It is `null` when that is not known, and the error's message then says `whether it was done is not known`
and names the command that settles it. A `put` over a file that the unit ends with `put err: ...` is one such case: the
unit may delete the old file before a rename that fails (inferred, not measured). A `save` over a profile that the unit
answers `prof save fail` is another: it failed for a reason that was not measured, and may have damaged the old file.

The folder of a `save` is not asked for, so a dry run cannot tell that it is missing: the real run is then `refused`
with `applied` false. If the folder is there and a new name still gets `prof save fail`, the cause was not measured, and
`rt4k stat /profile/NAME` shows whether something was left.

| Command | What settles it |
|---|---|
| `put`, nothing there before (`replaced` false) | `rt4k stat PATH` |
| `put` over a file (`replaced` true) | the `sha256` that `rt4k --json get PATH` gives, to compare with the one in `data`: `stat` cannot tell two files of one size apart |
| `mv`, nothing there before (`replaced` false) | `rt4k stat FROM`: the name is gone once it was moved |
| `mv` over a file (`replaced` true) | `rt4k stat FROM`, and `rt4k stat TO`: the old file may be gone, and its copy is at `kept` |
| `rm`, `mkdir` | `rt4k stat PATH` |
| `save`, nothing there before (`replaced` false) | `rt4k stat PATH`, the `path` in `data` |
| `save` over a profile (`replaced` true) | the `sha256` that `rt4k --json get PATH` gives, to compare with that of the copy at `kept`: while the two are the same, either the old profile is still there or the live settings were the same as it; if they differ, the file at that path was written, and may be cut short after an error (the `size` that `get` gives was 23,004 bytes for a whole profile on firmware 1.99.26, and the same `save --replace --apply` writes it once more). A saved profile is not the same bytes as the block `sget` gives, and the package does not compare them, so there is no other check |

For `mv`, `rm`, `mkdir` and `save`, which are one line of text, the unit is believed only in its own words. `applied` is
true only when the whole reply is `mv ok`, `rm ok`, `mkdir ok` or `prof save ok`, and false, with `refused`, only when
it is one line of `Bad Command...` or, for `mv`, `rm` and `mkdir`, `<word> err=<number> <NAME>`, and for `save`,
`prof save fail`. The exceptions are the writes over a file: `mv -f`, sent for a `mv` over a file, may have deleted the
target before the step that failed, and a `save` over a profile may have damaged it, so an `mv err=...` or
`prof save fail` line after them is `refused` with `applied` `null`, and only `Bad Command...` gives false. Any other
reply (damaged, cut, doubled, another command's line) is `protocol` and silence `no_reply`, both with `applied` `null`.
They wait 5 s for the line. For `put`, see [protocol.md](protocol.md#uploads): what ends an upload is read as described
there.

## The staged firmware

`fwup check` says which firmware is staged on the card, as `/rt4kup.bin`, and which the unit runs. It changes nothing
and takes no `--apply`. It sends `ver` and `fwup check` and waits up to 29 s for the unit's line, which took 3.2 s on
firmware 1.99.26. With nothing staged it is `refused`, with the unit's words (`fwup fail: no valid /rt4kup.bin`). A
staged version older than 1.99.0 is reported like any other. The unit's line also carries a token, which `data` and the
text output leave out; `raw` is the line as it came, so it is there.

`fwup go VERSION` flashes it. Without `--apply` it asks the same and stops, and `VERSION` may be left out. `--apply`
needs it, exactly as `fwup check` gives it (`invalid_argument` without it, and nothing is sent), because the file on the
card may have changed since you looked. With `--apply`, in one run that holds the port's
lock throughout:

1. It sends `fwup check`. A staged version older than 1.99.0, or other than the `VERSION` named, is `refused`, with or
   without `--apply`, and nothing more is sent.
2. The text form says on stderr `rt4k: flashing <running> to <staged>: do not cut the unit's power`.
3. It sends `fwup go <token>` at 1,000,000 baud and waits up to 29 s for the first line. A reply of exactly one
   `Bad Command...` line is `refused` (the message leaves out the echoed line, which holds the token; it is in `raw`).
   After anything else, silence and a port that goes away included, the line counts as sent, the port is closed and
   nothing more is sent on that connection.
4. 10 s after that reply, or the wait for it, has ended it looks for the unit, with 5 s between two looks, each on a new
   connection, until 300 s after the sending: a bare line ending and `ver` at each speed, and a unit that answers below
   2,000,000 baud is brought back to it. A unit that cannot be found, or whose version cannot be read, is not an answer.
   Neither is, for the first 60 s after the sending, the version it ran before when that is not the staged one, as a
   unit that has not restarted yet gives it.

It succeeds when the unit answers on the staged version. Any other version is `verify_failed` (one older than 1.99.0 is
`unsupported`), and no answer in time is `no_reply`; both leave `applied` `null`, and the message says that the unit may
still be working, what a blinking red LED means and how to recover.

**When the staged version is the one the unit runs,** an answer on it does not show that a flash took place: the unit
may not have restarted yet. `applied` is true all the same, and means no more than that the unit answers on that
version.

It was run on a unit twice, from 1.99.26 to 1.99.34 and on to 1.99.37. The first time, after 3.3 s, the unit printed `fwup: flashing /rt4kup.bin (bootloader
console: FTDI only)`, which `raw` holds, then NUL bytes, and it answered on the new version within 45 s of the sending.

## What `data` holds, per command

Values marked "text" are strings exactly as the unit wrote them. A key is present only when the unit's line gave
it.

| Command | `data` |
|---|---|
| `ver` | `model`, `firmware`, `build`: text. |
| `profile` | The fields of the unit's line: `loaded`, `dir`, `file`: text. |
| `input` | The fields (`input`, `ic`, `model`): text; and `name`, the bare words of the line (`HDMI`). |
| `output` | The fields (`sel`, `live`, `model`): text. |
| `status` | `ver`, `profile`, `input` and `output`, each an object as above. `raw` holds the four replies in that order. |
| `struct` | The fields (`size`, `poke_limit`, `pad0`, `ver`): text; and `known_layout`, a boolean: whether the firmware and this exact line are a layout the package has measured. |
| `counters` | Every `key=value` of the unit's `status` reply: text; `profile`, the loaded profile, is the rest of its line, spaces and all. On firmware 1.99.26, where it was seen, the keys were `fw`, `tag`, `model`, `ver_int`, `uptime_s`, `baud`, `input_source`, `input_ic`, `output_res`, `sd`, `xfer`, `loop_min_us`, `loop_avg_us`, `loop_max_us`, `loop_n`, `oerr`, `ring_drop`, `queue_drop`, `linedrop`, `u5oerr` and `profile`. Reading it starts the `loop_*` figures again. It is read at 1,000,000 baud, so `baud` says that. It is not `status`, which is four other commands in one call. Only `oerr`, `ring_drop`, `queue_drop` and `linedrop` are sure to be there; any other key is missing if the unit did not send it or its bytes were lost. |
| `osd` | `rows`: a list of at most 256 strings, the menu's text, trailing spaces cut; a cell that cannot be shown is a dot, except NUL, which is a space. `cursor`: a number or `null`, the index in `rows`, from 0, of the row the menu's cursor is on: the first row whose first colour byte is exactly `0x40` (the `0x55` of the status lines holds that bit too and does not count). It is `null` when no row has that byte (as on the recorded toast and status overlay), when there are no rows, and when the colours cannot be placed: they start at the ready line's `cells`, which must equal `rows` × `stride`, and a colour past the end of the data is no colour. `null` is not an error. The cursor row's colour was read on firmware 1.75.0, with another serial client, and on 1.99.26, where `rt4k osd` on the unit gave 14 with the main menu open and the menu core loaded, 15 after the `down` key, and `null` with the menu closed and with the status overlay up; it is not recorded for any other firmware, nor with a confirm dialog up (see [protocol.md](protocol.md#not-confirmed)). |
| `osd2` | `on`, `osk`: text, as the unit's ready line wrote them. `rows`: a list of at most 256 strings, the text of the unit's second text plane, cut as `osd`'s rows are, with the ready line's `cols` for the width; there is no `cursor`. `raw` is the ready line. On firmware 1.99.26 `on` and `osk` were 0 in every state tried (menu closed, menu open, one page deeper, status overlay up), and the plane, read with the menu closed, with the main menu open and with the status overlay up, held the text ` Profile Loaded ` and ` MENU ` each time, which reads as the last pop-up's (inferred). So the rows do not show that anything is on the screen, and what `on` and `osk` mean is not known. A ready line that cannot be used is a `protocol` failure with no `data`. |
| `ls` | `entries`: a list of objects of text fields (`t` is `F` or `D`, `sz`, `mt`, `nm`); `count`: a number; `truncated`: a boolean, true if the unit said it stopped at its limit of 512 entries (a reply recorded on firmware 1.75 to 1.86, not on 1.99.21 or 1.99.26). `raw` ends with the unit's `ls end` line. A folder of more than 1,023 entries is a `protocol` failure: the reply is capped at 1,024 lines, `ls end` included. |
| `stat` | The fields (`t`, `sz`, `mt`, `at`, `nm`): text. A file that is not there is a `refused` result with `err` in `data`. |
| `get` | `size`: a number of bytes; `sha256`: the hex digest of the bytes; `content_base64`: the bytes, in the JSON only and left out when `-o` saved them to a file (the plain text output writes the bytes raw, and never builds it). With `--rows` or `--step` the data is `path` and `size`. |
| `sget` | `size`: a number of bytes; `ver`: the layout version the unit's ready line gave, as text; `sha256`: the hex digest of the bytes; `content_base64`: the bytes, in the JSON only and left out when `-o` saved them to a file (the plain text output writes the bytes raw). |
| `vmeas` | `size`: the block's size in bytes, a number (224 on firmware 1.99.26); `src`, `live`, `ver` and `addr`: the unit's header, as text; `sha256`: the hex digest of the block; `raw_base64`: the block, base64; `timing`: an object, or `null`. `timing` is decoded only for the layout measured on firmware 1.99.26 (a block of 224 bytes, `ver` `109`): `htotal`, `hactive`, `hfront`, `hsync`, `hback`, `vactive`, `vtotal`, `pixel_clock_khz` (numbers), and `hfreq_khz` and `vfreq_hz` (the rates the clock gives, or `null` when the count they divide by is 0, as on a source with nothing on it). The clock was confirmed on three input modes and is doubtful on the `MiSTer Gen.` mode. `raw` is the header line. |
| `mode` | `number`: the input mode number, a number, or `null` where the layout of the `vmeas` block is not known; it is byte `0x18` of the block `vmeas` reads for source 0, so it is there with the menu closed. `slot` and `name`: the trim slot and the name of the mode, a number and text, only for the four numbers measured on firmware 1.99.26 (113 `HDMI. 1080p` slot 3, 120 `MiSTer 240p` slot 10, 121 `MiSTer 480i` slot 11, 124 `MiSTer Gen.` slot 14), else `null`: the number was the slot plus 110 on those four modes, which is not a rule for any other, and the slots rest on array start points inferred from the spacing of the offsets at which the unit's Input Crop trims were seen to change. `shown`: the text the unit shows, text, `null` with no menu page and no status overlay on screen: what follows `Mode:` in the footer of a menu page (`HDMI. 1080p`, or `MiSTer 240p (SNES)` with a core loaded) or what follows `Detected Mode:` on the first page of the status overlay (`HDMI. 1080p (113)`), kept whole. The rows are looked at from the bottom and the first that is one of the two is taken, so a screen that holds both gives the one nearest the bottom. If `number` and `shown` disagree both are given as read and the command succeeds: the number is live and the text is what the unit drew. `raw` is the `vmeas` header line, the `osd` ready line and the row `shown` came from. A screen that cannot be read, or whose ready line gives no usable layout of rows (a closed menu still has its rows), fails the whole command, with the code of that failure (`protocol` for the layout), and has no `data`. |
| `dv1` | `enabled`: a boolean; `state`: `On` or `Off`. The unit's `peek` row holds the word, 1 for On and 0 for Off; any other word is a `protocol` failure. `raw` is the one line `Auto Load DV1: On` or `Auto Load DV1: Off`, which the package makes, as `set` makes its `name = value` lines. |
| `remote` | `key`: the button the unit says it pressed. |
| `put` | `applied`: a boolean, or `null` when a failure leaves it unknown; `path`: as asked; `size`: the file's bytes, a number; `sha256`: their hex digest; `replaced`: a boolean, whether there is a file at `path` that the write replaces, or in a dry run (no `--apply`) would replace; `kept`: the path on the MiSTer of the copy of the old file, or `null` (always in a dry run). All six are always there once the unit was found, in a failure too. `raw` is the unit's `put done`, and empty in a dry run. |
| `mv` | `applied`, as above; `from` and `to`: the two paths as asked; `replaced`: a boolean, whether there is a file at `to` that the move replaces, or in a dry run would replace; `kept`: the path on the MiSTer of the copy of that file, or `null`. All five are always there once the unit was found, in a failure too. |
| `rm` | `applied`, as above; `path`: as asked; `type`: `F` or `D` as `stat` says, or `null` when the command failed before it knew; `size`: a file's bytes, a number, or `null` for a folder or when the command failed before it knew; `kept`: the path on the MiSTer of the copy of the file, or `null` (a folder, or a dry run). A dry run of a folder cannot know whether it is empty: the unit refuses one that is not. All five are always there once the unit was found, in a failure too. |
| `mkdir` | `applied`, as above; `path`: as asked. Both are always there once the unit was found, in a failure too. |
| `save` | `applied`, as above; `path`: `/profile/NAME`; `replaced`: a boolean, whether there is a file at `path` that the save replaces, or in a dry run would replace; `kept`: the path on the MiSTer of the copy of the old profile, or `null`. All four are always there once the unit was found, in a failure too. `raw` is the unit's `prof save ok`, and empty in a dry run. |
| `fwup check` | `running`: the firmware the unit answered `ver` with; `staged`: the version of the firmware on its card, or `null` when the unit did not give one. Both are text, and both are there once the unit was found, in a failure too. `raw` is the unit's `fwup ok` line, its token included. |
| `fwup go` | `applied`: true when the unit answers on the staged version after `fwup go`, false when nothing was flashed, `null` when that is not known; when `running` equals `staged`, true does not show that a flash took place. `running`: the version before; `staged`: as for `fwup check`; `firmware`: the version the unit answered on afterwards, or `null`. All four are there once the unit was found, in a failure too. `raw` is the unit's `fwup ok` line and the lines it said to `fwup go` that were read, however the reply ended; a line cut off before its end is not among them. |
| `load` | `profile`: the path as asked, which the unit's reply does not repeat. |
| `wake` | `woken`: a boolean, true when the unit said `Power On Requested`, which a sleeping unit does (seen on firmware 1.99.26). A unit that is already awake answers `Bad Command: pwr on` (seen on 1.99.26), which counts as success, with `woken` false. A sleeping unit answers `ver` at no speed, so `wake` is the one command that sends without having found the unit: after the probe gets no answer it sends `pwr on` once; a unit that then says nothing is `no_reply`. The unit loads its own start-up profile on waking. |
| `set list` | `settings`: an object from each setting's name to `values` (a list of labels, or null for a number), `minimum`, `maximum`, `step` (numbers, or null), `unit`, `desc` (text) and `writable` (a boolean). No unit is needed. |
| `set get`, `set` | `settings`: an object from each setting's name to its value as text, or null if the unit's bytes could not be shown. For `set` it is what was read back after the write. `set get --all` is `set get` of every setting, in the order of `set list`, and its `command` is `set get`. It took 15.6 s on a MiSTer with the unit on firmware 1.99.26, starting `rt4k` included, with the port held, so the optional watcher (`rt4k watch`) cannot load a profile meanwhile: a core in its map that is started during the read can keep the old profile until the watcher's next check, or, if the read outlasts both, until the next core change. The values are read one after another, so they are not a snapshot, and a profile the unit loads itself (DV1) during the read can leave values of two profiles in one result. A `set get` that fails, with `--all` or not, holds no settings. |
| `shot` | `path`: where the capture is on the card; `width`, `height`: numbers; `saved`: the file written with `-o`, or null; `sdr`: the viewing copy written with `--sdr`, or null (without `--sdr`, for a capture that is not HDR, or when the copy failed); `removed`: a boolean, true once `--rm` deleted the capture. A `--rm` the unit refused keeps its code, and the copy is still made; if the copy failed too, the message names both. |
| `watch` | No result: it prints nothing. What it did is in its log, `/tmp/party-line/watch.log`. |

## Text output

Without `--json` the command prints what the unit said, prefixes removed, a line each: `osd` prints its rows (with
`--cursor`, each row that has text follows two characters, `> ` for the cursor's row and two spaces for the others;
blank rows stay blank, and with no cursor no row is marked; `--json` output is the same with or without it), `osd2`
prints `on=<on> osk=<osk>` and then its rows, `get` writes the file's bytes to stdout (or to the file `-o` names,
printing nothing), `sget` the block's bytes, in the same way, `vmeas` its header line and, when it was decoded, the
timing as `key=value` pairs on a second line (the two rates to three decimals, and `null` for a rate that is not known),
`mode` the number with its name and trim slot (`113 HDMI. 1080p (trim slot 3)`, or the number alone when it has no name)
and, when the screen shows one, `shown: <text>` on a second line, nothing at all when it has neither, `dv1` `On` or
`Off`, and `shot` prints the capture's path, `-> file` if it was saved, `, SDR copy <file>` if `--sdr` made one and
`(removed from the card)` if it was removed, and with `--sdr` `(not HDR, no SDR copy)` at the end for a capture that is
not HDR. `put` prints `<PATH> written, <n> bytes` and, when an old file was kept, `the old file is kept in <path>` on a
second line, or in a dry run `<PATH> would be written, <n> bytes` (with `, replacing the file there` when it would be)
and `Nothing was changed. Add --apply to do it.`. `mv`, `rm` and `mkdir` print `<FROM> moved to <TO>`, `<PATH> removed`
or `<PATH> made`, and after it the same line for a kept copy; in a dry run `<FROM> would be moved to <TO>`, `<PATH>
would be removed` or `<PATH> would be made`, then `Nothing was changed. Add --apply to do it.`; a dry `mv` over a file
says `, replacing the file there` as `put` does. `save` prints `the live settings are saved as <PATH>` and the same line
for a kept copy, or in a dry run `the live settings would be saved as <PATH>` (with `, replacing the file there` when it
would be) and `Nothing was changed. Add --apply to do it.`. `fwup check` prints `running <version>, staged <version>`,
with ` (the same version)` when the two are equal; a dry `fwup go` adds `Nothing was changed. To flash it: rt4k fwup go <staged> --apply`,
and an applied one prints `the unit came back on <version>` or, when the staged version was the one it ran, `the unit
answers on <version>, which is the one it ran before, so this does not show that a flash took place`. An error is one
line on stderr, `rt4k: <code>: <message>`, and for `verify_failed` the lines the unit said follow (not for `fwup go`,
whose lines may hold the token). Nothing is on stdout
for an error. In text mode every character the unit sent below a space or from DEL to 0x9F (an escape, say) is printed
as `?`, so a misbehaving unit cannot drive the terminal; `--json` escapes them as JSON does, and a downloaded file is
written as it is.

`-o` replaces only a regular file or a name that is not yet there; an existing device, FIFO or symlink is
`invalid_argument` before the lock or the port is touched. With `shot --sdr` the same goes for the name of the viewing
copy (`FILE` with a final `.png` replaced by `-sdr.png`, or `-sdr.png` added), whether or not the capture turns out to
be HDR.

## Examples

Each example is a line `$ rt4k --json ...` and the one line of JSON it prints. The exit status is in the table
above. The `set advanced.crt_effects.bezel.zoom -5` example is the write; the same command is the example of
`verify_failed` against a unit that does not keep the value.

### Success

```
$ rt4k --json ver
{"schema": 1, "command": "ver", "ok": true, "data": {"model": "RT4KPRO", "firmware": "1.99.21", "build": "b1123h"}, "raw": ["RT4KPRO, FW Version: 1.99.21", "Build tag: b1123h"], "error": null}
```

```
$ rt4k --json profile
{"schema": 1, "command": "profile", "ok": true, "data": {"loaded": "1", "dir": "/profile", "file": "DV1/MENU.rt4"}, "raw": ["prof loaded=1 dir=/profile file=DV1/MENU.rt4"], "error": null}
```

```
$ rt4k --json input
{"schema": 1, "command": "input", "ok": true, "data": {"input": "0", "ic": "2", "model": "0", "name": "HDMI"}, "raw": ["input=0 HDMI ic=2 model=0"], "error": null}
```

```
$ rt4k --json output
{"schema": 1, "command": "output", "ok": true, "data": {"sel": "0", "live": "0", "model": "0"}, "raw": ["output sel=0 live=0 model=0"], "error": null}
```

```
$ rt4k --json status
{"schema": 1, "command": "status", "ok": true, "data": {"ver": {"model": "RT4KPRO", "firmware": "1.99.21", "build": "b1123h"}, "profile": {"loaded": "1", "dir": "/profile", "file": "DV1/MENU.rt4"}, "input": {"input": "0", "ic": "2", "model": "0", "name": "HDMI"}, "output": {"sel": "0", "live": "0", "model": "0"}}, "raw": ["RT4KPRO, FW Version: 1.99.21", "Build tag: b1123h", "prof loaded=1 dir=/profile file=DV1/MENU.rt4", "input=0 HDMI ic=2 model=0", "output sel=0 live=0 model=0"], "error": null}
```

```
$ rt4k --json struct
{"schema": 1, "command": "struct", "ok": true, "data": {"size": "22876", "poke_limit": "22504", "pad0": "9696", "ver": "109", "known_layout": true}, "raw": ["struct size=22876 poke_limit=22504 pad0=9696 ver=109"], "error": null}
```

The `counters` one is the reply recorded on 1.99.26, with a profile loaded whose name has spaces.

```
$ rt4k --json counters
{"schema": 1, "command": "counters", "ok": true, "data": {"fw": "1.99.26", "tag": "b1203d", "model": "0", "ver_int": "109", "uptime_s": "1000", "baud": "1000000", "input_source": "0", "input_ic": "2", "output_res": "0", "sd": "1", "xfer": "0", "loop_min_us": "795", "loop_avg_us": "1417", "loop_max_us": "14418", "loop_n": "3242", "oerr": "0", "ring_drop": "0", "queue_drop": "0", "linedrop": "3", "u5oerr": "0", "profile": "_CRT Emulation/CRT TV and PVM Emulation by Kuro Houou/JVC D-Series-D200 - 4K HDR.rt4"}, "raw": ["status fw=1.99.26 tag=b1203d model=0 ver_int=109 uptime_s=1000 baud=1000000", "status input_source=0 input_ic=2 output_res=0 sd=1 xfer=0", "status loop_min_us=795 loop_avg_us=1417 loop_max_us=14418 loop_n=3242", "status oerr=0 ring_drop=0 queue_drop=0 linedrop=3 u5oerr=0", "status profile=_CRT Emulation/CRT TV and PVM Emulation by Kuro Houou/JVC D-Series-D200 - 4K HDR.rt4"], "error": null}
```

```
$ rt4k --json osd
{"schema": 1, "command": "osd", "ok": true, "data": {"rows": [" Profile Loaded", " MENU", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", ""], "cursor": null}, "raw": ["osd ready rows=32 stride=64 width=40 cells=2048 nonce=0xBFAD"], "error": null}
```

```
$ rt4k --json osd --cursor
{"schema": 1, "command": "osd", "ok": true, "data": {"rows": ["", "", "", "", "", "", "", "", "RetroTINK-4K Pro Main Menu", "", " . Input Source:      HDMI", " . HDMI. Output:      4K60", "", " . Browse Starter Profiles", " . Manage Profiles", " . Save Current Profile", "", " . Scaling Controls", " . Aspect Ratio:      4:3", " . Scaling Mode:      Proportional", " . Vertical Pan:      N/A", "", " . Advanced Settings", "", " Press Enter to load, save, or", " organize profiles on the SD card.", " Save new or overwrite, reset to", " default, and assign profiles to", " quick-load slots.", "", "Profile: MENU", "v1.99.26, Mode: HDMI. 1080p"], "cursor": 14}, "raw": ["osd ready rows=32 stride=64 width=40 cells=2048 nonce=0x6942"], "error": null}
```

The `osd2` one is the plane recorded on 1.99.26. Its `on` is 0: the rows are not proof that a pop-up is showing.

```
$ rt4k --json osd2
{"schema": 1, "command": "osd2", "ok": true, "data": {"on": "0", "osk": "0", "rows": [" Profile Loaded", " MENU", "", ""]}, "raw": ["osd2 ready on=0 osk=0 rows=4 cols=32 stride=64 cells=2048 nonce=0x7CD2"], "error": null}
```

```
$ rt4k --json ls /screenshots
{"schema": 1, "command": "ls", "ok": true, "data": {"entries": [{"t": "F", "sz": "1377663", "mt": "1577836800", "nm": "snap 0.png"}], "count": 1, "truncated": false}, "raw": ["ent t=F sz=1377663 mt=1577836800 nm=snap 0.png", "ls end 1"], "error": null}
```

```
$ rt4k --json stat /profile/DV1/MENU.rt4
{"schema": 1, "command": "stat", "ok": true, "data": {"t": "F", "sz": "23004", "mt": "1787774028", "at": "0x20", "nm": "/profile/DV1/MENU.rt4"}, "raw": ["stat t=F sz=23004 mt=1787774028 at=0x20 nm=/profile/DV1/MENU.rt4"], "error": null}
```

The content of the file is `profile bytes`, 13 invented bytes.

```
$ rt4k --json get /profile/DV1/MENU.rt4
{"schema": 1, "command": "get", "ok": true, "data": {"size": 13, "sha256": "ded5d9e59e9b9e45965483355e990a6706b04304fec085e48cd128516d501aa0", "content_base64": "cHJvZmlsZSBieXRlcw=="}, "raw": [], "error": null}
```

The block in this one is `settings block`, 14 invented bytes, on a unit of firmware 1.99.26.

```
$ rt4k --json sget
{"schema": 1, "command": "sget", "ok": true, "data": {"size": 14, "ver": "109", "sha256": "914f2d24dcd8393629cf27cbb404d929031213cb9e9d98b7956f8aae2b967ad8", "content_base64": "c2V0dGluZ3MgYmxvY2s="}, "raw": ["sget ready size=14 ver=109 nonce=0x5B16"], "error": null}
```

The block in this one is the recorded one, 224 bytes, of a unit of firmware 1.99.26 showing 1080p at 60 Hz. The
unit's pixel clock, 148,500 kHz, over the 2,200 pixels of a line is 67.5 kHz, and over its 1,125 lines 60 Hz.

```
$ rt4k --json vmeas
{"schema": 1, "command": "vmeas", "ok": true, "data": {"size": 224, "src": "0", "live": "1", "ver": "109", "addr": "0xA000571C", "sha256": "08924e43b140f9753dac12b089afdb40de7ed09568ff9bedc522a990c6c862b7", "raw_base64": "gAeYCMAAZQQ4BCgAAAAAAAAAAAAAAAAAcQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAFEMBAAEAAACYCIAHWAAsAJQAOARlBDgEZQQFAAUABQAFACMAIwAAAAAAAAAACAEAAAAAGAAAFEQCAAEAAQAAAAAAAAABABAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAMQAPwgsAFsEfAcwBAAAAAA=", "timing": {"htotal": 2200, "hactive": 1920, "hfront": 88, "hsync": 44, "hback": 148, "vactive": 1080, "vtotal": 1125, "pixel_clock_khz": 148500, "hfreq_khz": 67.5, "vfreq_hz": 60.0}}, "raw": ["vmeas size=224 src=0 active addr=0xA000571C live=1 ver=109"], "error": null}
```

The `mode` example is of the same input with a menu page up, so that every field is shown; with the menu closed,
`shown` is `null` and `raw` has two lines.

```
$ rt4k --json mode
{"schema": 1, "command": "mode", "ok": true, "data": {"number": 113, "slot": 3, "name": "HDMI. 1080p", "shown": "HDMI. 1080p"}, "raw": ["vmeas size=224 src=0 active addr=0xA000571C live=1 ver=109", "osd ready rows=32 stride=64 width=40 cells=2048 nonce=0x6942", "v1.99.26, Mode: HDMI. 1080p"], "error": null}
```

The `dv1` example is of a unit whose Auto Load DV1 setting is On; the word is 1 in the fake's block.

```
$ rt4k --json dv1
{"schema": 1, "command": "dv1", "ok": true, "data": {"enabled": true, "state": "On"}, "raw": ["Auto Load DV1: On"], "error": null}
```

`set list` prints about 25 KB on one line, so it is [at the end of this page](#appendix-the-whole-of-set-list). A
setting that is a choice is read and written by its label, in any case; a number by its value in the menu's units.

```
$ rt4k --json set get advanced.crt_effects.bezel.zoom
{"schema": 1, "command": "set get", "ok": true, "data": {"settings": {"advanced.crt_effects.bezel.zoom": "0"}}, "raw": ["advanced.crt_effects.bezel.zoom = 0"], "error": null}
```

`rt4k --json set get --all` prints every setting's value on one line, so its example is
[at the end of this page](#appendix-the-whole-of-set-get---all) too.

```
$ rt4k --json set advanced.crt_effects.bezel.zoom -5
{"schema": 1, "command": "set", "ok": true, "data": {"settings": {"advanced.crt_effects.bezel.zoom": "-5"}}, "raw": ["advanced.crt_effects.bezel.zoom = -5"], "error": null}
```

```
$ rt4k --json shot output
{"schema": 1, "command": "shot", "ok": true, "data": {"path": "/screenshots/snap 0.png", "width": 8, "height": 6, "saved": null, "sdr": null, "removed": false}, "raw": ["/screenshots/snap 0.png"], "error": null}
```

```
$ rt4k --json load DV1/MENU.rt4
{"schema": 1, "command": "load", "ok": true, "data": {"profile": "DV1/MENU.rt4"}, "raw": ["prof load ok"], "error": null}
```

```
$ rt4k --json remote menu
{"schema": 1, "command": "remote", "ok": true, "data": {"key": "menu"}, "raw": ["Serial Remote: menu"], "error": null}
```

```
$ rt4k --json wake
{"schema": 1, "command": "wake", "ok": true, "data": {"woken": false}, "raw": ["Bad Command: pwr on"], "error": null}
```

A `put` without `--apply` reads the card and changes nothing:

```
$ rt4k --json put SNES.rt4 /profile/DV1/SNES.rt4
{"schema": 1, "command": "put", "ok": true, "data": {"applied": false, "path": "/profile/DV1/SNES.rt4", "size": 13, "sha256": "ded5d9e59e9b9e45965483355e990a6706b04304fec085e48cd128516d501aa0", "replaced": false, "kept": null}, "raw": [], "error": null}
```

With `--replace --apply` over a file that is there, the old one is kept first:

```
$ rt4k --json put SNES.rt4 /profile/DV1/SNES.rt4 --replace --apply
{"schema": 1, "command": "put", "ok": true, "data": {"applied": true, "path": "/profile/DV1/SNES.rt4", "size": 13, "sha256": "ded5d9e59e9b9e45965483355e990a6706b04304fec085e48cd128516d501aa0", "replaced": true, "kept": "/media/fat/party-line/replaced/20261224T101500Z/profile/DV1/SNES.rt4"}, "raw": ["put done"], "error": null}
```

`mv` in a dry run, and `rm` of a file and `mkdir` applied:

```
$ rt4k --json mv /profile/DV1/SNES.rt4 /profile/DV1/OLD.rt4
{"schema": 1, "command": "mv", "ok": true, "data": {"applied": false, "from": "/profile/DV1/SNES.rt4", "to": "/profile/DV1/OLD.rt4", "replaced": false, "kept": null}, "raw": [], "error": null}
```

```
$ rt4k --json rm /profile/DV1/SNES.rt4 --apply
{"schema": 1, "command": "rm", "ok": true, "data": {"applied": true, "path": "/profile/DV1/SNES.rt4", "type": "F", "size": 13, "kept": "/media/fat/party-line/replaced/20261224T101500Z/profile/DV1/SNES.rt4"}, "raw": ["rm ok"], "error": null}
```

```
$ rt4k --json mkdir /profile/DV1/mine --apply
{"schema": 1, "command": "mkdir", "ok": true, "data": {"applied": true, "path": "/profile/DV1/mine"}, "raw": ["mkdir ok"], "error": null}
```

`save` over a profile that is there keeps the old one, then writes all the unit's live settings under that name:

```
$ rt4k --json save DV1/SNES.rt4 --replace --apply
{"schema": 1, "command": "save", "ok": true, "data": {"applied": true, "path": "/profile/DV1/SNES.rt4", "replaced": true, "kept": "/media/fat/party-line/replaced/20261224T101500Z/profile/DV1/SNES.rt4"}, "raw": ["prof save ok"], "error": null}
```

`fwup check`, with a new version staged. The token is a new one each time:

```
$ rt4k --json fwup check
{"schema": 1, "command": "fwup check", "ok": true, "data": {"running": "1.99.21", "staged": "1.99.27"}, "raw": ["fwup ok version=1.99.27 token=1a2b3c4d"], "error": null}
```

`fwup go VERSION --apply`, after which the unit was found on the staged version:

```
$ rt4k --json fwup go 1.99.27 --apply
{"schema": 1, "command": "fwup go", "ok": true, "data": {"applied": true, "running": "1.99.21", "staged": "1.99.27", "firmware": "1.99.27"}, "raw": ["fwup ok version=1.99.27 token=1a2b3c4d"], "error": null}
```

A unit printed a line of its own for `fwup go`, which would be the last of `raw`; the fake prints nothing.

`rt4k watch` has no result and so no JSON. `rt4k watch --once` loads the profile the map names for the running core
and exits 0; both print nothing.

### Failure

`busy`, with the lock held by a tool that has not yet written its process id (with one that has, the message says
`process <pid>`):

```
$ rt4k --json output
{"schema": 1, "command": "output", "ok": false, "data": {}, "raw": [], "error": {"code": "busy", "message": "the RT4K is in use by another tool, which has not yet said who it is"}}
```

`invalid_argument`, found before the port is opened:

```
$ rt4k --json stat /a/../b
{"schema": 1, "command": "stat", "ok": false, "data": {}, "raw": [], "error": {"code": "invalid_argument", "message": "path may not contain a \"..\" segment: '/a/../b'"}}
```

`io`, here a unit unplugged in the middle of the command:

```
$ rt4k --json ver
{"schema": 1, "command": "ver", "ok": false, "data": {}, "raw": [], "error": {"code": "io", "message": "the port reports end of file: the unit is gone"}}
```

`no_reply`:

```
$ rt4k --json ver
{"schema": 1, "command": "ver", "ok": false, "data": {}, "raw": [], "error": {"code": "no_reply", "message": "no reply to ver at any speed: the unit is off, asleep or not connected"}}
```

`not_found`, with no unit attached:

```
$ rt4k --json ver
{"schema": 1, "command": "ver", "ok": false, "data": {}, "raw": [], "error": {"code": "not_found", "message": "the RT4K is not plugged in: no FT232R serial port found"}}
```

`protocol`, here a unit that never stops talking:

```
$ rt4k --json ver
{"schema": 1, "command": "ver", "ok": false, "data": {}, "raw": [], "error": {"code": "protocol", "message": "reply ran past 1024 lines"}}
```

`refused`:

```
$ rt4k --json input
{"schema": 1, "command": "input", "ok": false, "data": {}, "raw": ["Bad Command: input"], "error": {"code": "refused", "message": "the unit refused input: Bad Command: input"}}
```

`unsupported`, here a firmware older than 1.99.0:

```
$ rt4k --json ver
{"schema": 1, "command": "ver", "ok": false, "data": {}, "raw": [], "error": {"code": "unsupported", "message": "firmware '1.98.0' is older than 1.99.0 or not a version"}}
```

`verify_failed`, here a unit that said it took the write and kept the old value. `data` holds what it read back:

```
$ rt4k --json set advanced.crt_effects.bezel.zoom -5
{"schema": 1, "command": "set", "ok": false, "data": {"settings": {"advanced.crt_effects.bezel.zoom": "0"}}, "raw": ["advanced.crt_effects.bezel.zoom = 0"], "error": {"code": "verify_failed", "message": "the unit did not keep: advanced.crt_effects.bezel.zoom"}}
```

## Reading the trims of the mode on screen

There is no name for the trims of the mode on screen. A script that wants them runs `rt4k --json mode` and, when `name`
is not `null`, reads that mode's four rows with `rt4k set get`, each named `output.input_crop.<mode>.<edge>_trim`, the
edge being `top_trim`, `bottom_trim`, `left_trim` or `right_trim`:

| `number` | `name` | `<mode>` |
|---|---|---|
| 113 | `HDMI. 1080p` | `hdmi_1080p` |
| 120 | `MiSTer 240p` | `mister_240p` |
| 121 | `MiSTer 480i` | `mister_480i` |
| 124 | `MiSTer Gen.` | `mister_gen` |

```
rt4k --json mode          # "name": "MiSTer 240p"
rt4k set get output.input_crop.mister_240p.top_trim output.input_crop.mister_240p.bottom_trim \
    output.input_crop.mister_240p.left_trim output.input_crop.mister_240p.right_trim
```

`rt4k mode` is offered on firmware 1.99.26, 1.99.34 and 1.99.37 only, so on any other firmware the rows can be read but the mode on screen
cannot be learned through the package. Any other number, and a `name` of `null`, has no trim rows: the slots of other input modes were not measured. The four
above were each measured on one unit, on firmware 1.99.26, and the rows are read-only.

## The Python API

The command line is a thin layer over these. The calls that talk to the unit (`api.run`, `api.status`, `api.mode`,
`api.vmeas`, `settings.dv1`, `settings.read`, `settings.read_all`, `settings.write`, `shot.take`, `shot.get`,
and `api.with_session`) each return a `Result`, take the port lock, find the unit, do their work and give both back,
however it ends. The functions of `writes` that change the card, `fwup_check` and `fwup_go` return one too, but work on
a session that is open: `api.with_session` opens it, as in [the example below](#a-session-of-your-own).
`settings.listing()` does not touch the unit or take the lock, and `api.save` returns nothing.

| Call | What it does |
|---|---|
| `api.run(name, value=None, wait_s=90.0, offset=0, length=None)` | One of the commands `ver`, `profile`, `input`, `output`, `osd`, `osd2`, `ls`, `stat`, `get`, `sget`, `struct`, `counters`, `remote`, `load`, `wake`. `offset` and `length` apply to `get`. |
| `api.status(wait_s=90.0)` | `ver`, `profile`, `input` and `output` in one conversation. |
| `api.mode(wait_s=90.0)` | `mode`. |
| `api.vmeas(source='0', wait_s=90.0)` | `vmeas`: `source` is `'0'`, `'1'`, `'2'` or `'3'`. |
| `settings.dv1(wait_s=90.0)` | `dv1`. |
| `settings.listing()` | `set list`; it does not touch the unit. |
| `settings.read(names, wait_s=90.0)` | `set get`. |
| `settings.read_all(wait_s=90.0)` | `set get --all`. |
| `settings.write(pairs, wait_s=90.0)` | `set`: a list of `(name, value)`. |
| `shot.take(source, out, rows, step, remove, wait_s=90.0, sdr=False)` | `shot`: `source` is `'input'` or `'output'`; `out` a file or `None`; `sdr` also saves the viewing copy, and needs a file. |
| `shot.get(path, rows, step, wait_s=90.0)` | `get` of a screenshot, whole, as a band of rows or scaled down. |
| `writes.read_file(source)` | The bytes of a file to send. Raises `commands.ValidationError` unless it is a regular file of 64 MiB at most. |
| `writes.put(link, content, path, replace, apply)` | `put`, with the file's bytes. |
| `writes.mv(link, source, target, replace, apply)` | `mv`. |
| `writes.rm(link, path, apply)` | `rm`. |
| `writes.mkdir(link, path, apply)` | `mkdir`. |
| `writes.save(link, name, replace, apply)` | `save`: `name` is relative to `/profile`. |
| `writes.fwup_check(link)` | `fwup check`. |
| `writes.fwup_go(link, apply, told=None, version=None)` | `fwup go`: `version` is the staged version to flash, needed with `apply`; `told`, if given, is called with the one notice before `fwup go` is sent; the module prints nothing. It closes the session once `fwup go` has gone, unless the unit refused it; the caller holds the lock until it returns. |
| `api.save(path, content)` | Write a file so that a failure leaves the old one as it was. Returns `None`, takes no lock, and raises `OSError` if the path cannot be written. |

`wait_s` is how long to wait for another tool to leave the port. The watcher passes 0.

**The calls that talk to the unit never raise for anything the device or the user can send.** A bad argument, a unit
that is silent, babbles, is unplugged, or sends damaged data comes back as a failed `Result`. Two things do raise: an
unknown command name, or an internal one (`peek`, `poke`, `apply`, `snap-status`, `snap-take`, `rm`, `vmeas-info`,
`vmeas-chunk`, `card-put`, `card-mv`, `card-mv-force`, `card-rm`, `card-mkdir`, `prof-save`, `fwup-check`, `fwup-go`),
given to `api.run` is a programmer's mistake that argv and the unit cannot cause, and raises `KeyError`; and Ctrl-C
(`KeyboardInterrupt`) passes through, after the port is closed, the lock released and, in a transfer, the unit told to
stop (in an upload firmware 1.99.26 does not heed that, so the package then waits 6 s, which ends it). A write that has
been sent is not taken back: after the line of a `mv`, `rm`, `mkdir`, `save` or `fwup go`, or the last frame of a `put`,
Ctrl-C ends the waiting and not the work, and no `Result` says whether it was done.

`Result.content` holds the bytes of a download; `Result.warning` the text the command line prints on stderr.

### A session of your own

A program that does several things with the unit can take the port once and keep one session. This puts one file on the
card:

```python
content = writes.read_file('/media/fat/SNES.rt4')
result = api.with_session('put', 90.0, lambda link: writes.put(link, content, '/profile/SNES.rt4', False, True))
```

These names are stable too:

| Name | What it is |
|---|---|
| `api.with_session(name, wait_s, action)` | Takes the lock, finds the unit, runs `action` on the open session and releases both. `action` returns a `Result`; what it raises for the unit, the port or an argument comes back as a failed one. |
| `api.Action` | The type of `action`: it takes a `session.Session` and returns a `Result`. |
| `api.Result` | What a command did, as above. |
| `session.connect()` | Returns a `Session` and the port's warning, if any. It takes no lock: hold `port.take_lock` yourself, and `close()` the session. It raises `port.NotFoundError` when no unit is attached, `session.NoReplyError` when it answers at no speed, `session.UnsupportedError` for firmware older than 1.99.0, and its subclass `session.UnreadableVersionError` for a version that cannot be read. |
| `port.take_lock(wait_s)`, `port.drop_lock()` | Claim the port and give it back. |
| `commands.Command`, `commands.BY_NAME` | A row of the allowlist, and the package's rows by name. |
| `Session.send(command, value=None)` | One text or listing command. `counters` can lose bytes at the run speed: send it inside `with link.transfer():`, as `api.run` does. |
| `Session.download(command)` | One acknowledged download, such as the menu. |
| `Session.fetch(command, path, offset=0, length=None)` | A file, or a part of it. |
| `Session.fetch_ranges(command, path, ranges)` | Several parts of a file. |
| `Session.upload(command, path, content)` | Sends `content` to the card. The unit overwrites a file that is there without asking, and this keeps no copy: use `writes.put` for that. The package's one row that uploads, `card-put`, is for `writes` only; a row of the caller's is of kind `commands.KIND_UPLOAD`, with `{}` for the path, the fields `{size}` and `{digest}`, and an `arg` and a `validate` for the path. |
| `Session.transfer()` | A `with` block at 1,000,000 baud. The transfers inside it share one change of speed, and it may be nested. |

The methods of a session raise rather than return a failed `Result`: `commands.ValidationError` for an argument that is
not safe to send, `ValueError` for a row of the wrong kind, `session.NoReplyError`, `session.MissingError`,
`session.RefusedError` or another `session.SessionError` for what the unit did, and `OSError` or `port.PortError` for
the port. If every frame of an upload was sent and the failure is not `session.RefusedError`, whether the file was
stored is not known.

## Appendix: the whole of `set list`

```
$ rt4k --json set list
{"schema": 1, "command": "set list", "ok": true, "data": {"settings": {"advanced.hdmi_receiver.mister_dv1.auto_decimate": {"values": ["Infoframe", "Measure", "Off"], "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> HDMI Receiver -> MiSTer DV1 -> Auto-Decimate", "writable": true}, "advanced.hdmi_receiver.mister_dv1.auto_crop": {"values": ["On", "Off"], "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> HDMI Receiver -> MiSTer DV1 -> Auto-Crop", "writable": true}, "advanced.crt_effects.tube.shape": {"values": ["Flat", "Cylindrical", "Spherical"], "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Advanced CRT Effects -> Tube Shape", "writable": true}, "advanced.crt_effects.bezel.style": {"values": ["Off", "Classic", "Scatter", "No Bezel", "Consumer", "PVM", "Slim", "Rounded"], "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Advanced CRT Effects -> Bezel Style", "writable": true}, "advanced.crt_effects.glass.glow": {"values": null, "minimum": -5.0, "maximum": 9.0, "step": 1.0, "unit": "notch", "desc": "Advanced -> Advanced CRT Effects -> Glass Glow (notches from 2.3 %; the menu shows 0 % to 50 % through a fixed lookup, not a straight line)", "writable": true}, "advanced.crt_effects.glass.glow_blur": {"values": ["Normal", "Extra"], "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Advanced CRT Effects -> Glow Blur", "writable": true}, "advanced.crt_effects.tube.vertical_bow": {"values": null, "minimum": 0.0, "maximum": 100.0, "step": 1.0, "unit": "", "desc": "Advanced -> Advanced CRT Effects -> Vertical Bow (0..100; at 1080p output the menu shows a cap beside the value, the stored one goes past it)", "writable": true}, "advanced.crt_effects.tube.horizontal_bow": {"values": null, "minimum": 0.0, "maximum": 300.0, "step": 5.0, "unit": "", "desc": "Advanced -> Advanced CRT Effects -> Horizontal Bow (Spherical only; 0..300 in steps of 5)", "writable": true}, "advanced.crt_effects.bezel.reflection": {"values": null, "minimum": 0.0, "maximum": 200.0, "step": 1.0, "unit": "%", "desc": "Advanced -> Advanced CRT Effects -> Bezel Reflection (0..200 %, to 200 % since 1.99.11)", "writable": true}, "advanced.crt_effects.tube.h_convergence": {"values": null, "minimum": 0.0, "maximum": 0.5, "step": 0.01, "unit": "px", "desc": "Advanced -> Advanced CRT Effects -> H. Convergence (0 to 0.5 px)", "writable": true}, "advanced.crt_effects.tube.v_convergence": {"values": null, "minimum": 0.0, "maximum": 0.5, "step": 0.01, "unit": "line", "desc": "Advanced -> Advanced CRT Effects -> V. Convergence (0 to 0.5 line)", "writable": true}, "advanced.crt_effects.glass.breathing": {"values": null, "minimum": 0.0, "maximum": 5.0, "step": 0.1, "unit": "%", "desc": "Advanced -> Advanced CRT Effects -> Breathing (0 to 5 %; at 1080p output the menu shows a cap beside the value, the stored one goes past it)", "writable": true}, "advanced.crt_effects.composite.encoding": {"values": ["Off", "On"], "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Advanced CRT Effects -> Encoding", "writable": true}, "advanced.crt_effects.composite.standard": {"values": ["NTSC", "PAL"], "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Advanced CRT Effects -> Standard", "writable": true}, "advanced.crt_effects.composite.cycles_per_line": {"values": ["227.5 Standard", "227.333 NES/SNES", "228 Genesis"], "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Advanced CRT Effects -> Cycles/Line (the names are those for NTSC; for PAL the menu shows 283.7516 Standard, 285 Mega Drive and 284.167 NES/SNES)", "writable": true}, "advanced.crt_effects.composite.comb_filter": {"values": ["Notch", "1-Line Comb", "2-Line Comb"], "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Advanced CRT Effects -> Comb Filter", "writable": true}, "advanced.crt_effects.composite.lock_phase": {"values": ["Off", "On"], "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Advanced CRT Effects -> Lock Phase", "writable": true}, "advanced.crt_effects.composite.luma_bandwidth": {"values": ["Full", "3.4 MHz", "2.5 MHz", "1.5 MHz"], "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Advanced CRT Effects -> Luma Bandwidth", "writable": true}, "advanced.crt_effects.composite.rf_noise": {"values": ["Off", "Faint", "Soft", "Light", "Medium", "Heavy", "Extreme"], "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Advanced CRT Effects -> RF Noise", "writable": true}, "advanced.crt_effects.composite.chroma_bandwidth": {"values": ["1.8 MHz", "1.3 MHz", "1.0 MHz", "0.6 MHz"], "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Advanced CRT Effects -> Chroma Bandwidth", "writable": true}, "advanced.crt_effects.bezel.size": {"values": ["4:3", "16:9", "Crop"], "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Advanced CRT Effects -> Bezel Size", "writable": true}, "advanced.crt_effects.bezel.brightness": {"values": null, "minimum": 0.0, "maximum": 100.0, "step": 5.0, "unit": "%", "desc": "Advanced -> Advanced CRT Effects -> Bezel Brightness (0..100 %, 5 % steps)", "writable": true}, "advanced.crt_effects.bezel.zoom": {"values": null, "minimum": -30.0, "maximum": 12.0, "step": 1.0, "unit": "%", "desc": "Advanced -> Advanced CRT Effects -> Bezel Zoom (-30..+12)", "writable": true}, "advanced.crt_effects.bezel.details.extended": {"values": ["Off", "On"], "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Advanced CRT Effects -> Bezel Details -> Extended Bezel", "writable": true}, "advanced.crt_effects.bezel.details.mitre_base": {"values": ["Default", "1/32", "1/16", "1/8", "1/4", "1/2", "Full"], "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Advanced CRT Effects -> Bezel Details -> Mitre Base", "writable": true}, "advanced.crt_effects.bezel.details.face_shading": {"values": ["Default", "Light", "Medium", "Strong"], "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Advanced CRT Effects -> Bezel Details -> Face Shading", "writable": true}, "advanced.crt_effects.bezel.details.grain": {"values": ["Default", "Light", "Medium", "Strong"], "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Advanced CRT Effects -> Bezel Details -> Bezel Grain", "writable": true}, "advanced.crt_effects.bezel.details.edge_reflect_tb": {"values": null, "minimum": 0.0, "maximum": 100.0, "step": 5.0, "unit": "%", "desc": "Advanced -> Advanced CRT Effects -> Bezel Details -> Edge Reflect T/B (0 % shown as Off to 100 %, 5 % steps; a stored 0, the bezel style's default, cannot be set)", "writable": true}, "advanced.crt_effects.bezel.details.edge_reflect_lr": {"values": null, "minimum": 0.0, "maximum": 100.0, "step": 5.0, "unit": "%", "desc": "Advanced -> Advanced CRT Effects -> Bezel Details -> Edge Reflect L/R (0 % shown as Off to 100 %, 5 % steps; a stored 0, the bezel style's default, cannot be set)", "writable": true}, "advanced.crt_effects.bezel.details.tube_corner": {"values": null, "minimum": 0.0, "maximum": 160.0, "step": 2.0, "unit": "px", "desc": "Advanced -> Advanced CRT Effects -> Bezel Details -> Tube Corner (0 to 160 px, 2 px steps; a stored 0, the bezel style's default, cannot be set)", "writable": true}, "advanced.crt_effects.bezel.details.inner_border": {"values": null, "minimum": 0.0, "maximum": 200.0, "step": 1.0, "unit": "px", "desc": "Advanced -> Advanced CRT Effects -> Bezel Details -> Inner Border (0 to 200 px; a stored 0, the bezel style's default, cannot be set)", "writable": true}, "advanced.crt_effects.bezel.details.mitre_light": {"values": null, "minimum": 0.0, "maximum": 250.0, "step": 5.0, "unit": "", "desc": "Advanced -> Advanced CRT Effects -> Bezel Details -> Mitre Light (0 shown as Off, 5-unit steps up to 250, the last notch on the grid; the menu's next press stores 255 and shows 254; a stored 0, the bezel style's default, cannot be set)", "writable": true}, "advanced.crt_effects.bezel.details.outer_rim": {"values": ["Default", "Hard", "Soft"], "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Advanced CRT Effects -> Bezel Details -> Outer Rim", "writable": true}, "advanced.crt_effects.bezel.details.refl_spread": {"values": ["Default", "1x", "2x", "4x"], "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Advanced CRT Effects -> Bezel Details -> Refl. Spread", "writable": true}, "advanced.crt_effects.bezel.details.refl_inset": {"values": null, "minimum": -64.0, "maximum": 188.0, "step": 4.0, "unit": "px", "desc": "Advanced -> Advanced CRT Effects -> Bezel Details -> Refl. Inset (-64 px in 4 px steps up to +188, the last notch on the grid; the menu's next press stores 255 and shows +190; a stored 0, the bezel style's default, shown as Auto and read as -65, cannot be set)", "writable": true}, "advanced.crt_effects.bezel.details.thickness": {"values": null, "minimum": 4.0, "maximum": 200.0, "step": 2.0, "unit": "px", "desc": "Advanced -> Advanced CRT Effects -> Bezel Details -> Bezel Thickness (4 to 200 px, 2 px steps; a stored 0, the bezel style's default, cannot be set)", "writable": true}, "advanced.crt_effects.bezel.details.corner_dimming": {"values": null, "minimum": 0.0, "maximum": 100.0, "step": 5.0, "unit": "%", "desc": "Advanced -> Advanced CRT Effects -> Bezel Details -> Corner Dimming (0 % shown as Off to 100 %, 5 % steps)", "writable": true}, "advanced.bfi.color.blending_mode": {"values": ["Solid", "Alpha", "Solid Color", "Alpha Color", "CRT Beam", "Variable MPRT"], "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Black Frame Insertion -> BFI Color -> Blending Mode", "writable": true}, "advanced.bfi.variable_mprt.gain": {"values": null, "minimum": -10.0, "maximum": 10.0, "step": 1.0, "unit": "", "desc": "Advanced -> Black Frame Insertion -> Variable MPRT -> Gain (-10..10)", "writable": true}, "advanced.bfi.rolling.beam_steepness": {"values": ["Smooth", "Sharp 1", "Sharp 2", "Sharp 3", "Sharp 4", "Sharp 5", "Sharp 6", "Hard"], "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Black Frame Insertion -> Rolling BFI -> Beam Steepness", "writable": true}, "advanced.bfi.rolling.motion_clarity": {"values": null, "minimum": -12.0, "maximum": 12.0, "step": 1.0, "unit": "", "desc": "Advanced -> Black Frame Insertion -> Rolling BFI -> Motion Clarity (-12..12)", "writable": true}, "output.input_crop.hdmi_1080p.top_trim": {"values": null, "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Scaling/Cropping -> Input Crop -> Top Trim, for the HDMI. 1080p input mode (its range is not known)", "writable": false}, "output.input_crop.hdmi_1080p.bottom_trim": {"values": null, "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Scaling/Cropping -> Input Crop -> Bottom Trim, for the HDMI. 1080p input mode (its range is not known)", "writable": false}, "output.input_crop.hdmi_1080p.left_trim": {"values": null, "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Scaling/Cropping -> Input Crop -> Left Trim, for the HDMI. 1080p input mode (its range is not known)", "writable": false}, "output.input_crop.hdmi_1080p.right_trim": {"values": null, "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Scaling/Cropping -> Input Crop -> Right Trim, for the HDMI. 1080p input mode (its range is not known)", "writable": false}, "output.input_crop.mister_240p.top_trim": {"values": null, "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Scaling/Cropping -> Input Crop -> Top Trim, for the MiSTer 240p input mode (its range is not known)", "writable": false}, "output.input_crop.mister_240p.bottom_trim": {"values": null, "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Scaling/Cropping -> Input Crop -> Bottom Trim, for the MiSTer 240p input mode (its range is not known)", "writable": false}, "output.input_crop.mister_240p.left_trim": {"values": null, "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Scaling/Cropping -> Input Crop -> Left Trim, for the MiSTer 240p input mode (its range is not known)", "writable": false}, "output.input_crop.mister_240p.right_trim": {"values": null, "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Scaling/Cropping -> Input Crop -> Right Trim, for the MiSTer 240p input mode (its range is not known)", "writable": false}, "output.input_crop.mister_480i.top_trim": {"values": null, "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Scaling/Cropping -> Input Crop -> Top Trim, for the MiSTer 480i input mode (its range is not known)", "writable": false}, "output.input_crop.mister_480i.bottom_trim": {"values": null, "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Scaling/Cropping -> Input Crop -> Bottom Trim, for the MiSTer 480i input mode (its range is not known)", "writable": false}, "output.input_crop.mister_480i.left_trim": {"values": null, "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Scaling/Cropping -> Input Crop -> Left Trim, for the MiSTer 480i input mode (its range is not known)", "writable": false}, "output.input_crop.mister_480i.right_trim": {"values": null, "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Scaling/Cropping -> Input Crop -> Right Trim, for the MiSTer 480i input mode (its range is not known)", "writable": false}, "output.input_crop.mister_gen.top_trim": {"values": null, "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Scaling/Cropping -> Input Crop -> Top Trim, for the MiSTer Gen. input mode (its range is not known)", "writable": false}, "output.input_crop.mister_gen.bottom_trim": {"values": null, "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Scaling/Cropping -> Input Crop -> Bottom Trim, for the MiSTer Gen. input mode (its range is not known)", "writable": false}, "output.input_crop.mister_gen.left_trim": {"values": null, "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Scaling/Cropping -> Input Crop -> Left Trim, for the MiSTer Gen. input mode (its range is not known)", "writable": false}, "output.input_crop.mister_gen.right_trim": {"values": null, "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Scaling/Cropping -> Input Crop -> Right Trim, for the MiSTer Gen. input mode (its range is not known)", "writable": false}, "advanced.hdmi_receiver.mister_dv1.target_decimate": {"values": ["Off", "720", "1024", "1280", "1440", "1600"], "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> HDMI Receiver -> MiSTer DV1 -> Target Decimate", "writable": true}, "advanced.bfi.rolling.multi_frame_glow": {"values": ["Off", "On"], "minimum": null, "maximum": null, "step": null, "unit": "", "desc": "Advanced -> Black Frame Insertion -> Rolling BFI -> Multi-frame Glow", "writable": true}}}, "raw": ["advanced.hdmi_receiver.mister_dv1.auto_decimate  [Infoframe | Measure | Off]  Advanced -> HDMI Receiver -> MiSTer DV1 -> Auto-Decimate", "advanced.hdmi_receiver.mister_dv1.auto_crop  [On | Off]  Advanced -> HDMI Receiver -> MiSTer DV1 -> Auto-Crop", "advanced.crt_effects.tube.shape  [Flat | Cylindrical | Spherical]  Advanced -> Advanced CRT Effects -> Tube Shape", "advanced.crt_effects.bezel.style  [Off | Classic | Scatter | No Bezel | Consumer | PVM | Slim | Rounded]  Advanced -> Advanced CRT Effects -> Bezel Style", "advanced.crt_effects.glass.glow  [-5 to 9, step 1 notch]  Advanced -> Advanced CRT Effects -> Glass Glow (notches from 2.3 %; the menu shows 0 % to 50 % through a fixed lookup, not a straight line)", "advanced.crt_effects.glass.glow_blur  [Normal | Extra]  Advanced -> Advanced CRT Effects -> Glow Blur", "advanced.crt_effects.tube.vertical_bow  [0 to 100, step 1]  Advanced -> Advanced CRT Effects -> Vertical Bow (0..100; at 1080p output the menu shows a cap beside the value, the stored one goes past it)", "advanced.crt_effects.tube.horizontal_bow  [0 to 300, step 5]  Advanced -> Advanced CRT Effects -> Horizontal Bow (Spherical only; 0..300 in steps of 5)", "advanced.crt_effects.bezel.reflection  [0 to 200, step 1 %]  Advanced -> Advanced CRT Effects -> Bezel Reflection (0..200 %, to 200 % since 1.99.11)", "advanced.crt_effects.tube.h_convergence  [0 to 0.5, step 0.01 px]  Advanced -> Advanced CRT Effects -> H. Convergence (0 to 0.5 px)", "advanced.crt_effects.tube.v_convergence  [0 to 0.5, step 0.01 line]  Advanced -> Advanced CRT Effects -> V. Convergence (0 to 0.5 line)", "advanced.crt_effects.glass.breathing  [0 to 5, step 0.1 %]  Advanced -> Advanced CRT Effects -> Breathing (0 to 5 %; at 1080p output the menu shows a cap beside the value, the stored one goes past it)", "advanced.crt_effects.composite.encoding  [Off | On]  Advanced -> Advanced CRT Effects -> Encoding", "advanced.crt_effects.composite.standard  [NTSC | PAL]  Advanced -> Advanced CRT Effects -> Standard", "advanced.crt_effects.composite.cycles_per_line  [227.5 Standard | 227.333 NES/SNES | 228 Genesis]  Advanced -> Advanced CRT Effects -> Cycles/Line (the names are those for NTSC; for PAL the menu shows 283.7516 Standard, 285 Mega Drive and 284.167 NES/SNES)", "advanced.crt_effects.composite.comb_filter  [Notch | 1-Line Comb | 2-Line Comb]  Advanced -> Advanced CRT Effects -> Comb Filter", "advanced.crt_effects.composite.lock_phase  [Off | On]  Advanced -> Advanced CRT Effects -> Lock Phase", "advanced.crt_effects.composite.luma_bandwidth  [Full | 3.4 MHz | 2.5 MHz | 1.5 MHz]  Advanced -> Advanced CRT Effects -> Luma Bandwidth", "advanced.crt_effects.composite.rf_noise  [Off | Faint | Soft | Light | Medium | Heavy | Extreme]  Advanced -> Advanced CRT Effects -> RF Noise", "advanced.crt_effects.composite.chroma_bandwidth  [1.8 MHz | 1.3 MHz | 1.0 MHz | 0.6 MHz]  Advanced -> Advanced CRT Effects -> Chroma Bandwidth", "advanced.crt_effects.bezel.size  [4:3 | 16:9 | Crop]  Advanced -> Advanced CRT Effects -> Bezel Size", "advanced.crt_effects.bezel.brightness  [0 to 100, step 5 %]  Advanced -> Advanced CRT Effects -> Bezel Brightness (0..100 %, 5 % steps)", "advanced.crt_effects.bezel.zoom  [-30 to 12, step 1 %]  Advanced -> Advanced CRT Effects -> Bezel Zoom (-30..+12)", "advanced.crt_effects.bezel.details.extended  [Off | On]  Advanced -> Advanced CRT Effects -> Bezel Details -> Extended Bezel", "advanced.crt_effects.bezel.details.mitre_base  [Default | 1/32 | 1/16 | 1/8 | 1/4 | 1/2 | Full]  Advanced -> Advanced CRT Effects -> Bezel Details -> Mitre Base", "advanced.crt_effects.bezel.details.face_shading  [Default | Light | Medium | Strong]  Advanced -> Advanced CRT Effects -> Bezel Details -> Face Shading", "advanced.crt_effects.bezel.details.grain  [Default | Light | Medium | Strong]  Advanced -> Advanced CRT Effects -> Bezel Details -> Bezel Grain", "advanced.crt_effects.bezel.details.edge_reflect_tb  [0 to 100, step 5 %]  Advanced -> Advanced CRT Effects -> Bezel Details -> Edge Reflect T/B (0 % shown as Off to 100 %, 5 % steps; a stored 0, the bezel style's default, cannot be set)", "advanced.crt_effects.bezel.details.edge_reflect_lr  [0 to 100, step 5 %]  Advanced -> Advanced CRT Effects -> Bezel Details -> Edge Reflect L/R (0 % shown as Off to 100 %, 5 % steps; a stored 0, the bezel style's default, cannot be set)", "advanced.crt_effects.bezel.details.tube_corner  [0 to 160, step 2 px]  Advanced -> Advanced CRT Effects -> Bezel Details -> Tube Corner (0 to 160 px, 2 px steps; a stored 0, the bezel style's default, cannot be set)", "advanced.crt_effects.bezel.details.inner_border  [0 to 200, step 1 px]  Advanced -> Advanced CRT Effects -> Bezel Details -> Inner Border (0 to 200 px; a stored 0, the bezel style's default, cannot be set)", "advanced.crt_effects.bezel.details.mitre_light  [0 to 250, step 5]  Advanced -> Advanced CRT Effects -> Bezel Details -> Mitre Light (0 shown as Off, 5-unit steps up to 250, the last notch on the grid; the menu's next press stores 255 and shows 254; a stored 0, the bezel style's default, cannot be set)", "advanced.crt_effects.bezel.details.outer_rim  [Default | Hard | Soft]  Advanced -> Advanced CRT Effects -> Bezel Details -> Outer Rim", "advanced.crt_effects.bezel.details.refl_spread  [Default | 1x | 2x | 4x]  Advanced -> Advanced CRT Effects -> Bezel Details -> Refl. Spread", "advanced.crt_effects.bezel.details.refl_inset  [-64 to 188, step 4 px]  Advanced -> Advanced CRT Effects -> Bezel Details -> Refl. Inset (-64 px in 4 px steps up to +188, the last notch on the grid; the menu's next press stores 255 and shows +190; a stored 0, the bezel style's default, shown as Auto and read as -65, cannot be set)", "advanced.crt_effects.bezel.details.thickness  [4 to 200, step 2 px]  Advanced -> Advanced CRT Effects -> Bezel Details -> Bezel Thickness (4 to 200 px, 2 px steps; a stored 0, the bezel style's default, cannot be set)", "advanced.crt_effects.bezel.details.corner_dimming  [0 to 100, step 5 %]  Advanced -> Advanced CRT Effects -> Bezel Details -> Corner Dimming (0 % shown as Off to 100 %, 5 % steps)", "advanced.bfi.color.blending_mode  [Solid | Alpha | Solid Color | Alpha Color | CRT Beam | Variable MPRT]  Advanced -> Black Frame Insertion -> BFI Color -> Blending Mode", "advanced.bfi.variable_mprt.gain  [-10 to 10, step 1]  Advanced -> Black Frame Insertion -> Variable MPRT -> Gain (-10..10)", "advanced.bfi.rolling.beam_steepness  [Smooth | Sharp 1 | Sharp 2 | Sharp 3 | Sharp 4 | Sharp 5 | Sharp 6 | Hard]  Advanced -> Black Frame Insertion -> Rolling BFI -> Beam Steepness", "advanced.bfi.rolling.motion_clarity  [-12 to 12, step 1]  Advanced -> Black Frame Insertion -> Rolling BFI -> Motion Clarity (-12..12)", "output.input_crop.hdmi_1080p.top_trim  [range not known]  Advanced -> Scaling/Cropping -> Input Crop -> Top Trim, for the HDMI. 1080p input mode (its range is not known)  (read-only)", "output.input_crop.hdmi_1080p.bottom_trim  [range not known]  Advanced -> Scaling/Cropping -> Input Crop -> Bottom Trim, for the HDMI. 1080p input mode (its range is not known)  (read-only)", "output.input_crop.hdmi_1080p.left_trim  [range not known]  Advanced -> Scaling/Cropping -> Input Crop -> Left Trim, for the HDMI. 1080p input mode (its range is not known)  (read-only)", "output.input_crop.hdmi_1080p.right_trim  [range not known]  Advanced -> Scaling/Cropping -> Input Crop -> Right Trim, for the HDMI. 1080p input mode (its range is not known)  (read-only)", "output.input_crop.mister_240p.top_trim  [range not known]  Advanced -> Scaling/Cropping -> Input Crop -> Top Trim, for the MiSTer 240p input mode (its range is not known)  (read-only)", "output.input_crop.mister_240p.bottom_trim  [range not known]  Advanced -> Scaling/Cropping -> Input Crop -> Bottom Trim, for the MiSTer 240p input mode (its range is not known)  (read-only)", "output.input_crop.mister_240p.left_trim  [range not known]  Advanced -> Scaling/Cropping -> Input Crop -> Left Trim, for the MiSTer 240p input mode (its range is not known)  (read-only)", "output.input_crop.mister_240p.right_trim  [range not known]  Advanced -> Scaling/Cropping -> Input Crop -> Right Trim, for the MiSTer 240p input mode (its range is not known)  (read-only)", "output.input_crop.mister_480i.top_trim  [range not known]  Advanced -> Scaling/Cropping -> Input Crop -> Top Trim, for the MiSTer 480i input mode (its range is not known)  (read-only)", "output.input_crop.mister_480i.bottom_trim  [range not known]  Advanced -> Scaling/Cropping -> Input Crop -> Bottom Trim, for the MiSTer 480i input mode (its range is not known)  (read-only)", "output.input_crop.mister_480i.left_trim  [range not known]  Advanced -> Scaling/Cropping -> Input Crop -> Left Trim, for the MiSTer 480i input mode (its range is not known)  (read-only)", "output.input_crop.mister_480i.right_trim  [range not known]  Advanced -> Scaling/Cropping -> Input Crop -> Right Trim, for the MiSTer 480i input mode (its range is not known)  (read-only)", "output.input_crop.mister_gen.top_trim  [range not known]  Advanced -> Scaling/Cropping -> Input Crop -> Top Trim, for the MiSTer Gen. input mode (its range is not known)  (read-only)", "output.input_crop.mister_gen.bottom_trim  [range not known]  Advanced -> Scaling/Cropping -> Input Crop -> Bottom Trim, for the MiSTer Gen. input mode (its range is not known)  (read-only)", "output.input_crop.mister_gen.left_trim  [range not known]  Advanced -> Scaling/Cropping -> Input Crop -> Left Trim, for the MiSTer Gen. input mode (its range is not known)  (read-only)", "output.input_crop.mister_gen.right_trim  [range not known]  Advanced -> Scaling/Cropping -> Input Crop -> Right Trim, for the MiSTer Gen. input mode (its range is not known)  (read-only)", "advanced.hdmi_receiver.mister_dv1.target_decimate  [Off | 720 | 1024 | 1280 | 1440 | 1600]  Advanced -> HDMI Receiver -> MiSTer DV1 -> Target Decimate", "advanced.bfi.rolling.multi_frame_glow  [Off | On]  Advanced -> Black Frame Insertion -> Rolling BFI -> Multi-frame Glow"], "error": null}
```

## Appendix: the whole of `set get --all`

```
$ rt4k --json set get --all
{"schema": 1, "command": "set get", "ok": true, "data": {"settings": {"advanced.hdmi_receiver.mister_dv1.auto_decimate": "Infoframe", "advanced.hdmi_receiver.mister_dv1.auto_crop": "On", "advanced.crt_effects.tube.shape": "Flat", "advanced.crt_effects.bezel.style": "Off", "advanced.crt_effects.glass.glow": "0", "advanced.crt_effects.glass.glow_blur": "Normal", "advanced.crt_effects.tube.vertical_bow": "60", "advanced.crt_effects.tube.horizontal_bow": "50", "advanced.crt_effects.bezel.reflection": "70", "advanced.crt_effects.tube.h_convergence": "0", "advanced.crt_effects.tube.v_convergence": "0", "advanced.crt_effects.glass.breathing": "1", "advanced.crt_effects.composite.encoding": "Off", "advanced.crt_effects.composite.standard": "NTSC", "advanced.crt_effects.composite.cycles_per_line": "227.5 Standard", "advanced.crt_effects.composite.comb_filter": "Notch", "advanced.crt_effects.composite.lock_phase": "Off", "advanced.crt_effects.composite.luma_bandwidth": "Full", "advanced.crt_effects.composite.rf_noise": "Off", "advanced.crt_effects.composite.chroma_bandwidth": "1.3 MHz", "advanced.crt_effects.bezel.size": "4:3", "advanced.crt_effects.bezel.brightness": "40", "advanced.crt_effects.bezel.zoom": "0", "advanced.crt_effects.bezel.details.extended": "Off", "advanced.crt_effects.bezel.details.mitre_base": "Default", "advanced.crt_effects.bezel.details.face_shading": "Default", "advanced.crt_effects.bezel.details.grain": "Default", "advanced.crt_effects.bezel.details.edge_reflect_tb": "-1", "advanced.crt_effects.bezel.details.edge_reflect_lr": "-1", "advanced.crt_effects.bezel.details.tube_corner": "-1", "advanced.crt_effects.bezel.details.inner_border": "-1", "advanced.crt_effects.bezel.details.mitre_light": "-1", "advanced.crt_effects.bezel.details.outer_rim": "Default", "advanced.crt_effects.bezel.details.refl_spread": "Default", "advanced.crt_effects.bezel.details.refl_inset": "-65", "advanced.crt_effects.bezel.details.thickness": "-1", "advanced.crt_effects.bezel.details.corner_dimming": "0", "advanced.bfi.color.blending_mode": "Solid", "advanced.bfi.variable_mprt.gain": "0", "advanced.bfi.rolling.beam_steepness": "Smooth", "advanced.bfi.rolling.motion_clarity": "0", "output.input_crop.hdmi_1080p.top_trim": "0", "output.input_crop.hdmi_1080p.bottom_trim": "0", "output.input_crop.hdmi_1080p.left_trim": "0", "output.input_crop.hdmi_1080p.right_trim": "0", "output.input_crop.mister_240p.top_trim": "0", "output.input_crop.mister_240p.bottom_trim": "0", "output.input_crop.mister_240p.left_trim": "0", "output.input_crop.mister_240p.right_trim": "0", "output.input_crop.mister_480i.top_trim": "0", "output.input_crop.mister_480i.bottom_trim": "0", "output.input_crop.mister_480i.left_trim": "0", "output.input_crop.mister_480i.right_trim": "0", "output.input_crop.mister_gen.top_trim": "0", "output.input_crop.mister_gen.bottom_trim": "0", "output.input_crop.mister_gen.left_trim": "0", "output.input_crop.mister_gen.right_trim": "0", "advanced.hdmi_receiver.mister_dv1.target_decimate": "Off", "advanced.bfi.rolling.multi_frame_glow": "Off"}}, "raw": ["advanced.hdmi_receiver.mister_dv1.auto_decimate = Infoframe", "advanced.hdmi_receiver.mister_dv1.auto_crop = On", "advanced.crt_effects.tube.shape = Flat", "advanced.crt_effects.bezel.style = Off", "advanced.crt_effects.glass.glow = 0", "advanced.crt_effects.glass.glow_blur = Normal", "advanced.crt_effects.tube.vertical_bow = 60", "advanced.crt_effects.tube.horizontal_bow = 50", "advanced.crt_effects.bezel.reflection = 70", "advanced.crt_effects.tube.h_convergence = 0", "advanced.crt_effects.tube.v_convergence = 0", "advanced.crt_effects.glass.breathing = 1", "advanced.crt_effects.composite.encoding = Off", "advanced.crt_effects.composite.standard = NTSC", "advanced.crt_effects.composite.cycles_per_line = 227.5 Standard", "advanced.crt_effects.composite.comb_filter = Notch", "advanced.crt_effects.composite.lock_phase = Off", "advanced.crt_effects.composite.luma_bandwidth = Full", "advanced.crt_effects.composite.rf_noise = Off", "advanced.crt_effects.composite.chroma_bandwidth = 1.3 MHz", "advanced.crt_effects.bezel.size = 4:3", "advanced.crt_effects.bezel.brightness = 40", "advanced.crt_effects.bezel.zoom = 0", "advanced.crt_effects.bezel.details.extended = Off", "advanced.crt_effects.bezel.details.mitre_base = Default", "advanced.crt_effects.bezel.details.face_shading = Default", "advanced.crt_effects.bezel.details.grain = Default", "advanced.crt_effects.bezel.details.edge_reflect_tb = -1", "advanced.crt_effects.bezel.details.edge_reflect_lr = -1", "advanced.crt_effects.bezel.details.tube_corner = -1", "advanced.crt_effects.bezel.details.inner_border = -1", "advanced.crt_effects.bezel.details.mitre_light = -1", "advanced.crt_effects.bezel.details.outer_rim = Default", "advanced.crt_effects.bezel.details.refl_spread = Default", "advanced.crt_effects.bezel.details.refl_inset = -65", "advanced.crt_effects.bezel.details.thickness = -1", "advanced.crt_effects.bezel.details.corner_dimming = 0", "advanced.bfi.color.blending_mode = Solid", "advanced.bfi.variable_mprt.gain = 0", "advanced.bfi.rolling.beam_steepness = Smooth", "advanced.bfi.rolling.motion_clarity = 0", "output.input_crop.hdmi_1080p.top_trim = 0", "output.input_crop.hdmi_1080p.bottom_trim = 0", "output.input_crop.hdmi_1080p.left_trim = 0", "output.input_crop.hdmi_1080p.right_trim = 0", "output.input_crop.mister_240p.top_trim = 0", "output.input_crop.mister_240p.bottom_trim = 0", "output.input_crop.mister_240p.left_trim = 0", "output.input_crop.mister_240p.right_trim = 0", "output.input_crop.mister_480i.top_trim = 0", "output.input_crop.mister_480i.bottom_trim = 0", "output.input_crop.mister_480i.left_trim = 0", "output.input_crop.mister_480i.right_trim = 0", "output.input_crop.mister_gen.top_trim = 0", "output.input_crop.mister_gen.bottom_trim = 0", "output.input_crop.mister_gen.left_trim = 0", "output.input_crop.mister_gen.right_trim = 0", "advanced.hdmi_receiver.mister_dv1.target_decimate = Off", "advanced.bfi.rolling.multi_frame_glow = Off"], "error": null}
```
