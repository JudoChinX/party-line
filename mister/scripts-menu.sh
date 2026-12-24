#!/bin/sh
# party-line.sh -- install or update Party Line on a MiSTer.
#
# Copy this one file to the Scripts folder of the MiSTer's card and run it from
# the MiSTer's Scripts menu. Run it again, or a newer one, to update. Over SSH
# it takes the options of install.sh, which is packed inside it:
#
#   sh /media/fat/Scripts/party-line.sh --help
#
# It downloads nothing: the whole package follows the marker line below.
# Built by utils/build-installer.sh.
set -eu

# The Scripts menu's console can close as soon as this ends, so leave the messages up for a while. Not until a key is
# pressed: the MiSTer can hold every keyboard while a script runs. Over SSH there is nothing to wait for.
hold_console() {
    case "$(tty)" in
        /dev/tty[0-9]*)
            printf '\nThis closes in 15 seconds.\n'
            sleep 15
            ;;
    esac
}

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
trap 'exit 1' HUP INT TERM

sed '1,/^__PAYLOAD__$/d' "$0" | base64 -d >"$work/payload.tar.gz" 2>/dev/null || true
if ! gzip -t "$work/payload.tar.gz" 2>/dev/null; then
    echo "party-line.sh: this file is damaged or cut short; download it again." >&2
    hold_console
    exit 1
fi
mkdir "$work/party-line"
tar -xzf "$work/payload.tar.gz" -C "$work/party-line"
code=0
sh "$work/party-line/install.sh" "$@" || code=$?
hold_console
exit "$code"
