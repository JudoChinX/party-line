#!/bin/sh
# install.sh -- install party-line onto a MiSTer, or remove it.
#
# Run on the MiSTer, as root, from a copy of this repository:
#
#   sh install.sh                  install the package and the udev rename
#   sh install.sh --with-watcher   also start the watcher at every boot
#   sh install.sh --uninstall      remove it all
#
# Everything lands in /media/fat/party-line/. The only file outside it that is
# touched is /media/fat/linux/user-startup.sh, which gets marked blocks: the
# udev rename directly after the shebang (it must run before Zaparoo starts)
# and, with --with-watcher, the watcher at the bottom. Re-running replaces the
# blocks rather than adding more, and blocks written by v1 (retrothink) are
# replaced too. user-startup.sh is backed up once, to
# user-startup.sh.party-line-bak, and --uninstall does not restore it.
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
CR="$(printf '\r')"
WATCH_RUNNING='[p]ython3 -m party_line watch'

# Every marker pair this installer writes or replaces: "<opening line>|<closing line>".
PAIRS='# >>> party-line: udev >>>|# <<< party-line: udev <<<
# >>> party-line: watch >>>|# <<< party-line: watch <<<
# >>> retrothink: rt4k-serial udev rule >>>|# <<< retrothink: rt4k-serial udev rule <<<
# >>> retrothink: DV1 fallback watcher >>>|# <<< retrothink: DV1 fallback watcher <<<'

TMP1="$STARTUP.party-line-tmp1.$$"
TMP2="$STARTUP.party-line-tmp2.$$"
WITH_WATCHER=0
UNINSTALL=0

usage() {
    sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//'
    exit 2
}

fail() {
    echo "install.sh: $*" >&2
    exit 1
}

# Succeed if FILE holds only whole blocks for the markers: each opening line is
# closed before the next, and no closing line stands alone.
blocks_whole() {
    awk -v s="$2" -v e="$3" -v cr="$CR" '
        { line = $0; sub(cr "$", "", line) }
        line == s { if (open) bad = 1; open = 1; next }
        line == e { if (!open) bad = 1; open = 0; next }
        END { exit (bad || open) ? 1 : 0 }' "$1"
}

# Print FILE without any block this installer writes or v1 wrote.
stripped() {
    script=""
    while IFS='|' read -r open close; do
        blocks_whole "$1" "$open" "$close" || fail "$1 has an unmatched '$open' or '$close' line; fix it by hand first"
        script="$script -e '/^$open$CR*\$/,/^$close$CR*\$/d'"
    done <<EOF
$PAIRS
EOF
    eval "sed $script \"\$1\""
}

stop_watcher() {
    if command -v pkill >/dev/null 2>&1; then
        pkill -f 'python3 -m party_line watch' || true
    else
        # shellcheck disable=SC2009 # BusyBox on the MiSTer has no pgrep.
        ps w | grep "$WATCH_RUNNING" | while read -r pid _; do
            kill "$pid" 2>/dev/null || true
        done
    fi
}

# Back up user-startup.sh once, then move the new file in whole.
replace_startup() {
    if [ -f "$STARTUP" ] && [ ! -e "$BACKUP" ]; then
        cp "$STARTUP" "$BACKUP"
    fi
    mv "$1" "$STARTUP"
}

uninstall() {
    if [ -f "$STARTUP" ]; then
        stripped "$STARTUP" >"$TMP1"
        replace_startup "$TMP1"
    fi
    if [ "$LIVE" -eq 1 ]; then
        stop_watcher
        rm -f /run/udev/rules.d/99-rt4k-serial.rules
    fi
    rm -rf "$DEST"
    echo "party-line removed from $FAT."
    [ "$LIVE" -eq 0 ] || echo "Reboot to restore the RT4K's /dev/ttyUSB name."
}

install_files() {
    mkdir -p "$DEST/party_line" "$FAT/linux"
    for f in "$HERE"/party_line/*.py; do
        cp "$f" "$DEST/party_line/"
    done
    for f in "$DEST"/party_line/*.py; do
        [ -e "$HERE/party_line/$(basename "$f")" ] || rm -f "$f"
    done
    cp "$HERE/mister/rt4k" "$HERE/mister/rt4k-serial.rules" "$DEST/"
    chmod 755 "$DEST/rt4k" 2>/dev/null || true
    if [ "$WITH_WATCHER" -eq 1 ]; then
        if [ -f "$DEST/dv1-map.ini" ]; then
            echo "keeping existing $DEST/dv1-map.ini"
        else
            cp "$HERE/mister/dv1-map.ini" "$DEST/"
        fi
    fi
}

# Build the whole new user-startup.sh in TMP1 and move it into place once.
install_startup() {
    if [ -f "$STARTUP" ]; then
        stripped "$STARTUP" >"$TMP2"
    else
        printf '#!/bin/sh\n' >"$TMP2"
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
    replace_startup "$TMP1"
}

go_live() {
    sh "$HERE/mister/user-startup.udev.sh" || true
    stop_watcher
    if [ "$WITH_WATCHER" -eq 1 ]; then
        (sh "$DEST/rt4k" watch >/dev/null 2>&1 &)
    fi
    if [ -e /dev/rt4k-serial ]; then
        echo "RT4K found at /dev/rt4k-serial. Try: sh $DEST/rt4k ver"
    else
        echo "RT4K not detected yet -- check it is powered and its USB data leg is in the MiSTer."
    fi
}

for arg in "$@"; do
    case "$arg" in
        --with-watcher) WITH_WATCHER=1 ;;
        --uninstall) UNINSTALL=1 ;;
        -h | --help) usage ;;
        *)
            echo "unknown argument: $arg" >&2
            usage
            ;;
    esac
done
[ "$UNINSTALL" -eq 0 ] || [ "$WITH_WATCHER" -eq 0 ] || usage

trap 'rm -f "$TMP1" "$TMP2"' EXIT
trap 'exit 1' HUP INT TERM

if [ "$UNINSTALL" -eq 1 ]; then
    uninstall
    exit 0
fi

[ -d "$FAT" ] || fail "$FAT not found -- is this a MiSTer?"
{ [ -d "$HERE/party_line" ] && [ -f "$HERE/mister/rt4k" ]; } || fail "run this from a copy of the party-line repository"
[ "$LIVE" -eq 0 ] || command -v python3 >/dev/null 2>&1 || fail "python3 not found"

install_files
install_startup
echo "installed to $DEST"
echo "user-startup.sh updated"
[ ! -e "$BACKUP" ] || echo "the original is in $BACKUP"
[ "$LIVE" -eq 0 ] || go_live
