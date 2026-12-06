#!/usr/bin/env bash
# Upload the ESP-NOW transmitter to the CyberBrick remote's Core.
# Back up the remote's original boot.py before the first run:
#   mpremote fs cp :boot.py controller/boot.original.py
# Usage: ./scripts/deploy-controller.sh [port]   (default: auto-detect)
# Requires: pip install mpremote
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/mpremote.sh

PORT="${1:-auto}"
CONNECT=(connect "$PORT")
[ "$PORT" = "auto" ] && CONNECT=()

if grep -q 'xaa\\xbb\\xcc' controller/tx.py; then
  echo "controller/tx.py still has the placeholder MAC; set receiver*_mac first." >&2
  exit 1
fi

"${MPREMOTE[@]}" ${CONNECT[@]+"${CONNECT[@]}"} fs cp controller/tx.py :tx.py + fs cp controller/boot.py :boot.py + reset
echo "Controller files uploaded."
