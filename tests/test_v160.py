"""v1.6.0 tests: unified Passthrough tab, guarded Tailscale tab, demo flow,
auth-key hygiene, diagnostic redaction, and edition leak checks."""
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import suncomm_ui as ui  # noqa: E402
import tailscale_manager as tsm  # noqa: E402
import v15_features as v15  # noqa: E402

STATIC = ROOT / "static"
LAYOUTS = ("classic", "merlin", "glinet", "noc", "luci")
SECRET_KEY = "tskey-auth-kVerySecret123_abc-XYZ"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = {n: getattr(ui, n) for n in ("CONFIG_DIR", "CONFIG_PATH", "VPN_BACKUP_PATH")}
        ui.CONFIG_DIR = Path(self.tmp.name)
        ui.CONFIG_PATH = ui.CONFIG_DIR / "config.json"
        ui.VPN_BACKUP_PATH = ui.CONFIG_DIR / "vpn-backup.json"
        self.app = ui.SuncommApp(force_demo=True)

    def tearDown(self):
        self.app.signal_history.close()
        for n, v in self.saved.items():
            setattr(ui, n, v)
        self.tmp.cleanup()

    def get(self, path):
        return ui.dispatch_api(self.app, "GET", path)

    def post(self, path, body=None):
        return ui.dispatch_api(self.app, "POST", path, body or {})

    def set_passthrough(self, on):
        self.post("/api/keep/demo-scenario", {"scenario": "case_a" if on else "cant_tell"})


class TestVersionAndPassthroughTab(Base):
    def test_version(self):
        self.assertEqual(ui.APP_VERSION, "1.7.0")
        self.assertEqual(self.get("/api/status").payload["version"], "1.7.0")

    def test_unified_passthrough_tab_replaces_keep_nav(self):
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        nav = html.split('<nav class="nav" id="nav">', 1)[1].split("</nav>", 1)[0]
        views = re.findall(r'data-view="(\w+)"', nav)
        self.assertIn("passthrough", views)
        self.assertIn("tailscale", views)
        self.assertNotIn("keep", views)
        self.assertNotIn("Keep Suncomm Reachable", nav)
        self.assertRegex(nav, r'data-view="passthrough"><svg><use href="#i-passthrough"/></svg><span>Passthrough</span>')
        self.assertRegex(nav, r'data-view="tailscale"><svg><use href="#i-tailscale"/></svg><span>Tailscale</span>')
        self.assertIn('id="i-passthrough"', html)
        self.assertIn('id="i-tailscale"', html)
        # One shared nav serves all five layouts.
        layouts_js = (STATIC / "layouts.js").read_text(encoding="utf-8")
        for lay in LAYOUTS:
            self.assertIn('"' + lay + '"', layouts_js)
        self.assertNotIn('data-goto="keep"', layouts_js)
        self.assertNotIn('"keep"', layouts_js)

    def test_keep_alias_and_quick_links(self):
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        self.assertIn('keep: "passthrough"', js)
        self.assertIn("view = canonView(view);", js)
        self.assertIn('href="#passthrough"', js)
        self.assertNotIn('href="#keep"', js)
        self.assertNotIn("Keep Suncomm Reachable page", js)
        self.assertIn('passthrough: "Passthrough', js)
        self.assertIn("renderTailscale", js)

    def test_reachability_section_folded_into_passthrough(self):
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        self.assertIn("reachSectionHtml(s)", js)
        self.assertIn('id="keepReachable"', js)
        for needle in ("Keep Suncomm Reachable", "esc(sec) + '/24", "Asuswrt-Merlin", "OpenWrt: WAN alias",
                       "pfSense / OPNsense", "direct LAN / USB", '" -j SNAT --to-source " + sec'):
            self.assertIn(needle, js)
        # Existing passthrough controls remain on the same page.
        for needle in ('id="keepOn"', 'id="keepOff"', 'id="keepProbe"', 'id="keepMerlin"'):
            self.assertIn(needle, js)

    def test_passthrough_controls_still_work_in_demo(self):
        st = self.get("/api/keep").payload
        self.assertIn(st["passthrough_on"], (True, False))
        p = self.post("/api/keep/preflight", {"enable": True})
        self.assertEqual(p.status, 200)
        self.assertTrue(p.payload["warnings"])


