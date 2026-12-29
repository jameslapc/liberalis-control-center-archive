# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 jameslapc
"""Playwright checks for the per-theme color picker in demo mode."""
from __future__ import annotations

import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import suncomm_ui as ui  # noqa: E402

pytest = __import__("pytest")
_REQUIRE_BROWSER = os.environ.get("REQUIRE_BROWSER_TESTS") == "1"
try:
    from playwright import sync_api
except Exception as exc:  # pragma: no cover - import path depends on the environment
    if _REQUIRE_BROWSER:
        raise RuntimeError(
            "REQUIRE_BROWSER_TESTS=1 but Playwright/Chromium cannot run: " + str(exc)
        ) from exc
    sync_api = pytest.importorskip("playwright.sync_api")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ThemeColorBrowser(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.home = tempfile.mkdtemp(prefix="scc-colors-home-")
        cls.port = free_port()
        # Serve in-process. macOS CI child processes have failed to bind the demo port.
        cls._saved = {n: getattr(ui, n) for n in ("CONFIG_DIR", "CONFIG_PATH", "VPN_BACKUP_PATH")}
        ui.CONFIG_DIR = Path(cls.home) / ".config" / "suncomm-ui"
        ui.CONFIG_PATH = ui.CONFIG_DIR / "config.json"
        ui.VPN_BACKUP_PATH = ui.CONFIG_DIR / "vpn-previous.json"
        cls.app = ui.SuncommApp(force_demo=True)
        cls.server = ui.ThreadingHTTPServer(("127.0.0.1", cls.port), ui.make_handler(cls.app))
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.port}"
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(cls.base + "/api/status", timeout=2) as r:
                    cls.status = json.loads(r.read())
                    break
            except Exception:
                time.sleep(0.2)
        else:
            raise RuntimeError("demo server did not start")
        cls.pw = sync_api.sync_playwright().start()
        try:
            cls.browser = cls.pw.chromium.launch(headless=True)
        except Exception as first:
            try:
                cls.browser = cls.pw.chromium.launch(headless=True, channel="chrome")
            except Exception as second:
                if os.environ.get("REQUIRE_BROWSER_TESTS") == "1":
                    raise RuntimeError(
                        "REQUIRE_BROWSER_TESTS=1 but Chromium cannot run: "
                        + str(first) + " / " + str(second)
                    ) from second
                raise

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.browser.close()
        finally:
            cls.pw.stop()
            cls.server.shutdown()
            cls.server.server_close()
            cls.app.signal_history.close()
            for n, v in cls._saved.items():
                setattr(ui, n, v)

    def setUp(self) -> None:
        self.ctx = self.browser.new_context(viewport={"width": 1400, "height": 1000})
        self.page = self.ctx.new_page()
        self.errors: list[str] = []
        self.page.on("pageerror", lambda e: self.errors.append("pageerror: " + str(e)))
        self.page.on("console", lambda m: self.errors.append("console: " + m.text) if m.type == "error" else None)

    def tearDown(self) -> None:
        self.ctx.close()

    def css_var(self, name: str) -> str:
        return self.page.evaluate(
            "(n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim()",
            name,
        )

    def open_picker(self) -> None:
        self.page.goto(self.base + "/#overview")
        self.page.wait_for_selector("#colorPickerBtn", timeout=10000)
        self.page.click("#colorPickerBtn")
        self.page.wait_for_selector("#colorPickerPanel", timeout=5000)
        self.page.wait_for_selector("#themeColorHex-accent", timeout=5000)

    def test_hex_change_updates_css_persists_and_resets(self):
        self.open_picker()
        hex_input = self.page.locator("#themeColorHex-accent")
        hex_input.fill("#ff00aa")
        hex_input.press("Enter")
        self.page.wait_for_function(
            "() => getComputedStyle(document.documentElement).getPropertyValue('--accent').trim().toLowerCase() === '#ff00aa'",
            timeout=5000,
        )
        self.assertEqual(self.css_var("--accent").lower(), "#ff00aa")
        native = self.page.locator("#themeColorNative-accent")
        self.assertEqual(native.input_value().lower(), "#ff00aa")
        self.page.wait_for_function(
            """async () => {
                const r = await fetch('/api/settings');
                const j = await r.json();
                return j.theme_colors && j.theme_colors.classic && j.theme_colors.classic.dark
                    && j.theme_colors.classic.dark.accent === '#ff00aa';
            }""",
            timeout=5000,
        )

        self.page.reload()
        self.page.wait_for_selector("#colorPickerBtn", timeout=10000)
        self.page.wait_for_function(
            "() => getComputedStyle(document.documentElement).getPropertyValue('--accent').trim().toLowerCase() === '#ff00aa'",
            timeout=8000,
        )
        self.assertEqual(self.css_var("--accent").lower(), "#ff00aa")

        saved = self.page.evaluate(
            """async () => {
                const r = await fetch('/api/settings');
                return await r.json();
            }"""
        )
        self.assertEqual(saved["theme_colors"]["classic"]["dark"]["accent"], "#ff00aa")

        self.page.click("#colorPickerBtn")
        self.page.wait_for_selector("#colorResetTheme", timeout=5000)
        self.page.click("#colorResetTheme")
        self.page.wait_for_function(
            "() => getComputedStyle(document.documentElement).getPropertyValue('--accent').trim().toLowerCase() !== '#ff00aa'",
            timeout=5000,
        )
        self.page.wait_for_function(
            """async () => {
                const r = await fetch('/api/settings');
                const j = await r.json();
                return !j.theme_colors || Object.keys(j.theme_colors).length === 0;
            }""",
            timeout=5000,
        )
        after = self.page.evaluate(
            """async () => {
                const r = await fetch('/api/settings');
                return await r.json();
            }"""
        )
        self.assertEqual(after.get("theme_colors") or {}, {})
        self.assertEqual(self.errors, [])

    def test_bad_hex_shows_inline_error(self):
        self.open_picker()
        before = self.css_var("--accent").lower()
        hex_input = self.page.locator("#themeColorHex-accent")
        hex_input.fill("not-a-color")
        hex_input.press("Enter")
        err = self.page.locator("#themeColorErr-accent")
        err.wait_for(timeout=3000)
        self.assertTrue(err.is_visible())
        self.assertIn("hex", err.inner_text().lower())
        self.assertEqual(self.css_var("--accent").lower(), before)
        self.assertEqual(self.errors, [])

    def test_reset_all_clears_custom_colors(self):
        self.open_picker()
        self.page.locator("#themeColorHex-bg").fill("#102030")
        self.page.locator("#themeColorHex-bg").press("Enter")
        self.page.wait_for_function(
            "() => getComputedStyle(document.documentElement).getPropertyValue('--bg').trim().toLowerCase() === '#102030'",
            timeout=5000,
        )
        self.page.wait_for_function(
            """async () => {
                const r = await fetch('/api/settings');
                const j = await r.json();
                return j.theme_colors && j.theme_colors.classic && j.theme_colors.classic.dark
                    && j.theme_colors.classic.dark.bg === '#102030';
            }""",
            timeout=5000,
        )
        self.page.click("#colorResetAll")
        self.page.wait_for_function(
            "() => getComputedStyle(document.documentElement).getPropertyValue('--bg').trim().toLowerCase() !== '#102030'",
            timeout=5000,
        )
        self.page.wait_for_function(
            """async () => {
                const r = await fetch('/api/settings');
                const j = await r.json();
                return !j.theme_colors || Object.keys(j.theme_colors).length === 0;
            }""",
            timeout=5000,
        )
        saved = self.page.evaluate("async () => (await (await fetch('/api/settings')).json())")
        self.assertEqual(saved.get("theme_colors") or {}, {})
        self.assertEqual(self.errors, [])

    def test_picker_opens_on_every_layout(self):
        names = {
            "classic": "Classic",
            "merlin": "Merlin",
            "glinet": "GL.iNet",
            "noc": "Signal Wall",
            "luci": "LuCI",
        }
        self.page.goto(self.base + "/#overview")
        self.page.wait_for_selector("#colorPickerBtn", timeout=10000)
        for layout, label in names.items():
            btn = self.page.locator(f'#layoutSwitch button[data-layout="{layout}"]')
            if btn.count() and btn.first.is_visible():
                btn.first.click()
            else:
                self.page.evaluate(
                    """(l) => { const b = document.querySelector('[data-layout="' + l + '"]'); if (b) b.click(); }""",
                    layout,
                )
            self.page.wait_for_function(
                "(l) => document.documentElement.getAttribute('data-layout') === l",
                arg=layout,
                timeout=5000,
            )
            self.page.click("#colorPickerBtn")
            self.page.wait_for_selector("#colorPickerPanel", timeout=5000)
            scope = self.page.locator("#colorPickerScope").inner_text()
            self.assertIn(label, scope, layout)
            self.page.keyboard.press("Escape")
            self.page.wait_for_selector("#colorPickerPanel", state="detached", timeout=5000)
        self.assertEqual(self.errors, [])

    def test_served_index_injects_saved_colors(self):
        with urllib.request.urlopen(self.base + "/", timeout=5) as r:
            html = r.read().decode("utf-8")
        self.assertIn("__SCC_THEME_BOOT__", html)
        self.assertIn("theme-colors.js", html)
        self.assertIn("colorPickerBtn", html)


if __name__ == "__main__":
    unittest.main()
