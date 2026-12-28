#!/usr/bin/env bash
# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
# Starts Suncomm Control Center.
# Usage: ./run.sh                 desktop window (no local port)
#        ./run.sh --demo          desktop window in demo mode
#        ./run.sh --browser       browser mode on http://127.0.0.1:8790 (this computer only)
#        ./run.sh --browser --demo --port 8799
set -euo pipefail
HERE="$(cd -P "$(dirname "$0")" && pwd)"
cd "$HERE"
if [ "${1:-}" = "--browser" ]; then
  shift
  PY=python3
  [ -x "$HERE/.venv/bin/python" ] && PY="$HERE/.venv/bin/python"
  [ -x "$HERE/desktop-venv/bin/python" ] && PY="$HERE/desktop-venv/bin/python"
  exec "$PY" suncomm_ui.py --open "$@"
fi
exec ./SuncommControlCenter "$@"