class TestTailscalePreflight(Base):
    def checks(self):
        pre = self.get("/api/tailscale/preflight").payload
        return pre, {c["id"]: c for c in pre["checks"]}

    def test_default_preflight_passes(self):
        pre, c = self.checks()
        self.assertEqual(set(c), {"arch", "flash", "ram", "tun", "internet"})
        self.assertTrue(pre["install_allowed"])
        self.assertEqual(pre["min_overlay_free_mb"], 25)

    def test_low_flash_blocks_install(self):
        self.post("/api/tailscale/demo-setup", {"overlay_free_mb": 18})
        pre, c = self.checks()
        self.assertEqual(c["flash"]["state"], "block")
        self.assertIn("25 MB", c["flash"]["detail"])
        self.assertIn("soft-brick", c["flash"]["detail"])
        self.assertFalse(pre["install_allowed"])
        r = self.post("/api/tailscale/install", {})
        self.assertEqual(r.status, 409)
        self.assertFalse(self.app.tailscale.demo.installed)
        self.assertNotIn("opkg install tailscale", " ".join(x for x in self.app.tailscale.demo.commands if "@@ARCH@@" not in x))

    def test_flash_boundary_25mb(self):
        self.post("/api/tailscale/demo-setup", {"overlay_free_mb": 25})
        self.assertTrue(self.get("/api/tailscale/preflight").payload["install_allowed"])
        self.post("/api/tailscale/demo-setup", {"overlay_free_mb": 24.9})
        self.assertFalse(self.get("/api/tailscale/preflight").payload["install_allowed"])

    def test_unknown_arch_blocks(self):
        self.post("/api/tailscale/demo-setup", {"arch": "mips"})
        pre, c = self.checks()
        self.assertEqual(c["arch"]["state"], "block")
        self.assertFalse(pre["install_allowed"])
        self.assertEqual(self.post("/api/tailscale/install", {}).status, 409)
        for arch in ("aarch64", "armv7l", "x86_64"):
            self.post("/api/tailscale/demo-setup", {"arch": arch})
            self.assertTrue(self.get("/api/tailscale/preflight").payload["install_allowed"], arch)

    def test_no_internet_blocks(self):
        self.post("/api/tailscale/demo-setup", {"internet": False})
        pre, c = self.checks()
        self.assertEqual(c["internet"]["state"], "block")
        self.assertFalse(pre["install_allowed"])

    def test_passthrough_warning_flag(self):
        self.assertFalse(self.get("/api/tailscale/preflight").payload["passthrough_banner"])
        self.set_passthrough(True)
        pre = self.get("/api/tailscale/preflight").payload
        self.assertTrue(pre["passthrough_on"])
        self.assertTrue(pre["passthrough_banner"])
        self.assertIn("does not route the home LAN", pre["passthrough_banner_text"])
        self.assertIn("192.168.88.1", pre["passthrough_banner_text"])
        self.assertIn("downstream router", pre["passthrough_banner_text"])
        self.assertTrue(self.get("/api/tailscale/status").payload["preflight"]["passthrough_banner"])

    def test_df_parser(self):
        txt = "Filesystem 1K-blocks Used Available Use% Mounted on\n/dev/ubi0_1 131072 40000 20480 66% /overlay\n"
        self.assertEqual(tsm.parse_df_available_kb(txt), 20480)
        self.assertIsNone(tsm.parse_df_available_kb(""))


