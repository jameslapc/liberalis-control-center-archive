# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 jameslapc
"""v1.6.2 regression suite: Xiaowen's v1.6.1 re-review items."""
from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import keepreach
import suncomm_ui as ui
import tailscale_manager as tm
import v15_features as v15


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="scc-v162-"))
        self._orig = (ui.CONFIG_DIR, ui.CONFIG_PATH, getattr(ui, "KEEP_BACKUP_PATH", None))
        ui.CONFIG_DIR = self.tmp
        ui.CONFIG_PATH = self.tmp / "config.json"
        if self._orig[2] is not None:
            ui.KEEP_BACKUP_PATH = self.tmp / "passthrough-backup.json"
        self.app = ui.SuncommApp(force_demo=True)

    def tearDown(self) -> None:
        for h in (self.app._demo_history, self.app._live_history):
            try:
                if h:
                    h.close()
            except Exception:
                pass
        ui.CONFIG_DIR, ui.CONFIG_PATH = self._orig[0], self._orig[1]
        if self._orig[2] is not None:
            ui.KEEP_BACKUP_PATH = self._orig[2]


# ---------------------------------------------------------------- Must-fix 1
class TestMustFix1DoubleDollar(unittest.TestCase):
    def test_five_calls_use_double_dollar(self):
        js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        for needle in ('$$("#nrGrid .band-btn.on").map', '$$("#lteGrid .band-btn.on").map',
                       '$$(".lock-row").forEach', '$$(".apn-use").forEach', '$$(".apn-del").forEach'):
            self.assertIn(needle, js)
        bad = re.findall(r"(?<!\$)\$\([^()\n]*\)\s*\.(?:forEach|map|filter|some|every|find|reduce|flatMap)\b", js)
        self.assertEqual(bad, [], bad)
        for bad_sel in ('$("#nrGrid .band-btn.on").map', '$("#lteGrid .band-btn.on").map',
                        '$(".lock-row").forEach', '$(".apn-use").forEach', '$(".apn-del").forEach'):
            self.assertNotIn(bad_sel, js.replace("$" + bad_sel, ""))


# ---------------------------------------------------------------- Must-fix 2
class TestMustFix2SshPassthroughUnknown(Base):
    def test_ssh_unknown_passthrough_is_not_off(self):
        ssh = mock.Mock(spec=ui.SuncommSshClient)
        ssh.get_network.return_value = {"ports": [], "ip_passthrough": {"enabled": None}}
        kc = ui.KeepController(self.app)
        with mock.patch.object(kc, "_client", return_value=ssh):
            raw, err = kc.read_ipmode()
        self.assertIsNone(raw)
        self.assertIn("not available", err)

    def test_ssh_known_passthrough_still_reported(self):
        ssh = mock.Mock(spec=ui.SuncommSshClient)
        kc = ui.KeepController(self.app)
        for enabled, want in ((True, "1"), (False, "0")):
            ssh.get_network.return_value = {"ip_passthrough": {"enabled": enabled}}
            with mock.patch.object(kc, "_client", return_value=ssh):
                raw, err = kc.read_ipmode()
            self.assertEqual(raw, {"ipmode": want})
            self.assertIsNone(err)


# ---------------------------------------------------------------- Must-fix 3
class TestMustFix3SimInDiagnostics(Base):
    def test_export_includes_sim_lock_mode(self):
        diag = self.app.build_sanitized_diagnostics()
        blob = json.dumps(diag)
        sim = ui.SimController(self.app).status()
        self.assertIn("sim", blob.lower())
        mode = str(sim.get("mode") or "")
        self.assertTrue(mode and mode != "unknown", sim)
        self.assertEqual(diag["json"]["device"]["sim_lock_mode"], mode)
        self.assertNotEqual(diag["json"]["device"]["sim_lock_mode"], "unknown")


# ---------------------------------------------------------------- Must-fix 4
class FakeWapiRouter:
    """Accepts band writes but stays on its own bands."""
    def __init__(self, stay_nr, stay_lte, perl="AUTO", readback_fails=False):
        self.stay_nr, self.stay_lte, self.perl = stay_nr, stay_lte, perl
        self.readback_fails = readback_fails
        self.calls = []

    def call(self, module, method, param=None, mid=0, timeout=None):
        self.calls.append((module, method, param))
        return {"errcode": 0, "result": {}}

    def get_bands(self):
        if self.readback_fails:
            raise TimeoutError("readback timed out")
        return {"nr5g_bands": list(self.stay_nr), "lte_bands": list(self.stay_lte), "perl": self.perl}


