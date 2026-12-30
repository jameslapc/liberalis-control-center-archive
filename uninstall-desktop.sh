#!/usr/bin/env bash
# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
# Removes the Liberalis Control Center menu entry and installed app for the current user.
# Your settings in ~/.config/liberalis-control-center are kept unless you run:
#   ./uninstall-desktop.sh --all
#   ./uninstall-desktop.sh --purge-config
set -euo pipefail
HERE="$(cd -P "$(dirname "$0")" && pwd)"
ARGS=()
for arg in "$@"; do
  case "$arg" in
    --all) ARGS+=(--purge-config) ;;
    *) ARGS+=("$arg") ;;
  esac
done
exec "$HERE/uninstall.sh" "${ARGS[@]+"${ARGS[@]}"}"