class TestTailscaleDemoFlow(Base):
    def test_full_flow_login_url(self):
        st = self.get("/api/tailscale/status").payload
        self.assertFalse(st["installed"])
        self.assertEqual(st["backend_state"], "NotInstalled")
        dry = self.post("/api/tailscale/install", {"dry_run": True}).payload
        self.assertEqual(dry["commands"], ["opkg update", "opkg install tailscale"])
        self.assertFalse(self.app.tailscale.demo.installed)
        inst = self.post("/api/tailscale/install", {}).payload
        self.assertTrue(inst["installed"])
        self.assertIn("opkg", inst["output"])
        up = self.post("/api/tailscale/up", {"method": "login_url"}).payload
        self.assertTrue(up["login_url"].startswith("https://login.tailscale.com/"))
        self.assertEqual(up["status"]["login_url"], up["login_url"])
        self.assertFalse(up["status"]["logged_in"])
        self.app.tailscale.demo.run("DEMO_COMPLETE_LOGIN")
        st = self.get("/api/tailscale/status").payload
        self.assertTrue(st["logged_in"])
        self.assertTrue(st["service_running"])
        self.assertEqual(st["backend_state"], "Running")
        self.assertRegex(st["tailscale_ip"], r"^100\.")
        self.assertTrue(st["magicdns"])
        self.assertEqual(self.post("/api/tailscale/down", {}).status, 400)
        down = self.post("/api/tailscale/down", {"confirm": True}).payload
        self.assertEqual(down["status"]["backend_state"], "Stopped")
        self.assertEqual(self.post("/api/tailscale/logout", {}).status, 400)
        out = self.post("/api/tailscale/logout", {"confirm": True}).payload
        self.assertFalse(out["status"]["logged_in"])
        self.assertEqual(out["status"]["tailscale_ip"], "")

    def test_options_defaults_and_subnet(self):
        self.post("/api/tailscale/install", {})
        self.post("/api/tailscale/up", {"method": "login_url", "advertise_enabled": True, "advertise_subnet": "192.168.88.0/24",
                                        "start_on_boot": False})
        cmds = "\n".join(self.app.tailscale.demo.commands)
        self.assertIn("--accept-dns=false --accept-routes=false", cmds)
        self.assertIn("--advertise-routes=192.168.88.0/24", cmds)
        self.assertIn("/etc/init.d/tailscale disable", cmds)
        st = self.get("/api/tailscale/status").payload
        self.assertEqual(st["subnet_routes"], ["192.168.88.0/24"])
        self.assertFalse(st["start_on_boot"])
        bad = self.post("/api/tailscale/up", {"method": "login_url", "advertise_enabled": True, "advertise_subnet": "nope; reboot"})
        self.assertEqual(bad.status, 400)

    def test_subnet_warning_when_passthrough_on(self):
        self.set_passthrough(True)
        self.post("/api/tailscale/install", {})
        r = self.post("/api/tailscale/up", {"method": "login_url", "advertise_enabled": True, "advertise_subnet": "192.168.1.0/24"}).payload
        self.assertIn("Passthrough is ON", r["warning"])

    def test_auth_key_never_echoed_or_stored(self):
        self.post("/api/tailscale/install", {})
        r = self.post("/api/tailscale/up", {"method": "auth_key", "auth_key": SECRET_KEY})
        self.assertEqual(r.status, 200)
        self.assertTrue(r.payload["status"]["logged_in"])
        blob = json.dumps(r.payload)
        self.assertNotIn(SECRET_KEY, blob)
        self.assertNotIn("VerySecret", blob)
        for path in ("/api/tailscale/status", "/api/config", "/api/settings", "/api/diagnostics/preview"):
            self.assertNotIn("VerySecret", json.dumps(self.get(path).payload), path)
        bad = self.post("/api/tailscale/up", {"method": "auth_key", "auth_key": "tskey-auth-bad;reboot VerySecret"})
        self.assertEqual(bad.status, 400)
        self.assertNotIn("VerySecret", json.dumps(bad.payload))
        inj = self.post("/api/tailscale/up", {"method": "auth_key", "auth_key": "$(touch /tmp/x)VerySecret"})
        self.assertEqual(inj.status, 400)
        for p in Path(self.tmp.name).rglob("*"):
            if p.is_file():
                self.assertNotIn("VerySecret", p.read_text(errors="ignore"), str(p))
        self.assertNotIn("VerySecret", "\n".join(self.app.tailscale.demo.commands))
        cmds = "\n".join(self.app.tailscale.demo.commands)
        self.assertIn("--auth-key=file:/tmp/suncomm-ts-authkey", cmds)
        self.assertIn("rm -f /tmp/suncomm-ts-authkey", cmds)

    def test_join_requires_install(self):
        self.assertEqual(self.post("/api/tailscale/up", {"method": "login_url"}).status, 409)

    def test_demo_setup_rejected_outside_demo(self):
        self.app.cfg["mode"] = "wapi"
        try:
            with self.assertRaises(tsm.TailscaleError):
                self.app.tailscale.demo_setup({"reset": True})
        finally:
            self.app.cfg["mode"] = "demo"


