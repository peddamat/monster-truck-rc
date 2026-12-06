#!/usr/bin/env bash
# Upload the car receiver to the ESP32-C3 SuperMini.
# Usage: ./scripts/deploy-car.sh [port]   (default: auto-detect)
# Requires: pip install mpremote
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/mpremote.sh

PORT="${1:-auto}"
CONNECT=(connect "$PORT")
[ "$PORT" = "auto" ] && CONNECT=()

"${MPREMOTE[@]}" ${CONNECT[@]+"${CONNECT[@]}"} fs cp car/rccar.py :rccar.py + fs cp car/webui.py :webui.py \
  + fs cp car/index.html :index.html + fs cp car/main.py :main.py + reset
echo "Car files uploaded. Open the REPL with: ${MPREMOTE[*]} ${CONNECT[*]} repl"
