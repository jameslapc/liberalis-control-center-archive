# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 jameslapc
"""v1.6.4 tests: per-theme color overrides, hex validation, persistence, and reset."""
from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import desktop_app  # noqa: E402
import suncomm_ui as ui  # noqa: E402

LAYOUTS = ("classic", "merlin", "glinet", "noc", "luci")
MODES = ("dark", "light")
KEYS = ("accent", "bg", "surface", "text", "ok", "warn", "bad")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = {n: getattr(ui, n) for n in ("CONFIG_DIR", "CONFIG_PATH", "VPN_BACKUP_PATH")}
        ui.CONFIG_DIR = Path(self.tmp.name)
        ui.CONFIG_PATH = ui.CONFIG_DIR / "config.json"
        ui.VPN_BACKUP_PATH = ui.CONFIG_DIR / "vpn-backup.json"
        self.app = ui.SuncommApp(force_demo=True)
        self.bridge = desktop_app.DesktopBridge(self.app)

    def tearDown(self):
        self.app.signal_history.close()
        for n, v in self.saved.items():
            setattr(ui, n, v)
        self.tmp.cleanup()

    def post(self, body):
        return ui.dispatch_api(self.app, "POST", "/api/settings", body)

    def get(self):
        return ui.dispatch_api(self.app, "GET", "/api/settings")


class TestThemeColorValidation(Base):
    def test_settings_include_empty_theme_colors(self):
        rep = self.get()
        self.assertEqual(rep.status, 200)
        self.assertEqual(rep.payload.get("theme_colors"), {})
        self.assertEqual(list(rep.payload.get("theme_color_keys") or []), list(KEYS))

    def test_good_hex_is_saved_and_normalized(self):
        rep = self.post({"theme_colors": {"classic": {"dark": {"accent": "#F0A", "bg": "#112233"}}}})
        self.assertEqual(rep.status, 200, rep.payload)
        saved = rep.payload["theme_colors"]["classic"]["dark"]
        self.assertEqual(saved["accent"], "#ff00aa")
        self.assertEqual(saved["bg"], "#112233")
        again = self.get().payload["theme_colors"]["classic"]["dark"]
        self.assertEqual(again["accent"], "#ff00aa")
        self.assertEqual(again["bg"], "#112233")

    def test_short_and_long_hex_both_accepted(self):
        for raw, want in (("#abc", "#aabbcc"), ("#ABC", "#aabbcc"), ("#a1B2c3", "#a1b2c3")):
            rep = self.post({"theme_colors": {"merlin": {"light": {"text": raw}}}})
            self.assertEqual(rep.status, 200, raw)
            self.assertEqual(rep.payload["theme_colors"]["merlin"]["light"]["text"], want)

    def test_bad_hex_is_rejected(self):
        before = self.get().payload.get("theme_colors")
        for bad in ("red", "112233", "#12", "#1234", "#12345", "#gg0000", "#12345678",
                    "rgb(1,2,3)", "", " #fff", "#fff ", None, 12, ["#fff"]):
            rep = self.post({"theme_colors": {"classic": {"dark": {"accent": bad}}}})
            self.assertEqual(rep.status, 400, bad)
            self.assertFalse(rep.payload.get("ok", True))
            self.assertIn("hex", (rep.payload.get("error") or "").lower())
        self.assertEqual(self.get().payload.get("theme_colors"), before)

    def test_unknown_theme_or_key_is_rejected(self):
        ok = self.post({"theme_colors": {"classic": {"dark": {"accent": "#abcdef"}}}})
        self.assertEqual(ok.status, 200, ok.payload)
        cases = [
            {"theme_colors": {"neon": {"dark": {"accent": "#ffffff"}}}},
            {"theme_colors": {"classic": {"dusk": {"accent": "#ffffff"}}}},
            {"theme_colors": {"classic": {"dark": {"primary": "#ffffff"}}}},
            {"theme_colors": {"classic": {"dark": {"--accent": "#ffffff"}}}},
            {"theme_colors": ["classic"]},
            {"theme_colors": {"classic": "#ffffff"}},
        ]
        for body in cases:
            rep = self.post(body)
            self.assertEqual(rep.status, 400, body)
            err = (rep.payload.get("error") or "").lower()
            self.assertTrue("unknown" in err or "theme" in err or "color" in err, err)
        self.assertEqual(self.get().payload["theme_colors"]["classic"]["dark"]["accent"], "#abcdef")

    def test_partial_update_keeps_other_keys(self):
        self.post({"theme_colors": {"classic": {"dark": {"accent": "#112233", "text": "#eeeeee"}}}})
        rep = self.post({"theme_colors": {"classic": {"dark": {"bg": "#010203"}}}})
        dark = rep.payload["theme_colors"]["classic"]["dark"]
        self.assertEqual(dark["accent"], "#112233")
        self.assertEqual(dark["text"], "#eeeeee")
        self.assertEqual(dark["bg"], "#010203")

    def test_light_and_dark_are_kept_separately(self):
        self.post({"theme_colors": {"luci": {"dark": {"accent": "#111111"}, "light": {"accent": "#eeeeee"}}}})
        colors = self.get().payload["theme_colors"]["luci"]
        self.assertEqual(colors["dark"]["accent"], "#111111")
        self.assertEqual(colors["light"]["accent"], "#eeeeee")


