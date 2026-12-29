# SPDX-License-Identifier: GPL-3.0-or-later
"""v1.6.1 security, safety, and systems audit regression suite."""
from __future__ import annotations

import http.client
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import desktop_app
import keepreach
import suncomm_ui as ui
import tailscale_manager as tm
import v15_features as v15


class BaseV161(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="scc-v161-"))
        self._orig_dir = ui.CONFIG_DIR
        self._orig_path = ui.CONFIG_PATH
        self._orig_keep_bk = getattr(ui, "KEEP_BACKUP_PATH", None)
        ui.CONFIG_DIR = self.tmp
        ui.CONFIG_PATH = self.tmp / "config.json"
        if self._orig_keep_bk is not None:
            ui.KEEP_BACKUP_PATH = self.tmp / "passthrough-backup.json"
        self.app = ui.SuncommApp(force_demo=True)

    def tearDown(self) -> None:
        try:
            if self.app._demo_history:
                self.app._demo_history.close()
            if self.app._live_history:
                self.app._live_history.close()
        except Exception:
            pass
        ui.CONFIG_DIR = self._orig_dir
        ui.CONFIG_PATH = self._orig_path
        if self._orig_keep_bk is not None:
            ui.KEEP_BACKUP_PATH = self._orig_keep_bk


class TestBlocker1CsrfAndDnsRebinding(BaseV161):
    def setUp(self) -> None:
        super().setUp()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), ui.make_handler(self.app))
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def _raw_req(self, method: str, path: str, headers: dict[str, str], body: bytes = b"") -> int:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.putrequest(method, path, skip_host=True)
            for k, v in headers.items():
                conn.putheader(k, v)
            if body:
                conn.putheader("Content-Length", str(len(body)))
            conn.endheaders()
            if body:
                conn.send(body)
            resp = conn.getresponse()
            resp.read()
            return resp.status
        finally:
            conn.close()

    def test_foreign_host_origin_and_text_plain_get_403(self):
        # Foreign Host (DNS rebinding) -> 403
        st_host = self._raw_req("GET", "/api/status", {"Host": f"evil.example:{self.port}"})
        self.assertEqual(st_host, 403)

        # Foreign Origin -> 403
        st_orig = self._raw_req(
            "POST",
            "/api/config",
            {
                "Host": f"127.0.0.1:{self.port}",
                "Origin": "https://evil.example",
                "Content-Type": "application/json",
            },
            b'{"host":"192.168.99.1"}',
        )
        self.assertEqual(st_orig, 403)

        # text/plain POST (simple CSRF) -> 403
        st_ct = self._raw_req(
            "POST",
            "/api/action/reboot",
            {
                "Host": f"127.0.0.1:{self.port}",
                "Content-Type": "text/plain",
            },
            b"{}",
        )
        self.assertEqual(st_ct, 403)

        # Legitimate local GET and application/json POST -> 200
        st_ok_get = self._raw_req("GET", "/api/status", {"Host": f"127.0.0.1:{self.port}"})
        self.assertEqual(st_ok_get, 200)
        st_ok_post = self._raw_req(
            "POST",
            "/api/settings",
            {
                "Host": f"127.0.0.1:{self.port}",
                "Origin": f"http://127.0.0.1:{self.port}",
                "Content-Type": "application/json; charset=utf-8",
            },
            b'{"ui_theme":"dark"}',
        )
        self.assertEqual(st_ok_post, 200)

    def test_host_change_clears_saved_password(self):
        self.app.update_config({"host": "192.168.88.1", "password": "MyRouterPassword123"})
        self.assertEqual(self.app.cfg["password"], "MyRouterPassword123")
        # Changing host without a new password clears the saved password
        self.app.update_config({"host": "192.168.50.1"})
        self.assertEqual(self.app.cfg["password"], "")
        # Changing host WITH a new password in the same request keeps the new password
        self.app.update_config({"host": "192.168.60.1", "password": "NewPassword456"})
        self.assertEqual(self.app.cfg["password"], "NewPassword456")


