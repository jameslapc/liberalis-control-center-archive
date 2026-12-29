# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 jameslapc
"""Installer, packaging, frozen STATIC_DIR, and workflow presence checks."""
from __future__ import annotations

import importlib
import os
import shutil
import stat
import subprocess
import sys
import tempfile as tempfile_mod
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import suncomm_ui as ui  # noqa: E402
import desktop_app  # noqa: E402

NEW_TEXT_FILES = [
    "install.sh",
    "uninstall.sh",
    "install.ps1",
    "uninstall.ps1",
    "requirements-desktop.txt",
    "packaging/frozen_entry.py",
    "packaging/build.py",
    "packaging/liberalis_control_center.spec",
    "packaging/requirements-build.txt",
    "packaging/make_icons.py",
    "packaging/linux/AppRun",
    "packaging/windows/suncomm.iss",
    ".github/workflows/ci.yml",
    ".github/workflows/release.yml",
    "tests/test_install_packaging.py",
    "tests/test_cross_platform.py",
    "THIRD_PARTY_NOTICES.txt",
    "README.txt",
]

SHELL_SCRIPTS = [
    "install.sh",
    "uninstall.sh",
    "install-desktop.sh",
    "uninstall-desktop.sh",
    "run.sh",
    "LiberalisControlCenter",
    "tests/fixtures/keep-suncomm-reachable.sh",
    "packaging/linux/AppRun",
]


class TestStaticDirResolution(unittest.TestCase):
    def test_source_static_dir_points_at_repo_static(self):
        self.assertEqual(ui.resource_root(), ROOT)
        self.assertEqual(ui.STATIC_DIR, ROOT / "static")
        self.assertTrue((ui.STATIC_DIR / "index.html").is_file())
        self.assertTrue((ui.STATIC_DIR.parent / "branding.json").is_file())
        self.assertEqual(desktop_app.page_path(), ROOT / "static" / "index.html")

    def test_frozen_meipass_is_used_for_static_and_branding(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp)
            (bundle / "static").mkdir()
            (bundle / "static" / "index.html").write_text("<html>frozen</html>", encoding="utf-8")
            (bundle / "branding.json").write_text('{"theme": "plain"}', encoding="utf-8")
            old = getattr(sys, "_MEIPASS", None)
            sys._MEIPASS = str(bundle)  # type: ignore[attr-defined]
            try:
                reloaded = importlib.reload(ui)
                self.assertEqual(reloaded.resource_root(), bundle)
                self.assertEqual(reloaded.STATIC_DIR, bundle / "static")
                self.assertTrue((reloaded.STATIC_DIR / "index.html").is_file())
                self.assertTrue((reloaded.STATIC_DIR.parent / "branding.json").is_file())
            finally:
                if old is None:
                    if hasattr(sys, "_MEIPASS"):
                        delattr(sys, "_MEIPASS")
                else:
                    sys._MEIPASS = old  # type: ignore[attr-defined]
                importlib.reload(ui)
                importlib.reload(desktop_app)
            self.assertEqual(ui.STATIC_DIR, ROOT / "static")
            self.assertEqual(desktop_app.page_path(), ROOT / "static" / "index.html")