class TestThemeColorPersistenceAndReset(Base):
    def test_overrides_persist_with_config_permissions(self):
        self.post({"theme_colors": {"glinet": {"dark": {"ok": "#00aa55", "warn": "#cc8800", "bad": "#cc2233"}}}})
        self.assertTrue(ui.CONFIG_PATH.is_file())
        if sys.platform != "win32":
            mode = stat.S_IMODE(os.stat(ui.CONFIG_PATH).st_mode)
            self.assertEqual(mode, 0o600)
        on_disk = json.loads(ui.CONFIG_PATH.read_text(encoding="utf-8"))
        self.assertEqual(on_disk["theme_colors"]["glinet"]["dark"]["ok"], "#00aa55")
        reloaded = ui.SuncommApp(force_demo=True)
        try:
            got = ui.dispatch_api(reloaded, "GET", "/api/settings").payload["theme_colors"]
            self.assertEqual(got["glinet"]["dark"]["bad"], "#cc2233")
        finally:
            reloaded.signal_history.close()

    def test_reset_this_theme_clears_only_that_layout_and_mode(self):
        self.post({"theme_colors": {
            "classic": {"dark": {"accent": "#aa0000"}, "light": {"accent": "#00aa00"}},
            "noc": {"dark": {"accent": "#0000aa"}},
        }})
        rep = self.post({"reset_theme_colors": {"layout": "classic", "ui_theme": "dark"}})
        self.assertEqual(rep.status, 200, rep.payload)
        colors = rep.payload["theme_colors"]
        self.assertNotIn("dark", colors.get("classic") or {})
        self.assertEqual(colors["classic"]["light"]["accent"], "#00aa00")
        self.assertEqual(colors["noc"]["dark"]["accent"], "#0000aa")

    def test_reset_all_clears_every_override(self):
        self.post({"theme_colors": {
            "classic": {"dark": {"accent": "#aa0000"}},
            "merlin": {"light": {"bg": "#fafafa"}},
        }})
        rep = self.post({"reset_theme_colors": True})
        self.assertEqual(rep.status, 200, rep.payload)
        self.assertEqual(rep.payload["theme_colors"], {})
        self.assertEqual(self.get().payload["theme_colors"], {})
        on_disk = json.loads(ui.CONFIG_PATH.read_text(encoding="utf-8"))
        self.assertEqual(on_disk.get("theme_colors"), {})

    def test_reset_unknown_theme_is_rejected(self):
        self.post({"theme_colors": {"classic": {"dark": {"accent": "#aa0000"}}}})
        rep = self.post({"reset_theme_colors": {"layout": "nope", "ui_theme": "dark"}})
        self.assertEqual(rep.status, 400)
        self.assertEqual(self.get().payload["theme_colors"]["classic"]["dark"]["accent"], "#aa0000")

    def test_invalid_saved_colors_are_dropped_on_load(self):
        ui.CONFIG_PATH.write_text(json.dumps({
            "mode": "demo",
            "theme_colors": {
                "classic": {"dark": {"accent": "not-a-color", "bg": "#123456", "hack": "#ffffff"}},
                "unknown": {"dark": {"accent": "#ffffff"}},
            },
        }), encoding="utf-8")
        app = ui.SuncommApp(force_demo=True)
        try:
            colors = ui.dispatch_api(app, "GET", "/api/settings").payload["theme_colors"]
            self.assertEqual(colors.get("classic", {}).get("dark"), {"bg": "#123456"})
            self.assertNotIn("unknown", colors)
        finally:
            app.signal_history.close()

    def test_desktop_bridge_round_trip(self):
        r = self.bridge.call("POST", "/api/settings", {"theme_colors": {"classic": {"dark": {"surface": "#222244"}}}})
        self.assertEqual(r["status"], 200)
        self.assertEqual(r["data"]["theme_colors"]["classic"]["dark"]["surface"], "#222244")
        r2 = self.bridge.call("GET", "/api/settings")
        self.assertEqual(r2["data"]["theme_colors"]["classic"]["dark"]["surface"], "#222244")
        bad = self.bridge.call("POST", "/api/settings", {"theme_colors": {"classic": {"dark": {"surface": "blue"}}}})
        self.assertEqual(bad["status"], 400)


