"""v1.2.0 Keep Suncomm reachable tests. Mock data only; no router is contacted."""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import keepreach  # noqa: E402
import suncomm_ui as ui  # noqa: E402

# Stand-in router commands ship with the tests, so the suite runs anywhere.
STUBS = HERE / "stubs"

# Documentation / dummy values only.
DUMMY_PASSWORD = "dummy-admin-pw-000"
FAKE_PUBLIC_V4 = "8.8.4.4"
FAKE_IMEI = "123456789012345"
FAKE_ICCID = "89012345678901234567"
FAKE_MAC = "02:00:00:00:00:99"

OPENWRT_SECTIONS_A = {
    "release": "DISTRIB_ID='OpenWrt'",
    "tools": "uci yes\nip yes\nconfig_network yes",
    "uci_network": ui.DEMO_UCI_NETWORK,
    "uci_firewall": ui.DEMO_UCI_FIREWALL,
    "addrs": "5: br-lan    inet 192.168.88.1/24 brd 192.168.88.255 scope global br-lan",
}
OPENWRT_SECTIONS_B = dict(OPENWRT_SECTIONS_A, addrs="5: br-lan    inet 100.64.0.7/24 scope global br-lan")


class FakeSsh:
    def __init__(self, status="ok", sections=None):
        self.status = status
        self.sections = sections or {}
        self.scripts = []

    def run(self, script, timeout=25.0):
        self.scripts.append(script)
        if self.status != "ok":
            return {"status": self.status, "output": ""}
        if "===board" in script:
            return {"status": "ok", "output": "\n".join(f"==={k}\n{v}" for k, v in self.sections.items())}
        return {"status": "ok", "output": "APPLIED\nCONFIRMED\nUNDONE\n"}


class KeepBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="keep120-"))
        self.saved = {n: getattr(ui, n) for n in ("CONFIG_DIR", "CONFIG_PATH", "KEEP_BACKUP_PATH", "KEEP_REPORT_PATH",
                                                  "KEEP_CASEB_STATE_PATH", "VPN_BACKUP_PATH")}
        ui.CONFIG_DIR = self.tmp
        ui.CONFIG_PATH = self.tmp / "config.json"
        ui.KEEP_BACKUP_PATH = self.tmp / "passthrough-backup.json"
        ui.KEEP_REPORT_PATH = self.tmp / "keep-probe-report.json"
        ui.KEEP_CASEB_STATE_PATH = self.tmp / "keep-caseb-state.json"
        ui.VPN_BACKUP_PATH = self.tmp / "vpn-previous.json"
        self.app = ui.SuncommApp(force_demo=True)
        ui.KEEP_PENDING.clear()
        ui.KEEP_CASEB_PENDING.clear()

    def tearDown(self):
        for n, v in self.saved.items():
            setattr(ui, n, v)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def scenario(self, name):
        self.app.keep_demo_scenario = name
        self.app._keep_demo_shell = ui.DemoSuncommShell(name)
        self.app.demo._ippass = name in ("case_a", "case_b", "unrecognised")
        return self.app._keep_demo_shell


