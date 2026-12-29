# Install from source

These notes are for a source install of Suncomm Control Center. The app and its files still use that name.

You need Python 3.10 or newer. The scripts create a private `.venv`, install the desktop window library, and add a menu / Start Menu entry. Re-running the installer upgrades in place. None of these steps need administrator rights, and none of them change saved router settings in `~/.config/suncomm-ui`.

On Windows, saved settings live under your user profile folder and rely on that folder's permissions. The Unix `0600` file mode is not promised on Windows.

On Windows, install with:

```
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

Add `-Desktop` to that command for a Desktop shortcut. If Python is missing, install it from [python.org](https://www.python.org/downloads/) or with `winget install Python.Python.3.12`.

- Linux copies the app to `~/.local/share/suncomm-control-center`, adds **Suncomm Control Center** to the applications menu, and installs the `suncomm-control-center` command in `~/.local/bin`.
- macOS copies the app to `~/Library/Application Support/SuncommControlCenter` and adds a clickable **Suncomm Control Center.app** in `~/Applications`.
- Windows copies the app to `%LOCALAPPDATA%\SuncommControlCenter` and uses `pythonw.exe` so no console window flashes open.

If the Linux desktop window toolkit is missing, the installer still finishes and the app opens in your browser. Distro packages that enable the native window:

- Debian / Ubuntu: `python3-gi` `gir1.2-webkit2-4.1` `gir1.2-gtk-3.0`
- Fedora: `python3-gobject` `gtk3` `webkit2gtk4.1`
- Arch Linux: `python-gobject` `webkit2gtk-4.1` `gtk3`

When a release exists, developer archives will be `SuncommControlCenter-windows-x64.zip`, `SuncommControlCenter-macos-arm64.zip`, and `SuncommControlCenter-linux-x64.tar.gz`.

## Uninstall a source install

```
# Linux / macOS — keeps ~/.config/suncomm-ui
./uninstall.sh
# also delete saved settings
./uninstall.sh --purge-config

# Windows — keeps saved settings
powershell -ExecutionPolicy Bypass -File .\uninstall.ps1
powershell -ExecutionPolicy Bypass -File .\uninstall.ps1 -PurgeConfig
```

`./install-desktop.sh` and `./uninstall-desktop.sh` still work; they call the scripts above. `./uninstall-desktop.sh --all` is the same as `--purge-config`.

## Run from source without installing

```
python3 -m venv .venv
# Linux / macOS
.venv/bin/pip install -r requirements-desktop.txt
.venv/bin/python desktop_app.py --demo

# Windows
.\.venv\Scripts\pip install -r requirements-desktop.txt
.\.venv\Scripts\python desktop_app.py --demo
```

Or, after the virtual environment exists:

    ./SuncommControlCenter --demo

## Browser mode

If the desktop window toolkit is missing, you can still use the app in a browser on the same computer:

    ./run.sh --browser --demo
    suncomm-control-center --browser --demo --port 8790

Browser mode listens only on 127.0.0.1 (port 8790 by default).