class TestDiagnosticRedaction(Base):
    def test_redacts_tskey_and_cgnat(self):
        text = "auth tskey-auth-abc123_DEF-xyz and tskey-api-QQQ node 100.64.0.1 peer 100.101.102.103 end 100.127.255.254 lan 192.168.88.1"
        out = v15._scrub_string(text, [])
        self.assertNotIn("tskey-", out)
        for ip in ("100.64.0.1", "100.101.102.103", "100.127.255.254"):
            self.assertNotIn(ip, out)
        self.assertIn("192.168.88.1", out)
        obj = v15._sanitize_obj({"note": "tskey-auth-zzz111", "tailscale_ip": "100.90.1.2"}, [])
        self.assertNotIn("tskey-", json.dumps(obj))
        self.assertNotIn("100.90.1.2", json.dumps(obj))

    def test_exports_redact_tailscale_details(self):
        self.post("/api/tailscale/install", {})
        self.post("/api/tailscale/up", {"method": "auth_key", "auth_key": SECRET_KEY})
        diag = self.get("/api/diagnostics/preview").payload
        js = json.dumps(diag["json"])
        md = diag["markdown"]
        self.assertIn("tailscale", diag["json"])
        self.assertNotIn("100.101.102.103", js)
        self.assertIn("[REDACTED-TAILSCALE-IP]", js)
        self.assertNotIn("VerySecret", js + md)
        for path in ("/api/diagnostics/export.json", "/api/diagnostics/export.md"):
            rep = self.get(path)
            raw = rep.raw if rep.raw is not None else json.dumps(rep.payload)
            if isinstance(raw, bytes):
                raw = raw.decode()
            self.assertNotIn("100.101.102.103", raw, path)
            self.assertNotIn("tskey-auth-k", raw, path)


class TestEditionHygiene(unittest.TestCase):
    TEXT = (".py", ".js", ".css", ".html", ".json", ".md", ".sh", ".svg", ".txt", "")

    SKIP_PARTS = {".git", "__pycache__", ".pytest_cache", ".venv", "desktop-venv", "dist", "build"}

    def files(self):
        for p in ROOT.rglob("*"):
            if not p.is_file():
                continue
            if self.SKIP_PARTS.intersection(p.parts):
                continue
            if p.suffix.lower() in self.TEXT:
                yield p

    def test_no_specific_downstream_router_mentions_anywhere(self):
        pat = re.compile("rap" + "ture|gt-" + "be" + "98", re.I)
        for p in self.files():
            self.assertIsNone(pat.search(p.read_text(encoding="utf-8", errors="ignore")), str(p.relative_to(ROOT)))

    def test_no_external_cdn(self):
        for name in ("index.html", "style.css", "layouts.css", "tokens.css", "app.js", "layouts.js"):
            txt = (STATIC / name).read_text(encoding="utf-8").replace("http://www.w3.org/2000/svg", "")
            self.assertNotIn("https://cdn", txt)
            self.assertNotRegex(txt, r'(src|href)="https?://')
            self.assertNotIn("@import", txt)

    def test_public_edition_has_no_branding_or_personal_leaks(self):
        branding = json.loads((ROOT / "branding.json").read_text(encoding="utf-8"))
        if branding.get("theme") != "plain":
            self.skipTest("branded edition")
        # Distro names such as Fedora are allowed: install hints name supported systems.
        # The public product name is Liberalis Control Center, so that word is allowed.
        pat = re.compile(r"\bja" + "mes\b|\blane\b|/work" + "space|/ho" + "me|red *" + "hat|dis" + "cord|rap" + "ture|gt-" + "be" + "98", re.I)
        for p in self.files():
            m = pat.search(p.read_text(encoding="utf-8", errors="ignore"))
            self.assertIsNone(m, f"{p.relative_to(ROOT)}: {m.group(0) if m else ''}")
        self.assertFalse((STATIC / "brand" / ("lib" + "eralis-logo.svg")).exists())