class TestProbeCasesV120(KeepBase):
    def test_case_a(self):
        self.scenario("case_a")
        rep = ui.KeepController(self.app).probe()["report"]
        self.assertEqual(rep["analysis"]["case"], "A")
        self.assertIn("br-lan", rep["analysis"]["mgmt_interfaces"])

    def test_case_b(self):
        self.scenario("case_b")
        rep = ui.KeepController(self.app).probe()["report"]
        self.assertEqual(rep["analysis"]["case"], "B")
        self.assertTrue(rep["case_b_plan"]["available"])

    def test_cant_tell_when_passthrough_off(self):
        self.scenario("cant_tell")
        rep = ui.KeepController(self.app).probe()["report"]
        self.assertEqual(rep["analysis"]["case"], "cant_tell")

    def test_cant_tell_pure_when_on_but_no_evidence(self):
        a = keepreach.analyse_probe({"ipmode": "1"}, None, False, {"status": "refused"})
        self.assertEqual(a["case"], "cant_tell")
        a = keepreach.analyse_probe(None, "unreachable", None, {"status": "unreachable"})
        self.assertEqual(a["case"], "cant_tell")

    def test_case_a_from_reachability_without_ssh(self):
        a = keepreach.analyse_probe({"ipmode": "1"}, None, True, {"status": "refused"})
        self.assertEqual(a["case"], "A")

    def test_unrecognised_layout_disables_case_b(self):
        self.scenario("unrecognised")
        rep = ui.KeepController(self.app).probe()["report"]
        self.assertFalse(rep["analysis"]["layout"]["recognised"])
        self.assertFalse(rep["case_b_plan"]["available"])
        self.assertIn("not recognised", rep["case_b_plan"]["reason"])
        pv = ui.KeepController(self.app).case_b_preview()
        self.assertFalse(pv["available"])

    def test_ssh_refused(self):
        self.scenario("ssh_refused")
        rep = ui.KeepController(self.app).probe()["report"]
        self.assertEqual(rep["analysis"]["ssh_status"], "refused")
        self.assertFalse(rep["case_b_plan"]["available"])
        self.assertIn("refused", rep["case_b_plan"]["reason"])

    def test_probe_is_read_only(self):
        shell = self.scenario("case_b")
        before = (shell.network, shell.firewall)
        ui.KeepController(self.app).probe()
        self.assertEqual((shell.network, shell.firewall), before)
        self.assertEqual(set(shell.commands), {"probe"})

    def test_ssh_probe_script_only_reads(self):
        for bad in ("uci set", "uci commit", "uci delete", "reboot", "ifup", "ifdown", "reload", ">/etc"):
            self.assertNotIn(bad, keepreach.SSH_PROBE_SCRIPT)


class TestPassthroughPreflightV120(KeepBase):
    def test_preflight_saves_backup_0600_and_requires_confirm(self):
        kc = ui.KeepController(self.app)
        pf = kc.preflight(True)
        self.assertTrue(pf["ok"])
        self.assertTrue(ui.KEEP_BACKUP_PATH.exists())
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(ui.KEEP_BACKUP_PATH.stat().st_mode), 0o600)
        # v1.2.2: the address is known to survive passthrough on this router; preflight now says so and mentions the SIM lock.
        self.assertTrue(any("stayed reachable" in w for w in pf["warnings"]))
        self.assertTrue(any("SIM slot is locked" in w for w in pf["warnings"]))
        self.assertTrue(any("factory reset" in s for s in pf["recovery_steps"]))
        self.assertFalse(kc.set_passthrough(pf["token"], False)["ok"])
        self.assertFalse(kc.set_passthrough("bogus", True)["ok"])
        self.assertFalse(self.app.demo._ippass)
        res = kc.set_passthrough(pf["token"], True)
        self.assertTrue(res["ok"])
        self.assertTrue(self.app.demo._ippass)
        # token is single use
        self.assertFalse(kc.set_passthrough(pf["token"], True)["ok"])

    def test_turn_off_is_equally_easy(self):
        kc = ui.KeepController(self.app)
        self.app.demo._ippass = True
        pf = kc.preflight(False)
        self.assertTrue(kc.set_passthrough(pf["token"], True)["ok"])
        self.assertFalse(self.app.demo._ippass)

    def test_no_write_without_preflight_backup(self):
        kc = ui.KeepController(self.app)
        pf = kc.preflight(True)
        ui.KEEP_BACKUP_PATH.unlink()
        self.assertFalse(kc.set_passthrough(pf["token"], True)["ok"])
        self.assertFalse(self.app.demo._ippass)


