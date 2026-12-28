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
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "packaging" / "suncomm_control_center.spec"


def run(cmd: list[str]) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.check_call(cmd, cwd=str(ROOT))


def zip_dir(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        if src.is_file():
            zf.write(src, src.name)
            return
        for path in src.rglob("*"):
            if path.is_file():
                zf.write(path, Path(src.name) / path.relative_to(src))


def zip_files(files: list[Path], dest: Path, arc_root: str | None = None) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in files:
            arc = path.name if not arc_root else f"{arc_root}/{path.name}"
            zf.write(path, arc)


def tar_files(files: list[Path], dest: Path, arc_root: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    with tarfile.open(dest, "w:gz") as tf:
        for path in files:
            tf.add(path, arcname=f"{arc_root}/{path.name}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build standalone Suncomm Control Center binaries")
    parser.add_argument("--out", default=str(ROOT / "dist" / "release"), help="Folder for packaged archives")
    parser.add_argument("--skip-pyinstaller", action="store_true", help="Only package existing dist/ output")
    args = parser.parse_args(argv)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    if not args.skip_pyinstaller:
        run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", str(SPEC)])

    dist = ROOT / "dist"
    platform = sys.platform

    if platform.startswith("win"):
        exe = dist / "SuncommControlCenter.exe"
        if not exe.is_file():
            raise SystemExit(f"Expected Windows binary missing: {exe}")
        archive = out_dir / "SuncommControlCenter-windows-x64.zip"
        zip_files([exe], archive)
        print(f"Wrote {archive}")
        return 0

    if platform == "darwin":
        app = dist / "Suncomm Control Center.app"
        if not app.is_dir():
            raise SystemExit(f"Expected macOS app bundle missing: {app}")
        archive = out_dir / "SuncommControlCenter-macos-arm64.zip"
        zip_dir(app, archive)
        print(f"Wrote {archive}")
        return 0

    binary = dist / "SuncommControlCenter"
    if not binary.is_file():
        raise SystemExit(f"Expected Linux binary missing: {binary}")
    os.chmod(binary, 0o755)
    archive = out_dir / "SuncommControlCenter-linux-x64.tar.gz"
    extras = [binary]
    for name in ("install.sh", "uninstall.sh"):
        src = ROOT / name
        if src.is_file():
            extras.append(src)
    tar_files(extras, archive, "SuncommControlCenter-linux-x64")
    print(f"Wrote {archive}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
