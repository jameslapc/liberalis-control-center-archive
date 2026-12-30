# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 jameslapc
"""Web-API-only transport: no SSH client, AT Console over /wapi lte.at_cmd."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import suncomm_ui as ui  # noqa: E402


class TestNoSshSurface(unittest.TestCase):
    def test_ssh_client_classes_are_gone(self):
        self.assertFalse(hasattr(ui, "SuncommSshClient"))
        self.assertFalse(hasattr(ui, "SshInspector"))
        src = (ROOT / "suncomm_ui.py").read_text(encoding="utf-8")
        self.assertNotIn("SuncommSshClient", src)
        self.assertNotIn("SshInspector", src)
        self.assertNotIn('["ssh"', src)
        js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        self.assertNotIn("cSshUser", js)
        self.assertNotIn("cSshKey", js)
        self.assertNotIn('value="ssh"', js)

    def test_legacy_ssh_mode_loads_as_wapi(self):
        tmp = tempfile.TemporaryDirectory()
        saved = {n: getattr(ui, n) for n in ("CONFIG_DIR", "CONFIG_PATH")}
        try:
            ui.CONFIG_DIR = Path(tmp.name)
            ui.CONFIG_PATH = ui.CONFIG_DIR / "config.json"
            ui.CONFIG_PATH.write_text(json.dumps({
                "mode": "ssh",
                "host": "192.168.88.1",
                "password": "web-secret",
                "ssh_user": "root",
                "ssh_key": "~/.ssh/id_ed25519",
                "ssh_port": 22,
                "at_device": "auto",
            }), encoding="utf-8")
            cfg = ui.load_config()
            self.assertEqual(cfg["mode"], "wapi")
            self.assertEqual(cfg["password"], "web-secret")
            for stale in ("ssh_user", "ssh_key", "ssh_port", "at_device"):
                self.assertNotIn(stale, cfg)
        finally:
            for n, v in saved.items():
                setattr(ui, n, v)
            tmp.cleanup()

    def test_live_client_is_always_wapi(self):
        tmp = tempfile.TemporaryDirectory()
        saved = {n: getattr(ui, n) for n in ("CONFIG_DIR", "CONFIG_PATH", "VPN_BACKUP_PATH")}
        try:
            ui.CONFIG_DIR = Path(tmp.name)
            ui.CONFIG_PATH = ui.CONFIG_DIR / "config.json"
            ui.VPN_BACKUP_PATH = ui.CONFIG_DIR / "vpn-previous.json"
            app = ui.SuncommApp(force_demo=False)
            app.update_config({"mode": "ssh", "password": "web-secret"})
            self.assertEqual(app.cfg["mode"], "wapi")
            client = app.get_client()
            self.assertIsInstance(client, ui.SuncommWapiClient)
            app.update_config({"mode": "auto"})
            self.assertEqual(app.cfg["mode"], "wapi")
            self.assertIsInstance(app.get_client(), ui.SuncommWapiClient)
            if app._demo_history:
                app._demo_history.close()
            if app._live_history:
                app._live_history.close()
        finally:
            for n, v in saved.items():
                setattr(ui, n, v)
            tmp.cleanup()

    def test_missing_web_password_is_clear(self):
        tmp = tempfile.TemporaryDirectory()
        saved = {n: getattr(ui, n) for n in ("CONFIG_DIR", "CONFIG_PATH", "VPN_BACKUP_PATH")}
        try:
            ui.CONFIG_DIR = Path(tmp.name)
            ui.CONFIG_PATH = ui.CONFIG_DIR / "config.json"
            ui.VPN_BACKUP_PATH = ui.CONFIG_DIR / "vpn-previous.json"
            app = ui.SuncommApp(force_demo=False)
            app.update_config({"mode": "wapi"})
            with self.assertRaises(RuntimeError) as ctx:
                app.test_connection()
            self.assertIn("web password", str(ctx.exception).lower())
            if app._demo_history:
                app._demo_history.close()
            if app._live_history:
                app._live_history.close()
        finally:
            for n, v in saved.items():
                setattr(ui, n, v)
            tmp.cleanup()

    def test_old_tailscale_config_keys_are_ignored(self):
        tmp = tempfile.TemporaryDirectory()
        saved = {n: getattr(ui, n) for n in ("CONFIG_DIR", "CONFIG_PATH")}
        try:
            ui.CONFIG_DIR = Path(tmp.name)
            ui.CONFIG_PATH = ui.CONFIG_DIR / "config.json"
            ui.CONFIG_PATH.write_text(json.dumps({
                "mode": "wapi",
                "host": "192.168.88.1",
                "password": "web-secret",
                "tailscale": {"advertise_subnet": "192.168.88.0/24"},
                "tailscale_subnet": "192.168.88.0/24",
                "tailscale_auth_key": "tskey-auth-old",
            }), encoding="utf-8")
            cfg = ui.load_config()
            self.assertEqual(cfg["mode"], "wapi")
            self.assertEqual(cfg["password"], "web-secret")
            for stale in ("tailscale", "tailscale_subnet", "tailscale_auth_key"):
                self.assertNotIn(stale, cfg)
            self.assertFalse((ROOT / "tailscale_manager.py").exists())
            app = ui.SuncommApp(force_demo=True)
            try:
                gone = ui.dispatch_api(app, "GET", "/api/tailscale/status")
                self.assertEqual(gone.status, 404)
            finally:
                app.signal_history.close()
        finally:
            for n, v in saved.items():
                setattr(ui, n, v)
            tmp.cleanup()


class TestAtConsoleOverWapi(unittest.TestCase):
    def test_at_cmd_posts_lte_at_cmd(self):
        client = ui.SuncommWapiClient("192.168.88.1", password="secret")
        calls = []

        def fake_raw_post(module, api, param=None, mid=None, sid=None, timeout=None):
            calls.append((module, api, param, mid))
            if module == "login":
                return {"errcode": 0, "result": {"sid": "sid_at"}}
            return {"errcode": 0, "result": {"result": "+QRSRP: -84,-86,-85,-140,NR5G\r\nOK"}}

        client._raw_post = fake_raw_post
        out = client.at_cmd("AT+QRSRP")
        self.assertIn("+QRSRP", out)
        self.assertEqual(calls[1][0], "lte")
        self.assertEqual(calls[1][1], "at_cmd")
        self.assertEqual(calls[1][2], {"cmd": "AT+QRSRP"})
        self.assertEqual(calls[1][3], 0)

    def test_at_cmd_raises_on_wapi_error(self):
        client = ui.SuncommWapiClient("192.168.88.1", password="secret")

        def fake_raw_post(module, api, param=None, mid=None, sid=None, timeout=None):
            if module == "login":
                return {"errcode": 0, "result": {"sid": "sid_at"}}
            return {"errcode": -1005, "errmsg": "at rejected"}

        client._raw_post = fake_raw_post
        with self.assertRaises(RuntimeError) as ctx:
            client.at_cmd("AT+QGMR")
        self.assertIn("-1005", str(ctx.exception))

    def test_api_at_uses_wapi_client(self):
        tmp = tempfile.TemporaryDirectory()
        saved = {n: getattr(ui, n) for n in ("CONFIG_DIR", "CONFIG_PATH", "VPN_BACKUP_PATH")}
        try:
            ui.CONFIG_DIR = Path(tmp.name)
            ui.CONFIG_PATH = ui.CONFIG_DIR / "config.json"
            ui.VPN_BACKUP_PATH = ui.CONFIG_DIR / "vpn-previous.json"
            app = ui.SuncommApp(force_demo=False)
            app.update_config({"mode": "wapi", "password": "web-secret"})
            fake = ui.SuncommWapiClient("192.168.88.1", password="web-secret")
            fake.at_cmd = lambda cmd, timeout=15.0: "+QGMR: RM551EGL\r\nOK"
            app._wapi = fake
            rep = ui.dispatch_api(app, "POST", "/api/at", {"cmd": "AT+QGMR"})
            self.assertEqual(rep.status, 200)
            self.assertTrue(rep.payload["ok"])
            self.assertIn("RM551EGL", rep.payload["output"])
            if app._demo_history:
                app._demo_history.close()
            if app._live_history:
                app._live_history.close()
        finally:
            for n, v in saved.items():
                setattr(ui, n, v)
            tmp.cleanup()


class TestLiveKeepWithoutSsh(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = {n: getattr(ui, n) for n in ("CONFIG_DIR", "CONFIG_PATH", "VPN_BACKUP_PATH",
                                                  "KEEP_BACKUP_PATH", "KEEP_REPORT_PATH", "KEEP_CASEB_STATE_PATH")}
        ui.CONFIG_DIR = Path(self.tmp.name)
        ui.CONFIG_PATH = ui.CONFIG_DIR / "config.json"
        ui.VPN_BACKUP_PATH = ui.CONFIG_DIR / "vpn-previous.json"
        ui.KEEP_BACKUP_PATH = ui.CONFIG_DIR / "passthrough-backup.json"
        ui.KEEP_REPORT_PATH = ui.CONFIG_DIR / "keep-probe-report.json"
        ui.KEEP_CASEB_STATE_PATH = ui.CONFIG_DIR / "keep-caseb-state.json"
        self.app = ui.SuncommApp(force_demo=False)
        self.app.update_config({"mode": "wapi", "password": "web-secret"})

    def tearDown(self):
        try:
            if self.app._demo_history:
                self.app._demo_history.close()
            if self.app._live_history:
                self.app._live_history.close()
        except Exception:
            pass
        for n, v in self.saved.items():
            setattr(ui, n, v)
        self.tmp.cleanup()

    def test_live_keep_probe_does_not_use_shell(self):
        kc = ui.KeepController(self.app, reach_fn=lambda h: True)
        fake = ui.SuncommWapiClient("192.168.88.1", password="web-secret")
        fake.call = lambda *a, **kw: {"errcode": 0, "result": {"ipmode": "1"}}
        with mock.patch.object(kc, "_client", return_value=fake):
            report = kc.probe()["report"]
        self.assertEqual(report["analysis"]["shell_status"], "not_used")
        self.assertEqual(report["analysis"]["case"], "A")
        self.assertFalse(report["case_b_plan"]["available"])
        self.assertIn("not_used", report["case_b_plan"]["reason"])

    def test_live_case_b_undo_refuses_without_shell(self):
        kc = ui.KeepController(self.app)
        res = kc.case_b_undo(True)
        self.assertFalse(res["ok"])
        self.assertIn("/wapi", res["error"])


QENG_OK = '+QENG: "servingcell","NOCONN","NR5G-SA","TDD",310,260,1A4F8201,412,504990,41,12,1,-84,-10,23,1,24\r\nOK'
QCA_OK = '+QCAINFO: "PCC",504990,12,"NR5G BAND 41",412,-84,-10,23\r\nOK'
QRSRP_OK = "+QRSRP: -84,-86,-85,-88,NR5G\r\nOK"
QTEMP_OK = '+QTEMP:"modem-ambient-usr","41"\r\nOK'
QGMR_OK = "RM551EGLAAR01A04M8G\r\nOK"
AT_OK = {
    'AT+QENG="servingcell"': QENG_OK,
    "AT+QCAINFO": QCA_OK,
    "AT+QRSRP": QRSRP_OK,
    "AT+QTEMP": QTEMP_OK,
    "AT+QGMR": QGMR_OK,
}


class FakeAtRouter:
    """In-process /wapi stand-in. refuse is a set of AT commands, or True for all."""

    def __init__(self, refuse=None):
        self.refuse = refuse

    def raw_post(self, module, api, param=None, mid=None, sid=None, timeout=None):
        if module == "login" and api == "login":
            return {"errcode": 0, "result": {"sid": "sid_fake"}}
        if module == "lte" and api == "at_cmd":
            cmd = str((param or {}).get("cmd") or "")
            if self.refuse is True or (isinstance(self.refuse, set) and cmd in self.refuse):
                return {"errcode": -1005, "errmsg": "at rejected"}
            return {"errcode": 0, "result": {"result": AT_OK.get(cmd, "OK")}}
        if module == "system" and api == "get_info":
            return {"errcode": 0, "result": {"uptime": 1000, "soft_version": "demo"}}
        if module == "lte" and api == "get_runtime":
            return {"errcode": 0, "result": {
                "info": {"LTE_RSRP": -84, "LTE_RSRQ": -10, "LTE_SINR": 23, "LTE_COPS": "T-Mobile",
                         "LTE_SIMSLOT": "2", "LTE_VER": "RM551E"},
                "status": {"ipv4addr": "192.0.2.2", "uptime": 900},
                "ipv6status": {},
            }}
        if module == "lte" and api == "get_fan":
            return {"errcode": 0, "result": {"temp": 70}}
        if module == "ntraffic" and api == "get_total":
            return {"errcode": 0, "result": {}}
        if module == "lte" and api == "get_band":
            return {"errcode": 0, "result": {"nr5g_band": "41", "lte_band": "2", "def_nr5g_band": "41", "def_lte_band": "2"}}
        if module == "lte" and api == "get_mode":
            return {"errcode": 0, "result": {"mode": "5g", "perl": "NR5G-SA"}}
        if module == "lte" and api in ("get_cell", "get_cell4g", "get_cell_scan"):
            return {"errcode": 0, "result": {}}
        if module == "lte" and api == "get_ipmode":
            return {"errcode": 0, "result": {"ipmode": "0"}}
        if module == "lte" and api == "get_simslot":
            return {"errcode": 0, "result": {"simslot": "2", "pre_simslot": "2"}}
        if module == "lte" and api == "get":
            return {"errcode": 0, "result": {"list": [], "current_apn": "0"}}
        if module == "ttl" and api == "get":
            return {"errcode": 0, "result": {"enabled": "1", "ttl": 65, "ttlv6": 65}}
        if module == "wan" and api in ("get", "get_runtime"):
            return {"errcode": 0, "result": {"disabled": "1", "proto": "dhcp"}}
        if module == "lan" and api == "get":
            return {"errcode": 0, "result": {"ipv4addr": "192.168.88.1"}}
        return {"errcode": 0, "result": {}}


class TestAtRefusalDoesNotTakeDownPages(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = {n: getattr(ui, n) for n in ("CONFIG_DIR", "CONFIG_PATH", "VPN_BACKUP_PATH")}
        ui.CONFIG_DIR = Path(self.tmp.name)
        ui.CONFIG_PATH = ui.CONFIG_DIR / "config.json"
        ui.VPN_BACKUP_PATH = ui.CONFIG_DIR / "vpn-previous.json"
        self.app = ui.SuncommApp(force_demo=False)
        self.app.update_config({"mode": "wapi", "password": "web-secret"})

    def tearDown(self):
        try:
            if self.app._demo_history:
                self.app._demo_history.close()
            if self.app._live_history:
                self.app._live_history.close()
        except Exception:
            pass
        for n, v in self.saved.items():
            setattr(ui, n, v)
        self.tmp.cleanup()

    def attach(self, refuse):
        client = ui.SuncommWapiClient("192.168.88.1", password="web-secret")
        client._raw_post = FakeAtRouter(refuse).raw_post
        self.app._wapi = client
        return client

    def test_refused_qtemp_keeps_overview_and_signal(self):
        self.attach({"AT+QTEMP"})
        rep = ui.dispatch_api(self.app, "GET", "/api/overview")
        self.assertEqual(rep.status, 200, rep.payload)
        serving = (rep.payload or {}).get("serving") or {}
        self.assertEqual(serving.get("rsrp"), -84)
        self.assertEqual(serving.get("sinr"), 23)
        self.assertTrue(serving.get("band"))

    def test_all_at_refused_pages_ok_console_reports_error(self):
        self.attach(True)
        for path in ("/api/overview", "/api/snapshot", "/api/diagnostics/preview"):
            rep = ui.dispatch_api(self.app, "GET", path)
            self.assertEqual(rep.status, 200, (path, rep.status, rep.payload))
        at = ui.dispatch_api(self.app, "POST", "/api/at", {"cmd": "AT+QGMR"})
        self.assertEqual(at.status, 502)
        self.assertTrue(at.payload.get("error"))
        self.assertIn("AT command failed", at.payload["error"])

    def test_test_connection_ok_when_qgmr_refused(self):
        client = self.attach({"AT+QGMR"})
        client.login = lambda: None
        result = self.app.test_connection()
        self.assertTrue(result["ok"])
        self.assertEqual(
            result["message"],
            "Connected. The router refused the modem firmware query, so AT features may be limited.",
        )

    def test_rejected_login_session_is_an_error_not_a_refused_command(self):
        client = ui.SuncommWapiClient("192.168.88.1", password="web-secret")

        def fake_raw_post(module, api, param=None, mid=None, sid=None, timeout=None):
            if module == "login" and api == "login":
                return {"errcode": 0, "result": {"sid": "sid_ok"}}
            return {"errcode": -1006}

        client._raw_post = fake_raw_post
        self.app._wapi = client
        overview = ui.dispatch_api(self.app, "GET", "/api/overview")
        self.assertNotEqual(overview.status, 200, overview.payload)
        self.assertTrue((overview.payload or {}).get("error"), overview.payload)
        tested = ui.dispatch_api(self.app, "POST", "/api/config/test", {})
        self.assertNotEqual(tested.status, 200, tested.payload)
        self.assertTrue((tested.payload or {}).get("error"), tested.payload)
        self.assertFalse((tested.payload or {}).get("ok"))

    def test_caseb_disabled_msg_does_not_claim_live_undo(self):
        self.assertNotIn("Surgical Case B Undo is still available.", ui.CASEB_DISABLED_MSG)
        md = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("This version can no longer undo the backup-address change (Case B)", md)
        self.assertIn("BEFORE updating the router to 9.9.8", md)
        self.assertIn("Firmware 9.9.8 does not start SSH by default. This app doesn't need it.", md)
        self.assertNotIn("may disable", md)
        self.assertNotIn("removed SSH", md)
        live = ui.KeepController(self.app)
        res = live.case_b_undo(True)
        self.assertFalse(res["ok"])


if __name__ == "__main__":
    unittest.main()
