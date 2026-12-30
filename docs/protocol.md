# The RT4K serial protocol, as the package uses it

RetroTINK has not published a specification for the RT4K's extended serial interface. This page describes only
what the `party_line` package sends and expects, and says for each part how much is known. Replies marked
"recorded" were captured from **one RT4K Pro on firmware 1.99.21**, or where a row says so on 1.99.26, and are kept in
`tests/fixtures/`. Where a reply was not recorded there, this page says so; the list is at the end,
[Not confirmed](#not-confirmed). What was seen on firmware 1.99.26 is under
[Seen on 1.99.26](#seen-on-19926), on 1.99.34 under [Seen on 1.99.34](#seen-on-19934) and on 1.99.37, where the
unit now is, under [Seen on 1.99.37](#seen-on-19937); most of it was not kept as recordings. The exceptions are the replies to `vmeas`
and `status`, the `osd` planes of a menu page and of the status overlay and the `osd2` plane, which are in
`tests/fixtures/` too (see
[below](#seen-on-19926)). The reads added since 0.3.0 (`sget`, `vmeas`, `mode`, `dv1`, `osd2`) were measured with
another serial client, and then run through the package on the unit, which gave the same replies. `counters`, the
writes to the card and `fwup check` were measured with a separate probe, and then run through the package on the unit
(see [Seen on 1.99.26](#seen-on-19926)).

## Contents

- [Transport](#transport)
- [Speed](#speed)
- [Waking a sleeping unit](#waking-a-sleeping-unit)
- [Text commands](#text-commands)
- [RTL1 frames](#rtl1-frames)
- [Acknowledged transfers](#acknowledged-transfers)
- [Ranged reads of a file](#ranged-reads-of-a-file)
- [Moving, removing and making folders](#moving-removing-and-making-folders)
- [Saving a profile](#saving-a-profile)
- [Uploads](#uploads)
- [Firmware on the card](#firmware-on-the-card)
- [The settings block](#the-settings-block)
- [Screenshots](#screenshots)
- [Seen on 1.99.26](#seen-on-19926)
- [Seen on 1.99.34](#seen-on-19934)
- [Seen on 1.99.37](#seen-on-19937)
- [Not confirmed](#not-confirmed)

## Transport

- USB: the RT4K is an FTDI FT232R, USB id `0403:6001`. The package finds it through `/sys/class/tty` by that id
  and prefers the node `/dev/rt4k-serial` (see [zaparoo.md](zaparoo.md)) to the kernel's `/dev/ttyUSB<n>`.
- **2,000,000 baud**, 8 data bits, no parity, 1 stop bit. The package also sets hardware flow control, raw mode, and
  reads that return at once, and leaves HUPCL off so that closing the port does not drop the unit's modem lines.
- A command is text ended by `\r`. The package sends one at a time and waits for its reply before the next.
- A reply is lines ended by `\n`. Each begins with `[COM] ` or `[MCU] `; the package strips either, and any
  trailing spaces and `\r`.
- A line the unit does not know comes back as `Bad Command: <the text>` (as the earlier notes recorded it on firmware
  1.75.0 to 1.86.0, and seen again for `pwr on` on 1.99.26).
- The package holds one descriptor for the whole conversation and never toggles DTR.

## Speed

At connect the package does not assume what speed the unit is at, because a run that died during a transfer leaves
it below 2,000,000 baud. It tries 2,000,000, 1,000,000 and 500,000 in that order: at each it sets its line, waits
0.12 s, sends `\r\n`, throws away what arrives for 0.1 s, and sends `ver`. The first speed at which `ver` answers
with `FW Version:` is the unit's speed. If none does, the unit is off, asleep or disconnected (`wake` alone goes on from there; see [Waking](#waking-a-sleeping-unit)). The package then
brings the unit to 2,000,000 baud.

A change of speed is a handshake the firmware defines:

| Sent | Reply |
|---|---|
| `baud` | `baud 2000000 (ladder: 115200 500000 1000000 2000000)` (recorded; the package never sends a bare `baud`) |
| `baud <n>` | `baud switching to <n> -- send 'baud ok' within 5000 ms` (recorded) |
| `baud ok`, at the new speed | `baud confirmed <n>` (recorded) |

After the first reply the package changes its own line to `<n>`, waits 0.08 s and sends `baud ok`. A unit that is
not told `baud ok` in time goes back to its old speed by itself; if the package does not see `baud confirmed <n>`
it waits 5.3 s, sets its own line back and gives up. The package asks for 1,000,000 and 2,000,000 only; 500,000 is a speed it listens at while probing, never one it
requests.

Listings (`ls`), every binary transfer, `status` and `fwup go` run at **1,000,000 baud**, and the package returns to
2,000,000 afterwards, except after a `fwup go` that was not refused, when it closes the port instead (see
[Firmware on the card](#firmware-on-the-card)).
The reason is an overrun: an earlier measurement, with `TIOCGICOUNT` on firmware 1.75.0 to 1.86.0, found the unit's
FT232R overrunning its 256-byte receive FIFO at 2,000,000 baud on every 2,048-byte frame and not at 1,000,000. It
has not been repeated on 1.99.21. Short text commands stay at 2,000,000, `status` and `fwup go` excepted.

The reply to `status`, five lines, was seen on 1.99.26 with a separate probe to lose bytes at 2,000,000 baud: in one of
four readings `queue_drop=0 ` was missing and a NUL stood before the first line. The four at 1,000,000 were whole. The
unit's `oerr`, `ring_drop` and `queue_drop` stayed 0 through it.

The block `vmeas` returns is read at 1,000,000 baud too, in one stay for all its requests: seen with another serial
client at 2,000,000, the seven-row reply to `vmeas -s N 0 224` lost bytes in 16 of 20 reads, and at 1,000,000 none of 40
did. The one-line header was never short at either speed, so it is read at 2,000,000. The package reads a block of up to
4,096 bytes, in requests of at most 256; a block of more than 256 bytes was never seen on 1.99.26 (its 224 bytes are
one request), and that case follows the package's own rule, not a recording.

## Waking a sleeping unit

Measured on one RT4K Pro on firmware 1.99.26 (build `b1203d`). After `remote pwr` the unit answers `Serial Remote: pwr`
and sleeps; asleep, it answers nothing to `ver`, at any speed. Sent a bare line ending and then `pwr on` at 2,000,000
baud, it answers one line, `Power On Requested`, and about 8 s later `ver` answers again. Awake, `pwr on` is
answered `Bad Command: pwr on`. **Waking makes the unit load its own start-up profile, not the profile that was loaded
before it slept**, so load the profile you want afterwards.

Every command connects first, and connecting needs `ver` to be answered, so a sleeping unit would be `no_reply` to
all of them. `wake` alone does not stop there: with the port found and opened and no speed answering the probe `ver`
as an RT4K does, it sets 2,000,000 baud, sends a bare line ending and `pwr on` (and nothing else), and waits 2 s for
a reply line. `Power On Requested` or `Bad Command: pwr on` is success; no reply is the probe's own `no_reply`; any
other line is `refused`. When the probe is answered, `wake` is an
ordinary command: the firmware gate applies, and `pwr on` is sent once.

## Text commands

These are all the first words the package ever sends, 25 of them: `ver`, `prof`, `input`, `output`, `osd`, `osd2`,
`ls`, `stat`, `get`, `sget`, `remote`, `pwr`, `baud`, `struct`, `peek`, `poke`, `apply`, `snap`, `rm`, `vmeas`, `status`,
`put`, `mv`, `mkdir`, `fwup`. The replies, with their prefixes stripped:

| Sent | Reply | State |
|---|---|---|
| `ver` | `RT4KPRO, FW Version: 1.99.21`, then `Build tag: b1123h` | recorded |
| `prof get` | `prof loaded=1 dir=/profile file=DV1/MENU.rt4` | recorded |
| `input` | `input=0 HDMI ic=2 model=0` | recorded |
| `output` | `output sel=0 live=0 model=0` | recorded |
| `ls <dir>` | one `ent t=<F or D> sz=<bytes> mt=<unix time> nm=<name>` for each entry, then `ls end <n>`; at 1,000,000 baud | recorded |
| `stat <path>` | `stat t=F sz=23004 mt=1787774028 at=0x20 nm=/profile/DV1/MENU.rt4`, or `stat err=2 NOSUCH` | recorded |
| `struct` | `struct size=22876 poke_limit=22504 pad0=9696 ver=109` | recorded |
| `status` | five lines that each begin `status `, of `key=value` pairs: `fw`, `tag`, `model`, `ver_int`, `uptime_s`, `baud`; `input_source`, `input_ic`, `output_res`, `sd`, `xfer`; `loop_min_us`, `loop_avg_us`, `loop_max_us`, `loop_n`; `oerr`, `ring_drop`, `queue_drop`, `linedrop`, `u5oerr`; and `profile=<the loaded profile>`, whole with its spaces; at 1,000,000 baud | recorded on 1.99.26 |
| `put <size> <sha256> <path>` | `put ready nonce=0x<4 hex digits>`, then frames and `put done` (see [Uploads](#uploads)) | seen on 1.99.26 |
| `mv <from>\|<to>`; `mv -f <from>\|<to>` | `mv ok`, or `mv err=<number> <NAME>` (see [Moving, removing and making folders](#moving-removing-and-making-folders)) | seen on 1.99.26 |
| `rm <path>` | `rm ok`, or `rm err=<number> <NAME>` | seen on 1.99.26 |
| `mkdir <path>` | `mkdir ok`, or `mkdir err=<number> <NAME>` | seen on 1.99.26 |
| `remote <key>` | `Serial Remote: <key>` | seen on 1.99.26 for `menu`, `down` and `pwr`; the other keys not run |
| `prof load <path>` | `prof load ok` | seen on 1.99.26 |
| `prof save <path>` | `prof save ok`, or `prof save fail` (see [Saving a profile](#saving-a-profile)) | seen on 1.99.26 |
| `fwup check` | `fwup ok version=<version> token=<8 hex digits>`, or `fwup fail: no valid /rt4kup.bin` (see [Firmware on the card](#firmware-on-the-card)) | seen on 1.99.26 |
| `fwup go <token>` | `fwup: flashing /rt4kup.bin (bootloader console: FTDI only)`, then NUL bytes (see [Firmware on the card](#firmware-on-the-card)) | seen on 1.99.26 |
| `pwr on` | `Power On Requested` when the unit is asleep; `Bad Command: pwr on` when it is awake | seen on 1.99.26 (see [Waking](#waking-a-sleeping-unit)) |
| `vmeas -s <source>` | one header line, `vmeas size=224 src=0 active addr=0xA000571C live=1 ver=109`; `src=1 hdmi`, `src=2 analog` and `src=3 sdp` for the other sources, the last two with `live=0` | recorded on 1.99.26, the four sources |
| `vmeas -s <source> <offset> <length>` | rows `vmeas <5 hex digits> <hex bytes>`, 32 bytes each, in the form `peek` uses: seven rows for `0 224`, 224 bytes for every source. A request past the end of the block is refused whole, `vmeas: bad range`; `vmeas -s 4` and `vmeas -h` answer `vmeas: usage` | seen on 1.99.26; the `0 224` reply recorded for the four sources |

On the four input modes read on 1.99.26, the byte at `0x18` of the `vmeas` block for source 0 held the number of the
input mode in use: 113, 120, 121 and 124. `rt4k mode` reads the number there, so it works with the menu closed.

Paths are absolute on the unit's card for `ls`, `stat`, `get`, `put`, `mv`, `rm` and `mkdir`. All but `ls` take spaces
inside a name, which the unit takes whole (measured on 1.99.26 for each word); the package refuses them in an `ls` path
(its own rule). A path that is written has no `|`, backslash, empty name or space at either end of a name. `prof load`
takes a path relative to `/profile`, ending in `.rt4`, and may contain spaces; so does `prof save`, whose path also does
not start with `-` and, with `/profile/` in front, follows the rule for a path that is written. The package refuses any
path with a `..` segment, a character outside printable ASCII, or more than 200 characters, and any command line of more
than 255 characters, not counting its `\r`, which the unit drops without a word. A button is one of the names in
`commands.REMOTE_KEYS`. The earlier notes (firmware 1.75.0 to 1.86.0; not recorded on 1.99.21) say the firmware stops
`ls` at 512 entries and says so in an `ls truncated` line, which the package reports as `truncated`.

The package waits 0.6 s for the first line of a reply (5 s for `mv`, `mkdir`, `prof save` and the `rm` of `rt4k rm`; 3 s
for `ls`; 2 s for the ready line of a transfer, the capture of `snap`, the `rm` of `shot --rm`, `apply full` and the
`pwr on` sent to a unit that answered nothing; 29 s for `fwup check` and `fwup go`), then 0.18 s after each line for
another (2 s for `ls` and for a ready line), and ends a reply early at a line that settles it (`Bad Command`, an
expected line such as `prof load ok`, `ls end`, a missing file, though not for `stat`, whose reply is read until the
unit goes quiet so that it can be judged whole, and not for `fwup go`, whose reply is read the same way). It gives up on
a reply after 30 s or 1,024 lines, and on a line of more than 4,096 bytes. After each command it pauses 0.03 s.

## RTL1 frames

Binary data travels in frames. After a transfer's ready line (below) both ends speak this:

```
A5 5A | nonce (2, little-endian) | length (2, little-endian) | type (1) | sequence (1) | payload | CRC-16 (2, little-endian)
```

- The payload is at most 2,048 bytes. A header that claims more is taken for noise and skipped.
- The CRC is CRC-16/CCITT-FALSE (polynomial 0x1021, initial value 0xFFFF) over the bytes from the nonce to the end of
  the payload. It is `binascii.crc_hqx(data, 0xFFFF)`.
- The sequence number counts from 0 and wraps at 256.
- The types the package knows: 2 response (carries the SHA-256 of the whole transfer), 3 data, 4 acknowledgement,
  5 negative acknowledgement, 6 abort. The package **writes only types 3, 4 and 6**, type 3 in an [upload](#uploads) only. It never sends type 5, and a frame of
  any type but 2 or 3 fails the window it arrives in.
- The decoder reads a stream, skips noise between frames, resynchronises on the next magic, and flags a frame whose
  CRC does not match without raising.

## Acknowledged transfers

`osd -a` (the menu), `osd2 -a` (the second text plane), `get -a ...` (a file) and `sget -a` (the live settings block)
are answered with a text ready line and then frames:

```
osd ready rows=32 stride=64 width=40 cells=2048 nonce=0xBFAD     (recorded)
osd2 ready on=0 osk=0 rows=4 cols=32 stride=64 cells=2048 nonce=0x7CD2  (recorded on 1.99.26)
get ready off=0 len=23004 total=23004 nonce=0x5B16                (recorded)
sget ready size=22876 ver=109 nonce=0x5911                         (seen on 1.99.26)
```

The unit sends one frame and waits for its acknowledgement before the next. The package acknowledges each frame it
has checked with a type 4 frame that has the same nonce and the frame's sequence number. The frames are data (type
3) in order from sequence 0, then one response (type 2) whose payload is the SHA-256 digest of the data, which is
acknowledged too. The package accepts a frame only if its CRC is right, its nonce is the ready line's, its sequence
is the next one and its type is data or response; and it throws the window away if more than 262,144 bytes arrive or
the digest does not match the data. A nonce that is missing or does not fit in 16 bits makes the transfer unusable.

What the `osd -a` plane holds depends on what the unit is showing, as seen on 1.99.26 with another serial client. With
the menu closed it was blank rows (kept as text only; the recorded plane in `osd-acked-1M.raw` is from 1.99.21 and holds
the toast `Profile Loaded`). With a menu page open, its last two rows are `Profile: <profile>` and a footer, `v1.99.26,
Mode: HDMI. 1080p`, which with a core loaded reads `v1.99.26, Mode: MiSTer 240p (SNES)`; the footer is on every page
that was looked at, and the page's value rows, such as `Scaling Mode:`, also hold `Mode:` and are not the footer. With
the status overlay up, its first page has the row `Detected Mode:  HDMI. 1080p (113)`, the mode and then the mode
number in parentheses, and its last row is `. v1.99.26 System Status: Page 1 of 3 .`. What the parentheses hold
differs: a core name in the footer, the mode number on the overlay. `rt4k mode` therefore keeps the text whole and
does not split it. The recordings of the open menu (`osd-menu-open.raw`, `osd-menu-open-snes.raw`) and the overlay
(`osd-status.raw`) are in `tests/fixtures/`; the overlay's other rows are the input timing, the pixel clock, the
audio and FPGA figures, the output timing, the uptime and the free space on the card.

`sget -a` sends the whole live settings block as one such transfer, and its ready line gives the block's size, which
is read before any data is taken. The transfer is aborted if the size is missing, is not a plain number of at most
nine digits (a longer string of digits counts as too big, as it does for a file), or is more than 262,144; and the data
that arrive must be exactly that long. An aborted `sget -a` on 1.99.26 was answered `[COM] get aborted`, after the data
frame in flight, as an aborted `get` is.

**The closing line.** After the transfer's last frame the unit prints one text line that names the command and says it
is done: `[COM] get done` after `get -a ...`, `[COM] osd done` after `osd -a`. It ends both recordings
(`get-profile.raw` and `osd-acked-1M.raw`, made on firmware 1.99.21) and was seen again on 1.99.26. After `sget -a` it
is `[COM] get done` as well, not `sget done` (22,876 bytes, on 1.99.26), and after `osd2 -a` it is `[COM] osd done`,
not `osd2 done` (the recording `osd2.raw`, 1.99.26); the package takes either for each. The unit answers no
command written before it has printed the line: on 1.99.26 the next `get` of a multi-range read, written at once, was
answered with `get done` alone, and the `baud` after an `osd` or a one-window `get` went unanswered. So the package, after
every acknowledged window, **reads lines until it has `<verb> done`, where the verb is the first word of the command it
sent (`get` or `sget` for `sget`, `osd` or `osd2` for `osd2`), before it writes anything else.** That is so for a window whose digest did not
match as well: every frame was
acknowledged, so the line is coming before the retry can be heard. The wait is 1 s at most and 8 lines at most. A unit
that does not send the line is not an error; once a window has ended without it, the package stops waiting for it for
the rest of that connection, so that a read in hundreds of ranges pays the wait once. (The recordings hold only what the
unit sent, so where the line sits relative to the last acknowledgement is not known; the package's fake prints it
after it.) As a backstop for one that still arrives late, the readers of the ready line of the next window and of the
answers to `baud` drop a line of exactly the form `<word> done` (one lower-case word, a space, `done`). Any other
line, a refusal included, is read as before.

`osd -a` returns 2,048 character cells then 2,048 colour bytes: 32 rows of a stride of 64, of which 40 columns
are shown. The package turns the cells into text rows, and from the colours it takes one thing, the row of the menu's
cursor. The first colour byte of a row, in the planes recorded on 1.99.26 (a menu page, without a core and with one, and
the status overlay):

| Row | First colour byte | Bit `0x40` |
|---|---|---|
| The cursor's row (`Manage Profiles`; `Input Source:` with a core loaded) | `0x40` (its value cells `0x4c`) | set |
| Other items and the page title | `0x3f` (values `0x0c`) | clear |
| The rows of the status overlay but the last | `0x0c` | clear |
| A greyed-out item (`Vertical Pan:      N/A`) | `0x2a` | clear |
| Help text and blank rows | `0x00` (the text itself `0x3f`, `0x0f`, `0x3c`) | clear |
| The status lines (`Profile:`, the footer) and the overlay's last row | `0x55` | set |

So the bit alone would mark the status lines too, and the package takes the first row whose first colour byte is
exactly `0x40`. The same byte was seen on the cursor's row on 1.75.0, with another serial client.

`osd2 -a` returns the unit's second text plane in the same way: 2,048 character cells then 2,048 colour bytes, in rows
of a stride of 64, of which the ready line's `rows` (4) are used and the package keeps `cols` (32) of each. What follows
was seen on 1.99.26 with a separate probe; `rt4k osd2` then gave the same rows on the unit. It came as two data frames
of 2,048 bytes and the response frame. Sent no acknowledgement, the unit sent one data frame and then
`[COM] osd timeout` about 4 s after the command. The package turns the cells into text rows, takes `on` and `osk` from
the ready line, and reads nothing from the colours. It does not send `osd2 state`. The plane held the same bytes with
the menu closed and with it open, ` Profile Loaded ` and ` MENU `, while `on` was 0: it reads as the text of the last
pop-up (inferred; no pop-up was watched), so the rows do not show that anything is on the screen.

**Aborting.** To stop a transfer the package sends one abort frame (type 6) with the transfer's nonce and the next
expected sequence number, then discards what the unit still sends for 1.5 s. A window is aborted when no byte arrives
for 2 s, when it takes longer than 30 s, when a frame fails any check above, or when the user presses Ctrl-C.

What the unit does with the frame was measured on 1.99.26 on 2026-12-11, with an acknowledged ranged `get` of a
913,424-byte file at 1,000,000 baud, aborted after 0, 3, 3 and 40 acknowledged data frames:

- **During a transfer the unit does not echo the frame.** It finishes the data frame it was sending (up to 2,076 bytes)
  and prints one line, `[COM] get aborted`. The next command, `ver`, was answered normally in all four cases. The 1.5 s
  the package listens covers that line. Only `get` was measured: the package's fake prints `[COM] osd aborted` for an
  `osd` transfer, on the assumption that the unit names the verb as it does in `<verb> done`.
- **An abort frame sent when no transfer is running gets no reply.** The unit takes it for the start of a command line:
  the next command written is swallowed into that line, and the reply is `Bad Command: ` followed by the frame's bytes
  up to its first NUL byte (for nonce 0x1234, `\xa5Z4\x12`). That command is lost; the one after it is answered
  normally. So the echo that the earlier text of this page described is what a *late* abort looks like, and it is
  always cut at the first NUL.

The package knows that line by the magic bytes after `Bad Command: ` and drops it, and the lines of the frame that
follow if a line feed in the nonce cut it short, so it is never taken for a refusal of the next command; the command it
swallowed then gets no reply. The package is meant to abort a window only while the unit is still sending it (a stall
is found after 2 s, and the unit's own session timeout is taken to be 5 s, which is the package's assumption), so a run
should not meet that, but it is not established: a damaged or out-of-sequence *response* frame also ends the window
with an abort, and if the unit does not wait for that frame's acknowledgement the abort is late, the retry's `get` is
the command it swallows, and the read fails with no reply instead of being asked for again (see
[Not confirmed](#not-confirmed)). Ctrl-C in the instant after the last frame is acknowledged is the other late case.

## Ranged reads of a file

A file is read in windows, not in one transfer:

```
get -a -o <offset> -l <length> -- <path>
```

The unit answers a window with a ready line carrying `off`, `len`, `total` (the file's size) and `nonce`, and then
the frames of that window. The package asks for 262,144 bytes at a time (128 data frames of 2,048). The first
window says how long the file is; the read goes on until the end of the range or of the file. A file whose `total`
is over 64 MiB is refused before any data is taken, with an abort. A window must start where it was asked to and
have the length it says, and it may not be empty before the end of the range, nor shorter than one frame (2,048 bytes) unless it is the last
of the range (a unit that caps its windows below 262,144 bytes but not below 2,048 still works). A range is read in at
most ceil(length / 2,048) + 1 windows. A file that is not there is answered
`get err: cannot open <path>` (seen on 1.99.26).

Why windows. A transfer that stalls or arrives damaged would otherwise cost the whole file: with windows the
package aborts only the window, asks for it again, and tries up to 4 times before giving up. Each window is also
its own bound on time (30 s) and size (262,144 bytes), so nothing the unit sends can hold the caller. And a window
can start anywhere, which is what lets a screenshot be read by rows without reading all of it.

Measured on one RT4K Pro on firmware 1.99.21: one window of 262,144 bytes takes about 6.6 s. A 1920x1080 screenshot is read in 24
windows, and a 4K HDR one, 24,896,239 bytes, in 95, which is roughly ten minutes. On 1.99.26, `rt4k shot output -o FILE
--sdr --rm` of a 4K HDR capture took 12 min 6 s, with the capture and the viewing copy.

## Moving, removing and making folders

What the unit answers, measured on firmware 1.99.26 on 2026-12-23 with a separate probe:

| Sent | Reply |
|---|---|
| `mv <from>\|<to>` | `mv ok`, for a file and for a folder; `mv err=64 EXIST` when the new name is taken; `mv err=2 NOSUCH` for a name that is not there |
| `mv -f <from>\|<to>` | `mv ok` onto a file that is there |
| `rm <path>` | `rm ok`, for a file and for an empty folder; `rm err=70 NOTEMPTY`; `rm err=2 NOSUCH` |
| `mkdir <path>` | `mkdir ok`; `mkdir err=64 EXIST`; `mkdir err=2 NOSUCH` when the parent is not there |

- Each answered within 0.1 s. How long the unit takes to delete a large file was not measured, so the package waits 5 s
  for the line.
- The package asks what is at each path (`stat`, as for `put`) before it sends the word. It sends `mv -f` only over a
  file it has found and copied, so the unit refuses a name that appeared in between.
- It does not send `mv` onto a folder, or of a name onto itself or below itself, compared without case, `.` segments
  and the dots that end a name (FAT drivers drop them; the unit was not asked). What the unit does with a folder moved
  below itself was not measured.
- A `stat` line is believed to name a folder only with `sz=0`, as every folder line measured had; any other folder line
  is refused, for every command that asks, and nothing that changes the card is sent. A file that `rt4k rm` removes is
  always copied first.
- A write was not done only if the whole reply is one line of `Bad Command...` or `<word> err=<number> <NAME>`, and was
  done only if it is `<word> ok`. After anything else, silence included, the package says that it is not known.
- An error line after `mv -f` leaves it unknown too: the unit may delete the target before it renames (inferred; only
  `mv ok` was seen), so the package names a `stat` of both paths.

## Saving a profile

What the unit does with `prof save`, measured on firmware 1.99.26 on 2026-12-23 with a separate probe:

- `prof save <name>` answered `prof save ok` after 0.06 s: for a new name, for a name already there, and for a name
  with a space inside it.
- For a name ending in `.rt4`, a file of 23,004 bytes was then at `/profile/<name>`.
- For a folder that is not there it answered `prof save fail` and made nothing. No other cause of that line was made.
- The profile that `prof get` names afterwards is the one it named before.
- Over a file that is there, the file was written anew (2026-12-24, through the package).
- The file holds 128 bytes of its own, then the 22,876 bytes of the live block (2026-12-24, the block read with `sget`
  just before and just after the save). The 22,484 bytes that stand still were equal in the file and the live block, all
  of them, and in 22 of those the live block differed from the loaded profile: the live block is stored whole, not a
  copy of that profile. What differed is in the part the unit changes by itself.

Not measured on 1.99.26: that no `.rt4` is added to a name without one (seen on older firmware only).

`rt4k save` asks what is at `/profile/<name>` (`stat`) first, keeps a copy of a profile that is there, and waits 5 s for
the line. A `prof save fail` over a profile is reported as not known to be undone, as its folder is there and the reason
is not one that was measured.

## Uploads

`Session.upload()` sends a file to the card, for `rt4k put` and for a program that brings a row of its own. What the
unit does, as below, was measured on firmware 1.99.26 on 2026-12-23 with a separate probe.
`put` asks what is at the target (`stat`) before anything else, and for the folder of a target that is not there
(another `stat`, not sent for the card's root, which was not measured), because the unit finds a missing folder only at
the end. A `NOSUCH` is not believed once, as an earlier `stat`'s late answer can arrive alone: the same path is asked
again, and only a second `NOSUCH` means nothing is there. So a `put` sends one `stat` for a file that is there, two for
a new file in the root, and three for a new file in a folder.

| Sent | Reply |
|---|---|
| `put <size> <sha256 in hex> <path>` | `put ready nonce=0x<4 hex digits>` |
| data frames (type 3) of at most 2,048 bytes, sequence from 0, then an empty one | `put done`, or `put fail: size/sha mismatch` |

- **No frame is acknowledged**, and none is sent twice. The unit checks the size and the SHA-256 itself once the empty
  frame has come. A file of 0 bytes is the empty frame alone.
- **`put` overwrites a file that is there, without asking.**
- **`put done` came 0.44 to 0.45 s after the last byte**, for 0, 102, 23,004 and 600,000 bytes alike. The package waits
  10 s, or 1 s for each 100,000 bytes if that is longer. The delay after a larger file was not measured.
- **A failed upload leaves the old file whole** and no part of the new one under its name, in all the failures made: a
  wrong digest, silence, an abort frame and a folder that is not there.
- **After silence the unit gives up**: a NAK frame (type 5, payload `06`) and `put timeout` 4.4 to 4.5 s after the last
  byte, **on one line**, the frame's bytes in front of `[COM]` with no line break between them. So the package looks for
  `put ...` behind a prefix anywhere in a line. `ver` was answered 5.0 s after the last byte, the first time it was
  asked after that line.
- **An abort frame does nothing** during an upload. The same NAK and `put timeout` came as after silence, and lines
  sent meanwhile were swallowed. `put aborted`, seen on firmware 1.75.0 with another serial client, was not seen. So
  after an upload that failed the package sends one abort frame, unless the unit had already ended the upload, reads
  and throws away for 6 s, which is what ends it, and then sends a bare line ending. An upload whose ready line never
  came, or came damaged, is left the same way, without the abort, as there is no nonce to build one with. Nothing is
  sent on a port that has failed.
- **A folder that is not there** is found only after the whole upload: `put err: rename failed (upload kept at
  0:/.rtl1up.tmp)`, and the content stays on the card under that name. It was gone after six more failed uploads; which one
  replaced or removed it was not measured.
- **A command line of more than 255 characters is dropped without a word** (measured with `put` and `mv`; 255 was taken
  whole).
- A frame out of sequence drew a NAK frame and `put fail: seq` on firmware 1.75.0, with another serial client. It was
  not made on 1.99.26; while frames are going the package ends an upload at any `put ...` line but `put ready`.
- **After the last frame only a known ending says the file was not stored**: `put fail: ...`, `put err: ...`,
  `put timeout`, `put aborted` or `put: ...`. Any other `put ...` line but `put done` may be a damaged `put done`, so
  the package reports that it is not known whether the file was stored, and sends no abort frame, as the unit has
  already ended the upload.
- **A `put err: ...` over a file that is there does not say the old one is still there**: the unit writes the upload to
  a temporary name and renames it at the end, and may delete the old file before the rename (inferred, not measured;
  the one `put err` seen was for a missing folder, which a target that is there has). So `rt4k put --replace` then says
  that it is not known. `put fail: ...` and `put timeout` were measured to leave the old file whole, and
  `Bad Command...` and `put: ...` come before anything is written.

While the frames are going the package reads without waiting after each one, so a unit that has given up is not sent
the rest of the file. More than 1,024 other lines in one upload is an error.

## Firmware on the card

The unit installs the firmware staged as `/rt4kup.bin`. What it says of one, measured on firmware 1.99.26 on 2026-12-23
with a separate probe:

| Sent | Reply |
|---|---|
| `fwup check` | `fwup ok version=1.99.26 token=<8 hex digits>`, after 3.2 s, whole at 2,000,000 and at 1,000,000 baud, with a new token each time |
| `fwup check`, with nothing staged | `fwup fail: no valid /rt4kup.bin`, at once |

`rt4k fwup check` sends it at 2,000,000 baud and waits up to 29 s for the first line. It believes a `fwup ok` line that
gives a version and a token of 1 to 16 hex digits.

`rt4k fwup go --apply` sends `fwup go <token>` at 1,000,000 baud, the one speed the word has been sent at. It was
run on a unit twice. The first time, on 2026-12-24, from 1.99.26 to 1.99.34, every byte was logged:

| After the sending | What |
|---|---|
| 3.3 s | `fwup: flashing /rt4kup.bin (bootloader console: FTDI only)` |
| 3.3 to 5.7 s | some hundreds of NUL bytes, which look like a console at another speed (inferred) |
| 21, 29 and 37 s | no answer to `ver` at any of the three speeds; two NUL bytes at 29 s |
| 44.5 s | `Bad Command: x` to a bare line ending, then `ver` answered with 1.99.34, at 2,000,000 baud |

The unit's USB port stayed there throughout. The second time, on 2026-12-29, was from 1.99.34 to 1.99.37; what the unit
printed then was not kept. What it prints when it refuses is not recorded. So the package takes only a
whole reply of one `Bad Command...` line for a refusal; after anything else it closes the port without changing the speed
back, and looks for the unit on a new connection.

## The settings block

`struct` describes the unit's live settings block. On the recorded unit it says
`struct size=22876 poke_limit=22504 pad0=9696 ver=109`. `poke_limit` is the first offset a write may not reach.

| Sent | Reply | State |
|---|---|---|
| `peek 0x<offset in hex> <length in bytes>` | rows `peek <5 hex digits> <up to 32 bytes in hex>`, the digits being the row's offset (`peek 025B4 01`) | recorded; seen on 1.99.26 |
| `poke 0x<offset in hex> <bytes in hex>` | `poke ok <count> @ <offset>`, both decimal (`poke ok 1 @ 9652`) | seen on 1.99.26 |
| `apply full` | `apply full ok` | seen on 1.99.26; older firmware printed other lines |

The package pokes at most 64 bytes at a time, in lower-case hex, and reads a reply only if its rows are
contiguous from the offset asked for and number at most 64.

A write is allowed only when the firmware **and** the unit's `struct` line equal a layout the package has measured,
exactly. There are four today, firmware `1.99.21`, `1.99.26`, `1.99.34` and `1.99.37`, each with `struct size=22876 poke_limit=22504 pad0=9696 ver=109` (the same line). On any
other the setting commands answer `unsupported` and send nothing but the connection's own lines (`\r\n`, `ver`, the `baud` handshake) and `struct`. The sequence is `struct`;
a `poke` for each setting; one `apply full`; a `peek` for each setting, which must return the bytes that were
written. Every offset the package knows lies below `poke_limit`.

Auto Load DV1 is a 32-bit little-endian word at live offset `0x1eac` (file offset `0x1f2c`): 1 when the setting is On
and 0 when it is Off. `rt4k dv1` reads it with `struct` and one `peek 0x1eac 4`, only on firmware 1.99.26, 1.99.34 and 1.99.37 and only on
a layout the package has measured, and answers `protocol` for any other word or for a row of another offset or length.
It is not a row of the catalog, so no name reaches it and `rt4k set` cannot write it. Loading a profile did not change
it. This was measured on 1.99.26 by moving the setting on the unit's own menu; see [Seen on 1.99.26](#seen-on-19926).

The Input Crop trims are four arrays of 16-bit little-endian numbers, one slot for each input mode: Right, Left, Top
and Bottom Trim, starting at file offsets `0x0480`, `0x0580`, `0x0680` and `0x0780` (the live block is the file less
`0x80`). The starting points are inferred from the `0x100` between the arrays; they were not seen. The catalog has a
row for each edge of the four modes read on firmware 1.99.26, at the live offset that one notch of the trim moved in
that mode: slot 3 (`HDMI. 1080p`, `hdmi_1080p`), slot 10 (`MiSTer 240p`, `mister_240p`), slot 11 (`MiSTer 480i`,
`mister_480i`) and slot 14 (`MiSTer Gen.`, `mister_gen`); each slot is the number `rt4k mode` gives for that mode
(113, 120, 121 and 124) less 110. The slots of other input modes are not known and have no rows. There is no row for
the mode on screen: a script that wants those trims runs `rt4k mode` and reads that mode's rows. Firmware 1.99.21
reports the same layout line, so the rows are read there too, which is an inference, not a measurement.

Firmware 1.99.8 and 1.99.26 acknowledged a poke as `poke ok <count> @ <offset>`. The package checks that form against
what it sent if it sees it, and accepts any other reply that begins `poke ok`. It checks no reply to `apply full`:
older firmware printed other lines than 1.99.26's `apply full ok`, so the read-back is the check.

## Screenshots

From firmware 1.99.9 the unit can save a picture of its input or output to its card.

| Sent | Reply | State |
|---|---|---|
| `snap` | `snap state <s> row <r> lost <l>`; state 0 is idle | recorded |
| `snap 1` (input) or `snap 2` (output) | `snap: <name> <width>x<height>` | seen on 1.99.26 |
| `rm <path>` | begins `rm ok` | seen on 1.99.26, with a path that holds a space |

The package takes the unit's name for the file, which may hold spaces (`snap 0.png`), and the capture is at
`/screenshots/<name>`. It refuses a name that is not 1 to 64 letters, digits, spaces, dots, dashes and underscores, not starting with a dot
or a space, and ending in `.png`. It
polls `snap` every 2 s, for at most 900 s, until the state is 0, and fails if rows were lost. `rm` is sent for a
capture only when the user asked for it, only for the path that run's `snap` named, and only after the picture was
saved.

A capture is an uncompressed PNG: 8-bit RGB, no interlace, one `IDAT` chunk holding a zlib stream of stored blocks,
one block of `1 + 3 * width` bytes for each row, each row's filter byte 0. An HDR capture has one `cICP` chunk
(`09 10 00 01`) before the data. So the position of any row follows from the header, and the length of the file from
its size: a 1920x1080 capture is 6,227,343 bytes and a 3840x2160 HDR capture 24,896,239. The package checks the size
the unit reports against the one its header implies, and checks every row's block header before using it. It
rebuilds a band of rows, or a copy scaled down by averaging runs of pixels, as an ordinary compressed PNG.

## Seen on 1.99.26

The unit was updated from 1.99.21 to 1.99.26 (build `b1203d`, the same `struct` line) on 2026-12-09, and what follows
was seen on it that day, on one RT4K Pro. The package's fake answers these as the unit did.

- `ls`, `stat` (also of a path with a space under `/screenshots`), `get`, `osd`, `struct` and `rt4k status` worked as
  on 1.99.21. A missing file is `stat err=2 NOSUCH` and `get err: cannot open <path>`.
- `remote menu`, `remote down` and `remote pwr` (`Serial Remote: pwr`, after which the unit sleeps); `load DV1/MENU.rt4`
  answered `prof load ok`.
- `pwr on`: `Power On Requested` when the unit was asleep, `Bad Command: pwr on` when it was awake
  ([Waking](#waking-a-sleeping-unit)).
- `poke 0x25b4 01` answered `poke ok 1 @ 9652`; `apply full` answered `apply full ok`; `peek 0x25b4 1` answered `peek 025B4 01`.
  After that poke and apply the unit's own menu page read "Tube Shape: Cylindrical"; loading the profile again put it
  back to "Flat".
- The unit's own menu, stepped one notch at a time with the live block read back after each step, put Tube Shape at
  live offset 0x25b4 (1 = Cylindrical, 2 = Spherical) and Bezel Style at 0x25b5 (1 = Classic, 3 = No Bezel): the
  catalog's offsets and codes. All 45 rows the catalog then held decode identically from the live block and from the
  loaded profile.
- The same stepping, with the live block read back after each step, was done for fourteen rows of the Advanced CRT
  Effects page. Their offsets, widths, bases and scales are the catalog's, except Bezel Brightness: the menu went from
  40 % to 45 % while the stored byte at live offset 0x25cd went 0 to 5 (and 35 % for 0xFB), so it is `40 + raw`, in steps
  of 5, not `40 + raw * 5`. Seen: Bezel Style 4 Consumer, 5 PVM and 6 Slim; Vertical Bow base 60, step 1; Horizontal Bow
  base 50, menu step 5; Bezel Reflection base 70, step 1; the convergences 0.001 per stored unit, the menu moving
  0.01 per step; Breathing 1.0 + raw * 0.1; Bezel Zoom step 1.
- On 2026-12-11 the menu was stepped to both ends of each of seventeen numbers, with the live block read at each end.
  What the menu takes, and what is stored at the two ends (menu units, stored number):

  | Setting | Menu least | Menu greatest | Menu step | Stored at the ends |
  |---|---|---|---|---|
  | Vertical Bow | 0 | 100 | 1 | -60 to 40 |
  | Horizontal Bow | 0 | 300 | 5 | -50 to 250 |
  | H. Convergence | 0.00 px | 0.50 px | 0.01 | 0 to 500 |
  | V. Convergence | 0.00 line | 0.50 line | 0.01 | 0 to 500 |
  | Breathing | 0.0 % | 5.0 % | 0.1 | -10 to 40 |
  | Bezel Brightness | 0 % | 100 % | 5 | -40 to 60 |
  | Bezel Reflection | 0 % | 200 % | 1 | -70 to 130 |
  | Glass Glow | -5 notch | 9 notch | 1 | -5 to 9 |
  | Bezel Thickness | 4 px | 200 px | 2 | 5 to 201 |
  | Inner Border | 0 px | 200 px | 1 | 1 to 201 |
  | Tube Corner | 0 px | 160 px | 2 | 1 to 161 |
  | Mitre Light | 0 (Off) | 254 | 5 | 1 to 255 |
  | Refl. Inset | -64 px | +190 px | 4 | 1 to 255 |
  | Edge Reflect T/B | 0 % (Off) | 100 % | 5 | 1 to 101 |
  | Edge Reflect L/R | 0 % (Off) | 100 % | 5 | 1 to 101 |
  | Corner Dimming | 0 % (Off) | 100 % | 5 | 0 to 100 |
  | Variable MPRT Gain | -10 | 10 | 1 | -10 to 10 |

  Bezel Zoom (-30 to +12) and Motion Clarity (-12 to 12) agreed with the catalog. Glass Glow's menu shows 0 % to 50 %
  through a fixed lookup, not in a straight line, so its notch is what the package takes. Mitre Light steps from 0 in
  fives and Refl. Inset from -64 in fours; the menu walked Mitre Light from Off to 254 in exactly 51 notches and Refl.
  Inset from -64 to +190 in exactly 64, so 250 and +188 are real notches (the 50th and the 63rd), and the next press
  stores 255 and shows 254 or +190. Each intermediate value was not read; the count is the evidence. The package takes
  up to 250 and +188, the last notches on the step grid, and not the menu's final press. The Bezel Details numbers store
  0 for "this bezel style's default"; the menu cannot step back to it, and `set` does not take it. At a 1080p output the
  menu shows a cap beside two values (`100 (cap 20)` for Vertical Bow, `5.0% (cap 2.4%)` for Breathing); the stored
  value goes past the cap.
- Refl. Inset is `raw - 65` pixels, not `raw - 1`: with the menu stepped to both ends, a stored 1 showed `-64 px` and a
  stored 255 showed `+190 px`. A stored 0, the bezel style's own default, which the menu shows as Auto, is read as -65.
- An abort frame during an acknowledged ranged `get` is answered `get aborted` and not echoed, and one sent when no
  transfer is running is answered by the `Bad Command: ` line that the next command draws (see Aborting under
  [Acknowledged transfers](#acknowledged-transfers)).
- With this package installed on the MiSTer: `rt4k wake` on the sleeping unit returned ok with `woken` true and
  `Power On Requested`, and `ver` answered 12 s later. `rt4k set advanced.crt_effects.tube.shape Cylindrical` printed
  `... = Cylindrical`, `set get` read it back, the unit's own menu showed Cylindrical, and `load` put it back to Flat.
  `shot input -o FILE --rm --step 4` worked and removed its capture.
- `snap 2` took a capture (`/screenshots/snap 1.png`, 24,896,239 bytes) in about 97 s. `rt4k shot input -o FILE --rm`
  worked end to end: `snap 1` took `/screenshots/snap 2.png` (1920x1080), the whole file, 6,227,343 bytes, was fetched in
  about 3 minutes including the capture, and `rm` of that path, which holds a space, was accepted (`rm ok`); the
  card's listing afterwards no longer held it, and the two captures that were there before were untouched.
- `rt4k get "/screenshots/snap 1.png" -o FILE --step 4` on the 4K HDR capture took 3 min 17 s and wrote a 960x540 picture
  of 55,511 bytes that shows the output correctly.
- The watcher ran: `ps w` on the MiSTer (BusyBox 1.33.1) shows the whole line `python3 /media/fat/party-line/rt4k.py watch`,
  and its resident memory was 11,148 kB.
- On 2026-12-11 and 2026-12-13, with four cores loaded in turn (the menu core, and a SNES, a PlayStation and an ao486
  core), one notch of Top, Left, Right and Bottom Trim on the unit's own menu moved one stored word each: at file
  offsets `0x0686`, `0x0586`, `0x0486` and `0x0786` with the menu core (`HDMI. 1080p`), `0x0694`, `0x0594`, `0x0494` and
  `0x0794` with the SNES core (`MiSTer 240p`), `0x0696`, `0x0596`, `0x0496` and `0x0796` with the PlayStation core
  (`MiSTer 480i`) and `0x069c`, `0x059c`, `0x049c` and `0x079c` with the ao486 core (`MiSTer Gen.`), which are the
  catalog's sixteen trim rows ([The settings block](#the-settings-block)).
- On 2026-12-13, `sget -a` was answered `sget ready size=22876 ver=109 nonce=0x...`, then 22,876 bytes in frames of
  2,048 bytes, the SHA-256 response frame, and `[COM] get done`. An `sget -a` aborted after three acknowledged frames
  was answered with the data frame in flight and then `[COM] get aborted`, and `ver` answered next. This was seen with
  another client; `rt4k sget` was run later (the item of 2026-12-17 below).
- On 2026-12-13, with a menu page open and with the status overlay up, `osd -a` held the footer and the `Detected Mode:`
  row described under [Acknowledged transfers](#acknowledged-transfers). The mode number the overlay printed, 113, was
  the byte at `0x18` of the `vmeas` block, and for the four modes the number was the Input Crop trim slot of the mode
  plus 110 (slots 3, 10, 11 and 14). The slots rest on the start points of the trim arrays, which were inferred from
  their spacing of `0x100`, and the relation is not known for any other mode.
- On 2026-12-13, `vmeas` was answered as the [text commands](#text-commands) table says, 224 bytes for each of the
  four sources, with the menu core loaded and again with three other cores (a SNES, a PlayStation and an ao486 core)
  loaded; the headers and blocks of the four sources with the menu core, and the block of source 0 with each of the
  three other cores, are kept in `tests/fixtures/`. In the block, little-endian: the line and frame counts as 16-bit
  numbers (total pixels in a line at `0x6e`, then active pixels, front porch, sync and back porch at `0x70` to `0x76`;
  active lines at `0x78`, total lines at `0x7a`) and the pixel clock, in kHz, as a 32-bit number at `0x9c`. The active
  pixels, front porch, sync and back porch add up to the total on all four cores. The clock gives 67.500 kHz and
  60.000 Hz with the menu core (1080p), 15.746 kHz and 60.098 Hz with the SNES core, 15.732 kHz and 60.045 Hz with the
  PlayStation core, and 7.867 kHz and 42.3 Hz with the ao486 core, which is not a believable rate there: the clock is
  confirmed on three modes and doubtful on the `MiSTer Gen.` mode. Bytes from `0xd0` changed between reads with the
  menu core (a 1080p input), and with no other core. The byte at `0x18` held 113, 120, 121 and 124 with the four
  cores. This was seen with another serial client; `rt4k vmeas` was run later (the item of 2026-12-17 below).
- On 2026-12-13, the word at live offset `0x1eac` read `01000000` with Auto Load DV1 On on the unit's menu; `00000000`
  after the menu turned it Off; still `00000000` after a profile was loaded while it was Off, with the menu still saying
  Off; and `01000000` after the menu turned it On again. Either arrow key toggled the row. This was seen with another
  serial client, and only on firmware 1.99.26; `rt4k dv1` was run later (the item of 2026-12-17 below).
- On 2026-12-17, with the package installed on the MiSTer: `rt4k sget` gave 22,876 bytes, equal in their first
  22,496 to the block another serial client read next (nine bytes differed, all after that, where the unit keeps
  updating the block). `rt4k vmeas` and `rt4k vmeas --source 3` gave the same header line and the same 224 bytes
  as that client read at 1,000,000 baud, with the menu core and with the SNES core loaded: timing 2200, 1920, 88,
  44, 148, 1080, 1125 and 148,500 kHz, and 2728, 2528, 1, 184, 15, 254, 262 and 42,955 kHz; source 3 all zero.
  `rt4k mode` gave 113, slot 3, `HDMI. 1080p` and 120, slot 10, `MiSTer 240p`, with `shown` null while the menu
  was closed, the footer's text with a menu page open (`HDMI. 1080p`, `MiSTer 240p (SNES)`) and the overlay's
  with the status overlay up (`HDMI. 1080p (113)`, `MiSTer 240p (SNES) (120)`). `rt4k dv1` gave On, then Off
  after the setting was turned off, then On again. `rt4k set get` read the four trims of each of the two modes as
  the unit's Scaling/Cropping page showed them: 0 on all four, and -21, -9, -103 and -57.
- On 2026-12-23, with a separate probe: `osd2 -a` was acknowledged, and answered
  `osd2 ready on=0 osk=0 rows=4 cols=32 stride=64 cells=2048 nonce=0x...`, 4,096 bytes in two data frames, the SHA-256
  response frame and `[COM] osd done`. `osd2 state` answered `osd2 on=0 osk=0 rows=4 cols=32 stride=64` with the menu
  closed, with the main menu open, one page deeper and with the status overlay up: `on` and `osk` were 0 in all four.
- On 2026-12-23, with a separate probe, `status` answered five lines, recorded at 1,000,000 baud (`text17-status.raw`); why it is
  read at that speed is under [Speed](#speed). Reading it starts the `loop_*` figures again. `linedrop` seems to count
  command lines over 255 characters: it said 3 after three of them were sent (inferred).
- On 2026-12-23, with the package installed on the MiSTer, the menu core loaded, a 1080p input and a 4K60 HDR
  output:
  - `rt4k set get --all` read the 59 settings in 15.6 s, starting `rt4k` included. Every value was equal to the same
    setting read alone with `set get NAME`, and to another serial client's.
  - `rt4k osd` and `rt4k osd --cursor` gave `cursor` `null` and marked no row with the menu closed and with the status
    overlay up, 14 (`. Manage Profiles`) with the main menu open, and 15 (`. Save Current Profile`) after the `down`
    key. The rows and the marked row were those another serial client showed, but for the running figures of the
    status overlay (clocks, load, uptime), which change between two reads.
  - `rt4k osd2`, in those four states, gave `on=0 osk=0` and the rows ` Profile Loaded`, ` MENU` and two empty ones,
    equal to that client's. The unit answered the next command at once each time.
  - `rt4k shot output -o FILE --step 4 --sdr --rm` saved an HDR 960x540 picture and its viewing copy in 5 min 13 s,
    the capture included, and removed the capture.
  - `rt4k shot output -o FILE --sdr --rm` of a whole capture (24,896,239 bytes, 3840x2160, HDR) took 12 min 6 s in
    all. The copy was there 11.6 s after the port was given back, the process used at most 85,520 kB of memory, and the
    capture was removed.
  - In both, every row of the copy was equal to the one another implementation of the same conversion makes of the
    same picture.
  - `status`, `osd`, `mode`, `dv1`, `set get bezel.zoom` and `watch --once` answered as before.
- On 2026-12-24, with the package installed on the MiSTer, the menu core loaded and profile `DV1/MENU.rt4`, the writes
  run dry and then with `--apply`, the card read back with another serial client and compared by SHA-256, and every file
  replaced or removed kept on the MiSTer byte for byte. Times are of the whole command, run over ssh:
  - `mkdir` of a new folder answered `mkdir ok`; of one that is there, the package refused before any write.
  - `put` of 23,004 bytes as a new file: `put done`, about 5 s. Over a file: refused without `--replace`, the file
    untouched; with it, `put done`. Into a folder that is not there: refused before any write. A file of 5,078,176 bytes
    took 61 s as a new file and 185 s with `--replace`.
  - `mv` to a new name: `mv ok`. Over a file: refused without `--replace`; with it, `mv ok`.
  - `rm` of a file and of an empty folder: `rm ok`. Of a folder that is not empty: `rm err=70 NOTEMPTY`, reported as
    `refused` with `applied` false. Of a name that is not there: refused before any write.
  - `put` and `rm` of a path with a space in it worked.
  - `save` as a new profile: `prof save ok`, 23,004 bytes. Over it: refused without `--replace`; with it,
    `prof save ok` ([Saving a profile](#saving-a-profile)). `prof get` named the same loaded profile afterwards.
  - `counters` gave the same 21 keys as another serial client read from the unit.
  - `fwup check`: running 1.99.26, staged 1.99.26, 7 s in all, the token in `raw` only. `fwup go` without `--apply` gave
    the same two versions and `Nothing was changed.`, and `ver` still said 1.99.26.
  - `status`, `osd`, `mode`, `dv1`, `set get bezel.zoom`, `watch --once` and `shot output --step 4 --rm` as before.

## Seen on 1.99.34

The unit was flashed from 1.99.26 to 1.99.34 (build `b1222b`, the same `struct` line) on 2026-12-24
([Firmware on the card](#firmware-on-the-card)). The same day, with the menu core and profile `DV1/MENU.rt4` loaded:

- `mkdir`, `put`, `mv`, `rm` and `save`, dry and with `--apply`, `counters`, `fwup check` and `fwup go` without `--apply`
  answered as on 1.99.26. `shot output --step 4 --sdr --rm` saved both pictures and removed the capture.
- The live block, read with another serial client before and after the flash with the same profile loaded, differed in 12
  bytes, all where the unit keeps updating it.
- One notch on the unit's own menu moved the offset the catalog has, for every row but the trims of `MiSTer 240p`,
  `MiSTer 480i` and `MiSTer Gen.`. **Encoding has four values: Off, Y/C Separate, Simple and Full, stored as 0 to 3.**
  Before, the catalog had Off and On, On being 1, as firmware 1.99.21's menu had. The firmware's changelog has Y/C
  Separate from 1.99.24 on and the four values on 1.99.26; it was not looked at there.
- `mode`, `vmeas`, `osd2`, `sget`, `dv1`, `set get --all` and `set` ran through the package. `dv1` followed the menu from
  On to Off and back. Seven settings were written and read back, and the menu page showed the five of them it holds. The
  `vmeas` block of the 1080p input gave the same timing and mode number as before; the address in its header moved.
- **A `prof load` just after a core change can be undone.** On 2026-12-25, going from a game to the menu, 4 of 13 loads
  answered within about 1 s of the change were followed by the game's profile again, although each was answered
  `prof load ok`. None of 21 loads answered 1.2 s or more after it was. That DV1 acts on the last of the game's video is
  the likely reason; it was not measured.
- On 2026-12-25 six settings were changed with `set` and saved with `save`. After another profile was loaded they were back
  to that one's values, and after the saved one was loaded every setting `set get --all` reads was as it had been saved.
- The same day the installer was run on a card from which every rename had been removed, with Zaparoo off and on. The port
  went from `/dev/ttyUSB0` to `/dev/rt4k-serial` at once and at the next boot, and `ver` then answered 20 of 20 times.

## Seen on 1.99.37

The unit was flashed from 1.99.34 to 1.99.37 (build `b1228b`, the same `struct` line) on 2026-12-29. The same day, with
the menu core loaded:

- `ver`, `mode`, `vmeas`, `osd2`, `sget`, `dv1`, `load`, `set get --all` and `set` ran through the package and answered as
  before. `dv1` followed the menu from On to Off and back. The `vmeas` block of the 1080p input gave the same timing and
  mode number; the address in its header moved.
- Every settable row was written with a value of its own through the package. The unit's menu then showed that value,
  except where it greyed the row out; those rows were stepped on the menu instead and moved the offset the catalog has.
  So did one notch of the four trims of `HDMI. 1080p`. The trims of the other three modes were not looked at.
- **RF Noise has seven levels: Off, Faint, Soft, Light, Medium, Heavy and Extreme, stored as 0 to 6.** The catalog had
  four, so `Heavy`, stored as 3, gave Light. The firmware's changelog has the seven levels from 1.99.14 on.
- The third Comb Filter, stored as 2, is `2-Line Comb`; the catalog had `Adaptive Comb`. When it changed is not known.
- With Standard on PAL, the menu has other names for Cycles/Line, `283.7516 Standard`, `285 Mega Drive` and
  `284.167 NES/SNES` for 0 to 2, and it passes over `1-Line Comb`. The package has the names for NTSC only.
- The card writes, `counters`, `fwup check` and `shot` were not run again for this.

## Not confirmed

The package sends the following, but it has not been run on hardware, or only on firmware older than 1.99.26:

- Reads on any firmware but 1.99.21, 1.99.26, 1.99.34 and 1.99.37. The package accepts firmware from 1.99.0.
- The remote keys other than `menu`, `down` and `pwr`.
- `rt4k counters` on any firmware but 1.99.26 and 1.99.34: firmware 1.77.0 gave the same five lines to another serial client; no
  reply from any other firmware the package accepts was recorded.
- `rt4k fwup check` through the package with nothing staged: that reply was measured with a separate probe (see
  [Firmware on the card](#firmware-on-the-card)).
- `rt4k fwup go --apply` when the unit refuses it or the install fails: both have run against the fake only, whose replies
  are invented.
- A `prof save fail` over a profile that is there: the line was seen only for a folder that is not there.
- An `mv` over a file that the unit refuses, and a card with no space left.
- What happens when `put done` is lost: the package's abort frame then goes out after the unit's own timer has run, so
  the unit takes it for the start of a command line; whether the bare line ending that follows clears it was not
  measured.
- `osd2` on any firmware but 1.99.26, 1.99.34 and 1.99.37.
- What `osd2`'s `on` says: it was 0 in every state tried, and no other value has been seen. What `osk` means: it was 0
  in every state tried too.
- `rt4k vmeas` on any firmware but 1.99.26, 1.99.34 and 1.99.37, where nothing about it was measured; a block of more than 256 bytes,
  which the package reads in requests of 256 bytes and which was never seen; and `rt4k vmeas --source 1` and `2`,
  whose replies were seen only with another serial client.
- `rt4k mode`, `rt4k vmeas` and the trim rows through the package on the `MiSTer 480i` and `MiSTer Gen.` input modes:
  the package was run on the unit with the other two modes only. A mode other than the four read is given a number and
  no name or slot.
- `rt4k dv1` on any firmware but 1.99.26, 1.99.34 and 1.99.37: the word was read on one unit, and the offset was not
  measured on 1.99.21.
- `rt4k shot ... --sdr` on a capture of the input, and on one that is not HDR (which gets no copy): both were run on
  pictures the tests make only.
- That a poke is kept until `apply full`: not measured.
- That a core switch that loads a profile discards a `set` change: only an explicit `load` was seen to.
- The installer run from the Scripts menu of a MiSTer without Zaparoo: with Zaparoo turned off it was run over SSH.
- The ranges of the Input Crop trims: 2,500 presses to the right of Left Trim and Right Trim reached +2500 with no
  stop, and 2,500 presses to the left came back to +0 with no stop; the negative side was not reached, and Top and
  Bottom Trim were not walked. So there is no range to take and the sixteen trim rows are read-only.
- The pixel clock of the `MiSTer Gen.` input mode: it gave a rate that is not believable there, so the timing
  `rt4k vmeas` decodes for that mode is doubtful.
- That the mode number is the trim slot plus 110 for any input mode but the four read. Only 113, 120, 121 and 124 were
  seen, so any other number has no slot and no name.
- The trim slots of any input mode but the four read: they are not known, and those modes have no rows.
- The starting points of the four trim arrays, and so the slot numbers 3, 10, 11 and 14 of the four modes read: they
  were inferred from the spacing of `0x100` between the arrays, not seen. Only the offsets of the sixteen rows were
  seen to move.
- Whether the unit waits for the acknowledgement of a damaged or out-of-sequence response frame: if it does not, the
  abort the package then sends is late, swallows the next `get` of the retry, and the read fails with no reply instead
  of being asked for again.
- The colours of a confirm dialog, where `[Cancel]` and `[OK]` share a row: what the first colour byte of that row is,
  whether the page's cursor row stays `0x40` under it, and any dialog on 1.99.26. On 1.75.0, with another serial client,
  the selection moved bit `0x40` from one label's own cells to the other's. So what `rt4k osd` gives as `cursor` with a
  dialog up is not known: `null`, or the page's own row, is expected.
- The colour of the cursor's row on any firmware but 1.75.0 and 1.99.26, 1.99.21 included.
- The line an aborted `osd` or `osd2` transfer prints (the fake says `osd aborted` for both, as an assumption),
  and whether a line feed in the nonce of a late abort ends the unit's command line early.
- The ranges above, Refl. Inset's base and the trim rows were measured on firmware 1.99.26 only. Firmware 1.99.21 gets
  them because its settings-block layout line is the same as 1.99.26's, which is an inference, not a measurement;
  nothing was measured on 1.99.21 for them.
- Encoding on 1.99.21, whose menu had Off and On: a stored 1 is named `Y/C Separate` there too, and 2 and 3 were not tried.
- The RT4K CE: not tested at all.

The package does not send `i2cr` or `i2crb`. On 1.99.26 `i2cr 0x39 0x00` answered `I2C 0x39 reg 0x00 = 0xFF`, twice,
while `i2crb 0x39 0x00` with 1, 16 and 128 answered `I2C 0x39 reg 0x00 NAK after 0 bytes`; bare, each answers only
`usage: i2cr` or `usage: i2crb`. Read together, `i2cr` seems to print 0xFF for a chip that is not there (inferred).
