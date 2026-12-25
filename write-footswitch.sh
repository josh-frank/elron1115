#!/usr/bin/env bash
# Program a PCsensor foot switch for elron1115: pedal 1 = w, pedal 2 = c (rgerganov/footswitch, Linux).
# Usage: ./write-footswitch.sh <serial | vendor:product | usb-port>
set -euo pipefail
SYSFS=${SYSFS:-/sys/bus/usb/devices}
SUPPORTED=" 0c45:7403 0c45:7404 413d:2107 1a86:e026 3553:b001 "

die() { echo "error: $*" >&2; exit 1; }
read_attr() { cat "$1" 2>/dev/null || true; }

[ $# -eq 1 ] || die "usage: $0 <serial | vendor:product | usb-port>"
want=$1
found=() match=""
for d in "$SYSFS"/*; do
  [ -r "$d/idVendor" ] || continue
  id="$(read_attr "$d/idVendor"):$(read_attr "$d/idProduct")"
  [[ $SUPPORTED == *" $id "* ]] || continue
  serial=$(read_attr "$d/serial"); port=${d##*/}
  found+=("$id port=$port serial=${serial:-none}")
  if [[ $want == "$serial" || ${want,,} == "$id" || $want == "$port" ]]; then match=$id; fi
done

list() { [ ${#found[@]} -eq 0 ] || printf '  %s\n' "${found[@]}" >&2; }
[ -n "$match" ] || { list; die "no supported foot switch matches '$want'"; }
# footswitch opens the first supported device, so there must be only one.
[ ${#found[@]} -eq 1 ] || { list; die "unplug the other foot switches first"; }
command -v footswitch >/dev/null || die "footswitch is not installed (github.com/rgerganov/footswitch)"

SUDO=""; [ "$(id -u)" -eq 0 ] || SUDO=sudo
$SUDO footswitch -1 -k w -2 -k c
$SUDO footswitch -r
