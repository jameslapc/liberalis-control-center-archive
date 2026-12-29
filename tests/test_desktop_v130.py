"""v1.3 tests: shared API dispatch, desktop bridge (no port), branding, shortcuts, portable tests."""
import http.client
import json
import os
import re
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import suncomm_ui as ui  # noqa: E402
import desktop_app  # noqa: E402

STATIC = ROOT / "static"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = {n: getattr(ui, n) for n in ("CONFIG_DIR", "CONFIG_PATH", "VPN_BACKUP_PATH")}
        ui.CONFIG_DIR = Path(self.tmp.name)
        ui.CONFIG_PATH = ui.CONFIG_DIR / "config.json"
        ui.VPN_BACKUP_PATH = ui.CONFIG_DIR / "vpn-previous.json"
        self.app = ui.SuncommApp(force_demo=True)
        self.bridge = desktop_app.DesktopBridge(self.app)

    def tearDown(self):
        for n, v in self.saved.items():
            setattr(ui, n, v)
        self.tmp.cleanup()


class TestDispatchMatchesHttp(Base):
    def test_dispatch_get_routes_match_http_server(self):
        server = ui.ThreadingHTTPServer(("127.0.0.1", 0), ui.make_handler(self.app))
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            for path in ("/api/status", "/api/overview", "/api/aim", "/api/bands", "/api/cell-lock", "/api/network",
                         "/api/devices", "/api/keep", "/api/sim", "/api/vpn", "/api/sms", "/api/watchdog",
                         "/api/config", "/api/at/history", "/api/snapshot", "/api/keep/report", "/api/nope"):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                conn.request("GET", path)
                resp = conn.getresponse()
                raw = resp.read()
                conn.close()
                rep = ui.dispatch_api(self.app, "GET", path)
                self.assertEqual(resp.status, rep.status, path)
                body = rep.raw if rep.raw is not None else json.dumps(rep.payload).encode()
                if path not in ("/api/snapshot", "/api/overview", "/api/aim"):
                    self.assertEqual(json.loads(raw), json.loads(body), path)
                else:
                    self.assertEqual(sorted(json.loads(raw)), sorted(json.loads(body)), path)
        finally:
            server.shutdown()
            server.server_close()

    def test_dispatch_post_routes(self):
        rep = ui.dispatch_api(self.app, "POST", "/api/at", {"cmd": "AT+QGMR"})
        self.assertEqual(rep.status, 200)
        self.assertTrue(rep.payload["ok"])
        rep = ui.dispatch_api(self.app, "POST", "/api/at", {"cmd": ""})
        self.assertEqual(rep.status, 400)
        rep = ui.dispatch_api(self.app, "POST", "/api/network/ippass", {"enable": True})
        self.assertEqual(rep.status, 400)
        self.assertIn("Passthrough page", rep.payload["error"])
        rep = ui.dispatch_api(self.app, "POST", "/api/unknown", {})
        self.assertEqual(rep.status, 404)

    def test_dispatch_rejects_bad_method_and_body(self):
        self.assertEqual(ui.dispatch_api(self.app, "DELETE", "/api/status").status, 405)
        self.assertEqual(ui.dispatch_api(self.app, "POST", "/api/at", ["x"]).status, 400)
        self.assertEqual(ui.dispatch_api(self.app, "GET", "/index.html").status, 404)

    def test_static_files_still_served(self):
        server = ui.ThreadingHTTPServer(("127.0.0.1", 0), ui.make_handler(self.app))
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            for path in ("/", "/index.html", "/app.js", "/style.css", "/tokens.css", "/brand/router-icon.svg"):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                conn.request("GET", path)
                resp = conn.getresponse()
                resp.read()
                conn.close()
                self.assertEqual(resp.status, 200, path)
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("GET", "/../suncomm_ui.py")
            resp = conn.getresponse()
            resp.read()
            conn.close()
            self.assertEqual(resp.status, 404)
        finally:
            server.shutdown()
            server.server_close()