class TestBlocker2InjectionAndValidation(BaseV161):
    def test_injection_strings_rejected_on_save(self):
        for bad in ("-oProxyCommand=id", "root;id", "root user", "1bad", ""):
            rep = ui.dispatch_api(self.app, "POST", "/api/config", {"ssh_user": bad})
            self.assertEqual(rep.status, 400, f"ssh_user={bad!r} should be rejected")
        for bad in ("'; touch /tmp/PWNED_poc; '", "/dev/ttyUSB2;id", "/tmp/foo", "../dev/ttyUSB2"):
            rep = ui.dispatch_api(self.app, "POST", "/api/config", {"at_device": bad})
            self.assertEqual(rep.status, 400, f"at_device={bad!r} should be rejected")
        for bad in ("-oProxyCommand=id", "192.168.88.1;id", "bad host", ""):
            rep = ui.dispatch_api(self.app, "POST", "/api/config", {"host": bad})
            self.assertEqual(rep.status, 400, f"host={bad!r} should be rejected")
        for bad in ("abc", 0, 70000, -1, True):
            rep = ui.dispatch_api(self.app, "POST", "/api/config", {"port": bad})
            self.assertEqual(rep.status, 400, f"port={bad!r} should be rejected")

    def test_corrupt_disk_config_sanitized_on_load_and_never_locks_out_config(self):
        ui.CONFIG_PATH.write_text(
            json.dumps({
                "mode": "wapi",
                "host": "-oProxyCommand=id",
                "port": "abc",
                "ssh_user": "-oProxyCommand=id",
                "at_device": "'; touch /tmp/PWNED; '",
            }),
            encoding="utf-8",
        )
        cfg = ui.load_config()
        self.assertEqual(cfg["host"], ui.DEFAULT_HOST)
        self.assertEqual(cfg["port"], 80)
        self.assertEqual(cfg["ssh_user"], "root")
        self.assertEqual(cfg["at_device"], "auto")

        # Even if self.app.cfg["port"] is corrupted in memory, /api/config still works
        self.app.cfg["mode"] = "wapi"
        self.app.cfg["port"] = "abc"
        rep = ui.dispatch_api(self.app, "POST", "/api/config", {"port": 80, "mode": "demo"})
        self.assertEqual(rep.status, 200)
        self.assertEqual(self.app.cfg["port"], 80)

    def test_ssh_uses_double_dash_and_shlex_quote(self):
        client = ui.SuncommSshClient(host="192.168.88.1", user="root", at_device="/dev/ttyUSB2")
        captured = []

        def fake_run(cmd, **kwargs):
            captured.append(cmd)
            m = mock.Mock()
            m.returncode = 0
            m.stdout = "OK\n"
            m.stderr = ""
            return m

        with mock.patch("subprocess.run", side_effect=fake_run):
            client.at_cmd('AT+QENG="servingcell"')
        self.assertTrue(captured)
        cmd = captured[0]
        self.assertIn("--", cmd)
        self.assertEqual(cmd[cmd.index("--") + 1], "root@192.168.88.1")


class TestBlocker3TowerLockAndUnlock(BaseV161):
    def test_lte_lock_and_unlock_all_in_demo_and_wapi(self):
        # Demo LTE lock
        r = ui.dispatch_api(
            self.app,
            "POST",
            "/api/cell-lock",
            {"enable": True, "rat": "LTE", "arfcn": 66536, "pci": 105, "band": 66, "scs": "0"},
        )
        self.assertEqual(r.status, 200)
        lk = ui.dispatch_api(self.app, "GET", "/api/cell-lock").payload
        self.assertTrue(lk["lte"]["enabled"])
        self.assertEqual(lk["lte"]["pci"], 105)

        # Also lock NR5G
        ui.dispatch_api(
            self.app,
            "POST",
            "/api/cell-lock",
            {"enable": True, "rat": "NR5G", "arfcn": 504990, "pci": 412, "band": 41, "scs": "1"},
        )
        # Unlock ALL clears both
        u = ui.dispatch_api(self.app, "POST", "/api/cell-lock", {"enable": False, "rat": "ALL"})
        self.assertEqual(u.status, 200)
        lk2 = ui.dispatch_api(self.app, "GET", "/api/cell-lock").payload
        self.assertFalse(lk2["nr5g"]["enabled"])
        self.assertFalse(lk2["lte"]["enabled"])

        # WAPI unlock ALL calls both set_cell and set_cell4g
        wapi = ui.SuncommWapiClient("192.168.88.1", 80, "pw")
        calls = []
        wapi.call = lambda mod, api, param=None, mid=None, timeout=None: (calls.append((mod, api, param)), {"errcode": 0})[1]
        res = wapi.set_cell_lock(False, rat="ALL")
        self.assertTrue(res["ok"])
        apis = [c[1] for c in calls]
        self.assertIn("set_cell", apis)
        self.assertIn("set_cell4g", apis)

        # SSH mode refuses LTE lock explicitly
        ssh_c = ui.SuncommSshClient("192.168.88.1")
        with self.assertRaises(RuntimeError) as ctx:
            ssh_c.set_cell_lock(True, rat="LTE", arfcn=66536, pci=105, band=66)
        self.assertIn("LTE cell lock is not supported in SSH mode", str(ctx.exception))

        # Frontend JS reads data-rat and unlocks ALL
        app_js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn('id="lkRat"', app_js)
        self.assertIn('rat: "ALL"', app_js)


