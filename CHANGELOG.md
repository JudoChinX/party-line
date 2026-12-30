# Changelog

All notable changes to this project are written here, newest first.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). No release was tagged before 0.3.0:
0.1.0 and 0.2.0 label the history in git, 0.1.0 for the first import and 0.2.0 for the version `pyproject.toml` has
carried since 2026-09-28.

## [Unreleased]

## [0.9.0] - 2026-12-29

### Added

- Firmware 1.99.37: `set`, `osd2`, `sget`, `vmeas`, `mode` and `dv1` work on it, each measured on a unit.

### Fixed

- RF Noise has the seven levels of the RT4K's menu, `Off`, `Faint`, `Soft`, `Light`, `Medium`, `Heavy` and `Extreme`. Before,
  it had four, and `Light`, `Medium` and `Heavy` set what the menu calls Faint, Soft and Light.
- The third Comb Filter is called `2-Line Comb`, as on the RT4K's menu. `Adaptive Comb` is no longer taken.

## [0.8.1] - 2026-12-25

### Fixed

- The installer no longer says that the RT4K is not detected when its port has just been renamed. udev renames it a moment
  after the installer asks, and the installer now waits for that.
- The watcher's profile now stays. The RT4K sometimes went back to the last game's profile just after the watcher had
  loaded one, most often on the way back to the menu, and the log still said `ok`. The watcher now checks twice, about 4 and
  12 seconds after a core change, and loads its profile again if the RT4K has another.

## [0.8.0] - 2026-12-25

### Removed

- The installer no longer cleans up after the version of this project that was called retrothink, which no release
  held. To update from it, install 0.7.0 first.
- `writes.run_put()`, `run_mv()`, `run_rm()`, `run_mkdir()`, `run_save()`, `run_fwup_check()` and `run_fwup_go()`. Call
  `writes.put()` and the others through `api.with_session()`, as `rt4k` now does; `writes.read_file()` reads the file to
  send. The commands are as they were.

## [0.7.0] - 2026-12-24

### Added

- `party-line.sh`, one file that installs or updates Party Line from the MiSTer's Scripts menu. It holds the whole package
  and downloads nothing. Each version tag now makes a GitHub Release with this file and its
  SHA-256. On the MiSTer's screen it leaves its messages up for 15 seconds.