def wapi_with(fake):
    c = ui.SuncommWapiClient("192.168.88.1", 80, "pw")
    c.call = fake.call
    c.get_bands = fake.get_bands
    return c


class TestMustFix4BandReadback(unittest.TestCase):
    def test_wapi_readback_disagrees_reports_error(self):
        c = wapi_with(FakeWapiRouter(stay_nr=[71], stay_lte=[2, 66]))
        res = c.set_bands(nr5g_bands=[41], lte_bands=[2, 66], perl="AUTO")
        self.assertFalse(res["ok"])
        self.assertIn("n71", res["error"])
        self.assertIn("n41", res["error"])

    def test_wapi_mode_disagrees_reports_error(self):
        c = wapi_with(FakeWapiRouter(stay_nr=[41], stay_lte=[2], perl="AUTO"))
        res = c.set_bands(nr5g_bands=[41], lte_bands=[2], perl="LTE")
        self.assertFalse(res["ok"])
        self.assertIn("AUTO", res["error"])

    def test_wapi_readback_matches_ok(self):
        c = wapi_with(FakeWapiRouter(stay_nr=[77, 41], stay_lte=[66, 2], perl="NR5G-SA"))
        res = c.set_bands(nr5g_bands=[41, 77], lte_bands=[2, 66], perl="NR5G-SA")
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["confirmed"])

    def test_wapi_readback_failure_is_not_confirmed(self):
        c = wapi_with(FakeWapiRouter(stay_nr=[41], stay_lte=[2], readback_fails=True))
        res = c.set_bands(nr5g_bands=[41])
        self.assertFalse(res["ok"])
        self.assertFalse(res["confirmed"])
        self.assertIn("not confirmed", res["error"])

    def _ssh(self, nr_read, lte_read="2:66", mode_read="AUTO", fail_read=False):
        c = ui.SuncommSshClient("192.168.88.1")
        state = {"wrote": False}

        def at_cmd(cmd, timeout=18.0):
            if "," in cmd and "QNWPREFCFG" in cmd:
                state["wrote"] = True
                return "OK"
            if fail_read and state["wrote"]:
                raise TimeoutError("ssh readback timed out")
            if "nr5g_band" in cmd:
                return '+QNWPREFCFG: "nr5g_band",%s\r\nOK' % nr_read
            if "lte_band" in cmd:
                return '+QNWPREFCFG: "lte_band",%s\r\nOK' % lte_read
            if "mode_pref" in cmd:
                return '+QNWPREFCFG: "mode_pref",%s\r\nOK' % mode_read
            return "OK"
        c.at_cmd = at_cmd
        return c

    def test_ssh_readback_disagrees_reports_error(self):
        res = self._ssh(nr_read="71").set_bands(nr5g_bands=[41])
        self.assertFalse(res["ok"])
        self.assertIn("n71", res["error"])

    def test_ssh_readback_matches_ok(self):
        res = self._ssh(nr_read="41:77", mode_read="NR5G").set_bands(nr5g_bands=[77, 41], perl="NR5G-SA")
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["confirmed"])

    def test_ssh_readback_failure_is_not_confirmed(self):
        res = self._ssh(nr_read="41", fail_read=True).set_bands(nr5g_bands=[41])
        self.assertFalse(res["ok"])
        self.assertFalse(res["confirmed"])
        self.assertIn("not confirmed", res["error"])