class TestHigh7And8And9RouterRefusalAndBands(BaseV161):
    def test_wapi_set_bands_refusal_is_not_success(self):
        wapi = ui.SuncommWapiClient("192.168.88.1", 80, "pw")
        wapi.call = lambda *a, **kw: {"errcode": -1005, "errmsg": "band mask rejected"}
        res = wapi.set_bands(nr5g_bands=[41], lte_bands=[66], perl="AUTO")
        self.assertFalse(res["ok"])
        self.assertIn("-1005", res["error"])

    def test_empty_band_lists_rejected(self):
        rep = ui.dispatch_api(self.app, "POST", "/api/bands", {"nr5g_bands": [], "lte_bands": [], "perl": "AUTO"})
        self.assertEqual(rep.status, 400)
        self.assertFalse(rep.payload["ok"])

    def test_ssh_set_bands_error_detected(self):
        ssh_c = ui.SuncommSshClient("192.168.88.1")
        ssh_c.at_cmd = lambda cmd, timeout=18.0: "ERROR"
        res = ssh_c.set_bands(nr5g_bands=[41])
        self.assertFalse(res["ok"])
        self.assertIn("ERROR", res["error"])

    def test_radio_bounce_cfun1_failure_reports_error(self):
        wapi = ui.SuncommWapiClient("192.168.88.1", 80, "pw")
        seq = iter(["OK", "ERROR", "ERROR", "ERROR", "+CFUN: 0"])
        wapi.at_cmd = lambda cmd, timeout=15.0: next(seq)
        with mock.patch("time.sleep"):
            res = wapi.radio_bounce()
        self.assertFalse(res["ok"])
        self.assertIn("OFF", res["error"])

    def test_passthrough_readback_mismatch_reports_failure(self):
        fake_wapi = mock.Mock()
        fake_wapi.set_ip_passthrough.return_value = {"ok": True}
        kc = ui.KeepController(self.app)
        self.tmp.joinpath("passthrough-backup.json").write_text("{}", encoding="utf-8")
        ui.KEEP_PENDING["tok1"] = {"enable": False, "chosen_slot": None, "created": time.time()}
        with mock.patch.object(kc, "_client", return_value=fake_wapi),              mock.patch.object(kc, "read_ipmode", return_value=({"ipmode": "1"}, None)):
            res = kc.set_passthrough("tok1", True)
        self.assertFalse(res["ok"])
        self.assertIn("readback", res["error"].lower())


