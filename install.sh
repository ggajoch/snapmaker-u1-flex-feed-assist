#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Install or update flex_feed_assist on a Snapmaker U1 with paxx12 Extended firmware.
# Run on the printer as root:
#   curl -fsSL https://raw.githubusercontent.com/ggajoch/snapmaker-u1-flex-feed-assist/main/install.sh | sh
# Uninstall: the same command with "| sh -s uninstall".
set -e
REF=${REF:-main}
URL=https://raw.githubusercontent.com/ggajoch/snapmaker-u1-flex-feed-assist/$REF/klipper
CFG=/home/lava/printer_data/config/extended
DIR=$CFG/flex_feed_assist
INC=$CFG/klipper/flex_feed_assist_include.cfg
EXTRAS=/home/lava/klipper/klippy/extras

[ "$(id -u)" = 0 ] || { echo "Run as root."; exit 1; }

if [ "$1" = uninstall ]; then
    rm -f "$EXTRAS/flex_feed_assist.py" "$EXTRAS/flex_feed_assist.cfg" "$INC"
    echo "Removed. Settings stay in $DIR. Run RESTART in Fluidd or Mainsail."
    exit 0
fi

[ -d "$CFG/klipper" ] || { echo "$CFG/klipper not found: paxx12 Extended firmware is required."; exit 1; }
[ -f "$EXTRAS/filament_feed.py" ] || { echo "$EXTRAS/filament_feed.py not found: not a Snapmaker U1?"; exit 1; }

get() {  # get <file> <destination>: download to a temporary file first, so a failed download changes nothing
    curl -fsSL "$URL/$1" -o "$2.tmp" && mv "$2.tmp" "$2"
}
mkdir -p "$DIR"
get flex_feed_assist.py "$DIR/flex_feed_assist.py"
[ -f "$DIR/flex_feed_assist.cfg" ] || get flex_feed_assist.cfg "$DIR/flex_feed_assist.cfg"  # keep user settings
get flex_feed_assist_include.cfg "$INC"
chown -R lava:lava "$DIR" "$INC"
chmod 644 "$DIR"/flex_feed_assist.* "$INC"  # root umask on the U1 is 077

ln -sf "$DIR/flex_feed_assist.py" "$EXTRAS/flex_feed_assist.py"
ln -sf "$DIR/flex_feed_assist.cfg" "$EXTRAS/flex_feed_assist.cfg"
touch /oem/.debug  # keeps the two links in klippy/extras over reboots

echo "Installed. Run RESTART in Fluidd or Mainsail when the printer is idle, then FLEX_FEED_ASSIST."
