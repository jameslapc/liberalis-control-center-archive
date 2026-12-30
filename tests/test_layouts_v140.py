"""v1.4 tests: switchable interface layouts, /api/settings ui_layout, version, router-model wording."""
import json
import re
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import suncomm_ui as ui  # noqa: E402
import desktop_app  # noqa: E402

STATIC = ROOT / "static"
LAYOUTS = ("classic", "merlin", "glinet", "noc", "luci")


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


class TestLayoutSettings(Base):
    def test_default_is_classic(self):
        rep = ui.dispatch_api(self.app, "GET", "/api/settings")
        self.assertEqual(rep.status, 200)
        self.assertEqual(rep.payload["ui_layout"], "classic")
        self.assertEqual(list(rep.payload["layouts"]), list(LAYOUTS))

    def test_every_layout_is_saved_and_read_back(self):
        for lay in LAYOUTS:
            rep = ui.dispatch_api(self.app, "POST", "/api/settings", {"ui_layout": lay})
            self.assertEqual(rep.status, 200, lay)
            self.assertEqual(rep.payload["ui_layout"], lay)
            self.assertEqual(ui.dispatch_api(self.app, "GET", "/api/settings").payload["ui_layout"], lay)
            on_disk = json.loads(ui.CONFIG_PATH.read_text())
            self.assertEqual(on_disk["ui_layout"], lay)
            # A fresh app reads the saved layout from the config file.
            self.assertEqual(ui.SuncommApp(force_demo=True).get_ui_settings()["ui_layout"], lay)

    def test_case_and_spaces_are_normalised(self):
        rep = ui.dispatch_api(self.app, "POST", "/api/settings", {"ui_layout": " Merlin "})
        self.assertEqual(rep.payload["ui_layout"], "merlin")

    def test_invalid_values_are_rejected_and_do_not_change_saved_layout(self):
        ui.dispatch_api(self.app, "POST", "/api/settings", {"ui_layout": "glinet"})
        for bad in ("neon", "", "classic;drop", 3, None, ["noc"], {"x": 1}):
            rep = ui.dispatch_api(self.app, "POST", "/api/settings", {"ui_layout": bad})
            self.assertEqual(rep.status, 400, repr(bad))
            self.assertFalse(rep.payload["ok"])
        rep = ui.dispatch_api(self.app, "POST", "/api/settings", {})
        self.assertEqual(rep.status, 400)
        self.assertEqual(ui.dispatch_api(self.app, "GET", "/api/settings").payload["ui_layout"], "glinet")

    def test_invalid_stored_value_falls_back_to_classic(self):
        ui.CONFIG_PATH.write_text(json.dumps({"mode": "demo", "ui_layout": "broken-layout"}))
        app = ui.SuncommApp(force_demo=True)
        self.assertEqual(ui.dispatch_api(app, "GET", "/api/settings").payload["ui_layout"], "classic")

    def test_saving_layout_keeps_connection_settings(self):
        self.app.update_config({"host": "192.168.88.9"})
        ui.dispatch_api(self.app, "POST", "/api/settings", {"ui_layout": "noc"})
        cfg = ui.dispatch_api(self.app, "GET", "/api/config").payload
        self.assertEqual(cfg["host"], "192.168.88.9")
        self.assertEqual(ui.load_config()["ui_layout"], "noc")

    def test_desktop_bridge_serves_settings(self):
        r = self.bridge.call("POST", "/api/settings", {"ui_layout": "merlin"})
        self.assertEqual(r["status"], 200)
        self.assertEqual(r["data"]["ui_layout"], "merlin")
        r = self.bridge.call("GET", "/api/settings", None)
        self.assertEqual(r["data"]["ui_layout"], "merlin")
        r = self.bridge.call("POST", "/api/settings", {"ui_layout": "nope"})
        self.assertEqual(r["status"], 400)