class TestInstallerFilesAndSyntax(unittest.TestCase):
    def test_required_installer_and_workflow_files_exist(self):
        required = [
            "install.sh",
            "uninstall.sh",
            "install.ps1",
            "uninstall.ps1",
            "install-desktop.sh",
            "uninstall-desktop.sh",
            "requirements-desktop.txt",
            "packaging/liberalis_control_center.spec",
            "packaging/build.py",
            "packaging/frozen_entry.py",
            "packaging/make_icons.py",
            "packaging/windows/suncomm.iss",
            "packaging/linux/AppRun",
            "packaging/linux/liberalis-control-center.desktop",
            ".github/workflows/ci.yml",
            ".github/workflows/release.yml",
        ]
        for rel in required:
            self.assertTrue((ROOT / rel).is_file(), rel)

    def test_shell_scripts_pass_bash_n(self):
        # Linux CI already runs bash -n. Git Bash on Windows mangles native paths.
        if sys.platform == "win32":
            return
        for rel in SHELL_SCRIPTS:
            path = ROOT / rel
            self.assertTrue(path.is_file(), rel)
            proc = subprocess.run(["bash", "-n", rel], cwd=str(ROOT), capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, f"{rel}: {proc.stdout}{proc.stderr}")

    def test_install_scripts_are_executable(self):
        if sys.platform == "win32":
            return
        for rel in ("install.sh", "uninstall.sh", "install-desktop.sh", "uninstall-desktop.sh"):
            mode = (ROOT / rel).stat().st_mode
            self.assertTrue(mode & stat.S_IXUSR, rel)

    def test_spdx_headers_on_new_files(self):
        for rel in NEW_TEXT_FILES:
            text = (ROOT / rel).read_text(encoding="utf-8")
            head = "\n".join(text.splitlines()[:8])
            self.assertIn("SPDX-License-Identifier: GPL-3.0-or-later", head, rel)
            self.assertIn("Copyright (C) 2026 jameslapc", head, rel)
        for rel in ("install.sh", "uninstall.sh", "packaging/frozen_entry.py", "packaging/build.py"):
            self.assertTrue((ROOT / rel).read_text(encoding="utf-8").startswith("#!"), rel)

    def test_desktop_helpers_delegate_to_full_installers(self):
        install = (ROOT / "install-desktop.sh").read_text(encoding="utf-8")
        uninstall = (ROOT / "uninstall-desktop.sh").read_text(encoding="utf-8")
        self.assertIn("install.sh", install)
        self.assertIn("uninstall.sh", uninstall)
        self.assertIn("--purge-config", uninstall)

    def test_requirements_pin_pywebview(self):
        text = (ROOT / "requirements-desktop.txt").read_text(encoding="utf-8")
        self.assertRegex(text, r"pywebview==\d+\.\d+")

    def test_spec_bundles_static_and_branding(self):
        text = (ROOT / "packaging" / "liberalis_control_center.spec").read_text(encoding="utf-8")
        self.assertIn("static", text)
        self.assertIn("branding.json", text)
        self.assertIn("frozen_entry.py", text)

    def test_workflows_cover_ci_and_release_artifacts(self):
        ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        rel = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        self.assertIn("pytest", ci)
        self.assertIn("bash -n", ci)
        self.assertIn("3.11", ci)
        self.assertIn("3.12", ci)
        self.assertIn("ubuntu-latest", ci)
        self.assertIn("windows-latest", rel)
        self.assertIn("macos-latest", rel)
        self.assertIn("windows-latest", ci)
        self.assertIn("macos-latest", ci)
        self.assertIn("REQUIRE_BROWSER_TESTS", ci)
        self.assertIn("permissions:", ci)
        self.assertIn("contents: read", ci)
        self.assertIn("LiberalisControlCenter-windows-x64.zip", rel)
        self.assertIn("LiberalisControlCenter-linux-x64.tar.gz", rel)
        self.assertIn("LiberalisControlCenter-macos-arm64.zip", rel)
        self.assertIn("LiberalisControlCenter-Setup-", rel)
        self.assertIn("macos-arm64.dmg", rel)
        self.assertIn("x86_64.AppImage", rel)
        self.assertIn("SHA256SUMS.txt", rel)
        self.assertIn("VERYSILENT", ci)
        self.assertIn("appimage-extract-and-run", ci)
        self.assertIn("hdiutil", ci)
        self.assertIn("codesign --verify --deep --strict", ci)
        self.assertIn("spctl -a -vv -t exec", ci)
        self.assertIn("python -m pytest -q", ci)
        build = (ROOT / "packaging" / "build.py").read_text(encoding="utf-8")
        self.assertIn('codesign", "--force", "--deep", "-s", "-"', build)
        iss = (ROOT / "packaging" / "windows" / "suncomm.iss").read_text(encoding="utf-8")
        self.assertIn("{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}", iss)
        self.assertIn("MicrosoftEdgeWebview2Setup.exe", iss)
        self.assertIn("GetSHA256OfFile", iss)
        self.assertIn("/silent /install", iss)
        self.assertIn("DisableDirPage=yes", iss)
        self.assertIn("InitializeUninstall", iss)
        self.assertIn("PURGESETTINGS", iss)
        self.assertIn("GetEnv('USERPROFILE')", iss)
        self.assertNotIn("{userdocs}\\..\\.config\\suncomm-ui", iss)
        self.assertIn("PURGESETTINGS=1", ci)
        self.assertIn("Refuse an overlapping install folder", ci)
        build = (ROOT / "packaging" / "build.py").read_text(encoding="utf-8")
        self.assertIn("63e5bf691a7ef836950a28ab98dca63a0572bdadabe15a69588e61cf7f1812a1", build)
        self.assertIn("workflow_dispatch", rel)
        self.assertIn("v*", rel)

    def test_hygiene_scan_skips_git_directory(self):
        src = (ROOT / "tests" / "test_v160.py").read_text(encoding="utf-8")
        self.assertIn(".git", src)
        self.assertIn("SKIP_PARTS", src)

    def test_installers_never_require_sudo_or_touch_config_by_default(self):
        install = (ROOT / "install.sh").read_text(encoding="utf-8")
        uninstall = (ROOT / "uninstall.sh").read_text(encoding="utf-8")
        self.assertNotRegex(install, r"(?m)^\s*sudo\b")
        self.assertIn("without sudo", install)
        self.assertIn("~/.config/liberalis-control-center", uninstall)
        self.assertIn("--purge-config", uninstall)
        ps_install = (ROOT / "install.ps1").read_text(encoding="utf-8")
        ps_uninstall = (ROOT / "uninstall.ps1").read_text(encoding="utf-8")
        self.assertIn("pythonw.exe", ps_install)
        self.assertIn("PurgeConfig", ps_uninstall)
        self.assertIn("LOCALAPPDATA", ps_install)

    def test_readme_installation_section(self):
        md = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("## Download and install", md)
        self.assertIn("LiberalisControlCenter-Setup-", md)
        self.assertIn("macos-arm64.dmg", md)
        self.assertIn("x86_64.AppImage", md)
        self.assertIn("./install.sh", md)
        self.assertIn("install.ps1", md)
        self.assertIn("--demo", md)
        self.assertNotIn("curl -fsSL", md)
        self.assertIn("git clone", md)
        self.assertLess(md.find("## Download and install"), md.find("## Advanced: install from source"))
        self.assertLess(md.find("## Download and install"), md.find("git clone"))
        self.assertIn("experimental", md.lower())
        self.assertIn("Open Anyway", md)
        self.assertIn('"Liberalis Control Center" Not Opened. Apple could not verify "Liberalis Control Center" is free of malware', md)
        self.assertIn("administrator password or Touch ID", md)
        self.assertIn("Windows protected your PC", md)
        self.assertIn("Unknown publisher", md)
        self.assertIn("More info", md)
        self.assertIn("Run anyway", md)
        self.assertIn("Library/Application Support/LiberalisControlCenter", (ROOT / "install.sh").read_text(encoding="utf-8"))
        self.assertIn("Allow executing as program", md)
        self.assertIn("SmartScreen", md)
        self.assertIn("arm64", md)


