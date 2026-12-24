#!/bin/sh
# build-installer.sh -- pack install.sh and what it installs into one file, dist/party-line.sh,
# to run from the MiSTer's Scripts menu. The same tree always gives the same bytes. Needs GNU tar.
set -eu

cd "$(dirname "$0")/.."
mkdir -p dist
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

tar --sort=name --mtime='2026-01-01 00:00:00Z' --owner=0 --group=0 --numeric-owner --mode='u=rwX,go=rX' \
    --format=ustar --exclude=__pycache__ --exclude=scripts-menu.sh \
    -cf "$work/payload.tar" install.sh LICENSE mister party_line
gzip -n -9 "$work/payload.tar"
{
    cat mister/scripts-menu.sh
    echo __PAYLOAD__
    base64 "$work/payload.tar.gz"
} >dist/party-line.sh
echo "built dist/party-line.sh"
