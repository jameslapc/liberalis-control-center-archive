# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 jameslapc
"""Installer, packaging, frozen STATIC_DIR, and workflow presence checks."""
from __future__ import annotations

import importlib
import stat
import subprocess
import sys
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
    "packaging/suncomm_control_center.spec",
    "packaging/requirements-build.txt",
    ".github/workflows/ci.yml",
    ".github/workflows/release.yml",
    "tests/test_install_packaging.py",
]

SHELL_SCRIPTS = [
    "install.sh",
    "uninstall.sh",
    "install-desktop.sh",
    "uninstall-desktop.sh",
    "run.sh",
    "SuncommControlCenter",
    "tests/fixtures/keep-suncomm-reachable.sh",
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
            "packaging/suncomm_control_center.spec",
            "packaging/build.py",
            "packaging/frozen_entry.py",
            ".github/workflows/ci.yml",
            ".github/workflows/release.yml",
        ]
        for rel in required:
            self.assertTrue((ROOT / rel).is_file(), rel)

    def test_shell_scripts_pass_bash_n(self):
        for rel in SHELL_SCRIPTS:
            path = ROOT / rel
            self.assertTrue(path.is_file(), rel)
            proc = subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, f"{rel}: {proc.stderr}")

    def test_install_scripts_are_executable(self):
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
        text = (ROOT / "packaging" / "suncomm_control_center.spec").read_text(encoding="utf-8")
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
        self.assertIn("SuncommControlCenter-windows-x64.zip", rel)
        self.assertIn("SuncommControlCenter-linux-x64.tar.gz", rel)
        self.assertIn("SuncommControlCenter-macos-arm64.zip", rel)
        self.assertIn("SHA256SUMS.txt", rel)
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
        self.assertIn("~/.config/suncomm-ui", uninstall)
        self.assertIn("--purge-config", uninstall)
        ps_install = (ROOT / "install.ps1").read_text(encoding="utf-8")
        ps_uninstall = (ROOT / "uninstall.ps1").read_text(encoding="utf-8")
        self.assertIn("pythonw.exe", ps_install)
        self.assertIn("PurgeConfig", ps_uninstall)
        self.assertIn("LOCALAPPDATA", ps_install)

    def test_readme_installation_section(self):
        md = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("## Installation", md)
        self.assertIn("SuncommControlCenter-windows-x64.zip", md)
        self.assertIn("SuncommControlCenter-macos-arm64.zip", md)
        self.assertIn("SuncommControlCenter-linux-x64.tar.gz", md)
        self.assertIn("./install.sh", md)
        self.assertIn("install.ps1", md)
        self.assertIn("--demo", md)
        self.assertIn("curl -fsSL", md)


class TestCliFlags(unittest.TestCase):
    def test_launcher_documents_demo_browser_and_port(self):
        text = (ROOT / "SuncommControlCenter").read_text(encoding="utf-8")
        self.assertIn("--demo", text)
        self.assertIn("--browser", text)
        self.assertIn("--port", text)


if __name__ == "__main__":
    unittest.main()
