"""v1.5 tests: Signal History + Tower Log, Antenna Aiming, Sanitized Diagnostics,
Connectivity Watchdog guardrails, LuCI layout, and Dark/Light ui_theme."""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import suncomm_ui as ui  # noqa: E402
import v15_features as v15  # noqa: E402
import desktop_app  # noqa: E402

STATIC = ROOT / "static"


class BaseV15(unittest.TestCase):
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


class TestSignalHistoryAndTowerLog(BaseV15):
    def test_demo_seeded_history_windows_and_events(self):
        for win in ("15m", "1h", "6h", "24h"):
            rep = ui.dispatch_api(self.app, "GET", f"/api/history?window={win}")
            self.assertEqual(rep.status, 200)
            p = rep.payload
            self.assertTrue(p["ok"])
            self.assertEqual(p["window"], win)
            self.assertGreater(len(p["samples"]), 5)
            self.assertIsNotNone(p["stats"]["rsrp_avg"])
            self.assertIsNotNone(p["stats"]["sinr_avg"])
            self.assertIsNotNone(p["stats"]["rsrq_avg"])

        rep24 = ui.dispatch_api(self.app, "GET", "/api/history?window=24h")
        self.assertGreaterEqual(len(rep24.payload["events"]), 4)

    def test_sqlite_file_store_and_event_detection(self):
        db_file = Path(self.tmp.name) / "signal_history.db"
        store = v15.SignalHistoryStore(db_file, retention_days=7)
        t0 = time.time() - 600
        ev0 = store.record_sample({
            "rsrp": -84, "rsrq": -10, "sinr": 19, "rssi": -58,
            "pci": "312", "cell_id": "00A4F102", "mode": "NR5G-SA",
            "primary_band": "n41", "bands": "n41 + n71",
        }, ts=t0)
        self.assertEqual(ev0, [])

        # Drop n41 CA -> n71 only + PCI switch
        ev1 = store.record_sample({
            "rsrp": -92, "rsrq": -12, "sinr": 11, "rssi": -66,
            "pci": "408", "cell_id": "00A4F102", "mode": "NR5G-SA",
            "primary_band": "n71", "bands": "n71",
        }, ts=t0 + 60)
        types1 = {e["event_type"] for e in ev1}
        self.assertIn("pci_change", types1)
        self.assertIn("band_change", types1)
        self.assertTrue(any("312" in e["summary"] and "408" in e["summary"] for e in ev1))
        self.assertTrue(any("Dropped n41 CA" in e["summary"] and "n71 only" in e["summary"] for e in ev1))

        # Fall back to LTE + Cell ID change
        ev2 = store.record_sample({
            "rsrp": -96, "rsrq": -14, "sinr": 7, "rssi": -70,
            "pci": "408", "cell_id": "00B12C04", "mode": "LTE",
            "primary_band": "B66", "bands": "B66",
        }, ts=t0 + 120)
        types2 = {e["event_type"] for e in ev2}
        self.assertIn("mode_change", types2)
        self.assertIn("cell_change", types2)
        self.assertTrue(any("Fell back to LTE" in e["summary"] for e in ev2))

        # Retention pruning drops samples older than 7 days
        store.record_sample({"rsrp": -100, "sinr": 5, "pci": "100", "mode": "LTE", "bands": "B66"}, ts=time.time() - 10 * 86400)
        deleted = store.prune()
        self.assertGreaterEqual(deleted, 1)
        self.assertTrue(db_file.is_file())
        store.close()

    def test_clear_and_reseed_endpoint(self):
        rep = ui.dispatch_api(self.app, "POST", "/api/history/clear", {"reseed": False})
        self.assertEqual(rep.status, 200)
        h = ui.dispatch_api(self.app, "GET", "/api/history?window=24h").payload
        self.assertEqual(h["stats"]["count"], 0)
        rep2 = ui.dispatch_api(self.app, "POST", "/api/history/clear", {"reseed": True})
        self.assertTrue(rep2.payload["reseeded"])
        h2 = ui.dispatch_api(self.app, "GET", "/api/history?window=24h").payload
        self.assertGreater(h2["stats"]["count"], 50)