class TestCaseBV120(KeepBase):
    def apply(self, kc, rollback=180):
        pv = kc.case_b_preview(rollback)
        self.assertTrue(pv["available"])
        return kc.case_b_apply(pv["token"], True)

    def test_preview_lists_exact_changes_and_requires_confirm(self):
        shell = self.scenario("case_b")
        kc = ui.KeepController(self.app)
        pv = kc.case_b_preview()
        self.assertIn("uci set network.suncomm_keep.ipaddr='192.168.88.1'", pv["plan"]["changes"])
        self.assertFalse(kc.case_b_apply(pv["token"], False)["ok"])
        self.assertNotIn("suncomm_keep", shell.network)

    def test_apply_confirms_and_repeated_apply_is_idempotent(self):
        shell = self.scenario("case_b")
        kc = ui.KeepController(self.app)
        res = self.apply(kc)
        self.assertTrue(res["confirmed"])
        self.assertTrue(shell.confirmed)
        self.assertEqual(shell.network.count("network.suncomm_keep=interface"), 1)
        again = self.apply(kc)
        self.assertFalse(again["changed"])
        self.assertEqual(shell.network.count("network.suncomm_keep=interface"), 1)
        self.assertEqual(shell.firewall.count("suncomm_keep"), 1)
        shell.rollback_timer.cancel()

    def test_rollback_fires_when_not_confirmed(self):
        shell = self.scenario("case_b")
        kc = ui.KeepController(self.app)
        plan, secs = kc._fresh_plan()
        script = keepreach.build_case_b_apply_script(plan, 60)
        # Speed the router-side timer up for the test only.
        shell.run(script.replace("sleep 60;", "sleep 0.3;"))
        # v1.2.2: apply adds a runtime-only address and never touches uci.
        self.assertTrue(shell.runtime_addr)
        self.assertNotIn("suncomm_keep", shell.network)
        time.sleep(0.8)
        self.assertTrue(shell.rollback_fired)
        self.assertFalse(shell.runtime_addr)
        self.assertNotIn("suncomm_keep", shell.network)

    def test_rollback_cancelled_after_confirm(self):
        shell = self.scenario("case_b")
        kc = ui.KeepController(self.app)
        plan, _ = kc._fresh_plan()
        script = keepreach.build_case_b_apply_script(plan, 60).replace("sleep 60;", "sleep 0.3;")
        shell.run(script)
        shell.run(keepreach.build_case_b_commit_script(plan))  # v1.2.2: confirm = commit after reachable
        time.sleep(0.8)
        self.assertFalse(shell.rollback_fired)
        self.assertIn("suncomm_keep", shell.network)

    def test_apply_script_has_timer_and_backup(self):
        plan = keepreach.plan_case_b(keepreach.detect_layout(OPENWRT_SECTIONS_B), OPENWRT_SECTIONS_B)
        script = keepreach.build_case_b_apply_script(plan, 180)
        self.assertIn("sleep 180;", script)
        # v1.2.2: apply is runtime-only (ip addr add); the uci backup happens at commit time.
        self.assertIn("ip addr add 192.168.88.1/24 dev br-lan", script)
        self.assertNotIn("uci ", script)
        self.assertIn("/tmp/suncomm-keep-backup/network", keepreach.build_case_b_commit_script(plan))
        self.assertIn("[ ! -f /tmp/suncomm-keep-confirmed ]", script)
        if sys.platform != "win32":
            self.assertEqual(subprocess.run(["sh", "-n"], input=script, text=True).returncode, 0)
        with self.assertRaises(ValueError):
            keepreach.build_case_b_apply_script(plan, 5)

    def test_undo_restores_backup(self):
        shell = self.scenario("case_b")
        kc = ui.KeepController(self.app)
        orig = (shell.network, shell.firewall)
        self.apply(kc)
        self.assertFalse(kc.case_b_undo(False)["ok"])
        self.assertTrue(kc.case_b_undo(True)["ok"])
        self.assertEqual((shell.network, shell.firewall), orig)

    def test_unrecognised_layout_never_applies(self):
        shell = self.scenario("unrecognised")
        kc = ui.KeepController(self.app)
        self.assertFalse(kc.case_b_preview()["available"])
        self.assertFalse(kc.case_b_apply("x", True)["ok"])
        self.assertNotIn("script", shell.commands)


