#!/usr/bin/env bash
# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
# Install Suncomm Control Center for the current user on Linux or macOS.
# No administrator rights needed. Safe to re-run. Never touches ~/.config/suncomm-ui.
#
# From a clone or the unzipped release folder:
#   ./install.sh
set -euo pipefail

APP_NAME="Suncomm Control Center"
APP_ID="suncomm-control-center"
MARKER_NAME=".suncomm-control-center-install"
RELEASE_BASE="https://github.com/jameslapc/suncomm-control-center/releases/latest/download"
MIN_PY_MAJOR=3
MIN_PY_MINOR=10

DOWNLOAD_TMP=""
STAGE_DIR=""
BACKUP_DIR=""
INSTALL_DIR=""

cleanup() {
  if [ -n "${DOWNLOAD_TMP}" ] && [ -d "${DOWNLOAD_TMP}" ]; then
    rm -rf "${DOWNLOAD_TMP}"
  fi
  if [ -n "${STAGE_DIR}" ] && [ -d "${STAGE_DIR}" ]; then
    rm -rf "${STAGE_DIR}"
  fi
  # A kill between the two mv commands leaves the previous install only in BACKUP_DIR.
  if [ -n "${BACKUP_DIR}" ] && [ -d "${BACKUP_DIR}" ] && [ -n "${INSTALL_DIR}" ] && [ ! -e "${INSTALL_DIR}" ]; then
    mv "${BACKUP_DIR}" "${INSTALL_DIR}" || true
    BACKUP_DIR=""
  fi
}
trap cleanup EXIT
trap 'cleanup; exit 1' INT TERM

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

canon_path() {
  local p=$1
  if [ -d "$p" ]; then
    (cd -P "$p" && pwd)
    return 0
  fi
  local dir base
  dir=$(dirname "$p")
  base=$(basename "$p")
  if [ -d "$dir" ]; then
    echo "$(cd -P "$dir" && pwd)/$base"
  else
    echo "$p"
  fi
}

paths_overlap() {
  local a b
  a=$(canon_path "$1")
  b=$(canon_path "$2")
  [ "$a" = "$b" ] && return 0
  case "$a/" in
    "$b/"*) return 0 ;;
  esac
  case "$b/" in
    "$a/"*) return 0 ;;
  esac
  return 1
}

dir_is_nonempty() {
  local d=$1
  [ -d "$d" ] || return 1
  [ -n "$(ls -A "$d" 2>/dev/null)" ]
}

recover_interrupted_backups() {
  local dest=$1
  local parent
  parent=$(dirname "$dest")
  [ -d "$parent" ] || return 0
  local path
  local candidate=""
  # kill -9 cannot run the exit trap. If the install folder is gone, the previous copy is still in a backup folder.
  if [ ! -e "$dest" ]; then
    for path in "$parent"/.suncomm-control-center.backup.*; do
      [ -d "$path" ] || continue
      if [ -f "$path/$MARKER_NAME" ]; then
        candidate=$path
        break
      fi
    done
    if [ -n "$candidate" ]; then
      mv "$candidate" "$dest" || die "Could not restore the previous install from $candidate."
    fi
  fi
  for path in "$parent"/.suncomm-control-center.backup.*; do
    [ -e "$path" ] || continue
    rm -rf "$path"
  done
}

require_marker_or_empty() {
  local d=$1
  if dir_is_nonempty "$d" && [ ! -f "$d/$MARKER_NAME" ]; then
    die "Refusing to replace $d because it is not a Suncomm Control Center install
(missing $MARKER_NAME). Move that folder aside and run the installer again."
  fi
}

sha256_file() {
  local f=$1
  if need_cmd sha256sum; then
    sha256sum "$f" | awk '{print $1}'
  elif need_cmd shasum; then
    shasum -a 256 "$f" | awk '{print $1}'
  else
    die "Need sha256sum or shasum to verify the download."
  fi
}

