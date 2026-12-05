# >>> party-line: watch >>>
# Load an RT4K profile when the running core changes, for the cores listed in
# /media/fat/party-line/dv1-map.ini. Starts one watcher in the background, and
# none if one is already running. Managed by party-line's install.sh --
# edits here are replaced.
# shellcheck disable=SC2009 # BusyBox on the MiSTer has no pgrep.
if [ -f /media/fat/party-line/rt4k ] && ! ps w | grep -q '[p]ython3 /media/fat/party-line/rt4k\.py watch$'; then
    (sh /media/fat/party-line/rt4k watch >/dev/null 2>&1 &)
fi
# <<< party-line: watch <<<
