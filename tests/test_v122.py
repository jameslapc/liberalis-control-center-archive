"""v1.2.2 tests: SIM lock before passthrough, SIM control, runtime-only Case B, Merlin script. Demo/mock only."""
from __future__ import annotations

import os
import stat
import subprocess
import sys
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import keepreach  # noqa: E402
import suncomm_ui as ui  # noqa: E402
from test_keep_v120 import KeepBase, OPENWRT_SECTIONS_B  # noqa: E402


class SimBase(KeepBase):
    def sim(self, cfg="0", active="2", **flags):
        d = self.app.demo
        d.simslot_get()
        d._sim = {"simsw_rsrp_enable": "0", "simsw_time": "60", "simslot": cfg, "simsw_rsrp_check_count": "3",
                  "simsw_rsrp": "-95", "pre_simslot": "2"}
        d._sim_active = active
        d.sim_read_fail = d.sim_set_fail = d.sim_ignore_set = d.sim_active_unknown = False
        for k, v in flags.items():
            setattr(d, k, v)
        d.sim_writes = []
        d.write_log = []
        return d

    def turn_on(self, chosen=None):
        kc = ui.KeepController(self.app)
        pf = kc.preflight(True, chosen)
        return kc.set_passthrough(pf["token"], True)

    def turn_off(self):
        kc = ui.KeepController(self.app)
        pf = kc.preflight(False)
        return kc.set_passthrough(pf["token"], True)

    def log_names(self, d):
        return [x[0] for x in d.write_log]


