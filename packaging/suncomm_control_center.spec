# -*- mode: python ; coding: utf-8 -*-
# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
"""PyInstaller spec: bundle static/ and branding.json with the desktop app."""
from pathlib import Path
import sys

ROOT = Path(SPECPATH).resolve().parent
APP_NAME = "SuncommControlCenter"
MAC_APP_NAME = "Suncomm Control Center"

datas = [
    (str(ROOT / "static"), "static"),
    (str(ROOT / "branding.json"), "."),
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
)

if sys.platform == "darwin":
    app = BUNDLE(
        exe,
        name=f"{MAC_APP_NAME}.app",
        icon=None,
        bundle_identifier="local.suncomm.controlcenter",
        info_plist={
            "CFBundleName": MAC_APP_NAME,
            "CFBundleDisplayName": MAC_APP_NAME,
            "CFBundleShortVersionString": "1.6.2",
            "NSHighResolutionCapable": True,
        },
    )