download_file() {
  local url=$1
  local dest=$2
  if need_cmd curl; then
    curl -fsSL "$url" -o "$dest"
  elif need_cmd wget; then
    wget -qO "$dest" "$url"
  else
    die "Need curl or wget to download the app, or run ./install.sh from a cloned folder."
  fi
}

read_app_version() {
  local root=$1
  if [ -f "$root/suncomm_ui.py" ]; then
    python3 -c 'import re,sys; t=open(sys.argv[1],encoding="utf-8").read(); m=re.search(r"^APP_VERSION = \"([^\"]+)\"", t, re.M); print(m.group(1) if m else "")' "$root/suncomm_ui.py"
  elif [ -f "$root/$MARKER_NAME" ]; then
    awk -F= '/^version=/{print $2}' "$root/$MARKER_NAME"
  else
    echo ""
  fi
}

copy_notices() {
  local dest=$1
  local src=$2
  local name
  for name in LICENSE THIRD_PARTY_NOTICES.txt README.txt README.md; do
    if [ -f "$src/$name" ]; then
      cp "$src/$name" "$dest/$name"
    fi
  done
  if [ -f "$src/OFL.txt" ]; then
    cp "$src/OFL.txt" "$dest/OFL.txt"
  elif [ -f "$src/static/fonts/OFL.txt" ]; then
    cp "$src/static/fonts/OFL.txt" "$dest/OFL.txt"
  fi
  mkdir -p "$dest/static/brand"
  if [ -f "$src/static/brand/router-icon.svg" ]; then
    cp "$src/static/brand/router-icon.svg" "$dest/static/brand/router-icon.svg"
  elif [ -f "$src/router-icon.svg" ]; then
    cp "$src/router-icon.svg" "$dest/static/brand/router-icon.svg"
  fi
}

write_marker() {
  local dest=$1
  local version
  version=$(read_app_version "$dest")
  cat > "$dest/$MARKER_NAME" <<EOF
suncomm-control-center
version=${version}
EOF
}

verify_staged() {
  local dest=$1
  [ -f "$dest/$MARKER_NAME" ] || die "Staged install is missing the marker file."
  if [ -x "$dest/SuncommControlCenter.bin" ] || [ -f "$dest/suncomm_ui.py" ]; then
    :
  else
    die "Staged install is incomplete."
  fi
  [ -f "$dest/LICENSE" ] || die "Staged install is missing LICENSE."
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

# macOS release zips keep the frozen binary inside the .app bundle.
bundle_binary() {
  local candidate="$1/Suncomm Control Center.app/Contents/MacOS/SuncommControlCenter"
  if [ -f "$candidate" ]; then
    printf '%s\n' "$candidate"
  fi
}

download_source() {
  DOWNLOAD_TMP=$(mktemp -d "${TMPDIR:-/tmp}/suncomm-install.XXXXXX")
  info "Downloading the latest Suncomm Control Center release..."
  local archive_name
  case "$(os_name)" in
    Darwin) archive_name="SuncommControlCenter-macos-arm64.zip" ;;
    *) archive_name="SuncommControlCenter-linux-x64.tar.gz" ;;
  esac
  local sums="$DOWNLOAD_TMP/SHA256SUMS.txt"
  local archive="$DOWNLOAD_TMP/$archive_name"
  download_file "$RELEASE_BASE/SHA256SUMS.txt" "$sums" || die "Could not download SHA256SUMS.txt from the latest GitHub Release.
Clone the repository and run ./install.sh from that folder if no release is published yet."
  download_file "$RELEASE_BASE/$archive_name" "$archive" || die "Could not download $archive_name from the latest GitHub Release.
