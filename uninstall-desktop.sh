#!/usr/bin/env bash
# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
# Removes the Suncomm Control Center menu entry and command for the current user.
# Your settings in ~/.config/suncomm-ui are kept unless you run: ./uninstall-desktop.sh --all
set -euo pipefail
DEST="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons"
rm -f "$DEST/suncomm-control-center.desktop" "$ICON_DIR/suncomm-control-center.svg" "$HOME/.local/bin/suncomm-control-center"
# Older browser-mode launcher names, if present.
rm -f "$DEST/suncomm-ui.desktop" "$ICON_DIR/suncomm-ui.svg" "$HOME/.local/bin/suncomm-ui"
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$DEST" >/dev/null 2>&1 || true
if [ "${1:-}" = "--all" ]; then
  rm -rf "$HOME/.config/suncomm-ui"
  echo "Removed the launcher and your saved settings."
else
  echo "Removed the launcher. Settings in ~/.config/suncomm-ui were kept."
fi
echo "Delete this app folder to remove the app itself."