@unittest.skipIf(sys.platform == "win32", "POSIX-only: install.sh Unix installer tests need bash, a home directory layout, and Unix file modes")
class TestUnixInstallerBehavior(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile_mod.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.env = dict(os.environ, HOME=str(self.home), XDG_DATA_HOME=str(self.home / ".local" / "share"))
        if sys.platform == "darwin":
            self.install_dir = self.home / "Library" / "Application Support" / "LiberalisControlCenter"
        else:
            self.install_dir = self.home / ".local" / "share" / "liberalis-control-center"
        cfg = self.home / ".config" / "liberalis-control-center"
        cfg.mkdir(parents=True)
        (cfg / "config.json").write_text('{"keep": true}\n', encoding="utf-8")
        legacy = self.home / ".config" / "suncomm-ui"
        legacy.mkdir(parents=True)
        (legacy / "config.json").write_text('{"legacy": true}\n', encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_install(self, cwd=None, extra_env=None):
        env = dict(self.env)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            ["bash", str(ROOT / "install.sh")],
            cwd=str(cwd or ROOT),
            env=env,
            capture_output=True,
            text=True,
        )

    def test_refuse_install_from_inside_install_dir(self):
        first = self.run_install()
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        marker = self.install_dir / "suncomm_ui.py"
        before = marker.read_text(encoding="utf-8")
        nested = subprocess.run(
            ["bash", str(self.install_dir / "install.sh")],
            cwd=str(self.install_dir),
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(nested.returncode, 0, nested.stdout + nested.stderr)
        self.assertTrue(marker.is_file())
        self.assertEqual(marker.read_text(encoding="utf-8"), before)
        self.assertTrue((self.home / ".config" / "liberalis-control-center" / "config.json").is_file())
        self.assertTrue((self.home / ".config" / "suncomm-ui" / "config.json").is_file())

    def test_mid_copy_failure_leaves_existing_install(self):
        first = self.run_install()
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        stamp = self.install_dir / "suncomm_ui.py"
        before = stamp.read_bytes()
        failed = self.run_install(extra_env={"SUNCOMM_INSTALL_TEST_FAIL": "stage"})
        self.assertNotEqual(failed.returncode, 0)
        self.assertTrue(stamp.is_file())
        self.assertEqual(stamp.read_bytes(), before)
        self.assertTrue((self.install_dir / ".liberalis-control-center-install").is_file())

    def test_install_reinstall_and_uninstall_keep_or_purge_settings(self):
        first = self.run_install()
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        self.assertTrue((self.install_dir / ".liberalis-control-center-install").is_file())
        self.assertTrue((self.home / ".local" / "bin" / "liberalis-control-center").exists())
        second = self.run_install()
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertEqual(
            (self.home / ".config" / "liberalis-control-center" / "config.json").read_text(encoding="utf-8"),
            '{"keep": true}\n',
        )
        uninstall = subprocess.run(
            ["bash", str(ROOT / "uninstall.sh")],
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(uninstall.returncode, 0, uninstall.stdout + uninstall.stderr)
        self.assertFalse(self.install_dir.exists())
        self.assertTrue((self.home / ".config" / "liberalis-control-center" / "config.json").is_file())
        self.assertTrue((self.home / ".config" / "suncomm-ui" / "config.json").is_file())
        again = self.run_install()
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        purged = subprocess.run(
            ["bash", str(ROOT / "uninstall.sh"), "--purge-config"],
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(purged.returncode, 0, purged.stdout + purged.stderr)
        self.assertFalse((self.home / ".config" / "liberalis-control-center").exists())
        self.assertFalse((self.home / ".config" / "suncomm-ui").exists())

    def test_installer_replaces_legacy_named_install(self):
        if sys.platform == "darwin":
            legacy_dir = self.home / "Library" / "Application Support" / "SuncommControlCenter"
            legacy_app = self.home / "Applications" / "Suncomm Control Center.app"
            legacy_app.mkdir(parents=True)
        else:
            legacy_dir = self.home / ".local" / "share" / "suncomm-control-center"
            desktop = self.home / ".local" / "share" / "applications"
            desktop.mkdir(parents=True)
            (desktop / "suncomm-control-center.desktop").write_text("[Desktop Entry]\nName=Suncomm Control Center\n", encoding="utf-8")
            bindir = self.home / ".local" / "bin"
            bindir.mkdir(parents=True)
            (bindir / "suncomm-control-center").write_text("#!/bin/sh\n", encoding="utf-8")
        legacy_dir.mkdir(parents=True)
        (legacy_dir / ".suncomm-control-center-install").write_text("suncomm-control-center\nversion=1.7.1\n", encoding="utf-8")
        (legacy_dir / "suncomm_ui.py").write_text("# leftover\n", encoding="utf-8")
        proc = self.run_install()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue(self.install_dir.is_dir())
        self.assertFalse(legacy_dir.exists())
        self.assertTrue((self.home / ".config" / "suncomm-ui" / "config.json").is_file())
        if sys.platform == "darwin":
            self.assertFalse((self.home / "Applications" / "Suncomm Control Center.app").exists())
            self.assertTrue((self.home / "Applications" / "Liberalis Control Center.app").is_dir())
        else:
            self.assertFalse((self.home / ".local" / "share" / "applications" / "suncomm-control-center.desktop").exists())
            self.assertTrue((self.home / ".local" / "share" / "applications" / "liberalis-control-center.desktop").is_file())
            self.assertFalse((self.home / ".local" / "bin" / "suncomm-control-center").exists())
            self.assertTrue((self.home / ".local" / "bin" / "liberalis-control-center").exists())


class TestArchiveNotices(unittest.TestCase):
    def test_linux_archive_contains_license_files(self):
        if sys.platform == "win32" or sys.platform == "darwin":
            # Still verify the helper list; full tar packaging is exercised on Linux CI.
            for name in ("LICENSE", "THIRD_PARTY_NOTICES.txt", "README.txt"):
                self.assertTrue((ROOT / name).is_file(), name)
            self.assertTrue((ROOT / "static" / "fonts" / "OFL.txt").is_file())
            return
        dist = ROOT / "dist"
        dist.mkdir(exist_ok=True)
        dummy = dist / "LiberalisControlCenter"
        dummy.write_bytes(b"\x7fELF-dummy")
        dummy.chmod(0o755)
        out = Path(tempfile_mod.mkdtemp(prefix="scc-archive-"))
        try:
            proc = subprocess.run(
                [sys.executable, str(ROOT / "packaging" / "build.py"), "--skip-pyinstaller", "--out", str(out)],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            archive = out / "LiberalisControlCenter-linux-x64.tar.gz"
            self.assertTrue(archive.is_file())
            import tarfile

            with tarfile.open(archive, "r:gz") as tf:
                names = set(tf.getnames())
            for needed in (
                "LiberalisControlCenter-linux-x64/LICENSE",
                "LiberalisControlCenter-linux-x64/OFL.txt",
                "LiberalisControlCenter-linux-x64/THIRD_PARTY_NOTICES.txt",
                "LiberalisControlCenter-linux-x64/README.txt",
            ):
                self.assertIn(needed, names)
        finally:
            dummy.unlink(missing_ok=True)
            shutil.rmtree(out, ignore_errors=True)


class TestCliFlags(unittest.TestCase):
    def test_launcher_documents_demo_browser_and_port(self):
        text = (ROOT / "LiberalisControlCenter").read_text(encoding="utf-8")
        self.assertIn("--demo", text)
        self.assertIn("--browser", text)
        self.assertIn("--port", text)


if __name__ == "__main__":
    unittest.main()