Clone the repository and run ./install.sh from that folder if no release is published yet."
  local expected actual
  expected=$(awk -v f="$archive_name" '$2==f || $2=="*"f {print $1}' "$sums" | head -n 1)
  [ -n "$expected" ] || die "SHA256SUMS.txt does not list $archive_name."
  actual=$(sha256_file "$archive")
  if [ "$expected" != "$actual" ]; then
    die "Checksum mismatch for $archive_name. The download was not installed."
  fi
  info "Checksum verified for $archive_name."
  case "$archive_name" in
    *.tar.gz) tar -xz -C "$DOWNLOAD_TMP" -f "$archive" ;;
    *.zip)
      need_cmd unzip || die "Need unzip to extract the macOS release archive."
      unzip -q "$archive" -d "$DOWNLOAD_TMP"
      ;;
  esac
  local found=""
  local candidate
  while IFS= read -r candidate; do
    found=$candidate
    break
  done <<EOF
$(find "$DOWNLOAD_TMP" -maxdepth 4 \( -name suncomm_ui.py -o -name SuncommControlCenter -o -name 'Suncomm Control Center.app' \) -print)
EOF
  [ -n "$found" ] || die "The downloaded archive did not contain the app files."
  case "$found" in
    *"Suncomm Control Center.app"*)
      SOURCE_DIR=$(cd -P "${found%%Suncomm Control Center.app*}" && pwd)
      ;;
    *)
      SOURCE_DIR=$(cd -P "$(dirname "$found")" && pwd)
      ;;
  esac
  if is_source_tree "$SOURCE_DIR"; then
    INSTALL_MODE=source
  else
    INSTALL_MODE=binary
  fi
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
    if is_frozen_binary "$here/SuncommControlCenter" || is_frozen_binary "$here/SuncommControlCenter.bin" || is_frozen_binary "$(bundle_binary "$here")"; then
      SOURCE_DIR=$here
      INSTALL_MODE=binary
      return 0
    fi
  fi
  download_source
}

copy_source_files() {
  local dest=$1
  local src=$2
  mkdir -p "$dest"
  local name
  for name in \
    suncomm_ui.py desktop_app.py keepreach.py v15_features.py \
    wgconf.py branding.json requirements-desktop.txt \
    run.sh SuncommControlCenter LICENSE README.md README.txt uninstall.sh install.sh \
    THIRD_PARTY_NOTICES.txt OFL.txt
  do
    if [ -f "$src/$name" ]; then
      cp "$src/$name" "$dest/$name"
    fi
  done
  rm -rf "$dest/static"
  cp -R "$src/static" "$dest/static"
  copy_notices "$dest" "$src"
  chmod +x "$dest/run.sh" "$dest/SuncommControlCenter" "$dest/desktop_app.py" "$dest/suncomm_ui.py" 2>/dev/null || true
  if [ -f "$dest/uninstall.sh" ]; then
    chmod +x "$dest/uninstall.sh"
  fi
  if [ -f "$dest/install.sh" ]; then
    chmod +x "$dest/install.sh"
  fi
}

copy_binary_files() {
  local dest=$1
  local src=$2
  mkdir -p "$dest"
  local bundled=""
  bundled=$(bundle_binary "$src")
  if is_frozen_binary "$src/SuncommControlCenter.bin"; then
    cp "$src/SuncommControlCenter.bin" "$dest/SuncommControlCenter.bin"
    chmod +x "$dest/SuncommControlCenter.bin"
  elif is_frozen_binary "$src/SuncommControlCenter"; then
    cp "$src/SuncommControlCenter" "$dest/SuncommControlCenter.bin"
    chmod +x "$dest/SuncommControlCenter.bin"
  elif [ -n "$bundled" ] && is_frozen_binary "$bundled"; then
    # The macOS zip ships a onefile binary inside the .app. It runs when copied out.
    cp "$bundled" "$dest/SuncommControlCenter.bin"
    chmod +x "$dest/SuncommControlCenter.bin"
  else
    die "No standalone binary was found next to this installer."
  fi
  if [ -f "$src/uninstall.sh" ]; then
    cp "$src/uninstall.sh" "$dest/uninstall.sh"
    chmod +x "$dest/uninstall.sh"
  fi
  if [ -f "$src/install.sh" ]; then
    cp "$src/install.sh" "$dest/install.sh"
    chmod +x "$dest/install.sh"
  fi
  copy_notices "$dest" "$src"
}

