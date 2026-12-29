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

VIEWS = ["overview", "aiming", "bands", "network", "devices", "vpn", "passthrough", "console", "connection"]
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
            for name, value in cls._saved.items():
                setattr(ui, name, value)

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

    def save_layout(self, layout: str) -> None:
        self.page.goto(self.base + "/#connection")
        self.page.wait_for_selector("#nav a[data-view='network']", state="attached")
        saved = self.page.evaluate(
            """async (layout) => {
                const r = await fetch('/api/settings', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({ui_layout: layout}),
                });
                return await r.json();
            }""",
            layout,
        )
        self.assertEqual(saved.get("ui_layout"), layout)

    def test_direct_network_link_survives_saved_layout(self):
        for layout in ("merlin", "glinet", "noc", "luci"):
            self.save_layout(layout)
            ctx = self.browser.new_context(viewport={"width": 1400, "height": 1000})
            page = ctx.new_page()
            try:
                page.goto(self.base + "/#network")
                page.wait_for_function(
                    "(l) => document.documentElement.getAttribute('data-layout') === l",
                    arg=layout,
                    timeout=10000,
                )
                page.wait_for_selector("#btnSaveTtl", timeout=10000)
                page.wait_for_timeout(800)
                self.assertEqual(page.evaluate("() => location.hash"), "#network", layout)
                self.assertEqual(
                    page.evaluate("() => document.querySelector('#viewTitle').textContent"),
                    "Network, Passthrough & 2.5G Port",
                    layout,
                )
                self.assertTrue(page.locator("#nav a[data-view='network'].active").count(), layout)
                self.assertGreater(page.locator("#btnSaveTtl").count(), 0, layout)
                self.assertEqual(page.locator("#btnBounce").count(), 0, layout)
            finally:
                ctx.close()
        self.save_layout("classic")

    def test_slow_tab_does_not_overwrite_later_tab(self):
        # Delay inside the page. A time.sleep() in a Playwright route handler blocks the
        # test itself, so both tabs wait and the race never happens.
        self.page.add_init_script("""
            const realFetch = window.fetch;
            window.__bandsDone = false;
            window.fetch = async (url, opts) => {
                if (!String(url).includes('/api/bands')) return realFetch(url, opts);
                await new Promise(r => setTimeout(r, 1500));
                const res = await realFetch(url, opts);
                window.__bandsDone = true;
                return res;
            };
        """)
        self.page.goto(self.base + "/#overview")
        self.page.wait_for_selector("#nav a[data-view='bands']", state="attached")
        self.page.wait_for_timeout(600)
        self.page.click('#nav a[data-view="bands"]')
        self.page.click('#nav a[data-view="vpn"]')
        self.page.wait_for_selector("#vpnRefresh", timeout=10000)
        self.assertFalse(self.page.evaluate("() => window.__bandsDone"), "VPN must load before the slow Bands reply")
        self.page.wait_for_function("() => window.__bandsDone", timeout=10000)
        self.page.wait_for_timeout(800)
        self.assertEqual(self.page.evaluate("() => document.querySelector('#viewTitle').textContent"), "VPN (WireGuard)")
        self.assertEqual(self.page.locator("#vpnRefresh").count(), 1)
        self.assertEqual(self.page.locator("#btnSaveBands").count(), 0)
        self.assertEqual(self.errors, [])

    def test_delayed_backend_first_load_and_sidebar_end_healthy(self):
        # Fail the first status polls the way a not-yet-ready backend does, then
        # let later polls succeed. The first Overview paint and the sidebar must
        # both recover instead of sticking on Backend Error.
        self.page.add_init_script("""
            const realFetch = window.fetch;
            window.__statusFails = 3;
            window.fetch = async (url, opts) => {
                if (String(url).includes('/api/status') && window.__statusFails > 0) {
                    window.__statusFails -= 1;
                    throw new TypeError('Load failed');
                }
                return realFetch(url, opts);
            };
        """)
        self.page.goto(self.base + "/#overview")
        self.page.wait_for_function(
            "() => document.querySelector('#connText') && document.querySelector('#connText').textContent === 'Demo Simulator'",
            timeout=15000,
        )
        self.page.wait_for_function(
            "() => document.body.innerText.includes('n41') && !document.body.innerText.includes('Unable to reach Suncomm O8 Ultra')",
            timeout=15000,
        )
        conn = self.page.evaluate("() => document.querySelector('#connText').textContent")
        text = self.page.evaluate("() => document.body.innerText")
        self.assertEqual(conn, "Demo Simulator")
        self.assertNotIn("Backend Error", conn)
        self.assertNotIn("Unable to reach Suncomm O8 Ultra", text)
        self.assertIn("n41", text)
        self.assertEqual(self.errors, [])

    def test_status_poll_skips_while_one_is_in_flight(self):
        self.page.add_init_script("""
            const realFetch = window.fetch;
            window.__statusCount = 0;
            window.__statusInflight = 0;
            window.__statusMax = 0;
            window.fetch = async (url, opts) => {
                if (String(url).includes('/api/status')) {
                    window.__statusCount += 1;
                    window.__statusInflight += 1;
                    window.__statusMax = Math.max(window.__statusMax, window.__statusInflight);
                    await new Promise((resolve) => setTimeout(resolve, 2500));
                    try {
                        return await realFetch(url, opts);
                    } finally {
                        window.__statusInflight -= 1;
                    }
                }
                return realFetch(url, opts);
            };
        """)
        self.page.goto(self.base + "/#overview")
        self.page.wait_for_function(
            "() => document.querySelector('#connText') && document.querySelector('#connText').textContent === 'Demo Simulator'",
            timeout=20000,
        )
        self.page.wait_for_timeout(8000)
        stats = self.page.evaluate("() => ({count: window.__statusCount, max: window.__statusMax})")
        self.assertEqual(stats["max"], 1, stats)
        self.assertGreaterEqual(stats["count"], 2, stats)
        self.assertLessEqual(stats["count"], 6, stats)
        self.assertEqual(self.errors, [])

    def test_connection_and_at_console_are_web_only(self):
        self.page.goto(self.base + "/#connection")
        self.page.wait_for_selector("#btnSaveConn", timeout=10000)
        text = self.page.evaluate("() => document.body.innerText")
        self.assertIn("Web UI Password", text)
        self.assertIn("Firmware 9.9.8 does not start SSH by default. This app doesn't need it.", text)
        self.assertEqual(self.page.locator("#cSshUser").count(), 0)
        self.assertEqual(self.page.locator("#cSshKey").count(), 0)
        options = self.page.eval_on_selector_all("#cMode option", "els => els.map(e => e.value)")
        self.assertEqual(options, ["wapi", "demo"])
        self.page.goto(self.base + "/#console")
        self.page.wait_for_selector("#btnSendAt", timeout=10000)
        self.page.fill("#atInput", "AT+QGMR")
        self.page.click("#btnSendAt")
        self.page.wait_for_function(
            "() => (document.querySelector('#atTerm') || {}).innerText && document.querySelector('#atTerm').innerText.includes('AT+QGMR')",
            timeout=10000,
        )
        term = self.page.evaluate("() => document.querySelector('#atTerm').innerText")
        self.assertIn("AT+QGMR", term)
        self.assertEqual(self.errors, [])

    def test_network_unknown_passthrough_verdict(self):
        def patch_network(route):
            resp = route.fetch()
            data = resp.json()
            ip = dict(data.get("ip_passthrough") or {})
            ip["enabled"] = None
            data["ip_passthrough"] = ip
            route.fulfill(status=200, content_type="application/json", body=json.dumps(data))

        self.page.route("**/api/network", patch_network)
        try:
            self.page.goto(self.base + "/#network")
            self.page.wait_for_selector("#btnSaveTtl", timeout=10000)
            self.page.wait_for_selector(".verdict .v-title", timeout=10000)
            title = self.page.evaluate("() => document.querySelector('.verdict .v-title').textContent")
            self.assertEqual(title, "Could not tell if passthrough is on")
            text = self.page.evaluate("() => document.body.innerText")
            self.assertIn("Could not tell if passthrough is on", text)
            self.assertEqual(self.errors, [])
        finally:
            self.page.unroute("**/api/network")


if __name__ == "__main__":
    unittest.main()
