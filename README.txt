Suncomm Control Center
Copyright (C) 2026 jameslapc
SPDX-License-Identifier: GPL-3.0-or-later

Desktop app for the Suncomm O8 Ultra 5G router.

This archive is a standalone build. You do not need to install Python.

Windows: unzip and run SuncommControlCenter.exe.
  The .exe is unsigned, so SmartScreen will likely warn.
  Windows support is experimental until real-hardware testing is done.

macOS (Apple Silicon / arm64 only): unzip and open
  "Suncomm Control Center.app".
  On macOS 15+, if the unsigned app is blocked, open
  System Settings → Privacy & Security → Open Anyway.
  macOS support is experimental until real-hardware testing is done.

Linux: extract and run ./SuncommControlCenter, or ./install.sh.
  If the desktop window toolkit is missing, the binary falls back to
  browser mode on http://127.0.0.1:8790.

Demo mode (example data, no router):
  SuncommControlCenter --demo
  SuncommControlCenter --browser --demo

Licenses: see LICENSE, OFL.txt, and THIRD_PARTY_NOTICES.txt.
Source for a tagged release:
  https://github.com/jameslapc/suncomm-control-center

Full documentation is in the project README.md.
