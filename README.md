# Party Line

[![CI](https://github.com/JudoChinX/party-line/actions/workflows/ci.yml/badge.svg)](https://github.com/JudoChinX/party-line/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/JudoChinX/party-line)](https://github.com/JudoChinX/party-line/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9+-blue.svg)](https://www.python.org/downloads/)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![pylint](https://img.shields.io/badge/linting-pylint-yellowgreen)](https://github.com/pylint-dev/pylint)
[![mypy](https://img.shields.io/badge/type%20checked-mypy-blue)](https://mypy-lang.org)
[![yamllint](https://img.shields.io/badge/yamllint-enabled-blue)](https://github.com/adrienverge/yamllint)
[![ShellCheck](https://img.shields.io/badge/shellcheck-enabled-blue)](https://www.shellcheck.net)
[![security: bandit](https://img.shields.io/badge/security-bandit-yellow.svg)](https://github.com/PyCQA/bandit)
[![pytest](https://img.shields.io/badge/tested%20with-pytest-0a9edc)](https://pytest.org)
[![Sponsor](https://img.shields.io/badge/Sponsor-JudoChinX-ea4aaa?logo=github-sponsors)](https://github.com/sponsors/JudoChinX)

**Control your RetroTINK 4K from the MiSTer that is already plugged into it.**

The RT4K takes commands over its USB port, and the MiSTer is a small Linux computer that can send them. With Party Line
you can load profiles, change settings, take screenshots and manage the RT4K's SD card from an SSH session or a script,
with no Raspberry Pi, microcontroller or PC in between.

> Not affiliated with RetroTINK LLC. The RT4K's serial interface is undocumented upstream, and Party Line has been run on
> one RT4K Pro. See [Tested on](#tested-on) before you rely on it.

## Why use it?

- **Leave the SD card where it is.** Copy a profile to the MiSTer over your network, then put it on the RT4K's card with
  one command. You can list, fetch, move and remove files the same way.
- **Tune the picture by name.** `rt4k set bezel.style pvm` replaces a walk through the menus. More than 40 settings can
  be changed, most of them CRT effects, and `rt4k save` stores the live settings as a profile.
- **Get the right profile in the menu too.** The RT4K's own DV1 switching picks a profile from the core name in the
  MiSTer's video. Where that name is missing, as it can be in the MiSTer's menu, the last game's profile stays on. An
  optional watcher loads the one you choose.
- **See what the RT4K sees.** Capture its input or its output as a PNG, to compare two profiles or to show someone a
  problem.
- **Script it.** Every command but the watcher can answer in JSON, and there is a [Python API](docs/api.md).
- **Stop Zaparoo from garbling the link.** Zaparoo's search for tag readers resets the RT4K's serial port once a second,
  which looks just like a bad cable. The installer moves the port out of its way ([how](docs/zaparoo.md)).

This is `rt4k osd --cursor`, the RT4K's own menu read back as text (shortened):

```
  RetroTINK-4K Pro Main Menu

   . Input Source:      HDMI
   . HDMI. Output:      4K60

   . Browse Starter Profiles
>  . Manage Profiles
   . Save Current Profile
```

## Why trust it?

It runs as root next to a scaler you care about, so it is built to be checked:

- **It shows you first.** Putting, moving or removing files on the RT4K's card, saving a profile and flashing firmware
  only say what they would do until you add `--apply`. A file you replace or remove is copied to the MiSTer first.
- **It sends a short, fixed list of commands.** The [technical audit](docs/technical-audit.md) lists every one, and
  tests fail if the list and the code differ.
- **It doesn't guess.** Settings can be changed only on RT4K firmware where they have been measured, and each change is
  read back.
- **It keeps to itself.** It opens no network connection, collects nothing and uses only the Python already on the
  MiSTer. Nothing keeps running unless you turn the watcher on.
- **It comes off cleanly.** Uninstalling gives you back your own startup file, byte for byte.

## Is it for you?

It is if you have an RT4K and a MiSTer, and you are comfortable typing a command over SSH. There is no app or web page.
You also need a USB-C power/data splitter, described next.

Fetching a screenshot is slow: about ten minutes for a whole 4K picture, and a few minutes for a scaled-down one.

## Hardware

The RT4K takes its **power** and its serial **data** through one USB-C port, and it needs about 5 V 2 A. A USB port on a
SuperStation One or any other MiSTer can't supply that. A **USB-C power/data splitter** solves it: a separate supply
powers the RT4K, and data travels between the RT4K and the MiSTer.

```
5 V supply, 2 A or more ---power---> [ splitter ] ---power + data---> RT4K (USB-C)
                                          |
                                          +---------data only-------> SuperStation One / MiSTer (USB-A)
```

You need:

- **The splitter**, of the kind sold for powering a Raspberry Pi while using its data port.
- **A 5 V supply that gives at least 2 A**, for the splitter's power input.
- **A USB data cable** from the splitter's data side to a free USB-A port on the MiSTer. A charge-only cable won't work.

The SuperStation One keeps its own power supply: the splitter does not power it.

1. **Meter the splitter before it touches the RT4K.** With only the MiSTer side connected, there must be no 5 V on the
   RT4K side. If there is, don't use that splitter: the MiSTer and the supply would feed the same line.
2. Connect the supply, the MiSTer and the RT4K as above. Under load, the RT4K's port should still get at least 4.75 V.
3. [Install](#install) Party Line and run `sh /media/fat/party-line/rt4k ver`. If it says the RT4K is not plugged in,
   check the data cable and the splitter first.

There is no driver to install: the MiSTer kernel has the FTDI driver built in, and the RT4K appears as an FT232R
(`0403:6001`).

**Only one FT232R device at a time.** Party Line renames the port of every device with that common chip, not just the
RT4K's. With two plugged in it can pick the wrong one, and a tag reader that uses the chip is hidden from Zaparoo.

## Install

1. Download `party-line.sh` from the [latest release](https://github.com/JudoChinX/party-line/releases/latest).
2. Copy it to the `Scripts` folder of the MiSTer's SD card, over the network or with a card reader.
3. On the MiSTer, open the **Scripts** menu and run **party-line**.

That one file holds the whole package and downloads nothing. To update, replace it with a newer one and run it again.

Then check the link, over SSH or from the MiSTer's console:

```sh
sh /media/fat/party-line/rt4k status
```

To load profiles when cores change, turn the watcher on and [fill in its map](docs/user-guide.md#the-watcher). To remove
everything, uninstall:

```sh
sh /media/fat/Scripts/party-line.sh --with-watcher
sh /media/fat/Scripts/party-line.sh --uninstall
```

The installer adds a marked block to `/media/fat/linux/user-startup.sh`, after backing that file up, and puts everything
else in `/media/fat/party-line/`. The [user guide](docs/user-guide.md#install) has the details and how to install from a
clone.

## Quick examples

The examples write `rt4k` for `sh /media/fat/party-line/rt4k`.

```sh
rt4k status                                         # firmware, profile, input and output
rt4k load DV1/SNES.rt4                              # load a profile
rt4k set bezel.style pvm                            # change a setting until the next profile load
rt4k save SNES-pvm.rt4 --apply                      # keep the live settings as a new profile
rt4k put SNES.rt4 /profile/DV1/SNES.rt4 --replace   # say what this would do; add --apply to do it
rt4k shot output -o picture.png --step 4            # a scaled-down screenshot
rt4k --json status                                  # one line of JSON, for scripts
```

The [user guide](docs/user-guide.md) has every command.

## Tested on

| | |
|---|---|
| RT4K | One RT4K Pro, on firmware **1.99.37**, 1.99.34 and 1.99.26; earlier, some of it on 1.99.21. The RT4K CE is **untested**. |
| Other firmware | 1.99.0 is the oldest it talks to. Reads should work on others but have not been run. |
| Settings | `set` works on 1.99.21, 1.99.26, 1.99.34 and 1.99.37 only. New firmware turns it off until someone has measured it. |
| Flashing | `rt4k fwup go --apply` has flashed one unit **twice**, to 1.99.34 and to 1.99.37. A failed flash was never seen. |
| MiSTer | One SuperStation One, on Python 3.9.6, with Zaparoo and, for one install, with Zaparoo turned off. No other MiSTer has been tried. |

Reports from other setups are the most useful contribution right now: see [CONTRIBUTING.md](CONTRIBUTING.md).

## Documentation

- **[User guide](docs/user-guide.md)**: every command, settings, screenshots, the card, the watcher, troubleshooting.
- **[Technical audit](docs/technical-audit.md)** and **[security policy](SECURITY.md)**: what it can do to your devices.
- **[JSON and Python API](docs/api.md)** and **[serial protocol](docs/protocol.md)**, with what was measured and what
  was not.
- **[Contributing](CONTRIBUTING.md)**, **[style guide](docs/style-guide.md)** and **[changelog](CHANGELOG.md)**.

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

## Development Transparency

AI tooling (large language models) was used to help write this project's code, tests and documentation. Tests run on
every change, and the package has been run on a real RT4K and MiSTer: [Tested on](#tested-on) says which, and the
[serial protocol](docs/protocol.md#not-confirmed) lists what has not been confirmed on hardware.

## License

MIT. See [LICENSE](LICENSE).