# ---------------------------------------------------------------- Must-fix 5
class TestMustFix5RadioBounceRecovery(unittest.TestCase):
    def _run(self, client, timeout_exc):
        seen = []

        def at_cmd(cmd, timeout=15.0):
            seen.append(cmd)
            if cmd == "AT+CFUN=0":
                raise timeout_exc
            if cmd == "AT+CFUN=1":
                return "OK"
            if cmd == "AT+CFUN?":
                return "+CFUN: 1\r\nOK"
            return "OK"
        client.at_cmd = at_cmd
        with mock.patch("time.sleep"):
            res = client.radio_bounce()
        return res, seen

    def test_wapi_cfun0_timeout_still_runs_cfun1(self):
        res, seen = self._run(ui.SuncommWapiClient("192.168.88.1", 80, "pw"), TimeoutError("timed out"))
        self.assertIn("AT+CFUN=1", seen)
        self.assertIn("AT+CFUN?", seen)
        self.assertTrue(res["ok"], res)
        self.assertIn("AT+CFUN=0", res.get("note", ""))

    def test_ssh_cfun0_timeout_still_runs_cfun1(self):
        res, seen = self._run(ui.SuncommSshClient("192.168.88.1"), TimeoutError("timed out"))
        self.assertIn("AT+CFUN=1", seen)
        self.assertIn("AT+CFUN?", seen)
        self.assertTrue(res["ok"], res)
        self.assertIn("AT+CFUN=0", res.get("note", ""))

    def test_cfun0_timeout_and_recovery_failure_reports_both(self):
        c = ui.SuncommWapiClient("192.168.88.1", 80, "pw")
        seen = []

        def at_cmd(cmd, timeout=15.0):
            seen.append(cmd)
            if cmd == "AT+CFUN=0":
                raise TimeoutError("timed out")
            if cmd == "AT+CFUN=1":
                return "ERROR"
            return "+CFUN: 0"
        c.at_cmd = at_cmd
        with mock.patch("time.sleep"):
            res = c.radio_bounce()
        self.assertEqual(seen.count("AT+CFUN=1"), 3)
        self.assertFalse(res["ok"])
        self.assertIn("timed out", res["error"])


# ---------------------------------------------------------------- Should-fix
class TestShouldFix1ServerRefusal(Base):
    def test_watchdog_enable_refused(self):
        for path in ("/api/watchdog", "/api/watchdog/config"):
            rep = ui.dispatch_api(self.app, "POST", path, {"enabled": True})
            self.assertEqual(rep.status, 400, path)
            self.assertIn("disabled in this release", rep.payload["error"])
        self.assertFalse(self.app.cfg.get("watchdog", {}).get("enabled"))
        rep = ui.dispatch_api(self.app, "POST", "/api/config", {"watchdog": {"enabled": True}})
        self.assertEqual(rep.status, 400)
        rep = ui.dispatch_api(self.app, "POST", "/api/watchdog", {"enabled": False, "check_interval_sec": 120})
        self.assertEqual(rep.status, 200)
        self.assertEqual(self.app.cfg["watchdog"]["check_interval_sec"], 120)

    def test_caseb_preview_apply_refused_undo_kept(self):
        for path in ("/api/keep/caseb/preview", "/api/keep/caseb/apply"):
            rep = ui.dispatch_api(self.app, "POST", path, {"confirm": True, "token": "x"})
            self.assertEqual(rep.status, 400, path)
            self.assertIn("disabled in this release", rep.payload["error"])
        rep = ui.dispatch_api(self.app, "POST", "/api/keep/caseb/undo", {})
        self.assertNotIn("disabled in this release", json.dumps(rep.payload))
        self.assertIn("confirmation", json.dumps(rep.payload).lower())


class TestShouldFix2WatchdogStateSwitch(Base):
    def test_demo_to_live_switches_and_reloads_state(self):
        self.assertIsNone(self.app.watchdog_ctl.state_path)
        ts = 4102444800.0  # far future, never pruned by the 1h window? pruned relative to now
        import time as _t
        saved = [_t.time() - 60, _t.time() - 30]
        (self.tmp / "watchdog_state.json").write_text(json.dumps({"reset_timestamps": saved}))
        self.app.cfg["mode"] = "live"
        self.app._sync_history_store()
        self.assertEqual(self.app.watchdog_ctl.state_path, self.tmp / "watchdog_state.json")
        self.assertEqual(len(self.app.watchdog_ctl.reset_timestamps), 2)
        self.app.cfg["mode"] = "demo"
        self.app._sync_history_store()
        self.assertIsNone(self.app.watchdog_ctl.state_path)


