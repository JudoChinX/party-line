#!/bin/sh
# release-notes.sh -- print one version's section of CHANGELOG.md, for its GitHub Release.
#
#   sh utils/release-notes.sh 0.7.0
#
# A release page shows every line end as a line break, so an item's wrapped lines are joined into one.
set -eu

[ "$#" -eq 1 ] || { echo "usage: sh utils/release-notes.sh VERSION" >&2; exit 2; }
cd "$(dirname "$0")/.."

awk -v version="$1" '
    function flush() { if (text != "") print text; text = "" }
    index($0, "## [" version "]") == 1 { found = 1; next }
    !found { next }
    /^## \[/ { exit }
    /^[[:space:]]*$/ { flush(); if (printed) blank = 1; next }
    {
        if (blank) { flush(); print ""; blank = 0 }
        printed = 1
        if (text == "" || /^#/ || /^ *- /) { flush(); text = $0 }
        else { sub(/^ +/, ""); text = text " " $0 }
    }
    END {
        flush()
        if (!printed) { print "release-notes.sh: CHANGELOG.md has no notes for " version > "/dev/stderr"; exit 1 }
    }' CHANGELOG.md