if __name__ == "__main__":
    unittest.main()


class TestSimSlotMovedToBands(Base):
    """The SIM slot lock card belongs with the cellular/modem settings, not Passthrough."""

    def js(self):
        return (STATIC / "app.js").read_text(encoding="utf-8")

    @staticmethod
    def func(js, name):
        start = js.index("function " + name + "(")
        nxt = re.compile(r"\n  (?:async )?function \w+\(").search(js, start + 1)
        return js[start:nxt.start() if nxt else len(js)]

    def test_sim_card_lives_on_bands_and_tower_lock(self):
        js = self.js()
        self.assertEqual(js.count('id="simCard"'), 1)
        self.assertIn('id="simCard"', self.func(js, "simCardHtml"))
        bands = self.func(js, "renderBands")
        self.assertIn("simCardHtml(", bands)
        self.assertIn("bindSim()", bands)
        self.assertIn('id="simTarget"', self.func(js, "simCardHtml"))
        self.assertIn('id="simChange"', self.func(js, "simCardHtml"))

    def test_passthrough_has_only_a_one_line_tip(self):
        js = self.js()
        keep = self.func(js, "renderKeep")
        self.assertNotIn('id="simCard"', keep)
        self.assertNotIn("simCardHtml(", keep)
        self.assertNotIn('id="simTarget"', keep)
        self.assertNotIn('id="simChange"', keep)
        self.assertIn("simTipHtml(sim)", keep)
        tip = self.func(js, "simTipHtml")
        self.assertIn("If your modem hunts empty SIM slots in Passthrough mode, lock your active SIM slot under <strong>Bands &amp; Tower Lock</strong>.", tip)
        self.assertIn('id="simTipGo"', tip)
        self.assertIn('$("#simTipGo").onclick = () => navigate("bands");', keep)

    def test_layout_sim_shortcuts_open_bands(self):
        layouts = (STATIC / "layouts.js").read_text(encoding="utf-8")
        qt = [l for l in layouts.splitlines() if 'qt("i-sim", "SIM Slot Lock"' in l]
        self.assertEqual(len(qt), 1)
        self.assertIn('"bands", "Opens the SIM slot lock controls', qt[0])
        self.assertNotIn('"passthrough"', qt[0])
        self.assertIn('act("SIM Slot Lock", "bands", "i-sim")', layouts)
        self.assertNotIn('act("SIM Slot Lock", "passthrough"', layouts)

    def test_sim_api_unchanged_in_demo(self):
        st = self.get("/api/keep").payload
        self.assertIn("sim", st)