- `rt4k --version` says which Party Line is installed.
- Firmware 1.99.34: `set`, `osd2`, `sget`, `vmeas`, `mode` and `dv1` work on it, each measured on a unit.
- The installer warns when a second USB serial device uses the RT4K's chip, as the two cannot be told apart.
- A [user guide](https://github.com/JudoChinX/party-line/blob/main/docs/user-guide.md), with a troubleshooting table.

### Changed

- `rt4k fwup go --apply` has flashed a unit, once, from 1.99.26 to 1.99.34. What the unit prints is in the documents.
- `rt4k fwup go --apply` needs the version to flash, `rt4k fwup go 1.99.27 --apply`, and refuses if another one is staged
  by then. `writes.run_fwup_go()` and `writes.fwup_go()` take it as `version`, and refuse to flash without it.
- Running the installer again keeps the watcher if it was on. Before, a run without `--with-watcher` took it off; now
  `--no-watcher` does.
- `--uninstall` removes only the files the installer put in `/media/fat/party-line/`. Before, it deleted the whole
  folder but `replaced/`, so a copy of the repository kept there was lost.
- The installer refuses to install when `/media/fat/party-line/` is itself a copy of the repository, and says how to
  rename it. Before, it failed part way.
- The README is a short introduction. It shows how to wire the USB-C power/data splitter between the supply, the RT4K and
  a SuperStation One or other MiSTer.

### Fixed

- The composite Encoding setting has the four values of the RT4K's menu, `Off`, `Y/C Separate`, `Simple` and `Full`. Before,
  it had `On`, which since firmware 1.99.24 is not the composite simulation but `Y/C Separate`: use `Full` for that.
- A lock left by a killed `rt4k` no longer keeps the port `busy` when another process has since been given its process id.
- The installer starts the watcher in a session of its own. Before, one started from the Scripts menu was killed when the
  menu's console closed, and none ran until the next boot.
- `--rows` with a number of more than nine digits is `invalid_argument`. Before, one of thousands of digits ended in a
  Python error.

## [0.6.0] - 2026-12-24

### Added

- `rt4k put FILE PATH [--replace] [--apply]` puts a file of at most 64 MiB on the unit's card. Without `--apply` it only
  says what would be done; a file that is there needs `--replace`, and a copy of it is kept under
  `/media/fat/party-line/replaced/` first. `writes.put()` and `writes.run_put()` do the same from Python. The upload was
  measured on firmware 1.99.26 with a separate probe.
- `rt4k mv FROM TO [--replace]`, `rt4k rm PATH` and `rt4k mkdir PATH` move or rename, remove and make names on the
  unit's card, each only with `--apply`. A file that `mv` would move over needs `--replace`; it, and a file that `rm`
  removes, is copied under `/media/fat/party-line/replaced/` first. `writes.mv()`, `rm()`, `mkdir()` and `run_mv()`,
  `run_rm()`, `run_mkdir()` do the same from Python. What the unit answers was measured on firmware 1.99.26 with a
  separate probe.
- `rt4k save NAME [--replace] [--apply]` saves all the unit's live settings as the profile `/profile/NAME`, meant for
  keeping a change made with `set`. It writes only with `--apply`; a profile that is there needs `--replace`, and a copy
  of it is kept under `/media/fat/party-line/replaced/` first. `writes.save()` and `writes.run_save()` do the same from
  Python. What the unit answers was measured on firmware 1.99.26 with a separate probe.
- `rt4k fwup check` says which firmware is staged on the unit's card and which the unit runs. It changes nothing.
  `writes.fwup_check()` and `writes.run_fwup_check()` do the same from Python. What the unit answers was measured on
  firmware 1.99.26 with a separate probe.
- `rt4k fwup go` flashes the firmware staged on the unit's card, only with `--apply`, and waits up to five minutes for
  the unit to come back on it. A staged version older than 1.99.0 is not flashed. `writes.fwup_go()` and
  `writes.run_fwup_go()` do the same from Python, and `session.UnreadableVersionError` tells a firmware version that
  cannot be read from one that is too old. `--apply` has not been run on a unit, and what the unit prints for it is not
  recorded.
- `stat` and `get` take a path with spaces inside its names, which firmware 1.99.26 takes whole. A command line over 255
  characters, which the unit would drop without a word, is `invalid_argument`.
- `rt4k counters` reads the unit's own counters from its `status` line: lost bytes, uptime, loop times and the loaded
  profile, every value as text. Reading restarts the `loop_*` figures. It is not `rt4k status`. It was recorded on
  firmware 1.99.26 with a separate probe.
- For a program that imports the package: `Session.transfer()`, a `with` block at the transfer speed that may be nested,
  and `Session.upload()`, which sends a file to the card and keeps no copy of what it replaces.

### Changed

- `sh install.sh --uninstall` keeps `/media/fat/party-line/replaced/`, the folder for copies of files replaced or
  removed on the unit's card, when it holds anything, removes the rest and says so.
- The oldest firmware the package talks to is now 1.99.0. Firmware 1.75.0 to 1.98.x, which 0.5.0 and earlier accepted,
  is no longer talked to: a unit that answers `ver` with it is `unsupported`, and nothing more is sent.

## [0.5.0] - 2026-12-23

### Added

- `rt4k osd2` reads the unit's second text plane as text, with the unit's `on` and `osk` values, on firmware 1.99.26
  only. `on` was 0 in every state tried, and the plane held `Profile Loaded` and `MENU` with the menu closed and with it
  open, so its rows do not show that anything is on the screen.
- `rt4k set get --all` reads every named setting in one call, in the order of `set list`, and
  `settings.read_all()` does the same from Python. The result is that of `set get`, and a failure holds no settings. It
  took 15.6 s on a MiSTer with the unit on firmware 1.99.26, with the port held throughout, so the optional
  watcher cannot load a profile meanwhile: a core in its map that is started during the read keeps the old profile
  until the next core change. It is not a snapshot, and a profile the unit loads itself (DV1) during the read can leave
  values of two profiles in one result.
- `rt4k osd` gives the row the menu's cursor is on as `cursor`, a number or `null`, and `rt4k osd --cursor` marks that
  row in the text output. It is the first row whose first colour byte is `0x40`, a byte read on firmware 1.75.0 and
  1.99.26.
- `rt4k shot ... -o FILE --sdr` also saves a copy of an HDR capture for ordinary screens, in a second file named after
  `FILE` (`picture-sdr.png`), and `shot.take()` takes `sdr=True`. The copy is for looking at, not for measuring. The
  result's `data` gains `sdr`, the copy's name or `null`, with or without the flag. A capture that is not HDR gets no
  copy. On a MiSTer with the unit on firmware 1.99.26, `shot output` with `--sdr --rm` took 12 min 6 s for a whole 4K
  HDR capture and used at most 85,520 kB of memory, the copy being there 11.6 s after the port was given back; with
  `--step 4` it took 5 min 13 s. A capture of the input, and one that is not HDR, were tried only on pictures the tests
  make.

## [0.4.0] - 2026-12-17

### Added

- `rt4k dv1` reads the unit's Auto Load DV1 setting, `On` or `Off`, from the live settings block: a 32-bit word at
  offset `0x1eac`, 1 for On and 0 for Off, which the unit's menu agreed with on firmware 1.99.26, and which loading a
  profile did not reset. It only reads; there is no way to change the setting through it. It is offered only on firmware
  1.99.26, where it was measured, and on a settings layout the package knows; any other firmware is `unsupported` and
  nothing but the probe is sent. A word that is neither 0 nor 1 is a `protocol` failure.
- `rt4k mode` reads the input mode the unit measures: its number, a byte of the `vmeas` block, so that it works with
  the menu closed, and, for the four numbers measured on firmware 1.99.26 (113, 120, 121 and 124), the mode's name and
  its Input Crop trim slot (3, 10, 11 and 14). Any other number has no name and no slot. It also gives, as a separate
  field, the mode text the unit shows when a menu page or the first page of the status overlay is on screen, and
  `null` when neither is. If the two differ both are given. It never opens the menu and sends no key. A screen that
  cannot be read, or cannot be laid out in rows, fails the command. It is offered only on firmware 1.99.26; any other
  firmware is `unsupported` and nothing is sent after the probe.
  [docs/api.md](docs/api.md#reading-the-trims-of-the-mode-on-screen) says how a script reads the trims of the mode it
  names.
- `rt4k vmeas [--source N]` reads the unit's own measurement of one of its inputs: the header line, the 224-byte block
  (its SHA-256 and the bytes in base64 in the JSON) and, decoded from it, the line and frame timing: the counts, the
  pixel clock in kHz, and the line and frame rates. It is offered only on firmware 1.99.26, where it was measured; any
  other firmware is `unsupported` and nothing is sent after the probe. The block is read at 1,000,000 baud, because
  the unit's seven-row reply lost bytes at 2,000,000. The pixel clock gave believable rates on three input modes and
  not on the `MiSTer Gen.` mode. A block of another size, or of another layout version, is given whole and not decoded.
- `rt4k sget` copies the unit's live settings block, 22,876 bytes, to stdout, checked against the unit's SHA-256 and
  the size its ready line gives. It is offered only on firmware 1.99.26, where it was measured; any other firmware is
  `unsupported` and nothing is sent after the probe. The unit closes it with `get done`, which the package now takes.
- Seventeen more numbers can be set, 19 in all: Vertical and Horizontal Bow, the two convergences, Breathing,
  Bezel Brightness, Bezel Reflection, Glass Glow, Variable MPRT Gain and the Bezel Details numbers Thickness, Inner
  Border, Tube Corner, Mitre Light, Refl. Inset, the two Edge Reflects and Corner Dimming. The ranges are those of the
  unit's own menu, stepped to both ends of each row on firmware 1.99.26 only; firmware 1.99.21 uses them because its
  settings layout line is the same, which is an inference. Mitre Light and Refl. Inset take up to 250 and +188, the last
  notches on their steps; the menu's next press shows 254 and +190. A Bezel Details number cannot be set back to the
  bezel style's default. The Input Crop trims stay read-only: the menu did not stop Left Trim or Right Trim (2,500
  presses to the right reached +2500; 2,500 back came to 0), and Top and Bottom Trim were not walked.

### Changed

- **The two Input Crop trim settings are replaced by sixteen.** `output.input_crop.left_trim` and
  `output.input_crop.right_trim` read the stored word of one input mode, `MiSTer 240p`, whatever mode was on screen.
  Both names are gone, and `rt4k set get left_trim` now fails: a trim is stored once for each input mode, and the
  catalog has a read-only row for each edge of each of the four modes measured on firmware 1.99.26,
  `output.input_crop.<mode>.<edge>_trim`, where the mode is `hdmi_1080p`, `mister_240p`, `mister_480i` or `mister_gen`
  and the edge `top_trim`, `bottom_trim`, `left_trim` or `right_trim`. The `mister_240p` rows are at the offsets the
  old names had. The short name `left_trim` fits four rows and is refused as ambiguous, and so are the other three
  edges. The rows are read-only, as the trims were: no trim has a known range (the menu did not stop Left Trim or
  Right Trim in 2,500 presses, and Top and Bottom Trim were not walked). There is no name for the mode
  on screen; `rt4k mode` says which mode it is, and that mode's rows are the ones to read. Each offset was seen to move
  by one notch of its trim on the unit's own menu; the starting points of the trim arrays, and so the slot numbers,
  are inferred from their spacing, and the slots of other input modes are not known. Firmware 1.99.21 reads the rows
  too, because its settings layout line is the same, which is an inference, not a measurement. `set list` lists
  59 settings, 35 of them numbers.
- The JSON `schema` stays `1`: setting names are catalog data, which can change without a new number, as
  [docs/api.md](docs/api.md#schema-version) now says.
- The protocol page says what the unit does with an abort frame, as measured on firmware 1.99.26: during a transfer it
  prints `get aborted` and does not echo the frame; with no transfer running it says nothing, and the next command is
  lost to a `Bad Command: ` line made of the frame's bytes up to the first NUL. The fake the tests use does the same.
  The package itself is unchanged; it is believed to abort only a transfer that is still open, which one case, a
  damaged response frame, has not been shown to be.

### Fixed

- Refl. Inset was read 64 pixels too high: the unit's menu shows a stored 1 as -64 px and a stored 255 as +190 px, so it
  is the stored number less 65, not less 1 (seen on firmware 1.99.26). A stored 0, the bezel style's own default, is
  now read as -65.

## [0.3.0] - 2026-12-09

A rewrite as a Python package, `party_line`, run on the MiSTer as `rt4k`. It sends
the unit a short fixed list of commands, checks every reply, and keeps one process on the serial port at a time.

### Added

- The `rt4k` command, with the subcommands `ver`, `profile`, `input`, `output`, `status`, `struct`, `osd`, `ls`, `stat`,
  `get`, `set`, `shot`, `load`, `remote`, `wake` and `watch`.
- One result for every command, as one line of JSON with `--json` and as a Python object, with error codes and exit
  statuses ([docs/api.md](docs/api.md)).
- `set`: list, read and write the unit's settings by name, 45 of them. A choice can be set; a number only where its
  menu range is known, which is two today. A write is read back, and it is refused unless the unit's firmware and
  settings layout are ones that have been measured (firmware 1.99.21 and 1.99.26). A change is expected to be live only, as observed on
  firmware 1.99.8; on 1.99.26 loading the profile again put a changed Tube Shape back to Flat. The write was seen on firmware 1.99.26: `poke`,
  `apply full`, the read-back and the unit's own menu.
- `shot`: have the unit take a screenshot of its input or output (firmware 1.99.9 or later), fetch it, a band of its
  rows or a scaled-down copy, and with `--rm` remove it from the card afterwards. Seen end to end on firmware 1.99.26.
- `wake` reaches a unit that is asleep. A sleeping unit answers nothing to `ver`, which every command first asks, so
  when `ver` is answered at no speed `wake` alone sends a bare line ending and `pwr on` at 2,000,000 baud and waits 2 s
  for the reply (`Power On Requested`; `data.woken` is true). The unit then loads its own start-up profile, so load the
  profile you want afterwards. Seen on an RT4K Pro on firmware 1.99.26.
- `get` of a file in acknowledged windows of 262,144 bytes, each checked against the unit's SHA-256 and tried up to
  4 times, up to 64 MiB; a window of fewer than 2,048 bytes that is not the last is a failed attempt, so a unit cannot hold a read open by sending a byte at a time. `-o` replaces only a regular file or a new name, never a device, FIFO or symlink.
- `watch`: load the profile a map names for the running core, now and each time the core changes. It reads
  `/tmp/CORENAME` twice a second and does not need `inotifywait`. The map is `dv1-map.ini`, an INI file; its log is
  `/tmp/party-line/watch.log`.
- An installer that runs on the MiSTer: `sh install.sh`, `--with-watcher` and `--uninstall`. It backs up
  `user-startup.sh` once, replaces its own blocks and the earlier version's, and on uninstall gives back every byte of a `user-startup.sh` that existed before. It is
  tested under `sh`, `dash` and BusyBox `sh`.
- [docs/technical-audit.md](docs/technical-audit.md): everything the package can send and write, and its five
  guarantees with the test that enforces each. [docs/protocol.md](docs/protocol.md), [docs/api.md](docs/api.md),
  [docs/style-guide.md](docs/style-guide.md), [SECURITY.md](SECURITY.md) and [CONTRIBUTING.md](CONTRIBUTING.md).
- At connect, the package finds the unit's speed (2,000,000, 1,000,000 or 500,000 baud) and brings it to 2,000,000, so a
  run that died mid-transfer does not strand the next.
- Tests on Python 3.9 and 3.13 against a fake RT4K on a pty, with replies recorded from an RT4K Pro on firmware 1.99.21,
  a virtual clock and injected faults; every line of the package is covered.

### Changed

- The package is the standard library only, runs on Python 3.9, and is limited by a test to a list of imports with no
  network, no subprocess and no dynamic code.
- The port lock, still `/tmp/rt4k-serial.lock`, is built whole and renamed into place, and a stale one is replaced; the
  command line waits 90 s for it and the watcher does not wait.
- Everything the package installs is in `/media/fat/party-line/`.
- The `rt4k` wrapper runs a small launcher, `rt4k.py`, installed beside it, which imports the installed package
  whatever folder `rt4k` is run from; nothing in the current directory can shadow it.

### Fixed

- A transfer ends with the unit's `get done` or `osd done` line, which the package did not read. The unit answers no
  command written before it, so `osd` and `get -o` warned that the unit would not return to 2,000,000 baud and `shot`
  could be refused as `get done`. The line is now read after every acknowledged window, a bad digest included, before
  the next command is written; a unit that never sends it costs one wait of 1 s for the connection. A leftover one is
  also skipped where the reply to the next command is read. Seen on an RT4K Pro on firmware 1.99.21 and 1.99.26.

- Bezel Brightness was shown five times too coarse: the unit's menu steps it 40 % to 45 % when the stored byte goes 0 to
  5, so it is 40 plus the stored value, in steps of 5 (seen on firmware 1.99.26). `set list` now gives the step the menu
  moves in for it, for Horizontal Bow (5) and for the two convergences (0.01).

### Removed

- The standalone scripts of the earlier version: the serial client (`rt4k-serial.py`), the deploy tool that pushed
  profiles to the card (`rt4k-serial-deploy.py`), the shell watcher (`rt4k-dv1-watch.sh`) and its tab-separated map
  (`rt4k-dv1-map.conf`). `rt4k` replaces the client; nothing replaces the deploy tool, since the package never writes
  a profile to the card; `rt4k watch` with `dv1-map.ini` replaces the watcher and its map. An install made by the earlier
  version is cleaned up by the new installer: its `user-startup.sh` blocks are replaced and its running watcher is
  stopped. Its folder on the card is left alone, for you to delete.

### Tested on

One RT4K Pro with a DE10-Nano MiSTer running Python 3.9.6. Everything tested now was run on firmware 1.99.26: `wake` on a
sleeping unit (`Power On Requested`; the unit then loads its start-up profile), `poke ok 1 @ 9652`, `apply full ok`, `peek 025B4 01`,
the `set` write against the unit's own menu, `snap 1` and `snap 2`, `shot --rm` end to end, `remote menu`, `down` and `pwr`, and
the watcher's process line (`ps w` on BusyBox 1.33.1) and memory (11,148 kB). The 1.99.21 recordings were made on 2026-12-04, before the
unit was updated. Reads are expected to work from firmware 1.75.0 but have not been run there. The RT4K CE is untested.

## [0.2.0] - 2026-09-29

The start of the package, built command by command: the project's lint, type and test settings, CI on Python 3.9 and
3.13, hash-locked development tools and a pre-push hook; encoding and decoding of RTL1 frames; and the allowlisted
commands `ver`, `profile`, `input`, `output`, `stat`, `ls`, `get`, `osd`, `remote`, `load` and `wake`, with the first
words they send pinned by a test.

## [0.1.0] - 2026-09-24

The first import: a serial client script with RTL1 framing, 1 Mbaud transfers and a sysfs lookup of the unit's port; a
shell watcher that loads a profile for cores DV1 cannot see; the udev rule and startup blocks that keep Zaparoo's
reader scan off the unit's port; a profile deploy script; and an installer.