class TestSanitizedDiagnostics(BaseV15):
    def test_strict_redaction_markdown_and_json(self):
        raw_imei = "358472091234567"
        raw_iccid = "89012601234567890123"
        raw_imsi = "310260123456789"
        raw_phone = "+1-555-867-5309"
        raw_wan_v4 = "172.56.42.99"
        raw_wan_v6 = "2607:fb90:1234:5678::9"
        raw_pass = "SuperSecretWapiPass99!"
        raw_ssh_key = "~/.ssh/id_ed25519_test_private_key"
        raw_wifi_psk = "MyHomeWifiPassphrase42"

        diag = v15.build_sanitized_diagnostics(
            app_version="1.5.0",
            mode="wapi",
            overview={
                "device": {
                    "model": "Suncomm O8 Ultra",
                    "modem": "Quectel RM551E-GL",
                    "firmware": "RM551EGLAAR01A05M8G",
                    "imei": raw_imei,
                    "iccid": raw_iccid,
                    "imsi": raw_imsi,
                    "msisdn": raw_phone,
                    "sim_slot": 2,
                    "uptime_sec": 86400,
                },
                "serving": {
                    "carrier": "T-Mobile",
                    "rat": "NR5G-SA",
                    "band": "n41",
                    "bandwidth": "100 MHz",
                    "pci": 312,
                    "rsrp": -83,
                    "rsrq": -10,
                    "sinr": 21,
                    "rssi": -57,
                },
                "wan": {
                    "ipv4": raw_wan_v4,
                    "ipv6": raw_wan_v6,
                    "proto": "dhcp",
                    "uptime_sec": 43200,
                },
                "ca": [{"role": "PCC", "band": "n41", "bandwidth": "100 MHz", "pci": 312, "rsrp": -83, "sinr": 21}],
                "temps": {"modem": 42},
            },
            network={"ip_passthrough": {"enabled": True}, "wifi": {"passphrase": raw_wifi_psk}},
            keep={"passthrough_on": True, "sim": {"active_slot": 2, "mode": "fixed"}},
            watchdog={"enabled": False, "action": "log_only"},
            recent_events=[{"ts": time.time(), "event_type": "pci_change", "summary": "PCI switched 304 -> 312"}],
            cfg={"password": raw_pass, "ssh_key": raw_ssh_key},
        )

        md = diag["markdown"]
        js_str = json.dumps(diag["json"])
        for secret in (raw_imei, raw_iccid, raw_imsi, raw_phone, raw_wan_v4, raw_wan_v6, raw_pass, raw_ssh_key, raw_wifi_psk):
            self.assertNotIn(secret, md, f"Leaked secret in Markdown: {secret}")
            self.assertNotIn(secret, js_str, f"Leaked secret in JSON: {secret}")

        # Troubleshooting facts MUST remain intact
        self.assertIn("Suncomm O8 Ultra", md)
        self.assertIn("RM551EGLAAR01A05M8G", md)
        self.assertIn("NR5G-SA", md)
        self.assertIn("n41", md)
        self.assertIn("-83 dBm", md)
        self.assertIn("PCI switched 304 -> 312", md)
        self.assertEqual(diag["json"]["device"]["imei"], "[REDACTED-IMEI]")
        self.assertEqual(diag["json"]["device"]["iccid"], "[REDACTED-ICCID]")
        self.assertEqual(diag["json"]["network"]["wan_ipv4"], "[REDACTED-WAN-IP]")

    def test_diagnostics_api_endpoints_and_downloads(self):
        rep = ui.dispatch_api(self.app, "GET", "/api/diagnostics/preview")
        self.assertEqual(rep.status, 200)
        self.assertTrue(rep.payload["ok"])
        self.assertIn("Suncomm O8 Ultra Diagnostic Summary", rep.payload["markdown"])

        rep_json = ui.dispatch_api(self.app, "GET", "/api/diagnostics/export.json")
        self.assertEqual(rep_json.status, 200)
        self.assertIn("suncomm-diagnostics-sanitized-", rep_json.disposition)

        rep_md = ui.dispatch_api(self.app, "GET", "/api/diagnostics/export.md")
        self.assertEqual(rep_md.status, 200)
        self.assertIn("text/markdown", rep_md.content_type)
        self.assertIn(b"Diagnostic Summary", rep_md.raw)


