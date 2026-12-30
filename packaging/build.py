#!/usr/bin/env python3
# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a standalone Liberalis Control Center binary with PyInstaller.

Usage:
    python3 packaging/build.py
    python3 packaging/build.py --out dist/release
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "packaging" / "liberalis_control_center.spec"

NOTICE_FILES = (
    "LICENSE",
    "THIRD_PARTY_NOTICES.txt",
    "README.txt",
)

INNO_VERSION = "6.7.4"
INNO_URL = "https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/innosetup-6.7.4.exe"
INNO_SHA256 = "a549929319f9120716677c685535ca4671e4b937b5fdc87e2585f32d8eb30e8c"
APPIMAGE_TOOL_URL = "https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage"
APPIMAGE_TOOL_SHA256 = "ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0"
APPIMAGE_RUNTIME_URL = "https://github.com/AppImage/type2-runtime/releases/download/continuous/runtime-x86_64"
APPIMAGE_RUNTIME_SHA256 = "617aa77314d57c8b8e4fae9c3f0b35af7b30d5529cb69e98f64f92510ed98a46"
WEBVIEW2_URL = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"
WEBVIEW2_SHA256 = "63e5bf691a7ef836950a28ab98dca63a0572bdadabe15a69588e61cf7f1812a1"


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


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_verified(url: str, dest: Path, expected: str) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and sha256_file(dest) == expected:
        return dest
    print(f"Downloading {url}", flush=True)
    urllib.request.urlretrieve(url, dest)
    actual = sha256_file(dest)
    if actual != expected:
        dest.unlink(missing_ok=True)
        raise SystemExit(f"Checksum mismatch for {dest.name}: {actual} != {expected}")
    return dest


def ensure_icons() -> tuple[Path, Path]:
    png = ROOT / "packaging" / "icons" / "liberalis-control-center.png"
    ico = ROOT / "packaging" / "icons" / "liberalis-control-center.ico"
    if not png.is_file() or not ico.is_file():
        run([sys.executable, str(ROOT / "packaging" / "make_icons.py")])
    return png, ico


