#!/usr/bin/env bash
# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
# Remove the current-user install of Liberalis Control Center.
# Settings in ~/.config/liberalis-control-center are kept unless you pass --purge-config.
#
#   ./uninstall.sh
#   ./uninstall.sh --purge-config
set -euo pipefail

die() {
  echo "Error: $*" >&2
  exit 1
}

if [ "$(id -u)" -eq 0 ]; then
  die "Please run this uninstaller as your normal user, without sudo or root."
fi

PURGE=0
for arg in "$@"; do
  case "$arg" in
    --purge-config|--all) PURGE=1 ;;
    -h|--help)
      echo "Usage: uninstall.sh [--purge-config]"
      echo "Removes the installed app. Settings stay unless --purge-config is given."
      exit 0
      ;;
    *)
      die "Unknown option: $arg (try --help)"
      ;;
  esac
done

os_name() {
  uname -s
}

linux_install_dir() {
  echo "${XDG_DATA_HOME:-$HOME/.local/share}/liberalis-control-center"
}

macos_install_dir() {
  echo "$HOME/Library/Application Support/LiberalisControlCenter"
}

removed=0
MARKER_NAME=".liberalis-control-center-install"

remove_path() {
  local p=$1
  if [ -e "$p" ] || [ -L "$p" ]; then
    rm -rf "$p"
    echo "Removed $p"
    removed=1
  fi
}

remove_install_dir() {
  local d=$1
  if [ ! -d "$d" ]; then
    return 0
  fi
  if [ ! -f "$d/$MARKER_NAME" ]; then
    die "Refusing to delete $d because it is not a Liberalis Control Center install
(missing $MARKER_NAME)."
  fi
  remove_path "$d"
}

# Linux menu entry, icon, and CLI symlink.
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons"
remove_path "$APP_DIR/liberalis-control-center.desktop"
remove_path "$ICON_DIR/liberalis-control-center.svg"
remove_path "$HOME/.local/bin/liberalis-control-center"
# Previous app name, if a leftover install is still present.
remove_path "$APP_DIR/suncomm-control-center.desktop"
remove_path "$ICON_DIR/suncomm-control-center.svg"
remove_path "$HOME/.local/bin/suncomm-control-center"
# Older browser-mode launcher names, if present.
remove_path "$APP_DIR/suncomm-ui.desktop"
remove_path "$ICON_DIR/suncomm-ui.svg"
remove_path "$HOME/.local/bin/suncomm-ui"

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$APP_DIR" >/dev/null 2>&1 || true
fi

# macOS clickable app bundle.
remove_path "$HOME/Applications/Liberalis Control Center.app"
remove_path "$HOME/Applications/Suncomm Control Center.app"

# Installed app files and the isolated virtual environment.
remove_install_dir "$(linux_install_dir)"
remove_install_dir "$(macos_install_dir)"

remove_legacy_install_dir() {
  local d=$1
  if [ ! -d "$d" ]; then
    return 0
  fi
  if [ ! -f "$d/.suncomm-control-center-install" ]; then
    return 0
  fi
  remove_path "$d"
}

remove_legacy_install_dir "${XDG_DATA_HOME:-$HOME/.local/share}/suncomm-control-center"
remove_legacy_install_dir "$HOME/Library/Application Support/SuncommControlCenter"

if [ "$PURGE" -eq 1 ]; then
  remove_path "$HOME/.config/liberalis-control-center"
  remove_path "$HOME/.config/suncomm-ui"
  echo "Removed saved settings in ~/.config/liberalis-control-center."
else
  echo "Saved settings in ~/.config/liberalis-control-center were kept."
  echo "To delete them too, run: uninstall.sh --purge-config"
fi

if [ "$removed" -eq 0 ]; then
  echo "Nothing else to remove. Liberalis Control Center does not appear to be installed."
else
  echo "Liberalis Control Center has been uninstalled."
fi