class TestRedactionV120(KeepBase):
    def test_redact_text(self):
        t = (f"wireless.default.key='{DUMMY_PASSWORD}'\npassword={DUMMY_PASSWORD}\nimei {FAKE_IMEI}\n"
             f"iccid {FAKE_ICCID}\nmac {FAKE_MAC}\nwan {FAKE_PUBLIC_V4}\nlan 192.168.88.1\nv6 2001:db8::5 fe80::1")
        r = keepreach.redact_text(t, [DUMMY_PASSWORD])
        for secret in (DUMMY_PASSWORD, FAKE_IMEI, FAKE_ICCID, FAKE_MAC, FAKE_PUBLIC_V4, "2001:db8"):
            self.assertNotIn(secret, r)
        self.assertIn("192.168.88.1", r)

    def test_redact_obj_keys(self):
        o = keepreach.redact_obj({"password": "x", "imei": FAKE_IMEI, "ipmode": "1", "sid": "abc"})
        self.assertEqual(o["password"], "[redacted]")
        self.assertEqual(o["imei"], "[redacted]")
        self.assertEqual(o["ipmode"], "1")

    def test_saved_report_is_redacted_and_0600(self):
        secs = dict(OPENWRT_SECTIONS_A)
        secs["uci_network"] += f"network.wan.password='{DUMMY_PASSWORD}'\n"
        secs["model"] = f"serial {FAKE_MAC} imei {FAKE_IMEI} ip {FAKE_PUBLIC_V4}"
        fake = FakeSsh("ok", secs)
        self.app.cfg["password"] = DUMMY_PASSWORD
        kc = ui.KeepController(self.app, ssh_factory=lambda: fake, reach_fn=lambda h: True)
        kc.read_ipmode = lambda: ({"ipmode": "0", "imei": FAKE_IMEI}, None)
        rep = kc.probe()["report"]
        blob = json.dumps(rep) + ui.KEEP_REPORT_PATH.read_text()
        for secret in (DUMMY_PASSWORD, FAKE_IMEI, FAKE_MAC, FAKE_PUBLIC_V4):
            self.assertNotIn(secret, blob)
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(ui.KEEP_REPORT_PATH.stat().st_mode), 0o600)


@unittest.skipIf(sys.platform == "win32", "POSIX fake ssh scripts")
class TestSshInspectorV120(unittest.TestCase):
    def test_password_not_on_command_line(self):
        tmp = Path(tempfile.mkdtemp())
        fake_ssh = tmp / "ssh"
        log = tmp / "log"
        fake_ssh.write_text("#!/bin/sh\n{ echo \"ARGS: $*\"; echo \"ASKPASS: $SSH_ASKPASS\"; \"$SSH_ASKPASS\"; cat >/dev/null; } > " + str(log) + "\necho '===board'\n")
        fake_ssh.chmod(0o755)
        old = os.environ["PATH"]
        os.environ["PATH"] = str(tmp) + os.pathsep + old
        try:
            res = ui.SshInspector("192.168.88.1", 22, "root", DUMMY_PASSWORD).run(keepreach.SSH_PROBE_SCRIPT)
        finally:
            os.environ["PATH"] = old
        text = log.read_text()
        self.assertEqual(res["status"], "ok")
        self.assertNotIn(DUMMY_PASSWORD, text.split("ASKPASS")[0])
        self.assertIn(DUMMY_PASSWORD, text)  # delivered through the askpass helper only
        self.assertFalse(list(Path(tempfile.gettempdir()).glob("suncomm-askpass-*")))
        shutil.rmtree(tmp, ignore_errors=True)

    def test_refused_classification(self):
        tmp = Path(tempfile.mkdtemp())
        fake_ssh = tmp / "ssh"
        fake_ssh.write_text("#!/bin/sh\necho 'Permission denied, please try again.' >&2\nexit 255\n")
        fake_ssh.chmod(0o755)
        old = os.environ["PATH"]
        os.environ["PATH"] = str(tmp) + os.pathsep + old
        try:
            res = ui.SshInspector("192.168.88.1", 22, "root", DUMMY_PASSWORD).run("echo hi")
        finally:
            os.environ["PATH"] = old
        self.assertEqual(res["status"], "refused")
        shutil.rmtree(tmp, ignore_errors=True)

    def test_no_credentials(self):
        self.assertEqual(ui.SshInspector("192.168.88.1").run("echo")["status"], "no_credentials")


