#!/usr/bin/env python3
# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a standalone Suncomm Control Center binary with PyInstaller.

Usage:
    python3 packaging/build.py
    python3 packaging/build.py --out dist/release
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "packaging" / "suncomm_control_center.spec"

NOTICE_FILES = (
    "LICENSE",
    "THIRD_PARTY_NOTICES.txt",
    "README.txt",
)


def read_app_version() -> str:
    text = (ROOT / "suncomm_ui.py").read_text(encoding="utf-8")
    match = re.search(r'^APP_VERSION = "([^"]+)"', text, re.M)
    if not match:
        raise SystemExit("APP_VERSION was not found in suncomm_ui.py")
    return match.group(1)


def run(cmd: list[str]) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.check_call(cmd, cwd=str(ROOT))


def notice_paths() -> list[Path]:
    paths: list[Path] = []
    for name in NOTICE_FILES:
        path = ROOT / name
        if not path.is_file():
            raise SystemExit(f"Required notice file missing: {path}")
        paths.append(path)
    ofl = ROOT / "static" / "fonts" / "OFL.txt"
    if not ofl.is_file():
        raise SystemExit(f"Required font license missing: {ofl}")
    paths.append(ofl)
    icon = ROOT / "static" / "brand" / "router-icon.svg"
    if icon.is_file():
        paths.append(icon)
    return paths


def zip_dir(src: Path, dest: Path, extra: list[Path] | None = None) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        if src.is_file():
            zf.write(src, src.name)
        else:
            for path in src.rglob("*"):
                if path.is_file():
                    zf.write(path, Path(src.name) / path.relative_to(src))
        for path in extra or []:
            arc = "OFL.txt" if path.name == "OFL.txt" else path.name
            zf.write(path, arc)


def zip_files(files: list[Path], dest: Path, arc_root: str | None = None) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in files:
            name = "OFL.txt" if path.name == "OFL.txt" else path.name
            if path.name == "router-icon.svg":
                name = "router-icon.svg"
            arc = name if not arc_root else f"{arc_root}/{name}"
            zf.write(path, arc)


def tar_files(files: list[Path], dest: Path, arc_root: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    with tarfile.open(dest, "w:gz") as tf:
        for path in files:
            name = "OFL.txt" if path.name == "OFL.txt" else path.name
            tf.add(path, arcname=f"{arc_root}/{name}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build standalone Suncomm Control Center binaries")
    parser.add_argument("--out", default=str(ROOT / "dist" / "release"), help="Folder for packaged archives")
    parser.add_argument("--skip-pyinstaller", action="store_true", help="Only package existing dist/ output")
    args = parser.parse_args(argv)

    version = read_app_version()
    print(f"Building Suncomm Control Center {version}")

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    notices = notice_paths()

    if not args.skip_pyinstaller:
        run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", str(SPEC)])

    dist = ROOT / "dist"
    platform = sys.platform

    if platform.startswith("win"):
        exe = dist / "SuncommControlCenter.exe"
        if not exe.is_file():
            raise SystemExit(f"Expected Windows binary missing: {exe}")
        archive = out_dir / "SuncommControlCenter-windows-x64.zip"
        zip_files([exe, *notices], archive)
        print(f"Wrote {archive}")
        return 0

    if platform == "darwin":
        app = dist / "Suncomm Control Center.app"
        if not app.is_dir():
            raise SystemExit(f"Expected macOS app bundle missing: {app}")
        archive = out_dir / "SuncommControlCenter-macos-arm64.zip"
        extra = list(notices)
        for name in ("install.sh", "uninstall.sh"):
            src = ROOT / name
            if src.is_file():
                extra.append(src)
        zip_dir(app, archive, extra)
        print(f"Wrote {archive}")
        return 0

    binary = dist / "SuncommControlCenter"
    if not binary.is_file():
        raise SystemExit(f"Expected Linux binary missing: {binary}")
    os.chmod(binary, 0o755)
    archive = out_dir / "SuncommControlCenter-linux-x64.tar.gz"
    extras = [binary, *notices]
    for name in ("install.sh", "uninstall.sh"):
        src = ROOT / name
        if src.is_file():
            extras.append(src)
    tar_files(extras, archive, "SuncommControlCenter-linux-x64")
    print(f"Wrote {archive}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
