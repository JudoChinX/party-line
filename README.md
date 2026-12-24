# Party Line

Control a **RetroTINK 4K** from the **MiSTer** it is scaling, over the RT4K's USB serial port. You don't need a
microcontroller, a Raspberry Pi or any other extra computer, because the MiSTer is the host.

> Not affiliated with RetroTINK LLC. The RT4K's extended serial interface is undocumented upstream ("documentation
> pending"). Everything here was measured on one unit. See [Tested on](#tested-on).

## What it does

- **Reads the unit**: its firmware, the loaded profile, the input and output, its on-screen menu as text, the files
  on its SD card, and the unit's own counters (`counters`: lost bytes, uptime, loop times). On firmware 1.99.26 it also
  reads the unit's second text plane (`osd2`), the unit's live settings block whole (`sget`), the unit's own measurement
  of an input with its line and frame timing decoded (`vmeas`), the input mode the unit is in (`mode`) and whether Auto
  Load DV1 is on (`dv1`). These five only read, and are offered on no other firmware.
- **Controls it**: loads a profile, presses a remote button, wakes it, and changes named settings.
- **Takes screenshots** of what it is scaling, and fetches them.
- **Changes its card**: puts a file on it (`put`), moves or renames (`mv`), removes (`rm`), makes a folder (`mkdir`)
  and saves the unit's live settings as a profile (`save`), only with `--apply`, and over a file that is there only with
  `--replace`. A file that is replaced or removed is copied to the MiSTer first.
- **Says which firmware is staged** on its card (`fwup check`), which changes nothing, and **flashes it** (`fwup go`),
  only with `--apply`. `fwup go --apply` has not been run on a unit.
- **Gives DV1 a fallback.** DV1 picks an RT4K profile from the core name the MiSTer tags its video with. The menu core,
  when run with `[menu] direct_video=0` (the usual fix for the menu rendering garbled under direct video), sends
  *untagged* 1080p. The RT4K then keeps whatever profile the last game left loaded. The optional watcher loads the
  profile you mapped for the menu, and for any other core DV1 misses on your setup.
- **Fixes the Zaparoo "flaky serial" trap.** Zaparoo's reader auto-detect re-programs every `/dev/ttyUSB*` to 115200
  once a second. On the RT4K's port that looks exactly like a bad cable. A udev rule renames the RT4K to
  `/dev/rt4k-serial`, out of Zaparoo's reach. See [docs/zaparoo.md](docs/zaparoo.md).

It uses only the Python standard library, sends a short fixed list of commands, and keeps one process on the port at a
time. [docs/technical-audit.md](docs/technical-audit.md) lists everything it can send and write.

## Hardware

The RT4K's USB-C port carries both its **power** and its serial link, and the RT4K needs about 5 V 2 A. A MiSTer USB
port can't supply that. So:

- **A USB power/data splitter.** The kind sold for powering a Raspberry Pi while using its data port. The RT4K keeps its
  own 2 A supply on the power side, and only D+/D-/GND run to a MiSTer USB port. The ConsoleMods RT4K wiki lists this as
  one of the supported ways to connect.
  **Meter it before it touches the RT4K.** The host's 5 V must *not* reach the RT4K side, and the RT4K's jack should read
  at least 4.75 V under load.
- Nothing else. The MiSTer kernel has the FTDI driver built in, and the RT4K appears as an FT232R (`0403:6001`).

## Install

On the MiSTer, as root, from a copy of this repository (the installer is plain `sh` and needs Python 3, which the MiSTer
has; the package is written for 3.9 and later):

```sh
git clone https://github.com/JudoChinX/party-line.git && cd party-line
sh install.sh                  # the package and the udev rename
sh install.sh --with-watcher   # also start the watcher at every boot
sh install.sh --uninstall      # remove it, keeping any replaced/ folder
```

