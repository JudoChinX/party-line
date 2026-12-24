#!/bin/sh
# install.sh -- install party-line onto a MiSTer, or remove it.
#
# Run on the MiSTer, as root, from a copy of this repository:
#
#   sh install.sh                  install or update; a watcher stays as it was
#   sh install.sh --with-watcher   also start the watcher at every boot
#   sh install.sh --no-watcher     install or update, and take the watcher off
#   sh install.sh --uninstall      remove it, keeping any file it did not install
#
# Everything lands in /media/fat/party-line/, except the backup of user-startup.sh and, live,
# the udev rule in /run/udev/rules.d/. user-startup.sh in /media/fat/linux/ gets marked blocks: the
# udev rename directly after the shebang (it must run before Zaparoo starts)
# and, with --with-watcher, the watcher at the bottom. Re-running replaces the
# blocks rather than adding more, and blocks an earlier version wrote under the
# project's old name are replaced too. user-startup.sh is backed up once, to
# user-startup.sh.party-line-bak, and --uninstall does not restore it.
# --uninstall removes from /media/fat/party-line/ only what the installer put
# there. Anything else stays, such as replaced/, which holds copies of files
# replaced or removed on the RT4K's card. That folder cannot be the copy of the
# repository this is run from: such a copy is refused, and never deleted.
#
# PARTY_LINE_FAT=<dir> replaces /media/fat everywhere and skips the live steps
# (reloading udev, starting and stopping the watcher), for trying it out.
set -eu

FAT="${PARTY_LINE_FAT:-/media/fat}"
LIVE=1
[ -z "${PARTY_LINE_FAT:-}" ] || LIVE=0
DEST="$FAT/party-line"
STARTUP="$FAT/linux/user-startup.sh"
BACKUP="$STARTUP.party-line-bak"
HERE="$(cd "$(dirname "$0")" && pwd)"
# The wrapper's command line is kept this short on purpose: BusyBox `ps` truncates a long line, which would cut
# off ` watch` and hide a running watcher from the pattern below.
WATCH_RUNNING='[p]ython3 /media/fat/party-line/rt4k\.py watch$'
V1_WATCH_RUNNING='[ /][s]h [^ ]*/rt4k-dv1-watch\.sh$'
V1_INOTIFY_RUNNING='[i]notifywait -q -m -e close_write --format %f /tmp'

# Every marker pair this installer writes or replaces: "<opening line>|<closing line>".
PAIRS='# >>> party-line: udev >>>|# <<< party-line: udev <<<
# >>> party-line: watch >>>|# <<< party-line: watch <<<
# >>> retrothink: rt4k-serial udev rule >>>|# <<< retrothink: rt4k-serial udev rule <<<
# >>> retrothink: DV1 fallback watcher >>>|# <<< retrothink: DV1 fallback watcher <<<'

TMP1="$STARTUP.party-line-tmp1.$$"
TMP2="$STARTUP.party-line-tmp2.$$"
TMP3="$STARTUP.party-line-tmp3.$$"
TMP4="$STARTUP.party-line-tmp4.$$"
SYS_TTY=/sys/class/tty
WATCHER=keep
WITH_WATCHER=0
UNINSTALL=0
V1_WATCHER=0

usage() {
    sed -n '2,23p' "$0" | sed 's/^# \{0,1\}//'
    exit "${1:-2}"
}

fail() {
    echo "install.sh: $*" >&2
    exit 1
}

# Print the sed commands that delete every block of FILE, one range per block, or
# say why FILE cannot be trusted and fail. One pass both checks and chooses the
# lines, so what is deleted is exactly what was checked: a marker line is the
# marker text and at most one CR, only one block is open at a time, and each
# closing line closes the block that is open.
block_script() {
    PAIRS="$PAIRS" LC_ALL=C awk '
        function refuse(line, why) {
            printf "install.sh: %s: line %d: %s\n", FILENAME, line, why > "/dev/stderr"
            bad = 1
            exit 1
        }
        BEGIN {
            n = split(ENVIRON["PAIRS"], rows, "\n")
            for (i = 1; i <= n; i++) {
                split(rows[i], pair, "|")
                opens[pair[1]] = i
                closes[pair[2]] = i
            }
        }
        {
            line = $0
            if (substr(line, length(line), 1) == "\r") line = substr(line, 1, length(line) - 1)
        }
        line in opens {
            if (cur) refuse(NR, "a block opens inside the block opened at line " start "; fix it by hand first")
            cur = opens[line]
            start = NR
            next
        }
        line in closes {
            if (!cur) refuse(NR, "a closing marker with no opening one; fix it by hand first")
            if (closes[line] != cur) refuse(NR, "a closing marker for another block than the one opened at line " start "; fix it by hand first")
            print start "," NR "d"
            cur = 0
            last = NR
        }
        END {
            if (bad) exit 1
            if (cur) refuse(start, "a block that is never closed; fix it by hand first")
            if (last == NR) print "tail"
        }' "$1"
}