class TestSimLockBeforePassthrough(SimBase):
    def test_lock_happens_before_ipmode(self):
        d = self.sim("0", "2")
        res = self.turn_on()
        self.assertTrue(res["ok"])
        self.assertEqual(self.log_names(d), ["set_simslot", "set_ipmode"])
        self.assertEqual(d.sim_writes[0], {"simslot": "2", "pre_simslot": "2"})
        self.assertEqual(res["sim_lock"], "locked")
        self.assertTrue(d._ippass)

    def test_active_slot_1_is_used_when_reported(self):
        d = self.sim("0", "1")
        self.assertTrue(self.turn_on()["ok"])
        self.assertEqual(d._sim["simslot"], "1")

    def test_old_values_saved_0600(self):
        self.sim("0", "2")
        self.turn_on()
        p = ui._sim_saved_path()
        self.assertTrue(p.exists())
        self.assertEqual(p.parent, ui.CONFIG_DIR)
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
        import json
        saved = json.loads(p.read_text())["values"]
        self.assertEqual(saved["simslot"], "0")
        for k in ("simsw_time", "simsw_rsrp_enable", "simsw_rsrp", "simsw_rsrp_check_count", "pre_simslot"):
            self.assertIn(k, saved)

    def test_abort_when_lock_fails(self):
        d = self.sim("0", "2", sim_set_fail=True)
        res = self.turn_on()
        self.assertFalse(res["ok"])
        self.assertNotIn("set_ipmode", self.log_names(d))
        self.assertFalse(d._ippass)

    def test_abort_when_readback_fails(self):
        d = self.sim("0", "2", sim_ignore_set=True)
        res = self.turn_on()
        self.assertFalse(res["ok"])
        self.assertEqual(res["sim_lock"], "failed")
        self.assertNotIn("set_ipmode", self.log_names(d))
        self.assertFalse(d._ippass)

    def test_abort_when_sim_read_fails(self):
        d = self.sim("0", "2", sim_read_fail=True)
        self.assertFalse(self.turn_on()["ok"])
        self.assertEqual(d.write_log, [])

    def test_unknown_slot_stops_and_asks(self):
        d = self.sim("0", "2", sim_active_unknown=True)
        res = self.turn_on()
        self.assertFalse(res["ok"])
        self.assertTrue(res["needs_slot_choice"])
        self.assertEqual(d.write_log, [])
        self.assertFalse(d._ippass)

    def test_unknown_slot_never_defaults_to_1(self):
        d = self.sim("0", None)
        res = self.turn_on()
        self.assertFalse(res["ok"])
        self.assertEqual(d.sim_writes, [])
        # user chooses
        res = self.turn_on(chosen="2")
        self.assertTrue(res["ok"])
        self.assertEqual(d._sim["simslot"], "2")
        self.assertEqual(self.log_names(d), ["set_simslot", "set_ipmode"])

    def test_bad_choice_rejected(self):
        d = self.sim("0", None)
        self.assertFalse(self.turn_on(chosen="0")["ok"])
        self.assertEqual(d.write_log, [])

    def test_already_fixed_left_alone(self):
        d = self.sim("3", "3")
        res = self.turn_on()
        self.assertTrue(res["ok"])
        self.assertEqual(res["sim_lock"], "already_fixed")
        self.assertEqual(self.log_names(d), ["set_ipmode"])
        self.assertEqual(d._sim["simslot"], "3")

    def test_pre_simslot_not_used_as_active(self):
        # pre_simslot is "2" but the slot in use is not reported: must not lock to pre_simslot.
        d = self.sim("0", "2", sim_active_unknown=True)
        self.assertFalse(self.turn_on()["ok"])
        self.assertEqual(d.sim_writes, [])

    def test_restore_after_off_uses_saved_values(self):
        d = self.sim("0", "2")
        self.turn_on()
        self.assertEqual(d._sim["simslot"], "2")
        off = self.turn_off()
        self.assertTrue(off["ok"])
        self.assertTrue(off["restore_available"])
        self.assertIn("2.5G", off["off_warning"])
        self.assertIn("1G", off["off_warning"])
        sc = ui.SimController(self.app)
        self.assertFalse(sc.restore_saved(False)["ok"])
        self.assertTrue(sc.restore_saved(True)["ok"])
        self.assertEqual(d._sim["simslot"], "0")
        last = d.sim_writes[-1]
        self.assertEqual(last["pre_simslot"], "2")
        self.assertEqual(int(last["simsw_time"]), 60)
        self.assertEqual(int(last["simsw_rsrp"]), -95)
        self.assertEqual(int(last["simsw_rsrp_check_count"]), 3)

    def test_restore_reads_flat_saved_file(self):
        # The file saved live on Dec 23 is the flat get_simslot result.
        import json
        d = self.sim("2", "2")
        ui._sim_saved_path().write_text(json.dumps({"simsw_rsrp_enable": "0", "simsw_time": "60", "simslot": "0",
                                                    "simsw_rsrp_check_count": "3", "simsw_rsrp": "-95", "pre_simslot": "2"}))
        self.assertTrue(ui.SimController(self.app).status()["saved_automatic"])
        self.assertTrue(ui.SimController(self.app).restore_saved(True)["ok"])
        self.assertEqual(d._sim["simslot"], "0")
        self.assertEqual(d.sim_writes[-1]["pre_simslot"], "2")

    def test_restore_not_offered_when_was_fixed(self):
        if ui._sim_saved_path().exists():
            ui._sim_saved_path().unlink()
        self.sim("2", "2")
        self.turn_on()
        self.assertFalse(self.turn_off()["restore_available"])


class TestSimControl(SimBase):
    def test_status_fixed_2_no_warning(self):
        self.scenario("case_a")
        self.sim("2", "2")
        st = ui.SimController(self.app).status()
        self.assertEqual(st["label"], "fixed slot 2")
        self.assertFalse(st["warn_auto_in_passthrough"])

    def test_warning_when_auto_and_passthrough(self):
        self.scenario("case_a")
        self.sim("0", "2")
        self.assertTrue(ui.SimController(self.app).status()["warn_auto_in_passthrough"])

    def test_no_warning_when_auto_and_passthrough_off(self):
        self.scenario("cant_tell")
        self.sim("0", "2")
        self.assertFalse(ui.SimController(self.app).status()["warn_auto_in_passthrough"])

    def test_change_requires_preview_and_confirm(self):
        d = self.sim("2", "2")
        sc = ui.SimController(self.app)
        self.assertFalse(sc.apply("bogus", True)["ok"])
        pv = sc.preview("1")
        self.assertFalse(sc.apply(pv["token"], False)["ok"])
        self.assertEqual(d.sim_writes, [])
        pv = sc.preview("1")
        self.assertTrue(sc.apply(pv["token"], True)["ok"])
        self.assertEqual(d._sim["simslot"], "1")
        self.assertFalse(sc.preview("7")["ok"])

    def test_auto_warns_in_passthrough(self):
        self.scenario("case_a")
        self.sim("2", "2")
        pv = ui.SimController(self.app).preview("0")
        self.assertTrue(any("75 seconds" in w for w in pv["warnings"]))

    def test_determine_active_slot(self):
        d = self.sim("0", "2")
        self.assertEqual(ui.determine_active_slot(d, d.simslot_get())[0], "2")
        d._sim_active = 3
        self.assertEqual(ui.determine_active_slot(d, d.simslot_get())[0], "3")
        d._sim_active = "x"
        self.assertIsNone(ui.determine_active_slot(d, d.simslot_get())[0])