It puts the package, the `rt4k` wrapper and its short launcher `rt4k.py` in `/media/fat/party-line/` (`rt4k` runs
the installed copy whatever folder you run it from) and adds marked blocks to `/media/fat/linux/user-startup.sh`: the udev
rename directly after the shebang, so it runs before Zaparoo, and, with `--with-watcher`, the watcher at the bottom. The
file is backed up once, to `user-startup.sh.party-line-bak`. Re-running is safe, and a re-run without `--with-watcher`
removes the watcher block. `sh install.sh --uninstall` removes the folder, both blocks and the rule (a `replaced/`
folder that holds anything stays, with `/media/fat/party-line/` around it, as it may be the only copy of files that were
on the RT4K's card), and gives back
every byte of your `user-startup.sh` if it existed before the install (a file the installer created is left with its
shebang); it does not restore the backup. Your `dv1-map.ini` is kept across re-installs.
The full list of what it writes is in [the audit](docs/technical-audit.md#everything-it-writes-on-the-mister).

Then check the link:

```sh
sh /media/fat/party-line/rt4k ver        # RT4KPRO, FW Version: ...
sh /media/fat/party-line/rt4k status
sh /media/fat/party-line/rt4k osd        # the RT4K's on-screen menu, as text
```

The RT4K ships with serial over USB at **2,000,000 baud** (firmware 1.75.0 and later). The package talks to firmware
1.99.0 and later. It finds the speed itself and brings the unit to 2,000,000. The examples below write `rt4k` for
`sh /media/fat/party-line/rt4k`, and `rt4k --json COMMAND` prints the result as one line of JSON ([docs/api.md](docs/api.md)).

## Commands

| Command | Usage | What it does |
|---|---|---|
| `ver` | `rt4k ver` | Firmware version and build tag. |
| `profile` | `rt4k profile` | The profile currently loaded. |
| `input` | `rt4k input` | The selected input. |
| `output` | `rt4k output` | The selected output. |
| `status` | `rt4k status` | The unit, the loaded profile, the input and the output, in one call. |
| `counters` | `rt4k counters` | The unit's own counters: lost bytes, uptime, loop times, and the loaded profile (the unit's `status` line, which is not `rt4k status`). Reading restarts the `loop_*` figures. |
| `struct` | `rt4k struct` | The layout of the unit's settings block, and whether the package knows it. |
| `osd` | `rt4k osd [--cursor]` | The on-screen menu, as text; `--cursor` marks the row the menu's cursor is on with `> `. The JSON always has `cursor`, that row's number counted from 0, or `null`. |
| `osd2` | `rt4k osd2` | The unit's second text plane, as text, under its `on` and `osk` values (firmware 1.99.26 only; `unsupported` on any other). `on` was 0 in every state tried, and the plane held `Profile Loaded` and `MENU` with the menu closed and with it open, so its rows do not show that anything is on the screen. |
| `ls` | `rt4k ls DIR` | List a folder on the card (earlier firmware stopped at 512 entries; a folder of more than 1,023 entries is a `protocol` failure, the reply-line cap). |
| `stat` | `rt4k stat PATH` | Size and time of a file on the card. |
| `get` | `rt4k get PATH [-o FILE] [--rows A:B] [--step N]` | Copy a file from the card to stdout, or to `FILE`. |
| `sget` | `rt4k sget [-o FILE]` | Copy the unit's live settings block to stdout, or to `FILE`, whole (firmware 1.99.26 only; `unsupported` on any other). |
| `vmeas` | `rt4k vmeas [--source N]` | The unit's own measurement of one of its inputs, 0 to 3 (default 0): its header, and its line and frame timing decoded (firmware 1.99.26 only; `unsupported` on any other). |
| `mode` | `rt4k mode` | The input mode the unit measures, with its trim slot and name for the four modes measured, and the mode text it shows on screen when a menu page or the first page of the status overlay is up; it never opens the menu (firmware 1.99.26 only; `unsupported` on any other). |
| `dv1` | `rt4k dv1` | The unit's Auto Load DV1 setting, `On` or `Off`, read from its live settings; it only reads (firmware 1.99.26 only; `unsupported` on any other). |
| `set` | `rt4k set list`, `set get NAME...`, `set get --all`, `set NAME VALUE...` | List, read and write named settings. |
| `shot` | `rt4k shot input\|output [-o FILE] [--rows A:B] [--step N] [--rm] [--sdr]` | Capture the input or output picture to the card, and with `-o` fetch it; with `--sdr` also save a viewing copy of an HDR capture. |
| `put` | `rt4k put FILE PATH [--replace] [--apply]` | Put a file on the unit's card. Without `--apply` it only says what would be done; see [below](#changing-the-card). |
| `mv` | `rt4k mv FROM TO [--replace] [--apply]` | Move or rename a file or folder on the card. Without `--apply` it only says what would be done. |
| `rm` | `rt4k rm PATH [--apply]` | Remove a file or an empty folder from the card; a file is copied to the MiSTer first, and the unit refuses a folder that is not empty. Without `--apply` it only says what would be done. |
| `mkdir` | `rt4k mkdir PATH [--apply]` | Make a folder on the card; its parent must be there. Without `--apply` it only says what would be done. |
| `save` | `rt4k save NAME [--replace] [--apply]` | Save all the unit's live settings as a profile, `/profile/NAME`. Without `--apply` it only says what would be done; see [Settings](#settings). |
| `fwup` | `rt4k fwup check`, `rt4k fwup go [--apply]` | `check`: which firmware is staged on the card (`/rt4kup.bin`) and which the unit runs; it changes nothing. `go`: flash it and wait for the unit to come back. Without `--apply` it only says what is staged; see [below](#flashing-the-staged-firmware). |
| `load` | `rt4k load PROFILE` | Load a profile, relative to `/profile` (`DV1/MENU.rt4`). |
| `remote` | `rt4k remote KEY` | Press one remote button (`pwr` = sleep). |
| `wake` | `rt4k wake` | Wake the unit from sleep, even though a sleeping unit answers nothing to the probe every other command starts with. The unit then loads its own start-up profile, not the one it had loaded before it slept: load the profile you want afterwards. |
| `watch` | `rt4k watch [--once]` | The optional watcher; see [below](#the-optional-watcher). |

A command that fails prints `rt4k: <code>: <message>` on stderr (with `--json` the error is in the JSON, on stdout) and
exits non-zero; the codes and statuses are in [docs/api.md](docs/api.md#error-codes-and-exit-statuses). `rt4k --help`
and `rt4k COMMAND --help` say the rest.

## Settings

`rt4k set list` prints every setting the package knows, 59 of them, with where it is in the menu and what it takes.

```sh
rt4k set get bezel.zoom                       # a name, or the end of one if it is not ambiguous
rt4k set advanced.crt_effects.bezel.zoom -5   # a number, in the menu's units
rt4k set bezel.style pvm                      # a choice, by its label, in any case
rt4k set get --all                            # every setting, one `name = value` line each
```

`set get --all` reads all 59 in one conversation. On a MiSTer, with the unit on firmware 1.99.26, it took 15.6 s,
starting `rt4k` included. The port is held throughout, so the [optional watcher](#the-optional-watcher)
cannot load a profile meanwhile: a core in its map that is started during the read keeps the old profile until the next
core change. The values are read one after another, so they are not a snapshot, and a profile the unit loads itself
(DV1) during the read can leave values of two profiles in one result.

A choice can be set. A number can be set only where its menu range is known, and today that is 19 of the 35 numbers: the
menu of an RT4K Pro on firmware 1.99.26 was stepped to both ends of each. The other sixteen can only be read, and are
marked read-only: the Input Crop trims, `output.input_crop.<mode>.<edge>_trim`, for each of the four input modes
measured on 1.99.26 (`hdmi_1080p`, `mister_240p`, `mister_480i` and `mister_gen`) and each edge (`top_trim`,
`bottom_trim`, `left_trim` and `right_trim`). A trim is stored once for each input mode, so each row is one mode's;
there is no name for the mode on screen, and a script that wants the trims of the mode on screen runs `rt4k mode`,
takes the mode's name and reads that mode's four rows with `rt4k set get` (the four modes and their rows are in
[docs/api.md](docs/api.md#reading-the-trims-of-the-mode-on-screen); any other mode has no rows). `rt4k mode` is offered
on firmware 1.99.26 only, so on any other firmware the rows can be read but the mode on screen cannot be learned
through the package. The menu did not stop Left Trim or Right Trim (2,500 presses to the right reached +2500, and 2,500
back to the left came to 0; the negative side was not reached) and Top and Bottom Trim were not walked, so no trim has
a range. The short name `left_trim` fits four rows and is refused as ambiguous. The ranges were measured on firmware
1.99.26 only; firmware 1.99.21 uses them, and reads the trims, because its settings layout line is the same, which is an
inference, not a measurement. Every value is checked before anything is sent, and every write is read back; one that the
unit did not keep is `verify_failed`.

**A `set` change alone is expected to be lost at the next profile load**: as observed on firmware 1.99.8, `load`, or a
core switch that loads a profile, discarded it. On firmware 1.99.26 a changed Tube Shape showed in the unit's own menu,
and loading the profile again put it back to Flat; a core switch was not tried. To keep a change, save it as a profile
with `save`:

```sh
rt4k set advanced.crt_effects.bezel.zoom -5      # changes the live settings
rt4k profile                                     # which profile is loaded
rt4k save DV1/SNES.rt4 --replace --apply         # saves the live settings as that profile
```

The unit's command stores **all** the live settings as they are at that moment, whatever changed them, not only the
last `set` (on firmware 1.99.26 a saved profile held the whole live block, not a copy of the loaded profile): what was
changed from the unit's own menu would go in too, and if another profile was loaded meanwhile (a core switch, say), it
would be that profile's settings that are saved. A `set` change has not been tried saved and loaded again; as the block
is stored whole, it is expected to be there. Saving does not change which profile the unit says is loaded.

Settings work only where the package knows the layout of the unit's settings block, and that is firmware 1.99.21 and 1.99.26 today.
On any other firmware, `set` says `unsupported` and sends nothing to the block.

## Screenshots

`rt4k shot output -o picture.png` has the unit save a picture of its output, waits for it, fetches it and saves it.
It needs firmware **1.99.9 or later**. The capture is an uncompressed PNG on the unit's card: 6,227,343 bytes at
1920x1080 and 24,896,239 at 4K HDR. A 262,144-byte window takes about 6.6 s, so fetching a whole 4K capture takes
roughly **ten minutes**. On firmware 1.99.26, `rt4k shot output -o FILE --sdr --rm` of a 4K HDR capture (24,896,239
bytes, 3840x2160) took 12 min 6 s in all, with the capture and the viewing copy described below.

`-o FILE` writes the file beside itself first and renames it into place, so a failed transfer leaves an old `FILE`
alone. It replaces only a regular file or a name that is not yet there: a device such as `/dev/null`, a FIFO or a
symlink is refused with `invalid_argument` before the port is opened.

`--rows A:B` fetches only rows A up to B, and `--step N` a copy scaled down by N, built from only the rows it needs; both
need `-o`. `rt4k get '/screenshots/snap 0.png' -o part.png --rows 0:100` does the same to a capture already on the card.
Without `--rm` the capture stays on the card; with it, `shot` deletes that capture once your picture is saved.
On firmware 1.99.26 `rt4k shot input -o FILE --rm` worked end to end: the whole 1920x1080 file (6,227,343 bytes) was
fetched in about 3 minutes including the capture, and `rm` of its path, which holds a space, was accepted and the card's
listing afterwards no longer held it. A copy scaled down with `--step 4` of the 4K HDR capture (24,896,239 bytes on the
card) took 3 min 17 s and gave a 960x540 picture of 55,511 bytes that shows the output correctly; that is the `get`
alone. `rt4k shot output -o FILE --step 4 --sdr --rm`, with the capture, took 5 min 13 s.

An HDR capture looks wrong on an ordinary screen. `rt4k shot output -o picture.png --sdr` saves the capture as above and
then a second file, `picture-sdr.png` (a final `.png` of `FILE`, in any case, is replaced by `-sdr.png`; without one,
`-sdr.png` is added). The copy is **for looking at, not for measuring**: the brightest code found in the picture becomes
white, and the colours are not converted from the HDR (BT.2020) gamut, so they look muted. With `--rows` or `--step` it
is made from the band or the scaled picture as saved, so it is exposed by the brightest code of that part, which may not
be the brightest of the whole capture; `--step` averages the HDR codes before the conversion. A capture that is not HDR
gets no copy, the line says so, and a `-sdr.png` file left by an earlier capture stays as it was. The port is given back
before the copy is calculated, and `--rm` depends on `FILE` alone. For the whole 4K capture above, on the MiSTer, the
copy was there 11.6 s after the port was given back, and `rt4k` used at most 85,520 kB of memory. `--sdr` has been run
on the unit on HDR captures of the output only; on a capture of the input, and on one that is not HDR, it has been run
only on pictures the tests make.

## Changing the card

`put`, `mv`, `rm`, `mkdir` and `save` change the unit's card. Without `--apply` each only reads the card, says what it
would do and ends `Nothing was changed. Add --apply to do it.`

```sh
rt4k put menu.rt4 /profile/DV1/MENU.rt4                     # what would happen
rt4k put menu.rt4 /profile/DV1/MENU.rt4 --replace --apply   # do it, keeping the old one
rt4k mkdir /profile/mine --apply
rt4k mv /profile/DV1/OLD.rt4 /profile/mine/OLD.rt4 --apply
rt4k rm /rt4kup.bin --apply                                 # disarm a staged updater, keeping a copy of it
rt4k save mine/now.rt4 --apply                              # the live settings as a new profile
```

- **`put FILE PATH`** sends `FILE`, a regular file of 64 MiB at most, to `PATH`. The folder of a new file must already
  be there.
- **`mv FROM TO`** moves or renames a file or a folder. Nothing is moved onto itself or below itself. Names are compared
  without case for this, so a rename that changes only the case of letters is refused.
- **`rm PATH`** removes a file of at most 64 MiB, or a folder. The unit refuses a folder that is not empty, and a dry
  run cannot tell whether it is.
- **`mkdir PATH`** makes one folder; its parent must be there.
- **`save NAME`** writes all the unit's live settings as `/profile/NAME` (see [Settings](#settings)). `NAME` is relative
  to `/profile`, ends in `.rt4`, does not start with `-`, and is 191 characters at most. Its folder must be there; it is
  not asked for first, as it is for `put`, because the unit refuses at once and makes nothing, so a dry run cannot tell
  that it is missing. If the folder is there and a new `NAME` still gets `prof save fail`, the cause was not measured,
  and `rt4k stat /profile/NAME` shows whether something was left.

A file that is at the target of `put`, `mv` or `save` is replaced only with `--replace`, a folder never.

A path starts with `/`, is at most 200 printable ASCII characters, may hold spaces inside names, and may hold no `|`,
backslash, `..` segment, empty name or space at either end of a name. The unit drops a command line of more than 255
characters without a word, so for `put` a path is at most 185 characters less the digits of the file's size, and for
`mv` the two paths together at most 251 characters, 248 with `--replace`; a longer one is refused before anything is
sent.

**The old file is kept first.** A file that `put`, `mv` or `save` is about to replace, or that `rm` is about to remove,
is copied to `/media/fat/party-line/replaced/<time>/<path on the card>`, the time in UTC. If the copy cannot be made,
nothing is sent that changes the card. Nothing empties that folder: delete the folders in it that you no longer want
(`rm -r /media/fat/party-line/replaced/<time>`); they may be the only copies of what was on the card.

**A write is never retried.** If the unit's answer is lost or cannot be read, or is a `put err: ...` or an `mv err=...`
for a file that was being replaced (the unit may delete the old file before the rename that failed: inferred, not
measured), or is `prof save fail` for a profile that was being replaced, `rt4k` says that it is not known whether the
write was done, and names the command that settles it: `rt4k stat FROM` for `mv` (the name is gone once it was moved;
for a `mv` over a file also `rt4k stat TO`, as the old file may be gone even after an error from the unit, and its copy
is where the message says), and `rt4k stat PATH` for `rm`, `mkdir`, and a `put` or a `save` where nothing was before
(`PATH` being `/profile/NAME` for `save`). For a `put` that replaced a file it is the `sha256` that
`rt4k --json get PATH` gives, to compare with that of `FILE`: `stat` gives no more than type, size and time, so it
cannot tell two files of one size apart, and the time of a file written this way says nothing. After Ctrl-C or a closed
session `rt4k` says nothing about the write, so ask in the same way. If the old file had been copied by then, the copy
is in the newest folder under `/media/fat/party-line/replaced/`.

For a `save` over a profile, whatever left it unknown (a lost or unreadable answer, or `prof save fail`), compare the
`sha256` that `rt4k --json get /profile/NAME` gives with that of the kept copy, which the message names (`sha256sum` on
the MiSTer). While the two are the same, either the old profile is still there or the live settings were the same as it.
If they differ, the file at that path was written, and may be cut short after an error: the `size` that the same `get`
gives was 23,004 bytes for a whole profile on firmware 1.99.26, and the same `save --replace --apply` writes it once
more, with the live settings of that moment. A `prof save fail` over a profile may mean that the old one is damaged: its
folder is there, so the unit failed for a reason that was not measured (a full card, for one). A saved profile is not
the same bytes as the block `sget` gives, and the package does not compare them, so `rt4k` offers no other check.

The port is held throughout: a `put` of a 5 MB file takes about a minute, and about three when it replaces one, as the
old one is read first (on a MiSTer, with the unit on firmware 1.99.26: 61 s and 185 s for 5,078,176 bytes). Meanwhile
the [optional watcher](#the-optional-watcher) does not wait, so a core switched then keeps its old profile until the
next change. `rm` of a file and `mv --replace` first read the whole file they remove or replace, and print nothing while
they do: about two minutes for 5 MB, ten for a 24.9 MB 4K HDR capture and 28 for 64 MiB (calculated from the 6.6 s
that 256 KiB took on firmware 1.99.21).

### Flashing the staged firmware

A `put` (or a `mv`) to `/rt4kup.bin` already arms the unit: it installs that file when told to check the card, or when
it is plugged in with its blue reset button held. `rt4k fwup go` has the unit install it now.

```sh
rt4k fwup check            # which version is staged, and which the unit runs
rt4k fwup go --apply       # flash it; do not cut the unit's power
```

`fwup go --apply` asks `fwup check` again, says on stderr what it is flashing (the text form only), sends `fwup go` and
looks for the unit until it answers on the staged version, for five minutes at most. The port is held all that time, so
another `rt4k` command waits for it, 90 s at most, before it fails with `busy`, and the watcher does not load a profile.
A unit that comes back on any other version ends the wait with `verify_failed` (`unsupported` below 1.99.0), and the old
version does so only after a minute. Ctrl-C or a closed session ends the waiting and not the flash, so the power must
stay on. A staged version older than 1.99.0 is not flashed, as `rt4k` could not talk to the unit afterwards. When the
staged version is the one the unit runs, an answer on it does not show that a flash took place.

If the unit does not answer, leave its power on: it may still be working. A blinking red LED means that the install
failed; then unplug the power, hold the blue reset button and plug it in again.

`fwup go` does not do the rest of an update: it does not stage the file, compare the settings layout (`rt4k struct`),
check that Auto Load DV1 is still On, load the profile of the running core again, or choose a good moment. The unit
restarts, and is expected to come back on its start-up profile; which profile it is on after a flash was not recorded.

## The optional watcher

Edit `/media/fat/party-line/dv1-map.ini`: under `[cores]`, one `CORENAME = profile path` per line, with the path relative
to `/profile` on the RT4K's card. The shipped map has `MENU = DV1/MENU.rt4` commented out. **List only cores DV1
genuinely misses.** A watcher that answered for every core would race DV1 and override its correct choice. The file
explains the menu case, the one it was written for.

```sh
sh /media/fat/party-line/rt4k watch --once   # act on the current core, then exit
cat /tmp/party-line/watch.log                # what it did
```

With `--with-watcher` it starts at boot. It reads `/tmp/CORENAME` twice a second, loads the mapped profile when the
core changes, and never holds the port: if another tool has it, the load is logged as `busy` and tried again at the
next core change. The map is read when the watcher starts; restart it after an edit.

## Safety

- **One process at a time on the port.** Every command that talks to the unit takes `/tmp/rt4k-serial.lock` first and
  gives it back (the watcher takes it for each load only),
  because two readers on one tty interleave and corrupt binary transfers.
- File content, renames, deletes, folder creation, profile saves and flashing are sent only by `put`, `mv`, `rm`,
  `mkdir`, `save` and `fwup go`, only with `--apply`, never over an existing file without `--replace`, and the old copy
  is kept first. The one other delete is `shot --rm`, of the capture it just took. A `put` or a `mv` to `/rt4kup.bin`
  puts an updater on the card, which the unit installs when told to check the card, or when it is plugged in with its
  blue reset button held; `rt4k rm /rt4kup.bin --apply` removes it again.
- By themselves, only `shot` (the unit saves a capture), `shot --rm`, `put`, `mv`, `rm`, `mkdir` and `save` are meant to
  change the unit's card. `remote` presses buttons as the physical remote does, so a sequence of presses can do whatever
  the unit's menu can, including saving a profile. `shot --rm` of a path containing a space was accepted on firmware
  1.99.26, and `apply full` answered `apply full ok` there.
- A process ended by SIGTERM or SIGHUP (a closed SSH session, say) cannot clean up: it sends no abort and leaves the
  lock and the unit's speed as they were. The next run takes over a dead holder's lock and finds the unit's speed
  itself; started at once after a `put` that was ended while it was sending, it may be `no_reply`, until the unit has
  given the upload up.
- `osd2`, `sget`, `vmeas`, `mode` and `dv1` only read. `dv1` has no way to change the setting, `mode` presses no key and never opens
  the menu.
- Everything that comes back from the unit is treated as untrusted: replies and transfers have deadlines and size
  caps, and a unit that is silent, unplugged or babbling gives an error, not a hang.
- To report a vulnerability, see [SECURITY.md](SECURITY.md).

## Tested on

| | |
|---|---|
| RT4K | **One RT4K Pro.** Everything tested now was run on **firmware 1.99.26** (build `b1203d`). 1.99.21 remains as what was recorded on 2026-12-04, before the unit was updated. |
| Other firmware | Reads are expected to work from 1.99.0, the oldest the package talks to, but have **not been run** on any firmware but 1.99.21 and 1.99.26. `set` works only on a listed firmware layout, two today (1.99.21 and 1.99.26). `osd2`, `sget`, `vmeas`, `mode` and `dv1` are offered on 1.99.26 only, where they were measured, and are `unsupported` on any other firmware, 1.99.21 included. |
| Confirmed on 1.99.26 | `wake` on a sleeping unit: after `rt4k remote pwr` the unit answers nothing to `ver` at any speed; a bare line ending and `pwr on` at 2,000,000 baud get `Power On Requested`, and about 8 s later `ver` answers again. Awake, `pwr on` is answered `Bad Command: pwr on`. **After waking the unit has loaded its own start-up profile**, not the one it had before it slept. `set NAME VALUE`: `poke 0x25b4 01` answered `poke ok 1 @ 9652`, `apply full` answered `apply full ok`, `peek` read the byte back, and the unit's own menu then read "Tube Shape: Cylindrical"; loading the profile put it back to "Flat". With the package installed on the MiSTer, `rt4k wake` returned `woken` true and `ver` answered 12 s later, `rt4k set advanced.crt_effects.tube.shape Cylindrical` was read back by `set get` and shown by the menu, and `shot input -o FILE --rm --step 4` removed its capture. The unit's menu, stepped one notch at a time, put Tube Shape at offset 0x25b4 and Bezel Style at 0x25b5, as the catalog has them, and all 45 rows the catalog then held decode identically from the live block and from a loaded profile. The menu was stepped to both ends of seventeen numbers with the live block read at each end, which gave the ranges `set` takes. In each of four input modes (HDMI. 1080p, MiSTer 240p, MiSTer 480i and MiSTer Gen.) one notch of Top, Bottom, Left and Right Trim on the unit's own menu moved one stored word, the one of the trim row for that mode; the starting points of the trim arrays, and so the slot numbers, are inferred from their spacing. An abort frame during a ranged `get` (after 0, 3, 3 and 40 acknowledged frames) was answered `get aborted` (the unit does not echo it); one sent with no transfer running got no reply and made the next command answer `Bad Command: ` and the frame's bytes up to their first NUL. `sget -a` (the whole 22,876-byte block, closed by `get done`), `vmeas` for each of its four sources (224 bytes, read at 1,000,000 baud, and with four cores loaded to decode the timing), the mode text the unit's menu page and status overlay show, the mode number in the `vmeas` block, and the word `rt4k dv1` reads (On, Off, still Off after a profile was loaded, and On again, the first, second and fourth as the unit's menu changed it), all seen first with another serial client. Then, with the package installed on the MiSTer, `rt4k sget` gave the same block as that client but for bytes at its end that the unit keeps updating; `rt4k vmeas` gave the same header and the same 224 bytes for sources 0 and 3, with the menu core and with the SNES core loaded; `rt4k mode` gave 113 and 120 with the menu closed, and the footer's and the overlay's text with them open; `rt4k dv1` followed the setting from On to Off and back; and `rt4k set get` read the four trims of those two modes as the unit's menu showed them (0 on all four, and -21, -9, -103 and -57). `shot ... --rm` (`snap 1\|2`, `rm` of a path with a space), `remote menu`, `down` and `pwr`, `load`, `ls`, `stat`, `get`, `osd`, `struct` and `status`. The watcher: `ps w` on the MiSTer (BusyBox 1.33.1) shows `python3 /media/fat/party-line/rt4k.py watch`, and it holds 11,148 kB. Also with the package installed on the MiSTer: `rt4k set get --all` read the 59 settings in 15.6 s, each value equal to the one `set get NAME` read alone and to another serial client's; `rt4k osd` and `osd --cursor` gave `cursor` `null` and marked no row with the menu closed and with the status overlay up, 14 (`Manage Profiles`) with the main menu open and the menu core loaded, and 15 (`Save Current Profile`) after the `down` key, with the same rows (but for the overlay's running figures) and the same row marked as that client showed; `rt4k osd2`, in those four states, gave `on=0 osk=0` and the rows `Profile Loaded`, `MENU` and two empty ones, equal to that client's, and the unit answered the next command at once; `rt4k shot output -o FILE --sdr --rm`, whole and with `--step 4`, saved an HDR capture and its viewing copy and removed the capture, and every row of each copy was equal to the one another implementation of the same conversion makes of the same picture; `status`, `osd`, `mode`, `dv1`, `set get bezel.zoom` and `watch --once` answered as before. On 2026-12-24, through the installed package: `mkdir`, `put`, `mv`, `rm` and `save`, dry and then with `--apply`, the card read back with another serial client and compared by SHA-256, and every file replaced or removed kept byte for byte; `counters`; `fwup check`; `fwup go` without `--apply`; and `status`, `osd`, `mode`, `dv1`, `set get bezel.zoom`, `watch --once` and `shot output --step 4 --rm` as before ([docs/protocol.md](docs/protocol.md#seen-on-19926)). |
| Not yet confirmed | The `cursor` of `rt4k osd` on any firmware but 1.99.26 (1.99.21 included), and with a confirm dialog up; an `on` of `osd2` other than 0 (it was 0 with the menu closed, with it open, one page deeper and with the status overlay up, so what `on` says is not known), what `osk` means, and `osd2` on any other firmware; `rt4k shot ... --sdr` on a capture of the input, and on one that is not HDR (both run on pictures the tests make only); `rt4k mode`, `rt4k vmeas` and the trim rows through the package on the `MiSTer 480i` and `MiSTer Gen.` input modes, and `rt4k vmeas --source 1` and `2` (those were seen only with another serial client); a `vmeas` block of more than 256 bytes, which no 1.99.26 unit gave, so the package's reading of one in requests of 256 follows its own rule; the pixel clock `vmeas` gives on the `MiSTer Gen.` input mode, which gave a rate that is not believable; the mode number being the trim slot plus 110 for any mode but the four measured; the Auto Load DV1 word on 1.99.21; reads on other firmware; a range for any trim (the menu did not stop Left Trim or Right Trim in 2,500 presses, and Top and Bottom Trim were not walked); the trim slots of any input mode but the four measured, and the starting points of the trim arrays, from which the slots are inferred; the ranges, Refl. Inset's base and the trim rows on firmware 1.99.21 (measured on 1.99.26 only, applied there because the layout line is the same); the remote keys other than `menu`, `down` and `pwr`; whether the unit waits for the acknowledgement of a damaged response frame (if not, the abort that follows is late and costs the retry's `get`); the line an aborted `osd` or `osd2` transfer prints; that a core switch that loads a profile discards a `set` change; that a `set` change saved with `rt4k save` is there when the profile is loaded again; the installer's udev reload and trigger, first install and `--uninstall` on a real MiSTer, tested only against a fake card and through stubs. `rt4k fwup go --apply` has not been run on a unit, and what the unit prints for it is not recorded. Also not tried: `rt4k fwup check` through the package with nothing staged; a `prof save fail` over a profile that is there; an `mv` over a file that the unit refuses; a card with no space left. `rm` and `mv --replace` of a big file were not timed. `rt4k counters` was not run on 1.99.21. See [docs/protocol.md](docs/protocol.md#not-confirmed). |
| RT4K CE | **Untested.** |
| MiSTer | DE10-Nano, Python 3.9.6. |
| Host link | USB power/data splitter to a MiSTer USB port. |

Reports from other setups, especially a CE, another firmware or a stock-menu MiSTer, are the most useful contribution
right now. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Tests

```sh
sh utils/pre-push.sh    # the tools CI runs, on Python 3.13
.venv39/bin/pytest      # the tests on Python 3.9
```

The tests run the package against a fake RT4K on a pseudo-terminal, with replies recorded from an RT4K Pro on firmware
1.99.21 and, for what was seen later, 1.99.26. `tests/test_docs.py` checks that the table of commands above is the command line's own set, and replays every
example in [docs/api.md](docs/api.md). Set-up is in [CONTRIBUTING.md](CONTRIBUTING.md#set-up).

## More documents

- [docs/api.md](docs/api.md): the result, the error codes, the Python API, an example for each command.
- [docs/technical-audit.md](docs/technical-audit.md): what it can send and write, the guarantees and the tests that hold them.
- [docs/protocol.md](docs/protocol.md): the serial protocol as the package uses it.
- [docs/zaparoo.md](docs/zaparoo.md): why the RT4K's port is renamed.
- [docs/style-guide.md](docs/style-guide.md), [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md) and
  [CHANGELOG.md](CHANGELOG.md).

## Credits

- **PIPe**, whose [RT4K web remote](https://rt4k-remote.pipe.hr/) established the USB transport contract (baud, flow
  control, reply prefixes, timings) this client follows.
- **Guspaz** ([rt4k_pi](https://github.com/Guspaz/rt4k_pi)), and **donutswdad**
  ([DonutDongle](https://github.com/svirant/DonutDongle),
  [DonutShop](https://github.com/svirant/DonutShop)), for mapping the RT4K serial world first.
- **RetroTINK LLC** for opening the serial interface at all.

This client was written against the protocol those projects speak. The timing constants `REPLY_FIRST_S` and
`REPLY_IDLE_S` in `party_line/session.py` come from PIPe's client. The file-layer commands were found by probing, and
everything was re-measured on hardware.

## License

MIT. See [LICENSE](LICENSE).
