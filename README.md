# Party Line

[![CI](https://github.com/JudoChinX/party-line/actions/workflows/ci.yml/badge.svg)](https://github.com/JudoChinX/party-line/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Control a **RetroTINK 4K** from the **MiSTer** it is scaling, over the RT4K's USB serial port. The MiSTer is the host, so
you don't need a microcontroller, a Raspberry Pi or any other computer.

> Not affiliated with RetroTINK LLC. The RT4K's serial interface is undocumented upstream, and Party Line has been run on
> one RT4K Pro. See [Tested on](#tested-on) before you rely on it.

## What it does

- **Loads the right profile.** An optional watcher loads an RT4K profile when a MiSTer core starts, for the cores that
  the RT4K's own DV1 switching misses, such as the menu.
- **Controls the unit**: load a profile, press a remote button, wake it, read and change named settings.
- **Shows you what it is doing**: firmware, profile, input, output and the on-screen menu, as text or as JSON.
- **Takes screenshots** of its input or output, and fetches them.
- **Manages its SD card**: copy, move, remove, save the live settings as a profile. Nothing on the card changes without
  `--apply`, and a file is copied to the MiSTer before it is replaced or removed.
- **Fixes the "flaky serial" trap** caused by Zaparoo's reader scan ([why](docs/zaparoo.md)).

It uses only the Python that is already on the MiSTer, opens no network connection and sends a short, fixed list of
commands. The [technical audit](docs/technical-audit.md) lists every one of them.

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

Party Line's commands are run over SSH or from the MiSTer's console. Check the link:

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
rt4k load DV1/SNES.rt4                     # load a profile
rt4k osd                                   # the on-screen menu, as text
rt4k set bezel.style pvm                   # change a setting until the next profile load
rt4k shot output -o picture.png --step 4   # a scaled-down screenshot
rt4k --json status                         # one line of JSON, for scripts
```

## Tested on

| | |
|---|---|
| RT4K | One RT4K Pro, on firmware **1.99.34** and 1.99.26; earlier, some of it on 1.99.21. The RT4K CE is **untested**. |
| Other firmware | 1.99.0 is the oldest it talks to. Reads should work on others but have not been run. |
| Settings | `set` works on 1.99.21, 1.99.26 and 1.99.34 only. New firmware turns it off until someone has measured it. |
| Flashing | `rt4k fwup go --apply` has flashed one unit **once**, from 1.99.26 to 1.99.34. A failed flash was never seen. |
| MiSTer | Python 3.9.6. |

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

## License

MIT. See [LICENSE](LICENSE).
