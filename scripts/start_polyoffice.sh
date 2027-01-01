#!/usr/bin/env bash
# PolyOffice Studio — Cross-Platform Launcher (macOS / Linux)
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$SCRIPT_DIR"

if ! command -v python3 >/dev/null 2>&1; then
  echo "Error: Python 3.11+ is required to run PolyOffice Studio." >&2
  exit 1
fi

PY_VER="$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
echo "Starting PolyOffice Studio with Python ${PY_VER}..."
exec python3 -B -m polyoffice "$@"
