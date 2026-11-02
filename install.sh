#!/bin/sh
# Linux/macOS and Git Bash launcher; no sudo, global packages or shell profile edits.
set -eu
KAAL_ASSIST_ROOT=$(CDPATH= cd -P "$(dirname "$0")" && pwd)
if command -v python3 >/dev/null 2>&1; then
  exec python3 "$KAAL_ASSIST_ROOT/tools/install.py" "$@"
elif command -v python >/dev/null 2>&1; then
  exec python "$KAAL_ASSIST_ROOT/tools/install.py" "$@"
else
  echo "Kaal Assist needs Python 3.9 or newer. Install Python, then rerun this script." >&2
  exit 1
fi
