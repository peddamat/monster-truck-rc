# Sourced by the deploy scripts. Sets MPREMOTE to a working mpremote command:
# the mpremote executable if it's on PATH, otherwise "<python> -m mpremote"
# (pip --user installs often aren't on PATH, e.g. on Windows / Git Bash).

MPREMOTE=()
if command -v mpremote >/dev/null 2>&1; then
  MPREMOTE=(mpremote)
else
  for py in py python3 python; do
    if command -v "$py" >/dev/null 2>&1 && "$py" -m mpremote version >/dev/null 2>&1; then
      MPREMOTE=("$py" -m mpremote)
      break
    fi
  done
fi

if [ ${#MPREMOTE[@]} -eq 0 ]; then
  echo "mpremote not found. Install it with:  python -m pip install --user mpremote" >&2
  echo "  (on Windows:  py -m pip install --user mpremote)" >&2
  exit 1
fi