class TestValidationV120(unittest.TestCase):
    def test_defaults_ok(self):
        s = keepreach.validate_keep_settings()
        self.assertEqual(s["mgmt_net"], "192.168.88.0/24")

    def test_bad_inputs(self):
        for kw in ({"asus_ip": "192.168.88.999"}, {"asus_ip": "192.168.88.1"}, {"asus_ip": "192.168.89.2"},
                   {"prefix": "33"}, {"prefix": "abc"}, {"asus_ip": "192.168.88.0"}, {"asus_ip": "1.2.3"},
                   {"asus_lan_ip": "192.168.50.1", "asus_lan_prefix": "40"}, {"asus_lan_ip": "nope"}):
            with self.assertRaises(ValueError, msg=str(kw)):
                keepreach.validate_keep_settings(**kw)

    def test_overlap_refusal(self):
        for lan, pfx in (("192.168.88.1", "24"), ("192.168.88.0", "23"), ("192.168.0.1", "16")):
            with self.assertRaises(ValueError):
                keepreach.validate_keep_settings(asus_lan_ip=lan, asus_lan_prefix=pfx)
        s = keepreach.validate_keep_settings(asus_lan_ip="192.168.50.1", asus_lan_prefix="24")
        self.assertTrue(s["overlap_checked"])