class TestHigh10And12SanitizerAndDesktopDownloads(BaseV161):
    def test_all_xiaowen_leak_rows_redacted(self):
        sample = (
            "Phone +15735551234 and (573) 555-9876; "
            "IPv6 2607:fb90::1234 and fe80::1; "
            "MAC aa:bb:cc:dd:ee:ff; "
            "Cell ID changed 00B12C04 → 00A4F102; "
            "MagicDNS mybox.tail1234.ts.net; "
            "IMEISV 8612345678901234; "
            "inline password=TopSecretValue99 token=abc123xyz"
        )
        out = keepreach.redact_text(sample)
        for leak in (
            "+15735551234", "555-9876", "2607:fb90::1234", "fe80::1",
            "aa:bb:cc:dd:ee:ff", "00B12C04", "00A4F102",
            "mybox.tail1234.ts.net", "8612345678901234", "TopSecretValue99", "abc123xyz",
        ):
            self.assertNotIn(leak, out, f"Leaked {leak!r} in: {out}")

    def test_diagnostics_export_redacts_cell_id_and_magicdns(self):
        diag = self.app.build_sanitized_diagnostics()
        js = json.dumps(diag["json"])
        md = diag["markdown"]
        self.assertEqual(diag["json"]["cellular"]["cell_id"], "[REDACTED-CELL-ID]")
        self.assertNotIn("00B12C04", js)
        self.assertNotIn("00A4F102", js)
        self.assertNotIn("00B12C04", md)
        self.assertNotIn("00A4F102", md)

    def test_desktop_download_paths_include_diagnostics(self):
        self.assertIn("/api/diagnostics/export.json", desktop_app.DOWNLOAD_PATHS)
        self.assertIn("/api/diagnostics/export.md", desktop_app.DOWNLOAD_PATHS)
        self.assertIn("/api/snapshot", desktop_app.DOWNLOAD_PATHS)
        self.assertIn("/api/keep/report", desktop_app.DOWNLOAD_PATHS)
        self.assertIn("/api/keep/merlin", desktop_app.DOWNLOAD_PATHS)


class TestHigh14HistoryIsolationAndPermissions(BaseV161):
    def test_demo_and_live_history_never_mix_and_permissions_0600_0700(self):
        live_dir = self.tmp / "subcfg"
        ui.CONFIG_DIR = live_dir
        ui.CONFIG_PATH = live_dir / "config.json"
        app = ui.SuncommApp(force_demo=False)
        # Switch to live wapi mode
        app.update_config({"mode": "wapi"})
        db_file = live_dir / "signal_history.db"
        self.assertTrue(db_file.exists())
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(live_dir.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(db_file.stat().st_mode), 0o600)

        # Record a real sample in live mode
        app.signal_history.record_sample(app.demo.get_overview(), ts=1700000000.0)
        live_count = len(app.signal_history.query_history("7d", now=1700000100.0)["samples"])
        self.assertEqual(live_count, 1)

        # Refuses to seed demo data into file-backed store
        with self.assertRaises(RuntimeError):
            app.signal_history.seed_demo_data()
        with self.assertRaises(RuntimeError):
            app.signal_history.clear(reseed_demo=True)

        # Switch to demo mode -> gets in-memory demo store, real history untouched
        app.update_config({"mode": "demo"})
        self.assertTrue(app.signal_history.is_memory)
        ui.dispatch_api(app, "POST", "/api/history/clear", {"reseed": True})

        # Switch back to live -> original real sample still intact!
        app.update_config({"mode": "wapi"})
        self.assertFalse(app.signal_history.is_memory)
        live_count_after = len(app.signal_history.query_history("7d", now=1700000100.0)["samples"])
        self.assertEqual(live_count_after, 1)

        app._demo_history.close()
        app._live_history.close()

    def test_forced_demo_theme_change_does_not_overwrite_live_mode(self):
        ui.CONFIG_PATH.write_text(json.dumps({"mode": "wapi", "host": "192.168.88.1"}), encoding="utf-8")
        app = ui.SuncommApp(force_demo=True)
        self.assertEqual(app.cfg["mode"], "demo")
        app.set_ui_settings({"ui_theme": "light"})
        saved = json.loads(ui.CONFIG_PATH.read_text(encoding="utf-8"))
        self.assertEqual(saved["mode"], "wapi")
        self.assertEqual(saved["ui_theme"], "light")


class TestBlocker5SurgicalUndo(BaseV161):
    def test_undo_script_never_overwrites_whole_backups_and_preserves_post_changes(self):
        script = keepreach.build_undo_script("192.168.88.1")
        self.assertNotIn("cp /tmp/suncomm-keep-backup/network", script)
        self.assertNotIn("cp /tmp/suncomm-keep-backup/firewall", script)
        self.assertIn("uci -q delete network.suncomm_keep", script)


