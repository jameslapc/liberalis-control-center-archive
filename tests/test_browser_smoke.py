# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 jameslapc
"""Real headless-browser smoke test for Suncomm Control Center (demo mode).

Starts suncomm_ui.py --demo on an ephemeral port, opens headless Chromium through
Playwright, visits all 10 tabs in all 5 layouts, and presses the Bands / Network
buttons that v1.6.1 broke. Skips cleanly when Playwright is not installed.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

pytest = __import__("pytest")
sync_api = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).resolve().parent.parent
VIEWS = ["overview", "aiming", "bands", "network", "devices", "vpn", "passthrough", "tailscale", "console", "connection"]
LAYOUTS = ["classic", "merlin", "glinet", "noc", "luci"]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class BrowserSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.home = tempfile.mkdtemp(prefix="scc-smoke-home-")
        cls.port = free_port()
        env = dict(os.environ, HOME=cls.home, XDG_CONFIG_HOME=str(Path(cls.home) / ".config"))
        cls.proc = subprocess.Popen(
            [sys.executable, str(ROOT / "suncomm_ui.py"), "--demo", "--port", str(cls.port)],
            cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        cls.base = f"http://127.0.0.1:{cls.port}"
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(cls.base + "/api/status", timeout=2) as r:
                    cls.status = json.loads(r.read())
                    break
            except Exception:
                if cls.proc.poll() is not None:
                    raise RuntimeError("demo server exited: " + (cls.proc.stdout.read() if cls.proc.stdout else ""))
                time.sleep(0.2)
        else:
            raise RuntimeError("demo server did not start")
        cls.pw = sync_api.sync_playwright().start()
        try:
            cls.browser = cls.pw.chromium.launch(headless=True)
        except Exception:
            cls.browser = cls.pw.chromium.launch(headless=True, channel="chrome")

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.browser.close()
        finally:
            cls.pw.stop()
            cls.proc.terminate()
            try:
                cls.proc.wait(timeout=5)
            except Exception:
                cls.proc.kill()

    def setUp(self) -> None:
        self.ctx = self.browser.new_context(viewport={"width": 1400, "height": 1000})
        self.page = self.ctx.new_page()
        self.errors: list[str] = []
        self.page.on("pageerror", lambda e: self.errors.append("pageerror: " + str(e)))
        self.page.on("console", lambda m: self.errors.append("console: " + m.text) if m.type == "error" else None)
        self.posts: list[tuple[str, dict]] = []

        def on_request(req):
            if req.method == "POST" and "/api/" in req.url:
                try:
                    body = json.loads(req.post_data or "{}")
                except Exception:
                    body = {}
                self.posts.append((req.url.split("/api/", 1)[1], body))
        self.page.on("request", on_request)

    def tearDown(self) -> None:
        self.ctx.close()

    def error_cards(self) -> list[str]:
        return self.page.evaluate("""() => Array.from(document.querySelectorAll('#main .card, main .card, .card'))
            .filter(c => c.offsetParent !== null)
            .map(c => (c.innerText || '').trim())
            .filter(t => /(^|\\n)\\s*ERROR:|is not a function|^Error\\n/.test(t))""")

    def open_view(self, view: str) -> None:
        self.page.evaluate("(v) => { location.hash = '#' + v; }", view)
        self.page.wait_for_timeout(700)
        link = self.page.locator(f'#nav a[data-view="{view}"]')
        if link.count():
            try:
                if link.first.is_visible():
                    link.first.click()
                    self.page.wait_for_timeout(500)
            except Exception:
                pass

    def choose_layout(self, layout: str) -> None:
        btn = self.page.locator(f'#layoutSwitch button[data-layout="{layout}"]')
        if btn.count() and btn.first.is_visible():
            btn.first.click()
        else:
            self.page.evaluate("""(l) => { const b = document.querySelector('[data-layout="' + l + '"]'); if (b) b.click(); }""", layout)
        self.page.wait_for_timeout(500)
        self.assertEqual(self.page.evaluate("() => document.documentElement.getAttribute('data-layout')"), layout)

    def test_all_tabs_all_layouts_have_no_errors(self):
        self.page.goto(self.base + "/#overview")
        self.page.wait_for_selector("#nav a[data-view='bands']", state="attached")
        self.page.wait_for_timeout(800)
        for layout in LAYOUTS:
            self.choose_layout(layout)
            for view in VIEWS:
                self.open_view(view)
                cards = self.error_cards()
                self.assertEqual(cards, [], f"{layout}/{view}: error card {cards}")
                main_text = self.page.evaluate("() => (document.querySelector('#main') || document.body).innerText")
                self.assertNotIn("is not a function", main_text, f"{layout}/{view}")
                self.assertGreater(len(main_text.strip()), 20, f"{layout}/{view}: empty page")
        self.assertEqual(self.errors, [])

    def goto_bands(self) -> None:
        self.page.goto(self.base + "/#bands")
        self.page.wait_for_selector("#btnSaveBands", timeout=10000)
        self.page.wait_for_timeout(500)

    def confirm(self) -> None:
        self.page.wait_for_selector("#mOk", timeout=5000)
        self.page.click("#mOk")
        self.page.wait_for_timeout(800)

    def test_apply_bands_posts_payload(self):
        self.goto_bands()
        nr = self.page.eval_on_selector_all("#nrGrid .band-btn.on", "els => els.map(e => Number(e.dataset.band))")
        lte = self.page.eval_on_selector_all("#lteGrid .band-btn.on", "els => els.map(e => Number(e.dataset.band))")
        perl = self.page.eval_on_selector("#selPerl", "e => e.value")
        self.page.click("#btnSaveBands")
        self.confirm()
        sent = [b for (p, b) in self.posts if p.startswith("bands")]
        self.assertEqual(len(sent), 1, self.posts)
        self.assertEqual(sent[0].get("nr5g_bands"), nr)
        self.assertEqual(sent[0].get("lte_bands"), lte)
        self.assertEqual(sent[0].get("perl"), perl)
        self.assertTrue(nr or lte)
        self.assertEqual(self.error_cards(), [])
        self.assertEqual(self.errors, [])

    def test_lte_lock_row_and_unlock_all(self):
        self.goto_bands()
        rows = self.page.locator('.lock-row[data-rat="LTE"]')
        if rows.count() == 0:
            scan = self.page.locator("#btnScan")
            if scan.count():
                scan.click()
                self.page.wait_for_selector('.lock-row[data-rat="LTE"]', timeout=40000)
                rows = self.page.locator('.lock-row[data-rat="LTE"]')
        self.assertGreater(rows.count(), 0, "no LTE lock row in demo")
        rows.first.click()
        self.page.wait_for_timeout(300)
        self.assertEqual(self.page.eval_on_selector("#lkRat", "e => e.value"), "LTE")
        self.confirm()
        locks = [b for (p, b) in self.posts if p.startswith("cell-lock")]
        self.assertTrue(locks, self.posts)
        self.assertEqual(locks[-1].get("rat"), "LTE")
        self.assertTrue(locks[-1].get("enable"))
        self.page.wait_for_selector("#btnUnlockCell", timeout=10000)
        self.page.click("#btnUnlockCell")
        self.page.wait_for_timeout(800)
        locks = [b for (p, b) in self.posts if p.startswith("cell-lock")]
        self.assertEqual(locks[-1].get("rat"), "ALL")
        self.assertFalse(locks[-1].get("enable"))
        self.assertEqual(self.errors, [])

    def test_network_apn_buttons_render(self):
        self.page.goto(self.base + "/#network")
        self.page.wait_for_selector(".apn-use", timeout=10000)
        self.page.wait_for_timeout(500)
        self.assertGreater(self.page.locator(".apn-use").count(), 0)
        self.assertEqual(self.error_cards(), [])
        text = self.page.evaluate("() => document.body.innerText")
        self.assertNotIn("is not a function", text)
        # Buttons are wired: clicking Use opens the confirmation modal.
        self.page.locator(".apn-use").first.click()
        self.page.wait_for_selector("#mOk", timeout=5000)
        self.page.click("#mCancel")
        if self.page.locator(".apn-del").count():
            self.page.locator(".apn-del").first.click()
            self.page.wait_for_selector("#mOk", timeout=5000)
            self.page.click("#mCancel")
        self.assertEqual(self.errors, [])


if __name__ == "__main__":
    unittest.main()