# True if FILE is not empty and its last byte is not a newline.
lacks_newline() {
    [ -s "$1" ] && [ -n "$(tail -c 1 "$1")" ]
}

# Drop the final newline of FILE, if it ends in one.
drop_newline() {
    if [ -s "$1" ] && [ -z "$(tail -c 1 "$1")" ]; then
        head -c "$(($(wc -c <"$1") - 1))" "$1" >"$TMP4"
        mv "$TMP4" "$1"
    fi
}

# Write FILE without any block this installer writes or v1 wrote to DEST. A
# block at the very end of a file whose last line had no newline was written
# without one, so that the line before it keeps the newline it never had:
# stripping gives the original bytes back.
strip_into() {
    # BusyBox's awk and sed end a line at a NUL, GNU's do not, so the lines one
    # chooses would not be the lines the other deletes.
    [ "$(wc -c <"$1")" -eq "$(tr -d '\000' <"$1" | wc -c)" ] || fail "$1 contains a NUL byte; not editing it"
    script="$(block_script "$1")" || exit 1
    ends_file=0
    case "$script" in
        *tail)
            ends_file=1
            script="${script%tail}"
            ;;
    esac
    if [ -n "$script" ]; then
        sed "$script" "$1" >"$2"
    else
        cat "$1" >"$2"
    fi
    if [ "$ends_file" -eq 1 ] && lacks_newline "$1"; then
        drop_newline "$2"
    fi
}

# Succeed if a process matches PATTERN: a bracketed one such as '[p]ython3 ...',
# which cannot match the grep that looks for it. BusyBox has no pgrep.
is_running() {
    # shellcheck disable=SC2009 # BusyBox on the MiSTer has no pgrep.
    ps w | grep -q "$1"
}

# Kill every process matching PATTERN (see is_running).
stop_process() {
    # shellcheck disable=SC2009 # BusyBox on the MiSTer has no pgrep.
    ps w | grep "$1" | while read -r pid _; do
        kill "$pid" 2>/dev/null || true
    done
}

# Wait up to 5 s, polling once a second, for PATTERN's processes to be gone.
wait_gone() {
    waited=0
    while is_running "$1"; do
        [ "$waited" -lt 5 ] || return 1
        waited=$((waited + 1))
        sleep 1
    done
}

stop_watcher() {
    stop_process "$WATCH_RUNNING"
}

# The earlier version's watcher is a shell loop and an inotifywait child; its
# block going from user-startup.sh does not stop either.
stop_v1_watcher() {
    if is_running "$V1_WATCH_RUNNING" || is_running "$V1_INOTIFY_RUNNING"; then
        stop_process "$V1_WATCH_RUNNING"
        stop_process "$V1_INOTIFY_RUNNING"
        echo "stopped the earlier version's watcher, which was still running"
    fi
}

# Keep the first user-startup.sh this installer sees; install only, so the
# backup is the user's own file and never one that already holds our blocks.
back_up() {
    if [ -f "$STARTUP" ] && [ ! -e "$BACKUP" ]; then
        cp "$STARTUP" "$TMP3"
        mv "$TMP3" "$BACKUP"
    fi
}

# Move the new file in whole. FAT keeps no journal, so what was written is
# flushed first and the rename after: a power cut then leaves the old file or
# the new one, not an empty one.
replace_startup() {
    sync
    mv "$1" "$STARTUP"
    sync
}