class TestDynamicSuncommIp(Base):
    """Every management address follows the configured Suncomm host."""

    @staticmethod
    def func(js, name):
        start = js.index("function " + name + "(")
        nxt = re.compile(r"\n  (?:async )?function \w+\(").search(js, start + 1)
        return js[start:nxt.start() if nxt else len(js)]

    def test_helper_rules(self):
        import keepreach
        self.assertEqual(keepreach.derive_mgmt_addrs("192.168.50.1"), {
            "mgmt_ip": "192.168.50.1", "subnet": "192.168.50.0/24",
            "secondary_ip": "192.168.50.2", "fallback_client_ip": "192.168.50.10"})
        self.assertEqual(keepreach.derive_mgmt_addrs("10.1.2.2")["secondary_ip"], "10.1.2.254")
        self.assertEqual(keepreach.derive_mgmt_addrs("10.1.2.10")["fallback_client_ip"], "10.1.2.20")
        for bad in (None, "", "suncomm.lan", "999.1.1.1"):
            self.assertEqual(keepreach.derive_mgmt_addrs(bad)["mgmt_ip"], "192.168.88.1")

    def test_custom_host_updates_every_api(self):
        r = self.post("/api/settings", {"host": "192.168.50.1"})
        self.assertEqual(r.status, 200, r.payload)
        self.assertEqual(self.app.cfg["host"], "192.168.50.1")
        st = self.get("/api/status").payload
        self.assertEqual(st["host"], "192.168.50.1")
        self.assertEqual(st["mgmt"]["subnet"], "192.168.50.0/24")
        net = self.get("/api/network").payload
        self.assertEqual(net["ip_passthrough"]["lan_ip"], "192.168.50.1")
        ov = self.get("/api/overview").payload
        self.assertEqual(ov["host"], "192.168.50.1 (Demo)")
        for path in ("/api/tailscale/status", "/api/tailscale/preflight"):
            ts = self.get(path).payload
            self.assertEqual(ts["default_subnet"], "192.168.50.0/24", path)
            self.assertEqual(ts["mgmt_ip"], "192.168.50.1", path)
        keep = self.get("/api/keep").payload
        self.assertEqual(keep["mgmt_ip"], "192.168.50.1")
        self.assertEqual(keep["asus_secondary"], "192.168.50.2")
        self.assertEqual(keep["defaults"]["asus_ip"], "192.168.50.2")
        self.assertEqual(keep["subnet"], "192.168.50.0/24")
        self.assertEqual(keep["fallback_client_ip"], "192.168.50.10")
        blob = json.dumps(keep)
        self.assertNotIn("192.168.88.", blob)
        self.assertIn("192.168.50.10", " ".join(keep["recovery_steps"]))
        merlin = self.get("/api/keep/merlin").payload
        self.assertEqual(merlin["mgmt_ip"], "192.168.50.1")
        self.assertEqual(merlin["asus_secondary"], "192.168.50.2")
        self.assertIn("192.168.50.2", merlin["script"])
        self.assertNotIn("192.168.88.", merlin["script"])

    def test_custom_host_case_b_probe_and_scripts(self):
        self.post("/api/settings", {"host": "192.168.50.1"})
        self.post("/api/keep/demo-scenario", {"scenario": "case_b"})
        rep = self.post("/api/keep/probe", {}).payload["report"]
        self.assertEqual(rep["analysis"]["case"], "B", rep["analysis"])
        plan = rep["case_b_plan"]
        self.assertTrue(plan["available"], plan)
        self.assertEqual(plan["mgmt_ip"], "192.168.50.1")
        self.assertIn("192.168.50.1", " ".join(plan["changes"]))
        import keepreach
        script = keepreach.build_case_b_apply_script(plan, 180)
        self.assertIn("ip addr add 192.168.50.1/24", script)
        self.assertNotIn("192.168.88.1", script)
        # v1.6.2: automated Case B preview is refused server-side.
        prev = self.post("/api/keep/caseb/preview", {})
        self.assertEqual(prev.status, 400)
        self.assertIn("disabled in this release", prev.payload["error"])

    def test_host_via_config_endpoint_and_reset(self):
        self.post("/api/config", {"host": "10.20.30.2"})
        keep = self.get("/api/keep").payload
        self.assertEqual(keep["mgmt_ip"], "10.20.30.2")
        self.assertEqual(keep["asus_secondary"], "10.20.30.254")
        self.post("/api/settings", {"host": "192.168.88.1"})
        self.assertEqual(self.get("/api/tailscale/status").payload["default_subnet"], "192.168.88.0/24")

    def test_tailscale_default_advertised_subnet_follows_host(self):
        self.post("/api/settings", {"host": "192.168.50.1"})
        self.post("/api/tailscale/install", {})
        r = self.post("/api/tailscale/up", {"method": "login_url", "advertise_enabled": True, "advertise_subnet": ""})
        self.assertEqual(r.status, 200, r.payload)
        self.assertIn("--advertise-routes=192.168.50.0/24", "\n".join(self.app.tailscale.demo.commands))

    def test_frontend_snippets_are_dynamic(self):
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        self.assertIn("function deriveSuncommAddrs(", js)
        builder = self.func(js, "buildKeepSnippets")
        self.assertNotIn("192.168.88.", builder)
        section = self.func(js, "reachSectionHtml")
        self.assertNotIn("192.168.88.", section)
        self.assertIn("buildKeepSnippets(addrs)", section)
        for needle in ("addrs.mgmt_ip", "addrs.secondary_ip", "addrs.subnet", "addrs.fallback_client_ip"):
            self.assertIn(needle, builder)
        self.assertNotIn("192.168.88.1 goes away", js)
        self.assertNotIn("until 192.168.88.1 answers", js)
        self.assertIn("tsDefaultSubnet", js)
        self.assertIn("subnetEdited", js)

    def test_frontend_helper_matches_python(self):
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        src = self.func(js, "deriveSuncommAddrs")
        hosts = ["192.168.50.1", "192.168.88.1", "10.0.0.2", "10.0.0.10", "suncomm.lan", "", "192.168.50.1:80"]
        out = subprocess.run([node, "-e", src + "\nconsole.log(JSON.stringify(" + json.dumps(hosts) + ".map(deriveSuncommAddrs)))"],
                             capture_output=True, text=True, check=True).stdout
        import keepreach
        self.assertEqual(json.loads(out), [keepreach.derive_mgmt_addrs(h) for h in hosts])
        snippet = subprocess.run([node, "-e", src + "\n" + self.func(js, "buildKeepSnippets") +
                                  "\nconsole.log(JSON.stringify(buildKeepSnippets(deriveSuncommAddrs('192.168.50.1'))))"],
                                 capture_output=True, text=True, check=True).stdout
        snips = json.loads(snippet)
        self.assertIn("ip addr add 192.168.50.2/24", snips["merlin"])
        self.assertIn("SNAT --to-source 192.168.50.2", snips["merlin"])
        self.assertIn("ipaddr='192.168.50.2'", snips["openwrt"])
        self.assertIn("Destination: 192.168.50.0/24", snips["pfsense"])
        self.assertIn("192.168.50.10 / 255.255.255.0", snips["direct"])
        for v in snips.values():
            self.assertNotIn("192.168.88.", v)