make_stage_dir() {
  local dest=$1
  local parent
  parent=$(dirname "$dest")
  mkdir -p "$parent"
  STAGE_DIR=$(mktemp -d "$parent/.suncomm-control-center.stage.XXXXXX")
}

atomic_swap() {
  local dest=$1
  local parent
  parent=$(dirname "$dest")
  INSTALL_DIR=$dest
  BACKUP_DIR=""
  if [ -e "$dest" ]; then
    BACKUP_DIR="$parent/.suncomm-control-center.backup.$$"
    mv "$dest" "$BACKUP_DIR" || die "Could not move the existing install aside. The previous install was left unchanged."
    if [ "${SUNCOMM_INSTALL_TEST_FAIL:-}" = "swap" ]; then
      die "Simulated failure between the install swap commands"
    fi
  fi
  if mv "$STAGE_DIR" "$dest"; then
    STAGE_DIR=""
    if [ -n "$BACKUP_DIR" ]; then
      rm -rf "$BACKUP_DIR"
      BACKUP_DIR=""
    fi
  else
    if [ -n "$BACKUP_DIR" ] && [ -d "$BACKUP_DIR" ]; then
      mv "$BACKUP_DIR" "$dest" || true
    fi
    die "Could not move the new install into place. The previous install was restored."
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
Exec="$dest/SuncommControlCenter"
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
  local version
  version=$(read_app_version "$dest")
  [ -n "$version" ] || version="0"
  mkdir -p "$HOME/Applications" "$app/Contents/MacOS" "$app/Contents/Resources"
  cat > "$app/Contents/Info.plist" <<PLIST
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
  <string>$version</string>
  <key>CFBundleShortVersionString</key>
  <string>$version</string>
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
  recover_interrupted_backups "$dest"

  if [ -n "${SOURCE_DIR}" ] && paths_overlap "$SOURCE_DIR" "$dest"; then
    die "Refusing to install because the source folder and the install folder overlap:
  source:  $(canon_path "$SOURCE_DIR")
  install: $(canon_path "$dest")
Run the installer from a clone or extracted folder outside the install directory."
  fi
  require_marker_or_empty "$dest"

  info "Installing ${APP_NAME}..."
  info "Install folder: $dest"

  make_stage_dir "$dest"
  if [ -d "$dest/.venv" ]; then
    cp -R "$dest/.venv" "$STAGE_DIR/.venv"
  fi

  if [ "$INSTALL_MODE" = "source" ]; then
    local py
    py=$(find_python) || { python_hint >&2; die "Python 3.10+ was not found."; }
    info "Using $($py -c 'import sys; print(sys.executable + " (" + sys.version.split()[0] + ")")')"
    copy_source_files "$STAGE_DIR" "$SOURCE_DIR"
    setup_venv "$STAGE_DIR" "$py"
    write_linux_launcher "$STAGE_DIR"
    if ! gui_available "$STAGE_DIR"; then
      echo
      gui_hint
      echo
    fi
  else
    copy_binary_files "$STAGE_DIR" "$SOURCE_DIR"
    # Keep a small wrapper so --browser / --demo / --port still work.
    if [ -f "$SOURCE_DIR/suncomm_ui.py" ]; then
      copy_source_files "$STAGE_DIR" "$SOURCE_DIR"
    fi
    write_linux_launcher "$STAGE_DIR"
  fi

  write_marker "$STAGE_DIR"
  if [ "${SUNCOMM_INSTALL_TEST_FAIL:-}" = "stage" ]; then
    die "Simulated staging failure"
  fi
  verify_staged "$STAGE_DIR"
  atomic_swap "$dest"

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
