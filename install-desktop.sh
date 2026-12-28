#!/usr/bin/env bash
# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
# Adds Suncomm Control Center to the current user's application menu.
# No administrator rights needed. Settings stay in ~/.config/suncomm-ui.
set -euo pipefail
APP_DIR="$(dirname "$(readlink -f "$0")")"
if [ ! -f "$APP_DIR/CHANGELOG.md" ]; then
  echo "CHANGELOG.md is missing from this app folder." >&2
  exit 1
fi
DEST="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons"
BIN_DIR="$HOME/.local/bin"
mkdir -p "$DEST" "$ICON_DIR" "$BIN_DIR"
chmod +x "$APP_DIR/run.sh" "$APP_DIR/SuncommControlCenter" "$APP_DIR/desktop_app.py" "$APP_DIR/suncomm_ui.py"
ln -sf "$APP_DIR/SuncommControlCenter" "$BIN_DIR/suncomm-control-center"
# The icon comes from branding.json (logo_file), so each edition uses its own.
LOGO_FILE="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("logo_file", "brand/router-icon.svg"))' "$APP_DIR/branding.json" 2>/dev/null || echo brand/router-icon.svg)"
ICON="$APP_DIR/static/$LOGO_FILE"
[ -f "$ICON" ] || ICON="$APP_DIR/static/brand/router-icon.svg"
cp "$ICON" "$ICON_DIR/suncomm-control-center.svg"
cat > "$DEST/suncomm-control-center.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=Suncomm Control Center
Comment=Signal, aiming, bands, devices, SIM and passthrough for the Suncomm O8 Ultra
Exec=$APP_DIR/SuncommControlCenter
Icon=$ICON_DIR/suncomm-control-center.svg
Terminal=false
Categories=Network;
Keywords=suncomm;5g;modem;router;
DESK
chmod 644 "$DEST/suncomm-control-center.desktop"
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$DEST" >/dev/null 2>&1 || true
echo "Installed launcher: $DEST/suncomm-control-center.desktop"
echo "Installed command: $BIN_DIR/suncomm-control-center"