class TestCaseBRuntimeV122(KeepBase):
    def plan(self):
        return keepreach.plan_case_b(keepreach.detect_layout(OPENWRT_SECTIONS_B), OPENWRT_SECTIONS_B)

    def test_apply_script_runtime_only(self):
        s = keepreach.build_case_b_apply_script(self.plan(), 180)
        self.assertIn("ip addr add 192.168.88.1/24 dev br-lan", s)
        self.assertNotIn("uci", s)
        self.assertIn("sleep 180;", s)

    def test_commit_script_saves_uci(self):
        s = keepreach.build_case_b_commit_script(self.plan())
        self.assertIn("uci commit network", s)
        self.assertIn("network.suncomm_keep", s)

    def test_apply_commits_only_after_reachable(self):
        shell = self.scenario("case_b")
        kc = ui.KeepController(self.app)
        pv = kc.case_b_preview()
        res = kc.case_b_apply(pv["token"], True)
        self.assertTrue(res["confirmed"])
        scripts = shell.runtime_scripts
        self.assertEqual(len(scripts), 1)
        self.assertNotIn("uci", scripts[0])
        self.assertIn("suncomm_keep", shell.network)
        shell.rollback_timer.cancel()

    def test_not_reachable_rolls_back_without_commit(self):
        shell = self.scenario("case_b")
        kc = ui.KeepController(self.app)
        kc._reach = lambda ip: False
        before = (shell.network, shell.firewall)
        orig_sleep = time.sleep
        kc_deadline = keepreach  # noqa
        pv = kc.case_b_preview(60)
        # shorten wait loop
        real_time = time.time
        clock = [real_time()]
        def fake_time():
            clock[0] += 20
            return clock[0]
        time.time = fake_time
        time.sleep = lambda s: None
        try:
            res = kc.case_b_apply(pv["token"], True)
        finally:
            time.time = real_time
            time.sleep = orig_sleep
        self.assertFalse(res["confirmed"])
        self.assertEqual((shell.network, shell.firewall), before)
        self.assertFalse(getattr(shell, "runtime_addr", False))
        if shell.rollback_timer:
            shell.rollback_timer.cancel()

    def test_reboot_drops_unconfirmed_runtime_address(self):
        shell = self.scenario("case_b")
        kc = ui.KeepController(self.app)
        plan, _ = kc._fresh_plan()
        shell.run(keepreach.build_case_b_apply_script(plan, 180))
        self.assertTrue(shell.runtime_addr)
        shell.reboot_sim()
        self.assertFalse(shell.runtime_addr)
        self.assertNotIn("suncomm_keep", shell.network)
        shell.rollback_timer.cancel()

    def test_rollback_script_no_uci(self):
        s = keepreach.build_case_b_rollback_script(self.plan())
        self.assertNotIn("uci", s)
        self.assertIn("ip addr del", s)


class TestMerlinAndTextV122(unittest.TestCase):
    def test_generated_merlin_matches_live_copy(self):
        live = Path(__file__).resolve().parent / "fixtures" / "keep-suncomm-reachable.sh"
        self.assertTrue(live.is_file(), "tests/fixtures/keep-suncomm-reachable.sh is missing")
        gen = keepreach.generate_merlin_script(keepreach.validate_keep_settings())
        self.assertEqual(gen, live.read_text())

    def test_version(self):
        self.assertEqual(ui.APP_VERSION, "1.7.1")

    def test_explanation_says_address_survives(self):
        self.assertIn("stayed reachable", ui.KeepController(ui.SuncommApp(force_demo=True)).status()["explanation"])


if __name__ == "__main__":
    unittest.main()
