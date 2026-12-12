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
sudo apt-get update
sudo apt-get install -y tmux i2c-tools python3-venv

# I2C: enable the interface (0 means "enable") and let the service user access it
sudo raspi-config nonint do_i2c 0
sudo usermod -aG i2c "$RUN_USER"

# smbus2, inside the venv the service activates
[ -x "$DIR/.venv/bin/python" ] || python3 -m venv "$DIR/.venv"
"$DIR/.venv/bin/python" -m pip install smbus2
"$DIR/.venv/bin/python" -c 'import smbus2, tomllib' || die "need smbus2 and Python 3.11+"

TMP="$(mktemp)"
trap 'rm -f "$TMP"' EXIT
sed -e "s|^User=.*|User=$RUN_USER|" -e "s|/home/pi/elron1115|$DIR|g" "$SRC" > "$TMP"

# stop the old one first, so an active recording gets saved
if systemctl is-active --quiet elron1115; then sudo systemctl stop elron1115; fi

sudo install -m 644 "$TMP" "$DEST"

# let the menu's "shut down pi" button power off without a password: that one command only
echo "$RUN_USER ALL=(root) NOPASSWD: /usr/bin/systemctl poweroff" > "$TMP"
sudo visudo -cf "$TMP"                      # a broken sudoers file can lock you out of sudo
sudo install -m 440 -o root -g root "$TMP" /etc/sudoers.d/elron1115
sudo systemctl daemon-reload
sudo systemctl enable elron1115
sudo systemctl restart elron1115

echo "installed $DEST (user $RUN_USER, folder $DIR). Rebooting..."
sync
sudo reboot