class TestShouldFix3Sanitizer(unittest.TestCase):
    def test_spaced_intl_phones_and_dashed_macs(self):
        for raw in ("+44 20 7946 0958", "+1 573 555 1234"):
            out = keepreach.redact_text("phone " + raw + " end")
            self.assertNotIn(raw, out)
            self.assertIn("[redacted-phone]", out)
        for raw in ("aa-bb-cc-dd-ee-ff", "AA-BB-CC-DD-EE-FF"):
            out = keepreach.redact_text("mac " + raw)
            self.assertNotIn(raw, out)
            self.assertIn("[redacted-mac]", out)
        self.assertEqual(keepreach.redact_text("date 2026-12-28"), "date 2026-12-28")


class TestShouldFix4And5Headers(unittest.TestCase):
    def test_desktop_shebang_first_and_version(self):
        lines = (ROOT / "desktop_app.py").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], "#!/usr/bin/env python3")
        self.assertIn("Suncomm Control Center desktop window", "\n".join(lines[:8]))
        self.assertNotIn("desktop window (v1.4)", "\n".join(lines[:8]))
        self.assertNotIn("v1.6.2", "\n".join(lines[:8]))

    def test_spdx_headers_present(self):
        files = ["wgconf.py", "static/app.js", "static/layouts.js", "static/theme-colors.js", "run.sh", "install-desktop.sh",
                 "uninstall-desktop.sh", "SuncommControlCenter", "desktop_app.py", "suncomm_ui.py",
                 "keepreach.py", "v15_features.py", "tailscale_manager.py"]
        for rel in files:
            head = "\n".join((ROOT / rel).read_text(encoding="utf-8").splitlines()[:6])
            self.assertIn("SPDX-License-Identifier: GPL-3.0-or-later", head, rel)
            self.assertIn("Copyright (C) 2026 jameslapc", head, rel)
        for rel in ["run.sh", "install-desktop.sh", "uninstall-desktop.sh", "SuncommControlCenter",
                    "desktop_app.py", "suncomm_ui.py"]:
            self.assertTrue((ROOT / rel).read_text(encoding="utf-8").startswith("#!"), rel)
        script = keepreach.generate_merlin_script(keepreach.validate_keep_settings())
        self.assertTrue(script.startswith("#!/bin/sh\n"))
        self.assertIn("SPDX-License-Identifier: GPL-3.0-or-later", script.split("\n\n")[0] + script[:300])
        self.assertIn("Copyright (C) 2026 jameslapc", script[:300])


class TestShouldFix6And7Tailscale(unittest.TestCase):
    def test_cgnat_subnet_rejected_rfc1918_allowed(self):
        for bad in ("100.64.0.0/10", "100.64.1.0/24", "100.100.0.0/16"):
            with self.assertRaises(ValueError):
                tm.validate_subnet(bad)
        for good in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "192.168.88.0/24"):
            self.assertEqual(tm.validate_subnet(good), good)

    def test_authkey_trap_covers_signals(self):
        src = (ROOT / "tailscale_manager.py").read_text(encoding="utf-8")
        self.assertIn("trap 'rm -f /tmp/suncomm-ts-authkey' EXIT HUP INT TERM", src)


class TestReadmeAndVersion(unittest.TestCase):
    def test_version(self):
        self.assertEqual(ui.APP_VERSION, "1.6.4")

    def test_readme(self):
        md = (ROOT / "README.md").read_text(encoding="utf-8")
        heads = [ln for ln in md.splitlines() if ln.startswith("## ")]
        self.assertIn("## New in v1.6", heads)
        self.assertIn("## New in v1.6.1", heads)
        self.assertIn("## New in v1.6.2", heads)
        self.assertEqual(sum(1 for h in heads if "v1.6.1" in h), 1)
        self.assertIn("- **LuCI:**", md)
        self.assertIn("LuCI arrived in v1.5", md)
        self.assertIn("*(preview only, not active)*", md)
        self.assertIn("Created and directed by jameslapc.\nCode written with Grok (xAI). Code review and security testing with Claude (Anthropic).", md)
        self.assertIn("not affiliated with or endorsed by Suncomm, Quectel, xAI or Anthropic.", md)
        self.assertIn("QModem", md)
        self.assertIn("Chester Tech Repairs", md)
        self.assertIn("Exo 2", md)
        self.assertNotIn("Built with Grok.", md)


if __name__ == "__main__":
    unittest.main()
