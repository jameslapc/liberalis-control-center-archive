#!/usr/bin/env bash
# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
# Install Suncomm Control Center for the current user on Linux or macOS.
# No administrator rights needed. Safe to re-run. Never touches ~/.config/suncomm-ui.
#
# From a clone or unzipped folder:
#   ./install.sh
# One-line install:
#   curl -fsSL https://raw.githubusercontent.com/jameslapc/suncomm-control-center/main/install.sh | bash
set -euo pipefail

APP_NAME="Suncomm Control Center"
APP_ID="suncomm-control-center"
REPO_URL="https://github.com/jameslapc/suncomm-control-center.git"
TARBALL_URL="https://github.com/jameslapc/suncomm-control-center/archive/refs/heads/main.tar.gz"
MIN_PY_MAJOR=3
MIN_PY_MINOR=10

DOWNLOAD_TMP=""

cleanup() {
  if [ -n "${DOWNLOAD_TMP}" ] && [ -d "${DOWNLOAD_TMP}" ]; then
    rm -rf "${DOWNLOAD_TMP}"
  fi
}
trap cleanup EXIT

die() {
  echo "Error: $*" >&2
  exit 1
}

info() {
  echo "$*"
}

need_cmd() {
  command -v "$1" >/dev/null 2>&1
}

