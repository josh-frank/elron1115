#!/usr/bin/env bash
# Run once on your own computer (needs mkcert). Makes the Pi's certificate and copies it over.
#   ./make-cert.sh you@elron1115.local [repo folder on the Pi]
set -euo pipefail
pi="${1:?usage: ./make-cert.sh user@elron1115.local [repo folder on the Pi]}"
dir="${2:-elron1115}"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

mkcert -install                       # trusts your root on THIS computer
mkcert -cert-file "$tmp/cert.pem" -key-file "$tmp/key.pem" elron1115.local
cp "$(mkcert -CAROOT)/rootCA.pem" "$tmp/"      # public half; rootCA-key.pem never leaves

ssh "$pi" "mkdir -p '$dir/certs' && chmod 700 '$dir/certs'"
scp "$tmp/cert.pem" "$tmp/key.pem" "$tmp/rootCA.pem" "$pi:$dir/certs/"
ssh -t "$pi" "sudo systemctl restart elron1115"

echo "Done: https://elron1115.local:8008/"
openssl x509 -in "$tmp/rootCA.pem" -noout -fingerprint -sha256