# True if the folder installed to is itself a copy of the repository: nothing
# this installer puts there is called install.sh.
is_a_copy() {
    [ -e "$DEST/install.sh" ]
}

# Remove the files this installer puts in the folder, and the folder if nothing
# else is in it. Whatever else is there is not ours to delete: replaced/ may
# hold the only copy of what was on the RT4K's card, and a copy of the
# repository is left whole.
remove_folder() {
    if is_a_copy; then
        echo "kept $DEST: it is a copy of the repository, not only what was installed"
        return
    fi
    if [ -f "$DEST/dv1-map.ini" ]; then
        echo "removing $DEST/dv1-map.ini"
    fi
    rm -f "$DEST/rt4k" "$DEST/rt4k.py" "$DEST/rt4k-serial.rules" "$DEST/dv1-map.ini" "$DEST"/party_line/*.py
    rm -rf "$DEST/party_line/__pycache__"
    # rmdir removes only an empty folder.
    for folder in "$DEST/party_line" "$DEST/replaced" "$DEST"; do
        rmdir "$folder" 2>/dev/null || true
    done
    if [ -d "$DEST/replaced" ]; then
        echo "kept $DEST/replaced: it holds files that were replaced or removed on the RT4K's card"
    fi
    for entry in "$DEST"/* "$DEST"/.[!.]* "$DEST"/..?*; do
        if [ -e "$entry" ] && [ "$entry" != "$DEST/replaced" ]; then
            echo "kept $entry: the installer did not put it there"
        fi
    done
}

uninstall() {
    if [ -f "$STARTUP" ]; then
        strip_into "$STARTUP" "$TMP1"
        replace_startup "$TMP1"
    fi
    if [ "$LIVE" -eq 1 ]; then
        stop_watcher
        [ "$V1_WATCHER" -eq 0 ] || stop_v1_watcher
        rm -f /run/udev/rules.d/99-rt4k-serial.rules
    fi
    remove_folder
    echo "party-line removed from $FAT."
    [ "$LIVE" -eq 0 ] || echo "Reboot to restore the RT4K's /dev/ttyUSB name."
}

install_files() {
    mkdir -p "$DEST/party_line"
    for f in "$HERE"/party_line/*.py; do
        cp "$f" "$DEST/party_line/"
    done
    for f in "$DEST"/party_line/*.py; do
        [ -e "$HERE/party_line/$(basename "$f")" ] || rm -f "$f"
    done
    cp "$HERE/mister/rt4k" "$HERE/mister/rt4k.py" "$HERE/mister/rt4k-serial.rules" "$DEST/"
    chmod 755 "$DEST/rt4k" 2>/dev/null || true
    if [ "$WITH_WATCHER" -eq 1 ]; then
        if [ -f "$DEST/dv1-map.ini" ]; then
            echo "keeping existing $DEST/dv1-map.ini"
        else
            cp "$HERE/mister/dv1-map.ini" "$DEST/"
        fi
    fi
}

# Build the whole new user-startup.sh in TMP1; nothing else is touched.
build_startup() {
    lacks=0
    if [ -f "$STARTUP" ]; then
        strip_into "$STARTUP" "$TMP2"
    else
        printf '#!/bin/sh\n' >"$TMP2"
    fi
    if lacks_newline "$TMP2"; then
        lacks=1
    fi
    if head -n 1 "$TMP2" | grep -q '^#!'; then
        printf '%s\n' "$(head -n 1 "$TMP2")" >"$TMP1"
        cat "$HERE/mister/user-startup.udev.sh" >>"$TMP1"
        tail -n +2 "$TMP2" >>"$TMP1"
    else
        cat "$HERE/mister/user-startup.udev.sh" "$TMP2" >"$TMP1"
    fi
    if [ "$WITH_WATCHER" -eq 1 ]; then
        # A last line without its newline would swallow the opening marker.
        [ -z "$(tail -c 1 "$TMP1")" ] || printf '\n' >>"$TMP1"
        cat "$HERE/mister/user-startup.watch.sh" >>"$TMP1"
    fi
    # Our block now ends the file: it gives up the newline the user's last line lacked.
    if [ "$lacks" -eq 1 ]; then
        case "$(tail -n 1 "$TMP1")" in
            "# <<< party-line: "*) drop_newline "$TMP1" ;;
        esac
    fi
}

# Say so if more than one FT232R is plugged in: the udev rule cannot tell them apart.
warn_second_adapter() {
    found=0
    for t in "$SYS_TTY"/ttyUSB*; do
        if [ "$(cat "$t/device/../../idVendor" 2>/dev/null)" = "0403" ] && \
            [ "$(cat "$t/device/../../idProduct" 2>/dev/null)" = "6001" ]; then
            found=$((found + 1))
        fi
    done
    if [ "$found" -gt 1 ]; then
        echo "WARNING: $found USB serial devices use the RT4K's chip (FT232R, 0403:6001). Party Line cannot tell them"
        echo "apart, and both would be renamed to /dev/rt4k-serial. Unplug the other one and reboot."
    fi
}

go_live() {
    sh "$HERE/mister/user-startup.udev.sh" || true
    stop_watcher
    [ "$V1_WATCHER" -eq 0 ] || stop_v1_watcher
    if [ "$WITH_WATCHER" -eq 1 ]; then
        # The old watcher may still be exiting; never run two.
        if wait_gone "$WATCH_RUNNING"; then
            # In a session of its own: everything else a script leaves running is killed with the Scripts menu's console.
            (setsid sh "$DEST/rt4k" watch >/dev/null 2>&1 &)
        else
            echo "the old watcher is still running; not starting another. Reboot, or run this again."
        fi
    fi
    warn_second_adapter
    if [ -e /dev/rt4k-serial ]; then
        echo "RT4K found at /dev/rt4k-serial. Try: sh $DEST/rt4k ver"
    else
        echo "RT4K not detected yet -- check it is powered and its USB data leg is in the MiSTer."
    fi
}

for arg in "$@"; do
    case "$arg" in
        --with-watcher) WATCHER=yes ;;
        --no-watcher) WATCHER=no ;;
        --uninstall) UNINSTALL=1 ;;
        -h | --help) usage 0 ;;
        *)
            echo "unknown argument: $arg" >&2
            usage
            ;;
    esac
done
[ "$UNINSTALL" -eq 0 ] || [ "$WATCHER" = keep ] || usage

rm -f "$STARTUP".party-line-tmp[1-4].*
if [ -f "$STARTUP" ] && grep -q '^# >>> retrothink: DV1 fallback watcher >>>' "$STARTUP"; then
    V1_WATCHER=1
fi
# An update must not quietly turn the watcher off. The marker line may end in a CR, as block_script allows.
if [ "$WATCHER" = keep ] && [ -f "$STARTUP" ] &&
    tr -d '\r' <"$STARTUP" | grep -q '^# >>> party-line: watch >>>$'; then
    WATCHER=yes
fi
[ "$WATCHER" != yes ] || WITH_WATCHER=1
trap 'rm -f "$TMP1" "$TMP2" "$TMP3" "$TMP4"' EXIT
trap 'exit 1' HUP INT TERM

if [ "$UNINSTALL" -eq 1 ]; then
    uninstall
    exit 0
fi

[ -d "$FAT" ] || fail "$FAT not found -- is this a MiSTer?"
{ [ -d "$HERE/party_line" ] && [ -f "$HERE/mister/rt4k" ] && [ -f "$HERE/mister/rt4k.py" ]; } || fail "run this from a copy of the party-line repository"
[ "$LIVE" -eq 0 ] || command -v python3 >/dev/null 2>&1 || fail "python3 not found"

! is_a_copy || fail "$DEST is a copy of the repository, and the package is installed to that folder. Rename the copy and run it from there: mv $DEST $DEST-src && sh $DEST-src/install.sh"

mkdir -p "$FAT/linux"
build_startup
back_up
install_files
replace_startup "$TMP1"
echo "installed Party Line $(sed -n "s/^__version__ = '\(.*\)'$/\1/p" "$DEST/party_line/__init__.py") to $DEST"
[ "$WITH_WATCHER" -eq 0 ] || echo "the watcher starts at every boot; --no-watcher takes it off"
echo "user-startup.sh updated"
[ ! -e "$BACKUP" ] || echo "the original is in $BACKUP"
[ "$LIVE" -eq 0 ] || go_live
