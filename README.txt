Suncomm Control Center
Copyright (C) 2026 jameslapc
SPDX-License-Identifier: GPL-3.0-or-later

Desktop app for the Suncomm O8 Ultra 5G router.

This archive is a standalone build. You do not need to install Python.

Windows: run SuncommControlCenter-Setup-<version>.exe.
  If SmartScreen shows "Windows protected your PC" / "Unknown publisher",
  click More info, then Run anyway.
  Windows support is experimental until real-hardware testing is done.

macOS (Apple Silicon / arm64 only): open the .dmg and drag
  "Suncomm Control Center" to Applications.
  The first launch shows:
  "Suncomm Control Center" Not Opened. Apple could not verify
  "Suncomm Control Center" is free of malware.
  Click Done, then open System Settings → Privacy & Security → Open Anyway.
  Open Anyway asks for your administrator password or Touch ID.
  macOS support is experimental until real-hardware testing is done.

Linux: download the AppImage, allow executing as a program, then double-click it.
  If the desktop window toolkit is missing, the AppImage falls back to
  browser mode.

Demo mode (example data, no router):
  SuncommControlCenter --demo
  SuncommControlCenter --browser --demo

Licenses: see LICENSE, OFL.txt, and THIRD_PARTY_NOTICES.txt.
Source for a tagged release:
  https://github.com/jameslapc/suncomm-control-center

Full documentation is in the project README.md.