# Portable directory of this script (Linux readlink -f is missing on macOS).
script_dir() {
  local src=$1
  local dir
  while [ -L "$src" ]; do
    dir=$(cd -P "$(dirname "$src")" && pwd)
    src=$(readlink "$src")
    case "$src" in
      /*) ;;
      *) src="$dir/$src" ;;
    esac
  done
  cd -P "$(dirname "$src")" && pwd
}

os_name() {
  uname -s
}

linux_install_dir() {
  echo "${XDG_DATA_HOME:-$HOME/.local/share}/suncomm-control-center"
}

macos_install_dir() {
  echo "$HOME/Library/Application Support/SuncommControlCenter"
}

install_dir() {
  case "$(os_name)" in
    Darwin) macos_install_dir ;;
    *) linux_install_dir ;;
  esac
}

refuse_root() {
  if [ "$(id -u)" -eq 0 ]; then
    die "Please run this installer as your normal user, without sudo or root.
The app installs into your home folder and does not need administrator rights."
  fi
}

python_ok() {
  local py=$1
  "$py" -c "import sys; raise SystemExit(0 if sys.version_info >= (${MIN_PY_MAJOR}, ${MIN_PY_MINOR}) else 1)" >/dev/null 2>&1
}

find_python() {
  local candidate
  for candidate in python3 python; do
    if need_cmd "$candidate" && python_ok "$candidate"; then
      echo "$candidate"
      return 0
    fi
  done
  return 1
}

python_hint() {
  cat <<'EOF'
Python 3.10 or newer is required, but it was not found.

Install Python 3.10+ and run this installer again:
  Debian / Ubuntu:  install the python3 and python3-venv packages
  Fedora:           install the python3 package
  Arch Linux:       install the python package
  macOS:            install Python from https://www.python.org/downloads/
                    or with Homebrew: brew install python
EOF
}

venv_hint() {
  cat <<'EOF'
Python was found, but the venv module is missing, so an isolated environment
cannot be created.

  Debian / Ubuntu:  install the python3-venv package
  Fedora:           python3 already includes venv on most installs
  Arch Linux:       python includes venv
  macOS:            reinstall Python from https://www.python.org/downloads/
EOF
}

gui_hint() {
  cat <<'EOF'
The native desktop window toolkit was not found. The app is installed and will
open in your browser on this computer instead (http://127.0.0.1:8790).

To enable the desktop window later, install the WebKit / GTK packages for your
system, then start Suncomm Control Center again:

  Debian / Ubuntu:
    python3-gi gir1.2-webkit2-4.1 gir1.2-gtk-3.0
  Fedora:
    python3-gobject gtk3 webkit2gtk4.1
  Arch Linux:
    python-gobject webkit2gtk-4.1 gtk3

You can also start browser mode yourself:
  suncomm-control-center --browser
EOF
}

is_source_tree() {
  [ -f "$1/suncomm_ui.py" ] && [ -f "$1/desktop_app.py" ] && [ -d "$1/static" ]
}

is_frozen_binary() {
  local f=$1
  [ -f "$f" ] || return 1
  local hdr
  hdr=$(head -c 2 "$f" 2>/dev/null || true)
  [ "$hdr" != "#!" ]
}

download_source() {
  DOWNLOAD_TMP=$(mktemp -d "${TMPDIR:-/tmp}/suncomm-install.XXXXXX")
  info "Downloading Suncomm Control Center..."
  if need_cmd curl; then
    curl -fsSL "$TARBALL_URL" | tar -xz -C "$DOWNLOAD_TMP" || die "Could not download the app from GitHub.
If the repository is private, clone it first and run ./install.sh from that folder."
  elif need_cmd wget; then
    wget -qO- "$TARBALL_URL" | tar -xz -C "$DOWNLOAD_TMP" || die "Could not download the app from GitHub.
If the repository is private, clone it first and run ./install.sh from that folder."
  else
    die "Need curl or wget to download the app, or run ./install.sh from a cloned folder."
  fi
  local found=""
  local candidate
  while IFS= read -r candidate; do
    found=$candidate
    break
  done <<EOF
$(find "$DOWNLOAD_TMP" -maxdepth 3 -name suncomm_ui.py -print)
EOF
  [ -n "$found" ] || die "The downloaded archive did not contain the app files."
  SOURCE_DIR=$(cd -P "$(dirname "$found")" && pwd)
}

resolve_source() {
  SOURCE_DIR=""
  local self=${BASH_SOURCE[0]:-}
  if [ -n "$self" ] && [ -f "$self" ]; then
    local here
    here=$(script_dir "$self")
    if is_source_tree "$here"; then
      SOURCE_DIR=$here
      INSTALL_MODE=source
      return 0
    fi
    if is_frozen_binary "$here/SuncommControlCenter" || is_frozen_binary "$here/SuncommControlCenter.bin"; then
      SOURCE_DIR=$here
      INSTALL_MODE=binary
      return 0
    fi
  fi
  download_source
  INSTALL_MODE=source
}

copy_source_files() {
  local dest=$1
  local src=$2
  mkdir -p "$dest"
  local name
  for name in \
    suncomm_ui.py desktop_app.py keepreach.py v15_features.py \
    tailscale_manager.py wgconf.py branding.json requirements-desktop.txt \
    run.sh SuncommControlCenter LICENSE README.md uninstall.sh
  do
    if [ -f "$src/$name" ]; then
      cp "$src/$name" "$dest/$name"
    fi
  done
  rm -rf "$dest/static"
  cp -R "$src/static" "$dest/static"
  chmod +x "$dest/run.sh" "$dest/SuncommControlCenter" "$dest/desktop_app.py" "$dest/suncomm_ui.py" 2>/dev/null || true
  if [ -f "$dest/uninstall.sh" ]; then
    chmod +x "$dest/uninstall.sh"
  fi
}

copy_binary_files() {
  local dest=$1
  local src=$2
  mkdir -p "$dest"
  if is_frozen_binary "$src/SuncommControlCenter.bin"; then
    cp "$src/SuncommControlCenter.bin" "$dest/SuncommControlCenter.bin"
    chmod +x "$dest/SuncommControlCenter.bin"
  elif is_frozen_binary "$src/SuncommControlCenter"; then
    cp "$src/SuncommControlCenter" "$dest/SuncommControlCenter.bin"
    chmod +x "$dest/SuncommControlCenter.bin"
  else
    die "No standalone binary was found next to this installer."
  fi
  if [ -f "$src/uninstall.sh" ]; then
    cp "$src/uninstall.sh" "$dest/uninstall.sh"
    chmod +x "$dest/uninstall.sh"
  fi
}

prepare_install_dir() {
  local dest=$1
  local venv_backup=""
  if [ -d "$dest/.venv" ]; then
    venv_backup=$(mktemp -d "${TMPDIR:-/tmp}/suncomm-venv.XXXXXX")
    mv "$dest/.venv" "$venv_backup/.venv"
  fi
  rm -rf "$dest"
  mkdir -p "$dest"
  if [ -n "$venv_backup" ]; then
    mv "$venv_backup/.venv" "$dest/.venv"
    rm -rf "$venv_backup"
  fi
}

setup_venv() {
  local dest=$1
  local py=$2
  if ! "$py" -m venv --help >/dev/null 2>&1; then
    venv_hint >&2
    die "Python venv is not available."
  fi
  if [ ! -x "$dest/.venv/bin/python" ]; then
    info "Creating an isolated Python environment..."
    # Linux desktop toolkits (PyGObject / WebKit) usually come from distro packages.
    if [ "$(os_name)" = "Darwin" ]; then
      "$py" -m venv "$dest/.venv"
    else
      "$py" -m venv --system-site-packages "$dest/.venv"
    fi
  else
    info "Reusing the existing Python environment..."
  fi
  info "Installing the desktop window library (pywebview)..."
  if ! "$dest/.venv/bin/python" -m pip install --upgrade pip >/dev/null; then
    info "Could not upgrade pip; continuing with the current pip."
  fi
  if [ -f "$dest/requirements-desktop.txt" ]; then
    if ! "$dest/.venv/bin/python" -m pip install -r "$dest/requirements-desktop.txt"; then
      info "pywebview could not be installed. The app will use browser mode."
      return 0
    fi
  else
    if ! "$dest/.venv/bin/python" -m pip install "pywebview==6.2.1"; then
      info "pywebview could not be installed. The app will use browser mode."
      return 0
    fi
  fi
}

gui_available() {
  local dest=$1
  if [ -x "$dest/SuncommControlCenter.bin" ]; then
    return 0
  fi
  [ -x "$dest/.venv/bin/python" ] || return 1
  "$dest/.venv/bin/python" "$dest/desktop_app.py" --check >/dev/null 2>&1
}

write_linux_launcher() {
  local dest=$1
  cat > "$dest/SuncommControlCenter" <<'LAUNCH'
#!/usr/bin/env bash
# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
# Starts the installed Suncomm Control Center.
set -euo pipefail
script_dir() {
  local src=$1
  local dir
  while [ -L "$src" ]; do
    dir=$(cd -P "$(dirname "$src")" && pwd)
    src=$(readlink "$src")
    case "$src" in
      /*) ;;
      *) src="$dir/$src" ;;
    esac
  done
  cd -P "$(dirname "$src")" && pwd
}
HERE="$(script_dir "$0")"
if [ -x "$HERE/SuncommControlCenter.bin" ]; then
  exec "$HERE/SuncommControlCenter.bin" "$@"
fi
PY="$HERE/.venv/bin/python"
if [ ! -x "$PY" ]; then
  PY=python3
fi
BROWSER=0
PORT_SET=0
ARGS=()
for arg in "$@"; do
  case "$arg" in
    --browser) BROWSER=1 ;;
    --port|--port=*) PORT_SET=1; ARGS+=("$arg") ;;
    *) ARGS+=("$arg") ;;
  esac
done
if [ "$BROWSER" -eq 1 ] || [ "$PORT_SET" -eq 1 ]; then
  exec "$PY" "$HERE/suncomm_ui.py" --open "${ARGS[@]+"${ARGS[@]}"}"
fi
if "$PY" "$HERE/desktop_app.py" --check >/dev/null 2>&1; then
  exec "$PY" "$HERE/desktop_app.py" "${ARGS[@]+"${ARGS[@]}"}"
fi
echo "Desktop window toolkit not found; opening browser mode on http://127.0.0.1:8790" >&2
exec "$PY" "$HERE/suncomm_ui.py" --open --port 8790 "${ARGS[@]+"${ARGS[@]}"}"
LAUNCH
  chmod +x "$dest/SuncommControlCenter"
}

install_linux_desktop() {
  local dest=$1
  local app_dir="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
  local icon_dir="${XDG_DATA_HOME:-$HOME/.local/share}/icons"
  local bin_dir="$HOME/.local/bin"
  mkdir -p "$app_dir" "$icon_dir" "$bin_dir"
  local icon_src="$dest/static/brand/router-icon.svg"
  if [ -f "$icon_src" ]; then
    cp "$icon_src" "$icon_dir/suncomm-control-center.svg"
  fi
  local icon_line="Icon=$icon_dir/suncomm-control-center.svg"
  if [ ! -f "$icon_dir/suncomm-control-center.svg" ]; then
    icon_line="Icon=network-server"
  fi
  cat > "$app_dir/suncomm-control-center.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=Suncomm Control Center
Comment=Signal, aiming, bands, devices, SIM and passthrough for the Suncomm O8 Ultra
Exec=$dest/SuncommControlCenter
Icon=${icon_line#Icon=}
Terminal=false
Categories=Network;
Keywords=suncomm;5g;modem;router;
DESK
  chmod 644 "$app_dir/suncomm-control-center.desktop"
  ln -sfn "$dest/SuncommControlCenter" "$bin_dir/suncomm-control-center"
  if need_cmd update-desktop-database; then
    update-desktop-database "$app_dir" >/dev/null 2>&1 || true
  fi
  info "Installed menu entry: $app_dir/suncomm-control-center.desktop"
  info "Installed command:    $bin_dir/suncomm-control-center"
  case ":$PATH:" in
    *":$bin_dir:"*) ;;
    *) info "Note: $bin_dir is not on your PATH. You can still open the app from the applications menu." ;;
  esac
}

install_macos_app() {
  local dest=$1
  local app="$HOME/Applications/Suncomm Control Center.app"
  mkdir -p "$HOME/Applications" "$app/Contents/MacOS" "$app/Contents/Resources"
  cat > "$app/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key>
  <string>Suncomm Control Center</string>
  <key>CFBundleDisplayName</key>
  <string>Suncomm Control Center</string>
  <key>CFBundleIdentifier</key>
  <string>local.suncomm.controlcenter</string>
  <key>CFBundleVersion</key>
  <string>1.6.2</string>
  <key>CFBundleShortVersionString</key>
  <string>1.6.2</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleExecutable</key>
  <string>SuncommControlCenter</string>
  <key>LSMinimumSystemVersion</key>
  <string>11.0</string>
  <key>NSHighResolutionCapable</key>
  <true/>
</dict>
</plist>
PLIST
  cat > "$app/Contents/MacOS/SuncommControlCenter" <<EOF
#!/usr/bin/env bash
# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
DEST="$dest"
if [ -x "\$DEST/SuncommControlCenter.bin" ]; then
  exec "\$DEST/SuncommControlCenter.bin" "\$@"
fi
PY="\$DEST/.venv/bin/python"
if [ ! -x "\$PY" ]; then
  PY=python3
fi
if "\$PY" "\$DEST/desktop_app.py" --check >/dev/null 2>&1; then
  exec "\$PY" "\$DEST/desktop_app.py" "\$@"
fi
exec "\$PY" "\$DEST/suncomm_ui.py" --open --port 8790 "\$@"
EOF
  chmod +x "$app/Contents/MacOS/SuncommControlCenter"
  mkdir -p "$HOME/.local/bin"
  ln -sfn "$dest/SuncommControlCenter" "$HOME/.local/bin/suncomm-control-center"
  info "Installed app bundle: $app"
  info "Installed command:    $HOME/.local/bin/suncomm-control-center"
}

print_done() {
  local dest=$1
  echo
  info "Suncomm Control Center is installed in:"
  info "  $dest"
  info "Your router settings in ~/.config/suncomm-ui were left unchanged."
  echo
  if [ "$(os_name)" = "Darwin" ]; then
    info "Open it from Applications → Suncomm Control Center,"
    info "or run:  suncomm-control-center --demo"
  else
    info "Open it from your applications menu, or run:"
    info "  suncomm-control-center --demo"
  fi
  info "Browser mode:  suncomm-control-center --browser --demo"
  info "Uninstall:     $dest/uninstall.sh"
}

main() {
  refuse_root
  case "$(os_name)" in
    Linux|Darwin) ;;
    *) die "This installer supports Linux and macOS. On Windows, run install.ps1." ;;
  esac

  INSTALL_MODE=source
  resolve_source
  local dest
  dest=$(install_dir)

  info "Installing ${APP_NAME}..."
  info "Install folder: $dest"

  if [ "$INSTALL_MODE" = "source" ]; then
    local py
    py=$(find_python) || { python_hint >&2; die "Python 3.10+ was not found."; }
    info "Using $($py -c 'import sys; print(sys.executable + " (" + sys.version.split()[0] + ")")')"
    prepare_install_dir "$dest"
    copy_source_files "$dest" "$SOURCE_DIR"
    setup_venv "$dest" "$py"
    write_linux_launcher "$dest"
    if ! gui_available "$dest"; then
      echo
      gui_hint
      echo
    fi
  else
    prepare_install_dir "$dest"
    copy_binary_files "$dest" "$SOURCE_DIR"
    # Keep a small wrapper so --browser / --demo / --port still work.
    if [ -f "$SOURCE_DIR/suncomm_ui.py" ]; then
      copy_source_files "$dest" "$SOURCE_DIR"
    fi
    write_linux_launcher "$dest"
  fi

  # Never create or rewrite the user's router settings.
  if [ "$(os_name)" = "Darwin" ]; then
    # Also drop a source-style launcher in the install dir for the CLI symlink.
    if [ ! -x "$dest/SuncommControlCenter" ]; then
      write_linux_launcher "$dest"
    fi
    install_macos_app "$dest"
  else
    install_linux_desktop "$dest"
  fi

  print_done "$dest"
}

main "$@"
