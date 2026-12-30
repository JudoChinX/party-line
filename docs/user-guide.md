# User guide

How to install Party Line and use each part of it. The [README](../README.md) has the short version and the wiring. The
examples write `rt4k` for `sh /media/fat/party-line/rt4k`.

## Contents

- [Install](#install)
- [Commands](#commands)
- [Settings](#settings)
- [Screenshots](#screenshots)
- [Changing the card](#changing-the-card)
- [Flashing](#flashing)
- [The watcher](#the-watcher)
- [Troubleshooting](#troubleshooting)

## Install

`party-line.sh`, from the [latest release](https://github.com/JudoChinX/party-line/releases/latest), goes in the
`Scripts` folder of the MiSTer's SD card and is run from the MiSTer's **Scripts** menu. Its
messages stay on the screen for 15 seconds. Over SSH it takes options:

```sh
sh /media/fat/Scripts/party-line.sh                  # install or update; a watcher stays as it was
sh /media/fat/Scripts/party-line.sh --with-watcher   # also start the watcher at every boot
sh /media/fat/Scripts/party-line.sh --no-watcher     # install or update, and take the watcher off
sh /media/fat/Scripts/party-line.sh --uninstall      # remove it, keeping any file it did not install
```

To check the download first, compare what `sha256sum party-line.sh` prints (`Get-FileHash party-line.sh` in Windows
PowerShell) with `party-line.sh.sha256` from the same release.

From a clone, run `sh install.sh` on the MiSTer as root, with the same options. Don't keep the clone at
`/media/fat/party-line`: that is where the package goes, so the installer refuses to run over it.

**What it changes.** The package goes in `/media/fat/party-line/`. Marked blocks go in
`/media/fat/linux/user-startup.sh`: one that renames the RT4K's port so that Zaparoo leaves it alone and, with the watcher, one
that starts it. That file is backed up once, to `user-startup.sh.party-line-bak`. Your `dv1-map.ini` is kept when you
update.

**What uninstalling leaves.** It takes the blocks out again and gives back every byte of your own `user-startup.sh`. It
removes what it installed in `/media/fat/party-line/`, your `dv1-map.ini` included, and keeps anything else that is there,
such as `replaced/`, which may hold the only copies of files that were on the RT4K's card. Reboot afterwards to give the port its old name back.

Installing, updating and uninstalling have been run on one MiSTer, with Zaparoo and with it turned off. The full list of what is written
is in [the audit](technical-audit.md#everything-it-writes-on-the-mister).

## Commands

`rt4k --help` and `rt4k COMMAND --help` describe each one, `rt4k --version` says which Party Line is installed, and
`rt4k --json COMMAND` prints the result as one line of JSON ([api.md](api.md)).

| Command | Usage | What it does |
|---|---|---|
| `ver` | `rt4k ver` | Firmware version and build tag. |
| `profile` | `rt4k profile` | The profile currently loaded. |
| `input` | `rt4k input` | The selected input. |
| `output` | `rt4k output` | The selected output. |
| `status` | `rt4k status` | The unit, the loaded profile, the input and the output, in one call. |
| `counters` | `rt4k counters` | The unit's own counters: lost bytes, uptime, loop times. Reading restarts the `loop_*` figures. |
| `struct` | `rt4k struct` | The layout of the unit's settings block, and whether the package knows it. |
| `osd` | `rt4k osd [--cursor]` | The on-screen menu, as text; `--cursor` marks the row the menu's cursor is on with `> `. |
| `osd2` | `rt4k osd2` | The unit's second text plane (1.99.26, 1.99.34 and 1.99.37 only). What it means is not known: its rows do not show that anything is on the screen. |
| `ls` | `rt4k ls DIR` | List a folder on the card, up to 1,023 entries. |
| `stat` | `rt4k stat PATH` | Size and time of a file on the card. |
| `get` | `rt4k get PATH [-o FILE] [--rows A:B] [--step N]` | Copy a file from the card to stdout, or to `FILE`. |
| `sget` | `rt4k sget [-o FILE]` | Copy the unit's live settings block to stdout, or to `FILE` (1.99.26, 1.99.34 and 1.99.37 only). |
| `vmeas` | `rt4k vmeas [--source N]` | The unit's own measurement of one of its inputs, 0 to 3 (default 0), with its timing decoded (1.99.26, 1.99.34 and 1.99.37 only). |
| `mode` | `rt4k mode` | The input mode the unit measures, and the mode text on the screen, if there is any (1.99.26, 1.99.34 and 1.99.37 only). |
| `dv1` | `rt4k dv1` | Whether the unit's Auto Load DV1 is `On` or `Off` (1.99.26, 1.99.34 and 1.99.37 only). It cannot change it. |
| `set` | `rt4k set list`, `set get NAME...`, `set get --all`, `set NAME VALUE...` | List, read and write named settings. |
| `shot` | `rt4k shot input\|output [-o FILE] [--rows A:B] [--step N] [--rm] [--sdr]` | Capture the input or output picture; see [Screenshots](#screenshots). |
| `put` | `rt4k put FILE PATH [--replace] [--apply]` | Put a file on the unit's card; see [Changing the card](#changing-the-card). |
| `mv` | `rt4k mv FROM TO [--replace] [--apply]` | Move or rename a file or folder on the card. |
| `rm` | `rt4k rm PATH [--apply]` | Remove a file or an empty folder from the card. |
| `mkdir` | `rt4k mkdir PATH [--apply]` | Make a folder on the card; its parent must be there. |
| `save` | `rt4k save NAME [--replace] [--apply]` | Save all the live settings as the profile `/profile/NAME`; see [Settings](#settings). |
| `fwup` | `rt4k fwup check`, `rt4k fwup go [VERSION] [--apply]` | `check` says which firmware is staged on the card. `go` flashes it; see [Flashing](#flashing). |
| `load` | `rt4k load PROFILE` | Load a profile, relative to `/profile` (`DV1/MENU.rt4`). |
| `remote` | `rt4k remote KEY` | Press one remote button (`pwr` = sleep). |
| `wake` | `rt4k wake` | Wake the unit from sleep. It then loads its start-up profile, not the one it had before. |
| `watch` | `rt4k watch [--once]` | The optional watcher; see [The watcher](#the-watcher). |

"1.99.26, 1.99.34 and 1.99.37 only" is the RT4K firmware the command was measured on; on any other it says `unsupported`. A command that fails
prints `rt4k: <code>: <message>` and exits non-zero ([the codes](api.md#error-codes-and-exit-statuses)).

## Settings

`rt4k set list` prints every setting Party Line knows, where it is in the menu and what it takes.

```sh
rt4k set get bezel.zoom                       # a name, or the end of one if only one setting fits
rt4k set advanced.crt_effects.bezel.zoom -5   # a number, in the menu's units
rt4k set bezel.style pvm                      # a choice, by its label, in any case
rt4k set get --all                            # every setting; about 16 s, with the port held
```

Settings work on firmware 1.99.21, 1.99.26, 1.99.34 and 1.99.37 only. On any other firmware `set` says `unsupported` and reads and writes
nothing. Every value is checked before it is sent and read back afterwards. The sixteen Input Crop trims can be read but
not changed ([which rows belong to which input mode](api.md#reading-the-trims-of-the-mode-on-screen)).

**A change is lost when a profile is loaded.** To keep it, save it as a profile:

```sh
rt4k set advanced.crt_effects.bezel.zoom -5
rt4k profile                                  # which profile is loaded
rt4k save DV1/SNES.rt4 --replace --apply      # save the live settings as that profile
```

`save` stores **all** the live settings as they are at that moment, including anything changed from the RT4K's own menu.
If a core switch has loaded another profile meanwhile, it is that profile's settings that are saved.

## Screenshots

```sh
rt4k shot output -o picture.png --step 4         # scaled down by 4
rt4k shot output -o picture.png --rows 0:100     # only the first 100 rows
rt4k shot output -o picture.png --sdr --rm       # whole, with a copy for ordinary screens, then tidy the card
```

This needs firmware 1.99.9 or later. The RT4K saves an uncompressed PNG on its card, and `-o` fetches it.

**A whole 4K capture takes about ten minutes to fetch**, and a 1920x1080 one about three. `--step` and `--rows` fetch
less, so they are faster. The same options work with `rt4k get` on a capture that is already on the card.

- `--rm` deletes the capture from the card once your picture is saved. Without it the capture stays there.
- `--sdr` also saves `picture-sdr.png`. An HDR capture looks wrong on an ordinary screen, and this copy is for looking
  at, not for measuring. A capture that is not HDR gets no copy.
- A transfer that fails leaves an older `picture.png` as it was.

## Changing the card

`put`, `mv`, `rm`, `mkdir` and `save` change the RT4K's SD card. Without `--apply` they only say what they would do.

```sh
rt4k put menu.rt4 /profile/DV1/MENU.rt4                     # what would happen
rt4k put menu.rt4 /profile/DV1/MENU.rt4 --replace --apply   # do it, keeping the old file
rt4k mkdir /profile/mine --apply
rt4k mv /profile/DV1/OLD.rt4 /profile/mine/OLD.rt4 --apply
rt4k rm /profile/mine/OLD.rt4 --apply
```

- **Nothing is overwritten without `--replace`**, and a folder never is.
- **The old file is kept.** A file that is replaced or removed is first copied to
  `/media/fat/party-line/replaced/<time>/`. If the copy fails, the card is not changed. Nothing empties that folder, so
  delete what you no longer want from it yourself.
- **A write is never retried.** If the RT4K's answer is lost, `rt4k` says it doesn't know whether the write was done, and
  names the command that will tell you ([the full table](api.md#commands-that-change-the-card)). After Ctrl-C or a closed
  session it can't say so: check with `rt4k stat PATH`, or for a replaced file compare the `sha256` that
  `rt4k --json get PATH` gives.
- **It takes time.** Putting a 5 MB file takes about a minute, or three when it replaces one of that size. Other commands
  wait for the port meanwhile, and the watcher skips a core change.
- **Limits.** Files are 64 MiB at most. Paths start with `/`, are plain ASCII, and may have spaces inside names. A folder
  must be empty to be removed, and its parent must exist to be made. A rename that changes only upper and lower case is
  refused.

A file put or moved to `/rt4kup.bin` is a firmware updater: the RT4K installs it when its menu is told to check the card,
or when it is plugged in with its blue reset button held. `rt4k rm /rt4kup.bin --apply` takes it off again.

## Flashing

`rt4k fwup go --apply` has flashed one RT4K Pro twice, to 1.99.34, which took about 45 seconds, and to 1.99.37. A flash that
fails was never seen, so be where you can reach the RT4K's power and reset button.

```sh
rt4k fwup check                # which version is staged on the card, and which the RT4K runs
rt4k fwup go 1.99.27 --apply   # flash that version; do not cut the RT4K's power
```

Name the version that `fwup check` says is staged. If the card holds another one by then, nothing is flashed.

It flashes `/rt4kup.bin` and waits up to five minutes for the RT4K to come back on that version. Ctrl-C or a closed
session ends the waiting, not the flash, so **leave the power on**. If the RT4K doesn't answer, it may still be working. A
blinking red LED means that the install failed: unplug the power, hold the blue reset button and plug it in again.

A staged version older than 1.99.0 is refused, as Party Line could not talk to the RT4K afterwards. The
[API document](api.md#the-staged-firmware) describes each step.

## The watcher

The RT4K's DV1 feature picks a profile from the core name the MiSTer tags its video with. Some video carries no tag. The
usual case is the menu core with `[menu] direct_video=0`: the RT4K then keeps the last game's profile. The watcher loads
the profile you choose for those cores.

1. Turn it on: `sh /media/fat/Scripts/party-line.sh --with-watcher`.
2. Edit `/media/fat/party-line/dv1-map.ini`. Under `[cores]`, write one `CORENAME = profile path` per line, with the path
   relative to `/profile` on the RT4K's card, such as `MENU = DV1/MENU.rt4`.
3. Reboot, as the map is read when the watcher starts.

**List only cores that DV1 misses.** For any other core the watcher would race DV1 and could undo its choice.

```sh
rt4k watch --once                 # act on the current core, then exit
cat /tmp/party-line/watch.log     # what the watcher did
```

The RT4K can go back to the last game's profile just after the watcher has loaded one. So the watcher looks again about 4
and 12 seconds after a core change, and loads its profile once more if the RT4K has another. The log then says
`the unit has` that other profile. A profile you load by hand in those seconds is replaced as well. The two looks are also
the only other tries when another command is using the port as a core starts and the log says `busy`.

## Troubleshooting

| What you see | What to do |
|---|---|
| `not_found: the RT4K is not plugged in` | The MiSTer sees no RT4K. Check that the cable carries data, that it is on the splitter's data side, and that the RT4K has power. |
| `no_reply` | The RT4K is off, asleep or busy. Try `rt4k wake`. |
| `busy` | Another tool has the port. Wait for it, or see which process the message names. |
| `unsupported` | The command was not measured on the RT4K's firmware. `rt4k ver` shows the version. |
| A warning that the udev rule is not active | Run the installer again, or reboot. Without the rule, Zaparoo can disturb the port ([why](zaparoo.md)). |
| The installer warns of two USB serial devices | Another device uses the same FT232R chip as the RT4K, and Party Line can't tell them apart. Unplug it and reboot. |
| The menu keeps the last game's profile | Set up [the watcher](#the-watcher). |

Still stuck? [Open an issue](https://github.com/JudoChinX/party-line/issues/new/choose) with the output of
`rt4k --json ver` and what you ran.