def copy_notices(dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for path in notice_paths():
        name = "OFL.txt" if path.name == "OFL.txt" else path.name
        if path.name == "router-icon.svg":
            continue
        shutil.copy2(path, dest / name)


def find_iscc() -> Path | None:
    env = os.environ.get("ISCC")
    if env and Path(env).is_file():
        return Path(env)
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


def build_windows_setup(version: str, out_dir: Path) -> Path:
    png, ico = ensure_icons()
    del png
    tools = ROOT / "dist" / "tools"
    installer = download_verified(INNO_URL, tools / f"innosetup-{INNO_VERSION}.exe", INNO_SHA256)
    webview2 = download_verified(WEBVIEW2_URL, tools / "MicrosoftEdgeWebview2Setup.exe", WEBVIEW2_SHA256)
    iscc = find_iscc()
    if iscc is None:
        setup_dir = tools / "inno"
        setup_dir.mkdir(parents=True, exist_ok=True)
        subprocess.check_call(
            [
                str(installer),
                "/VERYSILENT",
                "/SUPPRESSMSGBOXES",
                "/NORESTART",
                f"/DIR={setup_dir}",
            ]
        )
        iscc = setup_dir / "ISCC.exe"
    if not iscc.is_file():
        raise SystemExit(f"Inno Setup compiler missing: {iscc}")
    run(
        [
            str(iscc),
            f"/DAppVersion={version}",
            f"/DSourceExe={ROOT / 'dist' / 'LiberalisControlCenter.exe'}",
            f"/DIconFile={ico}",
            f"/DWebView2Setup={webview2}",
            f"/DWebView2Sha256={WEBVIEW2_SHA256}",
            str(ROOT / "packaging" / "windows" / "suncomm.iss"),
        ]
    )
    built = ROOT / "dist" / "release" / f"LiberalisControlCenter-Setup-{version}.exe"
    dest = out_dir / built.name
    if built.resolve() != dest.resolve():
        shutil.copy2(built, dest)
    if not dest.is_file():
        raise SystemExit(f"Windows setup missing: {dest}")
    print(f"Wrote {dest}")
    return dest


def build_macos_dmg(version: str, out_dir: Path) -> Path:
    app = ROOT / "dist" / "Liberalis Control Center.app"
    if not app.is_dir():
        raise SystemExit(f"Expected macOS app bundle missing: {app}")
    stage = ROOT / "dist" / "dmg-stage"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    shutil.copytree(app, stage / app.name, symlinks=True)
    resources = stage / app.name / "Contents" / "Resources"
    # Notices must land in the bundle before the final signature. Adding them
    # after PyInstaller signs the app breaks the seal and Gatekeeper reports
    # the quarantined app as damaged.
    copy_notices(resources)
    subprocess.check_call(["codesign", "--force", "--deep", "-s", "-", str(stage / app.name)])
    copy_notices(stage)
    os.symlink("/Applications", stage / "Applications")
    dest = out_dir / f"LiberalisControlCenter-{version}-macos-arm64.dmg"
    if dest.exists():
        dest.unlink()
    subprocess.check_call(
        [
            "hdiutil",
            "create",
            "-volname",
            "Liberalis Control Center",
            "-srcfolder",
            str(stage),
            "-ov",
            "-format",
            "UDZO",
            str(dest),
        ]
    )
    print(f"Wrote {dest}")
    return dest


def build_linux_appimage(version: str, out_dir: Path) -> Path:
    binary = ROOT / "dist" / "LiberalisControlCenter"
    if not binary.is_file():
        raise SystemExit(f"Expected Linux binary missing: {binary}")
    png, _ico = ensure_icons()
    tools = ROOT / "dist" / "tools"
    tool = download_verified(APPIMAGE_TOOL_URL, tools / "appimagetool-x86_64.AppImage", APPIMAGE_TOOL_SHA256)
    runtime = download_verified(APPIMAGE_RUNTIME_URL, tools / "runtime-x86_64", APPIMAGE_RUNTIME_SHA256)
    tool.chmod(0o755)
    appdir = ROOT / "dist" / "AppDir"
    if appdir.exists():
        shutil.rmtree(appdir)
    (appdir / "usr" / "bin").mkdir(parents=True)
    (appdir / "usr" / "share" / "applications").mkdir(parents=True)
    (appdir / "usr" / "share" / "icons" / "hicolor" / "128x128" / "apps").mkdir(parents=True)
    shutil.copy2(binary, appdir / "usr" / "bin" / "LiberalisControlCenter")
    (appdir / "usr" / "bin" / "LiberalisControlCenter").chmod(0o755)
    shutil.copy2(ROOT / "packaging" / "linux" / "AppRun", appdir / "AppRun")
    (appdir / "AppRun").chmod(0o755)
    desktop = ROOT / "packaging" / "linux" / "liberalis-control-center.desktop"
    shutil.copy2(desktop, appdir / "liberalis-control-center.desktop")
    shutil.copy2(desktop, appdir / "usr" / "share" / "applications" / "liberalis-control-center.desktop")
    shutil.copy2(png, appdir / "liberalis-control-center.png")
    shutil.copy2(png, appdir / "usr" / "share" / "icons" / "hicolor" / "128x128" / "apps" / "liberalis-control-center.png")
    copy_notices(appdir)
    dest = out_dir / f"LiberalisControlCenter-{version}-x86_64.AppImage"
    if dest.exists():
        dest.unlink()
    env = dict(os.environ, ARCH="x86_64", APPIMAGE_EXTRACT_AND_RUN="1")
    subprocess.check_call(
        [str(tool), "--runtime-file", str(runtime), str(appdir), str(dest)],
        env=env,
    )
    dest.chmod(0o755)
    print(f"Wrote {dest}")
    return dest


def tar_files(files: list[Path], dest: Path, arc_root: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    with tarfile.open(dest, "w:gz") as tf:
        for path in files:
            name = "OFL.txt" if path.name == "OFL.txt" else path.name
            tf.add(path, arcname=f"{arc_root}/{name}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build standalone Liberalis Control Center binaries")
    parser.add_argument("--out", default=str(ROOT / "dist" / "release"), help="Folder for packaged archives")
    parser.add_argument("--skip-pyinstaller", action="store_true", help="Only package existing dist/ output")
    parser.add_argument("--skip-gui", action="store_true", help="Skip the graphical installer, dmg, and AppImage")
    args = parser.parse_args(argv)

    version = read_app_version()
    print(f"Building Liberalis Control Center {version}")

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    notices = notice_paths()

    if not args.skip_pyinstaller:
        run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", str(SPEC)])

    dist = ROOT / "dist"
    platform = sys.platform

    if platform.startswith("win"):
        exe = dist / "LiberalisControlCenter.exe"
        if not exe.is_file():
            raise SystemExit(f"Expected Windows binary missing: {exe}")
        archive = out_dir / "LiberalisControlCenter-windows-x64.zip"
        zip_files([exe, *notices], archive)
        print(f"Wrote {archive}")
        if not args.skip_pyinstaller and not args.skip_gui:
            build_windows_setup(version, out_dir)
        return 0

    if platform == "darwin":
        app = dist / "Liberalis Control Center.app"
        if not app.is_dir():
            raise SystemExit(f"Expected macOS app bundle missing: {app}")
        archive = out_dir / "LiberalisControlCenter-macos-arm64.zip"
        extra = list(notices)
        for name in ("install.sh", "uninstall.sh"):
            src = ROOT / name
            if src.is_file():
                extra.append(src)
        zip_dir(app, archive, extra)
        print(f"Wrote {archive}")
        if not args.skip_pyinstaller and not args.skip_gui:
            build_macos_dmg(version, out_dir)
        return 0

    binary = dist / "LiberalisControlCenter"
    if not binary.is_file():
        raise SystemExit(f"Expected Linux binary missing: {binary}")
    os.chmod(binary, 0o755)
    archive = out_dir / "LiberalisControlCenter-linux-x64.tar.gz"
    extras = [binary, *notices]
    for name in ("install.sh", "uninstall.sh"):
        src = ROOT / name
        if src.is_file():
            extras.append(src)
    tar_files(extras, archive, "LiberalisControlCenter-linux-x64")
    print(f"Wrote {archive}")
    if not args.skip_pyinstaller and not args.skip_gui:
        build_linux_appimage(version, out_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