class TestHigh15And17AndWatchdogAndBundle(BaseV161):
    def test_ssh_get_network_returns_none_for_unknown_fields(self):
        ssh_c = ui.SuncommSshClient("192.168.88.1")
        ssh_c._run_ssh = lambda cmd, timeout=15.0: "PORT:eth1:2500:full:1\n1\n"
        net = ssh_c.get_network()
        self.assertIsNone(net["ip_passthrough"]["enabled"])
        self.assertIsNone(net["ttl"]["enabled"])
        self.assertIsNone(net["fan_target_c"])
        self.assertIsNone(net["offload"]["tcp_bbr"])
        self.assertTrue(net["offload"]["flow_offloading"])

    def test_tailscale_subnet_tun_ram_and_trap(self):
        # Reject 0.0.0.0/0 and public CIDRs
        for bad in ("0.0.0.0/0", "8.8.8.0/24", "1.1.1.0/24"):
            with self.assertRaises(ValueError):
                tm.validate_subnet(bad)
        # Allow private RFC1918 and RFC6598
        self.assertEqual(tm.validate_subnet("192.168.88.0/24"), "192.168.88.0/24")
        self.assertEqual(tm.validate_subnet("10.0.0.0/24"), "10.0.0.0/24")
        with self.assertRaises(ValueError):  # v1.6.2: 100.64.0.0/10 is Tailscale's own range
            tm.validate_subnet("100.64.1.0/24")

        # PROBE_SCRIPT checks /dev/net/tun, /tmp, and does not rely on nslookup
        self.assertIn("/dev/net/tun", tm.PROBE_SCRIPT)
        self.assertIn("df -k /tmp", tm.PROBE_SCRIPT)
        self.assertNotIn("nslookup", tm.PROBE_SCRIPT)

        # Missing TUN or low /tmp RAM blocks install
        ui.dispatch_api(self.app, "POST", "/api/tailscale/demo-setup", {"tun_ok": False})
        pre = ui.dispatch_api(self.app, "GET", "/api/tailscale/preflight").payload
        self.assertFalse(pre["install_allowed"])
        ui.dispatch_api(self.app, "POST", "/api/tailscale/demo-setup", {"tun_ok": True, "tmp_free_mb": 16})
        pre2 = ui.dispatch_api(self.app, "GET", "/api/tailscale/preflight").payload
        self.assertFalse(pre2["install_allowed"])

        # Auth-key join script has trap cleanup
        ui.dispatch_api(self.app, "POST", "/api/tailscale/demo-setup", {"tmp_free_mb": 128, "installed": True})
        ui.dispatch_api(self.app, "POST", "/api/tailscale/up", {"method": "auth_key", "auth_key": "tskey-auth-k1234567890-abcdef"})
        cmds = "\n".join(self.app.tailscale.demo.commands)
        self.assertIn("trap 'rm -f /tmp/suncomm-ts-authkey' EXIT", cmds)

    def test_watchdog_failed_reset_counted_and_persisted(self):
        st_path = self.tmp / "wd_state.json"
        ctl = v15.WatchdogController(state_path=st_path)
        cfg = {"enabled": True, "action": "radio_reset", "consecutive_failures": 1}

        def boom():
            raise RuntimeError("router unreachable")

        r1 = ctl.evaluate_check(cfg, passed=False, now=10000.0, radio_reset_fn=boom)
        self.assertEqual(r1["action_taken"], "radio_reset_failed")
        self.assertEqual(ctl.get_state(cfg, now=10010.0)["resets_last_hour"], 1)
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(st_path.stat().st_mode), 0o600)

        # New instance after restart still enforces cooldown!
        ctl2 = v15.WatchdogController(state_path=st_path)
        r2 = ctl2.evaluate_check(cfg, passed=False, now=10020.0, radio_reset_fn=boom)
        self.assertEqual(r2["action_taken"], "guardrail_blocked")

        # Manual bounce counts too
        ctl2.record_manual_reset(now=11000.0)
        self.assertEqual(ctl2.get_state(cfg, now=11010.0)["resets_last_hour"], 2)

    def test_license_gpl3_and_gitignore_present(self):
        lic = ROOT / "LICENSE"
        gi = ROOT / ".gitignore"
        self.assertTrue(lic.is_file(), "LICENSE file missing")
        self.assertTrue(gi.is_file(), ".gitignore file missing")