class TestWatchdogGuardrails(BaseV15):
    def test_watchdog_strictly_off_by_default(self):
        rep = ui.dispatch_api(self.app, "GET", "/api/watchdog")
        self.assertEqual(rep.status, 200)
        wd = rep.payload
        self.assertFalse(wd["enabled"])
        self.assertEqual(wd["action"], "log_only")
        self.assertEqual(wd["targets"], ["1.1.1.1", "9.9.9.9"])
        self.assertEqual(wd["consecutive_failures"], 3)
        self.assertEqual(wd["cooldown_sec"], 600)
        self.assertEqual(wd["max_resets_per_hour"], 3)

    def test_watchdog_cooldown_and_hourly_cap_enforced_server_side(self):
        ctl = v15.WatchdogController()
        cfg = {"enabled": True, "action": "radio_reset", "consecutive_failures": 2, "targets": ["1.1.1.1"]}
        resets_called = []
        t0 = 10000.0

        # 2 consecutive failures trigger reset #1
        ctl.evaluate_check(cfg, passed=False, now=t0, radio_reset_fn=lambda: resets_called.append(1))
        r1 = ctl.evaluate_check(cfg, passed=False, now=t0 + 10, radio_reset_fn=lambda: resets_called.append(2))
        self.assertEqual(r1["action_taken"], "radio_reset")
        self.assertEqual(len(resets_called), 1)

        # Within 10-minute cooldown -> MUST be blocked
        ctl.evaluate_check(cfg, passed=False, now=t0 + 120, radio_reset_fn=lambda: resets_called.append(3))
        r_blk = ctl.evaluate_check(cfg, passed=False, now=t0 + 130, radio_reset_fn=lambda: resets_called.append(4))
        self.assertEqual(r_blk["action_taken"], "guardrail_blocked")
        self.assertEqual(len(resets_called), 1)

        # After 10-minute cooldown -> reset #2 allowed
        ctl.evaluate_check(cfg, passed=False, now=t0 + 700, radio_reset_fn=lambda: resets_called.append(5))
        r2 = ctl.evaluate_check(cfg, passed=False, now=t0 + 710, radio_reset_fn=lambda: resets_called.append(6))
        self.assertEqual(r2["action_taken"], "radio_reset")
        self.assertEqual(len(resets_called), 2)

        # After another 10-minute cooldown -> reset #3 allowed
        ctl.evaluate_check(cfg, passed=False, now=t0 + 1400, radio_reset_fn=lambda: resets_called.append(7))
        r3 = ctl.evaluate_check(cfg, passed=False, now=t0 + 1410, radio_reset_fn=lambda: resets_called.append(8))
        self.assertEqual(r3["action_taken"], "radio_reset")
        self.assertEqual(len(resets_called), 3)

        # After another 10-minute cooldown (still within 1 hour) -> 4th reset MUST be blocked by 3/hr cap!
        ctl.evaluate_check(cfg, passed=False, now=t0 + 2100, radio_reset_fn=lambda: resets_called.append(9))
        r4 = ctl.evaluate_check(cfg, passed=False, now=t0 + 2110, radio_reset_fn=lambda: resets_called.append(10))
        self.assertEqual(r4["action_taken"], "guardrail_blocked")
        self.assertEqual(len(resets_called), 3)

        # Clearing visible log does NOT bypass hourly cap
        ctl.clear_log()
        self.assertEqual(ctl.get_state(cfg, now=t0 + 2120)["resets_last_hour"], 3)

    def test_watchdog_demo_simulation_endpoint(self):
        ui.dispatch_api(self.app, "POST", "/api/watchdog", {"enabled": False, "action": "radio_reset", "consecutive_failures": 2})
        r1 = ui.dispatch_api(self.app, "POST", "/api/watchdog/simulate", {"outcome": "fail", "count": 1}).payload
        self.assertFalse(r1["triggered"])
        r2 = ui.dispatch_api(self.app, "POST", "/api/watchdog/simulate", {"outcome": "fail", "count": 1}).payload
        self.assertTrue(r2["triggered"])
        self.assertEqual(r2["action_taken"], "simulated_radio_reset")
        # Immediate second trigger must be blocked by cooldown
        r3 = ui.dispatch_api(self.app, "POST", "/api/watchdog/simulate", {"outcome": "fail", "count": 2}).payload
        self.assertEqual(r3["action_taken"], "guardrail_blocked")


class TestLuciLayoutAndTheme(BaseV15):
    def test_luci_layout_and_ui_theme_persistence(self):
        rep = ui.dispatch_api(self.app, "GET", "/api/settings")
        self.assertEqual(rep.status, 200)
        self.assertIn("luci", rep.payload["layouts"])
        self.assertEqual(rep.payload["ui_theme"], "dark")
        self.assertEqual(rep.payload["themes"], ["dark", "light"])

        rep2 = ui.dispatch_api(self.app, "POST", "/api/settings", {"ui_layout": "luci", "ui_theme": "light"})
        self.assertEqual(rep2.status, 200)
        self.assertEqual(rep2.payload["ui_layout"], "luci")
        self.assertEqual(rep2.payload["ui_theme"], "light")

        # Persists across reload and desktop bridge
        r_bridge = self.bridge.call("GET", "/api/settings")
        self.assertEqual(r_bridge["data"]["ui_layout"], "luci")
        self.assertEqual(r_bridge["data"]["ui_theme"], "light")

        # Invalid theme rejected
        bad = ui.dispatch_api(self.app, "POST", "/api/settings", {"ui_theme": "neon"})
        self.assertEqual(bad.status, 400)

    def test_aim_sample_includes_cell_id(self):
        rep = ui.dispatch_api(self.app, "GET", "/api/aim")
        self.assertEqual(rep.status, 200)
        self.assertIn("cell_id", rep.payload)

    def test_no_external_cdns_and_no_router_models(self):
        for rel in ("index.html", "style.css", "layouts.css", "tokens.css", "theme-colors.css",
                    "app.js", "layouts.js", "theme-colors.js"):
            txt = (STATIC / rel).read_text(encoding="utf-8")
            stripped = txt.replace("http://www.w3.org/2000/svg", "")
            self.assertNotIn("https://", stripped, f"External URL found in {rel}")
            self.assertNotIn("http://", stripped, f"External URL found in {rel}")
            self.assertNotIn("rap" + "ture", txt.lower(), f"Forbidden router name found in {rel}")
            self.assertNotIn("gt-" + "be" + "98", txt.lower(), f"Forbidden router model found in {rel}")


if __name__ == "__main__":
    unittest.main()
