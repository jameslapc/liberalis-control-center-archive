# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 jameslapc
"""Settings migration from the previous suncomm-ui config folder."""
from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import suncomm_ui as ui  # noqa: E402


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


class TestRenameMigration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.legacy = self.root / "suncomm-ui"
        self.dest = self.root / "liberalis-control-center"

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, folder: Path, name: str, text: str, mode: int = 0o600) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        path.write_text(text, encoding="utf-8")
        os.chmod(path, mode)
        os.chmod(folder, 0o700)
        return path

    def test_fresh_install_creates_nothing_from_missing_legacy(self):
        result = ui.migrate_legacy_settings(self.legacy, self.dest)
        self.assertEqual(result["copied"], 0)
        self.assertFalse(self.dest.exists())

    def test_old_only_copies_settings_history_and_login(self):
        self._write(self.legacy, "config.json", json.dumps({"password": "saved-login", "host": "192.168.88.1"}))
        history = self._write(self.legacy, "signal_history.db", "history-bytes", 0o600)
        result = ui.migrate_legacy_settings(self.legacy, self.dest)
        self.assertGreaterEqual(result["copied"], 2)
        copied = json.loads((self.dest / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(copied["password"], "saved-login")
        self.assertEqual((self.dest / "signal_history.db").read_text(encoding="utf-8"), "history-bytes")
        self.assertTrue((self.legacy / "config.json").is_file())
        self.assertEqual((self.legacy / "signal_history.db").read_text(encoding="utf-8"), "history-bytes")
        if os.name != "nt":
            self.assertEqual(_mode(self.dest / "config.json"), 0o600)
            self.assertEqual(_mode(self.dest / "signal_history.db"), _mode(history))
            self.assertEqual(_mode(self.dest), 0o700)

    def test_both_present_keeps_newer_destination_settings(self):
        old = self._write(self.legacy, "config.json", '{"from":"old"}\n')
        new = self._write(self.dest, "config.json", '{"from":"new"}\n')
        os.utime(old, (1_700_000_000, 1_700_000_000))
        os.utime(new, (1_800_000_000, 1_800_000_000))
        self._write(self.legacy, "signal_history.db", "legacy-history")
        result = ui.migrate_legacy_settings(self.legacy, self.dest)
        self.assertEqual((self.dest / "config.json").read_text(encoding="utf-8"), '{"from":"new"}\n')
        self.assertEqual((self.dest / "signal_history.db").read_text(encoding="utf-8"), "legacy-history")
        self.assertGreaterEqual(result["skipped"], 1)

    def test_interrupted_copy_can_finish_on_the_next_run(self):
        self._write(self.legacy, "config.json", '{"password":"saved-login"}\n')
        self._write(self.legacy, "signal_history.db", "history-bytes")
        with self.assertRaises(RuntimeError):
            ui.migrate_legacy_settings(self.legacy, self.dest, interrupt_after=1)
        leftovers = list(self.dest.glob("*.migrating")) + list(self.dest.glob(".*.migrating"))
        # A crash may leave a temp file; the next run must still complete.
        result = ui.migrate_legacy_settings(self.legacy, self.dest)
        self.assertTrue((self.dest / "config.json").is_file())
        self.assertTrue((self.dest / "signal_history.db").is_file())
        self.assertEqual(
            json.loads((self.dest / "config.json").read_text(encoding="utf-8"))["password"],
            "saved-login",
        )
        self.assertEqual(list(self.dest.glob(".*.migrating")), [])
        self.assertGreaterEqual(result["copied"] + result["skipped"], 1)
        del leftovers

    def test_second_run_is_idempotent(self):
        self._write(self.legacy, "config.json", '{"password":"saved-login"}\n')
        first = ui.migrate_legacy_settings(self.legacy, self.dest)
        before = (self.dest / "config.json").read_text(encoding="utf-8")
        second = ui.migrate_legacy_settings(self.legacy, self.dest)
        self.assertEqual((self.dest / "config.json").read_text(encoding="utf-8"), before)
        self.assertGreaterEqual(first["copied"], 1)
        self.assertEqual(second["copied"], 0)
        self.assertGreaterEqual(second["skipped"], 1)

    def test_load_config_migrates_when_using_the_default_folder(self):
        home = self.root / "home"
        home.mkdir(parents=True)
        saved = {
            "HOME": os.environ.get("HOME"),
            "USERPROFILE": os.environ.get("USERPROFILE"),
            "CONFIG_DIR": ui.CONFIG_DIR,
            "CONFIG_PATH": ui.CONFIG_PATH,
        }
        try:
            # Path.home() follows HOME on Unix and USERPROFILE on Windows.
            os.environ["HOME"] = str(home)
            os.environ["USERPROFILE"] = str(home)
            self.assertEqual(Path.home().resolve(), home.resolve())
            legacy = Path.home() / ".config" / "suncomm-ui"
            dest = ui.default_config_dir()
            self._write(legacy, "config.json", json.dumps({"mode": "wapi", "password": "saved-login", "host": "192.168.88.1"}))
            ui.CONFIG_DIR = dest
            ui.CONFIG_PATH = dest / "config.json"
            cfg = ui.load_config()
            self.assertEqual(cfg.get("password"), "saved-login")
            self.assertTrue((dest / "config.json").is_file())
            self.assertTrue((legacy / "config.json").is_file())
        finally:
            for key in ("HOME", "USERPROFILE"):
                if saved[key] is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = saved[key]
            ui.CONFIG_DIR = saved["CONFIG_DIR"]
            ui.CONFIG_PATH = saved["CONFIG_PATH"]


if __name__ == "__main__":
    unittest.main()
