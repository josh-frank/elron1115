#!/usr/bin/env bash
# Run once (needs mkcert) to makes the Pi's certificate and copy it over.
#   ./make-cert.sh you@elron1115.local [repo folder on the Pi] [extra names or IPs...]
# The cert covers the address you give, localhost, and the Pi's current hostname and IPs.
# Run it again if any of those change.
set -euo pipefail

printf '\033[1;97;41m\n%s\n%s\n%s\n\033[0m\n' \
  '  ##############################################  ' \
  '  #  RUN THIS ON YOUR COMPUTER, NOT THE METER! #  ' \
  '  ##############################################  ' >&2

pi="${1:?usage: ./make-cert.sh user@elron1115.local [repo folder on the Pi] [extra names or IPs...]}"
dir="${2:-elron1115}"
extra=("${@:3}")
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

mkcert -install                       # trusts your root on THIS computer
# ask the Pi what it is called and which addresses it has right now (includes the USB gadget 10.x)
info="$(ssh "$pi" 'hostname; hostname -I' | tr -d '\r')"
{ read -r name; read -r -a ips || true; } <<< "$info"
names=("${pi#*@}" "$name.local" localhost 127.0.0.1 ::1 ${ips[@]+"${ips[@]}"} ${extra[@]+"${extra[@]}"})
mapfile -t names < <(printf '%s\n' "${names[@]}" | awk '!seen[$0]++')
mkcert -cert-file "$tmp/cert.pem" -key-file "$tmp/key.pem" "${names[@]}"
cp "$(mkcert -CAROOT)/rootCA.pem" "$tmp/"      # public half; rootCA-key.pem never leaves

ssh "$pi" "mkdir -p '$dir/certs' && chmod 700 '$dir/certs'"
scp "$tmp/cert.pem" "$tmp/key.pem" "$tmp/rootCA.pem" "$pi:$dir/certs/"
ssh -t "$pi" "sudo systemctl restart elron1115"

echo "Done. The cert is good for:"
for n in "${names[@]}"; do
  [[ $n == *:* ]] && n="[$n]"         # IPv6 needs brackets in a URL
  echo "  https://$n:8008/"
done
openssl x509 -in "$tmp/rootCA.pem" -noout -fingerprint -sha256