class TestCarrierApnPresets(Base):
    LABELS = ("T-Mobile", "AT&T", "Verizon", "Visible", "Mint", "US Mobile", "FirstNet", "Boost / Dish", "Google Fi", "Custom APN")

    def test_presets_in_ui(self):
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        self.assertIn("Carrier Quick-Fill Presets", js)
        self.assertIn("apnPresetsHtml()", js)
        block = js.split("const APN_PRESETS = [", 1)[1].split("];", 1)[0]
        for label in self.LABELS[:-1]:
            self.assertIn(label, block)
        self.assertIn("Custom APN", js)
        for apn in ("fast.t-mobile.com", "fbb.home", "broadband", "nxtgenphone", "vzwinternet", "vsblinternet",
                    "Wholesale", "pwg", "ereseller", "firstnet-broadband", "internet", "h2g2"):
            self.assertIn('apn: "' + apn + '"', block)
        # Presets only fill the form; adding still needs the Add APN click.
        bind = js.split("function bindApnPresets()", 1)[1].split("\n  }\n", 1)[0]
        self.assertNotIn("/api/network/apn", bind)
        self.assertIn("val.focus()", bind)

    def test_server_presets_and_plmn_map(self):
        labels = [p["label"] for p in self.get("/api/status").payload["apn_presets"]]
        for label in self.LABELS[:-1]:
            self.assertTrue(any(label in x for x in labels), label)
        for plmn, name in (("310410", "AT&T"), ("310280", "AT&T"), ("310380", "AT&T"), ("313100", "FirstNet"),
                           ("311480", "Verizon"), ("310260", "T-Mobile US"), ("310240", "T-Mobile US"),
                           ("310160", "T-Mobile US"), ("310490", "T-Mobile US"), ("313340", "Dish 5G"),
                           ("302720", "Rogers"), ("302610", "Bell"), ("302220", "Telus")):
            self.assertEqual(ui.PLMN_MAP.get(plmn), name, plmn)

    def test_add_att_and_verizon_apn_in_demo(self):
        for name, apn in (("AT&T Broadband / 5G Data", "broadband"), ("Verizon 5G / LTE", "vzwinternet")):
            r = self.post("/api/network/apn", {"action": "add", "name": name, "apn": apn})
            self.assertEqual(r.status, 200, r.payload)
            self.assertTrue(r.payload.get("ok", True), r.payload)
        apns = self.get("/api/network").payload["apns"]
        got = {(a["name"], a["apn"]) for a in apns}
        self.assertIn(("AT&T Broadband / 5G Data", "broadband"), got)
        self.assertIn(("Verizon 5G / LTE", "vzwinternet"), got)