@unittest.skipIf(sys.platform == "win32", "Merlin script needs a POSIX sh")
@unittest.skipUnless(STUBS.is_dir(), "stub commands not available")
class TestMerlinScriptV120(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="merlin120-"))
        self.state = self.root / "state"
        self.jffs = self.root / "jffs" / "scripts"
        self.state.mkdir(parents=True)
        self.jffs.mkdir(parents=True)
        self.script = self.root / "ksr.sh"
        text = keepreach.generate_merlin_script(keepreach.validate_keep_settings())
        self.script.write_text(text.replace("/jffs/scripts", str(self.jffs)))
        self.nvram(wan0_ifname="eth0", lan_ipaddr="192.168.50.1", lan_netmask="255.255.255.0",
                   lan_ifname="br0", jffs2_scripts="1")
        (self.state / "addrs").write_text("eth0 100.64.0.5/24\nbr0 192.168.50.1/24\n")
        (self.state / "nat").write_text("-i br0 -o eth0 -j MASQUERADE\n")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def nvram(self, **kw):
        (self.state / "nvram").write_text("".join(f"{k}={v}\n" for k, v in kw.items()))

    def run_script(self, *args, shell="sh", path=None):
        env = dict(os.environ, STUB_STATE=str(self.state), PATH=str(STUBS) + os.pathsep + (path or os.environ["PATH"]))
        target = self.script
        return subprocess.run([shell, str(target), *args], capture_output=True, text=True, env=env, timeout=30)

    def addrs(self):
        return (self.state / "addrs").read_text()

    def nat(self):
        return (self.state / "nat").read_text()

    def test_syntax(self):
        for sh in ("sh", "dash"):
            if shutil.which(sh):
                self.assertEqual(subprocess.run([sh, "-n", str(self.script)]).returncode, 0, sh)
        if shutil.which("shellcheck"):
            out = subprocess.run(["shellcheck", "-s", "sh", "-S", "warning", str(self.script)], capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stdout)

    def test_install_apply_idempotent_and_hooks_preserved(self):
        (self.jffs / "nat-start").write_text("#!/bin/sh\necho existing-nat\n")
        (self.jffs / "services-start").write_text("#!/bin/sh\necho existing-svc")  # no trailing newline
        r = self.run_script("install")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("eth0 192.168.88.2/24", self.addrs())
        self.assertEqual(self.nat().count("SUNCOMM_KEEP"), 1)
        self.assertIn("-s 192.168.50.1/255.255.255.0 -o eth0 -d 192.168.88.0/24 -j SNAT --to-source 192.168.88.2", self.nat())
        self.assertIn("-j MASQUERADE", self.nat())
        for _ in range(2):
            self.run_script("install")
            self.run_script("apply")
        self.assertEqual(self.addrs().count("192.168.88.2/24"), 1)
        self.assertEqual(self.nat().count("SUNCOMM_KEEP"), 1)
        nat_hook = (self.jffs / "nat-start").read_text()
        self.assertTrue(nat_hook.startswith("#!/bin/sh\necho existing-nat\n"))
        self.assertEqual(nat_hook.count("SUNCOMM_KEEP"), 1)
        svc = (self.jffs / "services-start").read_text()
        self.assertIn("echo existing-svc\n", svc)
        self.assertEqual(svc.count("SUNCOMM_KEEP"), 1)
        wan = (self.jffs / "wan-event").read_text()
        self.assertIn('[ "$1" = "0" ] && [ "$2" = "connected" ]', wan)
        self.assertFalse((self.state / "route.log").exists(), "no route changes")

    def test_wan_event_hook_reapplies_only_on_primary_connected(self):
        self.run_script("install")
        (self.state / "addrs").write_text("eth0 100.64.0.9/24\nbr0 192.168.50.1/24\n")
        (self.state / "nat").write_text("-i br0 -o eth0 -j MASQUERADE\n")
        env = dict(os.environ, STUB_STATE=str(self.state), PATH=str(STUBS) + os.pathsep + os.environ["PATH"])
        subprocess.run(["sh", str(self.jffs / "wan-event"), "0", "disconnected"], env=env)
        self.assertNotIn("192.168.88.2", self.addrs())
        subprocess.run(["sh", str(self.jffs / "wan-event"), "0", "connected"], env=env)
        self.assertIn("eth0 192.168.88.2/24", self.addrs())
        self.assertEqual(self.nat().count("SUNCOMM_KEEP"), 1)

    def test_detects_wan_iface_at_runtime_and_fallback(self):
        self.nvram(wan_ifname="vlan2", lan_ipaddr="192.168.50.1", lan_netmask="255.255.255.0", lan_ifname="br0")
        r = self.run_script("apply")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("vlan2 192.168.88.2/24", self.addrs())

    def test_overlap_refused_on_asus(self):
        self.nvram(wan0_ifname="eth0", lan_ipaddr="192.168.88.254", lan_netmask="255.255.255.0", lan_ifname="br0")
        r = self.run_script("install")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("REFUSED", r.stdout)
        self.assertNotIn("192.168.88.2", self.addrs())
        self.assertNotIn("SUNCOMM_KEEP", self.nat())
        self.assertFalse((self.jffs / "nat-start").exists())

    def test_remove_restores_hooks_and_runtime(self):
        (self.jffs / "nat-start").write_text("#!/bin/sh\necho existing-nat\n")
        self.run_script("install")
        r = self.run_script("remove")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("192.168.88.2", self.addrs())
        self.assertEqual(self.nat(), "-i br0 -o eth0 -j MASQUERADE\n")
        self.assertEqual((self.jffs / "nat-start").read_text(), "#!/bin/sh\necho existing-nat\n")
        self.assertNotIn("SUNCOMM_KEEP", (self.jffs / "wan-event").read_text())
        self.assertFalse((self.jffs / "suncomm-keep-run").exists())

    def test_generated_script_has_no_default_route_or_exposure(self):
        text = self.script.read_text()
        for bad in ("ip route", "route add", "default via", "DNAT", "-I INPUT", "-A INPUT", "FORWARD"):
            self.assertNotIn(bad, text)


if __name__ == "__main__":
    unittest.main()
