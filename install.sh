#!/usr/bin/env bash
# Install elron1115 as a boot service, then reboot.
# Run from anywhere as your normal user:  bash install.sh   (keep this file in the repo folder)
set -euo pipefail

RUN_USER="${SUDO_USER:-$(id -un)}"
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$DIR/elron1115.service.example"
DEST=/etc/systemd/system/elron1115.service

die() { echo "error: $*" >&2; exit 1; }

[ "$RUN_USER" != root ] || die "run as your normal user, not root"
[ -f "$SRC" ] || die "$SRC not found"
[[ "$DIR" =~ ^[A-Za-z0-9_./-]+$ ]] || die "unsupported characters in path: $DIR"
[ -f "$DIR/.venv/bin/activate" ] || die "no venv. Create it with:
  python3 -m venv $DIR/.venv && $DIR/.venv/bin/pip install smbus2"

sudo apt-get update
sudo apt-get install -y tmux

sudo raspi-config nonint do_i2c 0

TMP="$(mktemp)"
trap 'rm -f "$TMP"' EXIT
sed -e "s|^User=.*|User=$RUN_USER|" -e "s|/home/pi/elron1115|$DIR|g" "$SRC" > "$TMP"

# stop the old one first, so an active recording gets saved
if systemctl is-active --quiet elron1115; then sudo systemctl stop elron1115; fi

sudo install -m 644 "$TMP" "$DEST"
sudo systemctl daemon-reload
sudo systemctl enable elron1115
sudo systemctl restart elron1115

echo "installed $DEST (user $RUN_USER, folder $DIR). Rebooting..."
sync
sudo reboot