class TestDesktopBridge(Base):
    def test_bridge_returns_same_json_as_dispatch(self):
        for path in ("/api/status", "/api/overview", "/api/network", "/api/keep", "/api/vpn", "/api/devices"):
            r = self.bridge.call("GET", path, None)
            rep = ui.dispatch_api(self.app, "GET", path)
            self.assertEqual(r["status"], rep.status, path)
            self.assertEqual(sorted(r["data"]), sorted(rep.payload), path)
            if path != "/api/overview":
                self.assertEqual(r["data"], json.loads(json.dumps(rep.payload, default=str)), path)
        json.dumps(self.bridge.call("GET", "/api/overview"))

    def test_bridge_post_and_errors(self):
        r = self.bridge.call("POST", "/api/at", {"cmd": "AT+QTEMP"})
        self.assertEqual(r["status"], 200)
        r = self.bridge.call("POST", "/api/at", '{"cmd": "AT+QTEMP"}')
        self.assertEqual(r["status"], 200)
        r = self.bridge.call("POST", "/api/at", "not json")
        self.assertEqual(r["status"], 400)
        r = self.bridge.call("GET", "/api/missing")
        self.assertEqual(r["status"], 404)
        r = self.bridge.call("GET", "/etc/passwd")
        self.assertEqual(r["status"], 404)

    def test_bridge_keeps_safety_flows(self):
        # Passthrough cannot be changed through the old direct route.
        r = self.bridge.call("POST", "/api/network/ippass", {"enable": True})
        self.assertEqual(r["status"], 400)
        # Preflight gives a token; applying without confirmation is refused.
        p = self.bridge.call("POST", "/api/keep/preflight", {"enable": True})
        self.assertEqual(p["status"], 200)
        token = p["data"].get("token", "")
        a = self.bridge.call("POST", "/api/keep/passthrough", {"token": token, "confirm": False})
        self.assertFalse(a["data"].get("ok", True) and a["data"].get("changed", False))
        st = self.bridge.call("GET", "/api/keep")
        self.assertFalse(st["data"]["passthrough_on"])

    def test_bridge_never_returns_saved_password(self):
        self.bridge.call("POST", "/api/config", {"password": "dummy-admin-pw-000"})
        r = self.bridge.call("GET", "/api/config")
        self.assertNotIn("dummy-admin-pw-000", json.dumps(r))

    def test_bridge_opens_no_port(self):
        with mock.patch.object(socket.socket, "bind", side_effect=AssertionError("bind called")), \
                mock.patch.object(ui, "ThreadingHTTPServer", side_effect=AssertionError("server started")):
            for path in ("/api/status", "/api/overview", "/api/keep"):
                self.assertEqual(self.bridge.call("GET", path)["status"], 200)
            self.bridge.call("POST", "/api/network/latency", {"count": 1})
        self.assertFalse(self.bridge.opened_port)
        src = (ROOT / "desktop_app.py").read_text()
        self.assertIn("wait_for_backend", src)
        self.assertIn("127.0.0.1", src)
        self.assertIn("open_browser_fallback", src)

    def test_only_call_and_download_are_public(self):
        public = sorted(n for n in dir(self.bridge) if not n.startswith("_"))
        self.assertEqual(public, ["call", "download", "file_for", "opened_port"])
        # pywebview exposes public attributes; file_for and opened_port are harmless reads,
        # but keep the exposed surface small.
        self.assertFalse(hasattr(self.bridge, "app"))

    def test_download_files(self):
        st, name, raw, err = self.bridge.file_for("/api/snapshot")
        self.assertEqual(st, 200)
        self.assertTrue(name.startswith("liberalis-snapshot-"))
        self.assertEqual(json.loads(raw)["app"], "liberalis-control-center")
        st, name, raw, err = self.bridge.file_for("/api/keep/report")
        self.assertEqual(st, 404)
        self.assertTrue(err)
        self.bridge.call("POST", "/api/keep/probe", {})
        st, name, raw, err = self.bridge.file_for("/api/keep/report")
        self.assertEqual(st, 200)
        self.assertEqual(name, "liberalis-probe-report.json")
        st, name, raw, err = self.bridge.file_for("/api/keep/merlin?download=1")
        self.assertEqual(st, 200)
        self.assertEqual(name, "keep-suncomm-reachable.sh")
        self.assertIn(b"SUNCOMM_KEEP", raw)
        st, name, raw, err = self.bridge.file_for("/api/config")
        self.assertEqual(st, 404)

    def test_download_save_dialog_writes_file(self):
        target = Path(self.tmp.name) / "saved.json"

        class Win:
            def create_file_dialog(self, kind, save_filename=""):
                return str(target)

        fake = mock.MagicMock()
        fake.SAVE_DIALOG = 30
        self.bridge._window = Win()
        with mock.patch.dict(sys.modules, {"webview": fake}):
            r = self.bridge.download("/api/snapshot")
        self.assertTrue(r["ok"], r)
        self.assertEqual(json.loads(target.read_text())["app"], "liberalis-control-center")

    def test_download_cancel(self):
        class Win:
            def create_file_dialog(self, kind, save_filename=""):
                return None

        self.bridge._window = Win()
        with mock.patch.dict(sys.modules, {"webview": mock.MagicMock()}):
            r = self.bridge.download("/api/snapshot")
        self.assertTrue(r.get("cancelled"))

    def test_desktop_page_uses_relative_files(self):
        html = (STATIC / "index.html").read_text()
        self.assertNotIn('href="/', html)
        self.assertNotIn('src="/', html)
        css = (STATIC / "style.css").read_text()
        self.assertNotIn("url(\"/" + "", css)
        self.assertTrue(desktop_app.page_path().is_file())
        self.assertTrue(desktop_app.page_path().as_uri().startswith("file://"))

    def test_check_reports_missing_toolkit_plainly(self):
        msg = desktop_app.check_gui()
        if msg is not None:
            self.assertIn("browser mode", msg)

    def test_windows_backend_is_edgechromium_never_mshtml(self):
        self.assertEqual(desktop_app.windows_gui_backend(), "edgechromium")
        src = (ROOT / "desktop_app.py").read_text(encoding="utf-8")
        self.assertIn('webview.start(gui=windows_gui_backend())', src)
        self.assertNotIn('gui="mshtml"', src.lower())
        self.assertNotIn("gui='mshtml'", src.lower())
        self.assertIn("WEBVIEW2_CLIENT", src)
        self.assertIn("{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}", src)

    def test_windows_check_fails_without_webview2(self):
        with mock.patch.object(desktop_app.sys, "platform", "win32"), \
                mock.patch.object(desktop_app, "webview2_runtime_version", return_value=None), \
                mock.patch.dict(sys.modules, {"webview": mock.MagicMock()}):
            msg = desktop_app.check_gui()
        self.assertIsNotNone(msg)
        self.assertIn("WebView2", msg)
        self.assertIn("MSHTML", msg)

    def test_window_fits_a_1024x768_work_area(self):
        width, height, min_w, min_h, x, y = desktop_app.fit_window_to_work_area(1024, 768)
        self.assertEqual(width, min(1280, int(1024 * 0.92)))
        self.assertEqual(height, min(860, int(768 * 0.92)))
        self.assertLessEqual(width, 1024)
        self.assertLessEqual(height, 768)
        self.assertLessEqual(min_w, width)
        self.assertLessEqual(min_h, height)
        self.assertEqual(x, (1024 - width) // 2)
        self.assertEqual(y, (768 - height) // 2)
        wide = desktop_app.fit_window_to_work_area(1920, 1080)
        self.assertEqual(wide[0], 1280)
        self.assertEqual(wide[1], 860)

    def test_missing_webview_falls_back_to_browser(self):
        with mock.patch.object(desktop_app, "check_gui", return_value="WebView2 Runtime is missing"), \
                mock.patch.object(desktop_app, "open_browser_fallback", return_value=0) as fallback:
            rc = desktop_app.main(["--demo"])
        self.assertEqual(rc, 0)
        fallback.assert_called_once()
        self.assertIn("WebView2", fallback.call_args[0][1])


class TestBrandingAndPages(unittest.TestCase):
    def test_branding_file(self):
        b = json.loads((ROOT / "branding.json").read_text())
        self.assertEqual(b["app_name"], "Liberalis Control Center")
        self.assertEqual(b["tagline"], "For the Suncomm O8 Ultra. Independent project, not affiliated with or endorsed by Suncomm. Suncomm is a trademark of its owner.")
        self.assertEqual(b["theme"], "plain")
        loaded = ui.load_branding()
        self.assertEqual(loaded["theme"], b["theme"])

    def test_tokens(self):
        t = (STATIC / "tokens.css").read_text()
        for tok, val in (("--bg", "#151515"), ("--surface", "#1b1b1e"), ("--elev", "#232326"), ("--border", "#2a2a2d"),
                         ("--border-strong", "#3a3a3f"), ("--text", "#e6e6e6"), ("--muted", "#a0a0a0"),
                         ("--faint", "#6a6a6a"), ("--ok", "#10b981"), ("--warn", "#f59e0b"), ("--bad", "#ef4444"),
                         ("--radius", "12px")):
            self.assertIn(f"{tok}: {val};", t)
        self.assertIn("ui-monospace", t)
        css = (STATIC / "style.css").read_text()
        self.assertIn("font-size: 15px; line-height: 1.5;", css)
        self.assertNotIn("JetBrains", css + t)

    def test_sidebar_shortcuts_follow_visual_order(self):
        html = (STATIC / "index.html").read_text()
        nav = html.split('<nav class="nav" id="nav">', 1)[1].split("</nav>", 1)[0]
        keys = re.findall(r'data-view="(\w+)".*?<kbd>(\d)</kbd>', nav)
        self.assertEqual([k for _, k in keys], [str(i) for i in range(1, 9)] + ["0"])
        self.assertEqual([v for v, _ in keys], ["overview", "aiming", "bands", "network", "devices", "vpn", "passthrough", "console", "connection"])
        js = (STATIC / "app.js").read_text()
        self.assertIn('$$("#nav a").map(a => a.dataset.view)', js)

    def test_pages_go_through_scc_api(self):
        js = (STATIC / "app.js").read_text()
        self.assertIn("window.SCC_API = {", js)
        self.assertEqual(js.count("fetch("), 2)  # only inside the HTTP transport and HTTP download
        self.assertNotIn("window.location.href = \"/api", js)
        self.assertNotIn('href="/api', js)

    def test_legal_line_present(self):
        html = (STATIC / "index.html").read_text()
        self.assertIn("For the Suncomm O8 Ultra. Independent project, not affiliated with or endorsed by Suncomm. Suncomm is a trademark of its owner.", html)

    def test_no_box_paths_in_tests(self):
        for f in HERE.glob("test_*.py"):
            self.assertNotIn("/work" + "space/", f.read_text(), f.name)
        self.assertTrue((HERE / "stubs" / "ip").is_file())
        self.assertTrue((HERE / "fixtures" / "keep-suncomm-reachable.sh").is_file())

    def test_version(self):
        self.assertEqual(ui.APP_VERSION, "1.7.1")


if __name__ == "__main__":
    unittest.main()