class TestThemeColorStaticAndVersion(unittest.TestCase):
    def test_version_is_1_6_4(self):
        self.assertEqual(ui.APP_VERSION, "1.6.4")

    def test_picker_assets_are_local(self):
        html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn("theme-colors.js", html)
        self.assertIn("colorPickerBtn", html)
        js = (ROOT / "static" / "theme-colors.js").read_text(encoding="utf-8")
        self.assertIn('type="color"', js)
        self.assertNotIn("https://", js)
        self.assertNotIn("http://", js.replace("http://www.w3.org/2000/svg", ""))
        css = (ROOT / "static" / "theme-colors.css").read_text(encoding="utf-8")
        self.assertNotIn("https://", css)

    def test_index_applies_colors_before_paint(self):
        html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn("suncomm_theme_colors", html)
        head = html.split("</head>", 1)[0]
        self.assertIn("suncomm_theme_colors", head)

    def test_http_index_injects_saved_theme_colors(self):
        tmp = tempfile.TemporaryDirectory()
        saved = {n: getattr(ui, n) for n in ("CONFIG_DIR", "CONFIG_PATH", "VPN_BACKUP_PATH")}
        ui.CONFIG_DIR = Path(tmp.name)
        ui.CONFIG_PATH = ui.CONFIG_DIR / "config.json"
        ui.VPN_BACKUP_PATH = ui.CONFIG_DIR / "vpn-backup.json"
        app = ui.SuncommApp(force_demo=True)
        ui.dispatch_api(app, "POST", "/api/settings", {"theme_colors": {"merlin": {"dark": {"accent": "#22c55e"}}}})
        server = ui.ThreadingHTTPServer(("127.0.0.1", 0), ui.make_handler(app))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as r:
                html = r.read().decode("utf-8")
            self.assertIn("__SCC_THEME_BOOT__", html)
            self.assertIn("#22c55e", html)
            self.assertIn("theme-colors.js", html)
        finally:
            server.shutdown()
            server.server_close()
            app.signal_history.close()
            for n, v in saved.items():
                setattr(ui, n, v)
            tmp.cleanup()
