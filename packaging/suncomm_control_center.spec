# -*- mode: python ; coding: utf-8 -*-
# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
"""PyInstaller spec: bundle static/ and branding.json with the desktop app."""
from pathlib import Path
import re
import sys

ROOT = Path(SPECPATH).resolve().parent
APP_NAME = "SuncommControlCenter"
MAC_APP_NAME = "Liberalis Control Center"


def read_app_version() -> str:
    text = (ROOT / "suncomm_ui.py").read_text(encoding="utf-8")
    match = re.search(r'^APP_VERSION = "([^"]+)"', text, re.M)
    if not match:
        raise SystemExit("APP_VERSION was not found in suncomm_ui.py")
    return match.group(1)


APP_VERSION = read_app_version()

ICON_ICO = ROOT / "packaging" / "icons" / "suncomm-control-center.ico"
ICON_ICNS = ROOT / "packaging" / "icons" / "suncomm-control-center.icns"
ICON_PNG = ROOT / "packaging" / "icons" / "suncomm-control-center.png"

datas = [
    (str(ROOT / "static"), "static"),
    (str(ROOT / "branding.json"), "."),
    (str(ROOT / "LICENSE"), "."),
    (str(ROOT / "static" / "fonts" / "OFL.txt"), "."),
    (str(ROOT / "THIRD_PARTY_NOTICES.txt"), "."),
    (str(ROOT / "README.txt"), "."),
    (str(ICON_ICO), "."),
    (str(ICON_ICNS), "."),
    (str(ICON_PNG), "."),
]

hiddenimports = [
    "suncomm_ui",
    "desktop_app",
    "keepreach",
    "v15_features",
    "tailscale_manager",
    "wgconf",
    "webview",
    "webview.platforms",
]

a = Analysis(
    [str(ROOT / "packaging" / "frozen_entry.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

# Linux keeps a console so --browser can print the local URL.
# Windows and macOS stay windowed so no console flashes open.
windowed = sys.platform.startswith("win") or sys.platform == "darwin"

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=not windowed,
    disable_windowed_traceback=False,
    argv_emulation=sys.platform == "darwin",
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ICON_ICO) if sys.platform.startswith("win") else None,
)

if sys.platform == "darwin":
    app = BUNDLE(
        exe,
        name=f"{MAC_APP_NAME}.app",
        icon=str(ICON_ICNS),
        bundle_identifier="local.suncomm.controlcenter",
        info_plist={
            "CFBundleName": MAC_APP_NAME,
            "CFBundleDisplayName": MAC_APP_NAME,
            "CFBundleShortVersionString": APP_VERSION,
            "CFBundleVersion": APP_VERSION,
            "NSHighResolutionCapable": True,
        },
    )
