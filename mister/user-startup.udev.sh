# >>> party-line: udev >>>
# Rename the RetroTINK 4K's FT232R tty to /dev/rt4k-serial so Zaparoo's reader
# auto-detect leaves it alone. Must run BEFORE Zaparoo starts, so the installer
# puts this block right after the shebang. The loop covers an RT4K that
# enumerated before this script ran. Managed by party-line's install.sh --
# edits here are replaced.
if [ -f /media/fat/party-line/rt4k-serial.rules ]; then
    mkdir -p /run/udev/rules.d
    cp /media/fat/party-line/rt4k-serial.rules /run/udev/rules.d/99-rt4k-serial.rules
    udevadm control --reload
    for t in /sys/class/tty/ttyUSB*; do
        [ -e "$t" ] || continue
        if [ "$(cat "$t/device/../../idVendor" 2>/dev/null)" = "0403" ] && \
           [ "$(cat "$t/device/../../idProduct" 2>/dev/null)" = "6001" ]; then
            udevadm trigger --action=add "$t"
        fi
    done
fi
# <<< party-line: udev <<<