class TestLayoutFrontend(unittest.TestCase):
    def setUp(self):
        self.html = (STATIC / "index.html").read_text(encoding="utf-8")
        self.js = (STATIC / "layouts.js").read_text(encoding="utf-8")
        self.css = (STATIC / "layouts.css").read_text(encoding="utf-8")
        self.app = (STATIC / "app.js").read_text(encoding="utf-8")

    def test_header_switcher_has_all_four_layouts(self):
        m = re.search(r'id="layoutSwitch".*?</div>', self.html, re.S)
        self.assertIsNotNone(m)
        for lay in LAYOUTS:
            self.assertIn('data-layout="' + lay + '"', m.group(0))
        self.assertIn('data-layout="classic"', self.html.split("<body")[0])

    def test_layout_assets_are_loaded(self):
        self.assertIn('href="layouts.css"', self.html)
        self.assertIn('src="layouts.js"', self.html)
        self.assertIn('id="layoutStrip"', self.html)

    def test_layouts_js_switches_data_layout_and_persists_both_ways(self):
        self.assertIn('setAttribute("data-layout"', self.js)
        self.assertIn('const LAYOUTS = ["classic", "merlin", "glinet", "noc", "luci"]', self.js)
        self.assertIn("localStorage.setItem(STORE_KEY", self.js)
        self.assertIn("localStorage.getItem(key)", self.js)
        self.assertIn("LEGACY_STORE_KEY", self.js)
        self.assertIn('"/api/settings"', self.js)
        self.assertIn('method: "POST"', self.js)
        self.assertIn("ui().api(", self.js)  # goes through the shared SCC_API bridge

    def test_settings_page_has_layout_picker(self):
        self.assertIn('card.id = "layoutSettings"', self.js)
        self.assertIn('ui().state.view !== "connection"', self.js)

    def test_each_layout_has_its_own_structure(self):
        for sel in ('html[data-layout="merlin"]', 'html[data-layout="glinet"]', 'html[data-layout="noc"]'):
            self.assertIn(sel, self.css)
        # Merlin: status strip + key-value panels; GL.iNet: connection flow; NOC: metric wall + top nav.
        self.assertIn("merlin-strip", self.js)
        self.assertIn("ml-kv", self.js)
        self.assertIn("gl-flow", self.js)
        self.assertIn("Connection Flow", self.js)
        self.assertIn("gl-quick", self.js)
        self.assertIn("noc-metrics", self.js)
        self.assertIn('html[data-layout="noc"] .sidebar', self.css)
        self.assertIn("border-radius: 5px", self.css)
        self.assertIn("border-radius: 16px", self.css)

    def test_app_notifies_layouts_after_each_render(self):
        self.assertIn('new CustomEvent("scc:rendered"', self.app)
        self.assertIn("window.SCC_UI = {", self.app)
        self.assertIn('addEventListener("scc:rendered"', self.js)

    def test_existing_features_still_present(self):
        self.assertIn("window.SCC_API", self.app)
        self.assertIn("verdict", self.app)
        self.assertIn("#nav a", self.app)


class TestVersionAndWording(unittest.TestCase):
    def test_version_is_1_4_0(self):
        self.assertEqual(ui.APP_VERSION, "1.7.2")

    def test_no_specific_router_model_names_anywhere(self):
        bad = re.compile("rap" + "ture|" + "be" + "98|gt-" + "be", re.I)
        hits = []
        for p in ROOT.rglob("*"):
            if not p.is_file() or "__pycache__" in p.parts or ".git" in p.parts or p.suffix.lower() in (".ttf", ".png", ".zip", ".pyc"):
                continue
            try:
                text = p.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            if bad.search(text):
                hits.append(str(p.relative_to(ROOT)))
        self.assertEqual(hits, [])

    def test_bundles_have_no_specific_router_model_names(self):
        bad = re.compile("rap" + "ture|" + "be" + "98", re.I)
        for z in ROOT.parent.glob("suncomm-ui-v1.5*.zip"):
            with zipfile.ZipFile(z) as zf:
                for name in zf.namelist():
                    if name.endswith("/"):
                        continue
                    data = zf.read(name)
                    try:
                        text = data.decode("utf-8")
                    except UnicodeDecodeError:
                        continue
                    self.assertIsNone(bad.search(text), f"{z.name}:{name}")


if __name__ == "__main__":
    unittest.main()
