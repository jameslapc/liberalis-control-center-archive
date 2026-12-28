# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tailscale manager for Suncomm Control Center v1.6.2.

Runs only standard OpenWrt / Tailscale CLI commands on the Suncomm over SSH
(uname, df, nslookup/wget, opkg, /etc/init.d/tailscale, tailscale ...).
No firmware binaries are read or modified.

Safety rules:
- Preflight (architecture, /overlay free space, control-plane reachability) runs
  before every install and every join.
- Install is blocked when /overlay has less than 25 MB free, so the flash is
  never filled and the router cannot be soft-bricked by the package.
- A Tailscale auth key is validated, sent to the router over the encrypted SSH
  session on stdin (never on a command line), never logged, never written to
  settings or disk on this computer, and never returned in any API response.
"""
from __future__ import annotations

import ipaddress
import json
import re

import keepreach
import shlex
import threading
from typing import Any, Callable

MIN_OVERLAY_FREE_KB = 25 * 1024
MIN_TMP_FREE_KB = 32 * 1024
SUPPORTED_ARCHES = ("aarch64", "armv7l", "x86_64")
CONTROL_HOST = "login.tailscale.com"
MGMT_IP = "192.168.88.1"
LOGIN_URL_RE = re.compile(r"https://login\.tailscale\.com/[A-Za-z0-9/_\-.?=&#%]+")
AUTH_KEY_RE = re.compile(r"^tskey-auth-[A-Za-z0-9_-]{6,200}$")
TSKEY_ANY_RE = re.compile(r"tskey-[A-Za-z0-9_-]+")

def passthrough_banner(mgmt_ip: str = MGMT_IP) -> str:
    """Passthrough warning naming the configured Suncomm management address."""
    return (
    "IP Passthrough is ON. In Passthrough mode the Suncomm passes WAN traffic straight through and does not "
    "route the home LAN. Tailscale on the Suncomm gives direct remote admin access to the Suncomm (" + mgmt_ip + "). "
    "Reaching the rest of the home LAN requires running a Tailscale subnet router on your downstream router "
    "or on a LAN device instead."
    )


PASSTHROUGH_BANNER = passthrough_banner(MGMT_IP)

# Read-only probe. Every value is printed between markers so it can be parsed safely.
PROBE_SCRIPT = r"""
echo '@@ARCH@@'; uname -m 2>/dev/null
echo '@@DF@@'; df -k /overlay 2>/dev/null || df -k / 2>/dev/null
echo '@@TMP@@'; df -k /tmp 2>/dev/null || true
echo '@@TUN@@'; if [ -c /dev/net/tun ]; then echo YES; else echo NO; fi
echo '@@NET@@'
if command -v wget >/dev/null 2>&1 && wget -q -T 6 -O /dev/null https://login.tailscale.com/ 2>/dev/null; then echo REACH_OK
elif command -v curl >/dev/null 2>&1 && curl -s -m 6 -o /dev/null https://login.tailscale.com/ 2>/dev/null; then echo REACH_OK
elif command -v nc >/dev/null 2>&1 && nc -z -w 5 login.tailscale.com 443 >/dev/null 2>&1; then echo REACH_OK
else echo REACH_FAIL; fi
echo '@@INSTALLED@@'
if command -v tailscale >/dev/null 2>&1; then echo YES; tailscale version 2>/dev/null | head -n 1; else echo NO; fi
echo '@@RUNNING@@'
if pidof tailscaled >/dev/null 2>&1; then echo YES; else echo NO; fi
echo '@@BOOT@@'
if [ -x /etc/init.d/tailscale ] && /etc/init.d/tailscale enabled >/dev/null 2>&1; then echo YES; else echo NO; fi
echo '@@STATUS@@'
if command -v tailscale >/dev/null 2>&1; then tailscale status --json 2>/dev/null; fi
echo '@@PREFS@@'
if command -v tailscale >/dev/null 2>&1; then tailscale debug prefs 2>/dev/null; fi
echo '@@END@@'
"""

INSTALL_SCRIPT = "opkg update 2>&1 && opkg install tailscale 2>&1\n"


def _sections(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    cur = None
    buf: list[str] = []
    for line in (text or "").splitlines():
        m = re.match(r"^@@([A-Z]+)@@\s*$", line.strip())
        if m:
            if cur:
                out[cur] = "\n".join(buf).strip()
            cur = m.group(1)
            buf = []
            continue
        if cur:
            buf.append(line)
    if cur:
        out[cur] = "\n".join(buf).strip()
    return out


def parse_df_available_kb(text: str) -> int | None:
    """Available KiB from 'df -k' output (the 4th column of the data line)."""
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[0] != "Filesystem":
            try:
                return int(parts[3])
            except ValueError:
                continue
    return None


_ALLOWED_SUBNET_RANGES = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)


def validate_subnet(value: Any) -> str:
    s = str(value or "").strip()
    try:
        net = ipaddress.ip_network(s, strict=False)
    except ValueError:
        raise ValueError("Advertise subnet must be a private IPv4 network like 192.168.88.0/24.")
    if net.version != 4:
        raise ValueError("Advertise subnet must be an IPv4 network.")
    if net.prefixlen == 0 or not any(net.subnet_of(allowed) for allowed in _ALLOWED_SUBNET_RANGES):
        raise ValueError("Advertise subnet must be inside a private range (10.0.0.0/8, 172.16.0.0/12, or 192.168.0.0/16). Default route 0.0.0.0/0 and public CIDRs are not allowed.")
    return str(net)


def scrub(text: Any, secrets: list[str] | None = None) -> str:
    out = str(text or "")
    for s in secrets or []:
        if s and len(s) >= 4:
            out = out.replace(s, "[REDACTED-AUTH-KEY]")
    return TSKEY_ANY_RE.sub("[REDACTED-AUTH-KEY]", out)


def _bool(v: Any, default: bool = False) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "on")
    return default


class TailscaleError(Exception):
    def __init__(self, message: str, status: int = 400, extra: dict[str, Any] | None = None):
        super().__init__(message)
        self.status = status
        self.extra = extra or {}


class DemoTailscaleRouter:
    """In-memory model of the Suncomm's OpenWrt shell for --demo mode and tests."""

    def __init__(self) -> None:
        self.arch = "aarch64"
        self.overlay_free_kb = 86 * 1024
        self.tmp_free_kb = 128 * 1024
        self.tun_ok = True
        self.internet = True
        self.installed = False
        self.running = False
        self.boot = True
        self.backend = "NoState"
        self.ip = ""
        self.dns = ""
        self.routes: list[str] = []
        self.accept_dns = False
        self.accept_routes = False
        self.pending_url = ""
        self.commands: list[str] = []   # never contains an auth key
        self._lock = threading.Lock()

    def run(self, script: str, timeout: float = 25.0, stdin_secret: str | None = None) -> dict[str, Any]:
        with self._lock:
            return self._run(script, stdin_secret)

    def _run(self, script: str, secret: str | None) -> dict[str, Any]:
        self.commands.append(scrub(script, [secret] if secret else None)[:400])
        if "@@ARCH@@" in script:
            lines = ["@@ARCH@@", self.arch, "@@DF@@", "Filesystem           1K-blocks      Used Available Use% Mounted on",
                     f"/dev/ubi0_1              131072     {131072 - self.overlay_free_kb}     {self.overlay_free_kb}  34% /overlay",
                     "@@TMP@@", "Filesystem           1K-blocks      Used Available Use% Mounted on",
                     f"tmpfs                    262144     {max(0, 262144 - self.tmp_free_kb)}     {self.tmp_free_kb}  50% /tmp",
                     "@@TUN@@", "YES" if self.tun_ok else "NO",
                     "@@NET@@", "REACH_OK" if self.internet else "REACH_FAIL",
                     "@@INSTALLED@@", "YES" if self.installed else "NO"]
            if self.installed:
                lines.append("1.86.2")
            lines += ["@@RUNNING@@", "YES" if self.running else "NO", "@@BOOT@@", "YES" if self.boot else "NO", "@@STATUS@@"]
            if self.installed:
                st: dict[str, Any] = {"BackendState": self.backend if self.running else "Stopped", "AuthURL": self.pending_url}
                if self.ip:
                    st["Self"] = {"TailscaleIPs": [self.ip, "fd7a:115c:a1e0::1"], "DNSName": self.dns}
                    st["TailscaleIPs"] = [self.ip]
                lines.append(json.dumps(st))
            lines += ["@@PREFS@@"]
            if self.installed:
                lines.append(json.dumps({"CorpDNS": self.accept_dns, "RouteAll": self.accept_routes,
                                         "AdvertiseRoutes": self.routes or None}))
            lines.append("@@END@@")
            return {"status": "ok", "output": "\n".join(lines) + "\n"}
        if "opkg install tailscale" in script:
            self.installed = True
            self.running = True
            self.backend = "NeedsLogin"
            return {"status": "ok", "output": "Downloading https://downloads.example/packages/Packages.gz\n"
                    "Updated list of available packages in /var/opkg-lists/openwrt_core\n"
                    "Installing tailscale (1.86.2) to root...\nConfiguring tailscale.\n"}
        if "tailscale up" in script:
            if not self.installed:
                return {"status": "ok", "output": "sh: tailscale: not found\n"}
            self.running = True
            m = re.search(r"--advertise-routes=(\S+)", script)
            self.routes = [m.group(1)] if m else []
            self.accept_dns = "--accept-dns=true" in script
            self.accept_routes = "--accept-routes=true" in script
            if "--auth-key=file:" in script:
                if not secret:
                    return {"status": "ok", "output": "invalid key: unable to read auth key\n"}
                self._login()
                return {"status": "ok", "output": "Success.\n"}
            if self.backend == "Running":
                return {"status": "ok", "output": ""}
            self.backend = "NeedsLogin"
            self.pending_url = "https://login.tailscale.com/a/demo0example16"
            return {"status": "ok", "output": "\nTo authenticate, visit:\n\n\t" + self.pending_url + "\n\n"}
        if "DEMO_COMPLETE_LOGIN" in script:
            if self.pending_url:
                self._login()
            return {"status": "ok", "output": ""}
        if "tailscale down" in script:
            self.backend = "Stopped"
            return {"status": "ok", "output": ""}
        if "tailscale logout" in script:
            self.backend = "NeedsLogin"
            self.ip = ""
            self.dns = ""
            self.pending_url = ""
            return {"status": "ok", "output": ""}
        if "/etc/init.d/tailscale enable" in script:
            self.boot = True
            return {"status": "ok", "output": ""}
        if "/etc/init.d/tailscale disable" in script:
            self.boot = False
            return {"status": "ok", "output": ""}
        return {"status": "ok", "output": ""}

    def _login(self) -> None:
        self.backend = "Running"
        self.ip = "100.101.102.103"
        self.dns = "suncomm-o8.tailnet-demo.ts.net."
        self.pending_url = ""


class SshRunner:
    """Adapter: sends a script over SSH with SshInspector; an optional secret is appended
    to the script on stdin as a quoted assignment, never placed on a command line."""

    def __init__(self, inspector: Any):
        self.inspector = inspector

    def run(self, script: str, timeout: float = 25.0, stdin_secret: str | None = None) -> dict[str, Any]:
        return self.inspector.run(script, timeout=timeout)


class TailscaleManager:
    def __init__(self, app: Any, passthrough_fn: Callable[[], bool | None], ssh_factory: Callable[[], Any] | None = None):
        self.app = app
        self._passthrough_fn = passthrough_fn
        self._ssh_factory = ssh_factory
        self.demo = DemoTailscaleRouter()
        self._live_login_url = ""
        self._lock = threading.Lock()

    # -- plumbing ------------------------------------------------------------
    def is_demo(self) -> bool:
        return self.app.cfg.get("mode") == "demo"

    def _mgmt(self) -> dict[str, str]:
        """Management addresses derived from the configured Suncomm host (factory default if unset/not IPv4)."""
        return keepreach.derive_mgmt_addrs(self.app.cfg.get("host") or MGMT_IP)

    def _runner(self) -> Any:
        if self._ssh_factory:
            return self._ssh_factory()
        if self.is_demo():
            return self.demo
        import suncomm_ui as ui  # local import avoids a cycle at module load
        cfg = self.app.cfg
        host = str(cfg.get("host") or "192.168.88.1")
        return SshRunner(ui.SshInspector(host, int(cfg.get("ssh_port", 22)), cfg.get("ssh_user", "root"),
                                         cfg.get("password", ""), cfg.get("ssh_key", "")))

    def passthrough_on(self) -> bool | None:
        try:
            return self._passthrough_fn()
        except Exception:
            return None

    def _probe(self) -> dict[str, Any]:
        res = self._runner().run(PROBE_SCRIPT, timeout=30)
        if res.get("status") != "ok":
            reason = {"no_credentials": "No stored router password or SSH key. Add one on the Connection page.",
                      "refused": "SSH login was refused.",
                      "unreachable": "The router could not be reached over SSH."}.get(res.get("status"), "SSH failed.")
            return {"ssh_ok": False, "ssh_detail": reason}
        sec = _sections(res.get("output", ""))
        status: dict[str, Any] = {}
        prefs: dict[str, Any] = {}
        try:
            status = json.loads(sec.get("STATUS") or "{}")
        except ValueError:
            status = {}
        try:
            prefs = json.loads(sec.get("PREFS") or "{}")
        except ValueError:
            prefs = {}
        inst_lines = (sec.get("INSTALLED") or "").splitlines()
        return {
            "ssh_ok": True,
            "arch": (sec.get("ARCH") or "").strip(),
            "overlay_free_kb": parse_df_available_kb(sec.get("DF") or ""),
            "tmp_free_kb": parse_df_available_kb(sec.get("TMP") or ""),
            "tun_ok": (sec.get("TUN") or "").strip() == "YES",
            "internet": (sec.get("NET") or "").strip() == "REACH_OK",
            "installed": bool(inst_lines) and inst_lines[0].strip() == "YES",
            "version": inst_lines[1].strip() if len(inst_lines) > 1 else "",
            "running": (sec.get("RUNNING") or "").strip() == "YES",
            "boot": (sec.get("BOOT") or "").strip() == "YES",
            "status": status if isinstance(status, dict) else {},
            "prefs": prefs if isinstance(prefs, dict) else {},
        }

    # -- preflight -----------------------------------------------------------
    def preflight(self, probe: dict[str, Any] | None = None) -> dict[str, Any]:
        p = probe if probe is not None else self._probe()
        pt = self.passthrough_on()
        checks: list[dict[str, Any]] = []
        if not p.get("ssh_ok"):
            for cid, label in (("arch", "Architecture"), ("flash", "Flash / overlay free space"),
                               ("ram", "RAM / /tmp free space"), ("tun", "Kernel TUN device (/dev/net/tun)"),
                               ("internet", "Internet / Tailscale control plane")):
                checks.append({"id": cid, "label": label, "state": "unknown", "detail": p.get("ssh_detail", "SSH unavailable.")})
            install_allowed = False
            join_allowed = False
        else:
            arch = p.get("arch") or ""
            if arch in SUPPORTED_ARCHES:
                checks.append({"id": "arch", "label": "Architecture", "state": "pass",
                               "detail": f"uname -m reports {arch}, a supported OpenWrt architecture."})
            else:
                checks.append({"id": "arch", "label": "Architecture", "state": "block",
                               "detail": f"uname -m reports {arch or 'nothing'}, which is not a known supported architecture "
                                         "(aarch64, armv7l, x86_64). Automatic install is blocked."})
            free = p.get("overlay_free_kb")
            if free is None:
                checks.append({"id": "flash", "label": "Flash / overlay free space", "state": "block",
                               "detail": "Could not read df -k /overlay. Automatic install is blocked to protect the flash."})
            elif free < MIN_OVERLAY_FREE_KB:
                checks.append({"id": "flash", "label": "Flash / overlay free space", "state": "block",
                               "detail": f"Only {free / 1024:.1f} MB free on /overlay. The tailscale package needs at least 25 MB. "
                                         "Automatic install is blocked so /overlay is never filled, which could soft-brick the router. "
                                         "Free space first, or use the smaller tailscale-combined build manually if you know what you are doing."})
            else:
                checks.append({"id": "flash", "label": "Flash / overlay free space", "state": "pass",
                               "detail": f"{free / 1024:.1f} MB free on /overlay (25 MB required)."})
            tmp_free = p.get("tmp_free_kb")
            if tmp_free is None:
                checks.append({"id": "ram", "label": "RAM / /tmp free space", "state": "block",
                               "detail": "Could not read df -k /tmp. Automatic install is blocked because opkg downloads into RAM."})
            elif tmp_free < MIN_TMP_FREE_KB:
                checks.append({"id": "ram", "label": "RAM / /tmp free space", "state": "block",
                               "detail": f"Only {tmp_free / 1024:.1f} MB free on /tmp (32 MB required for opkg download/extract)."})
            else:
                checks.append({"id": "ram", "label": "RAM / /tmp free space", "state": "pass",
                               "detail": f"{tmp_free / 1024:.1f} MB free on /tmp (32 MB required)."})
            if p.get("tun_ok"):
                checks.append({"id": "tun", "label": "Kernel TUN device (/dev/net/tun)", "state": "pass",
                               "detail": "/dev/net/tun is present (kmod-tun available)."})
            else:
                checks.append({"id": "tun", "label": "Kernel TUN device (/dev/net/tun)", "state": "block",
                               "detail": "/dev/net/tun is missing. tailscaled requires kmod-tun matching this router kernel."})
            if p.get("internet"):
                checks.append({"id": "internet", "label": "Internet / Tailscale control plane", "state": "pass",
                               "detail": f"{CONTROL_HOST} is reachable."})
            else:
                checks.append({"id": "internet", "label": "Internet / Tailscale control plane", "state": "block",
                               "detail": f"{CONTROL_HOST} could not be reached. Check the internet connection and DNS."})
            install_allowed = all(c["state"] == "pass" for c in checks)
            join_allowed = bool(p.get("internet"))
        free = p.get("overlay_free_kb")
        return {
            "ok": True,
            "mode": "demo" if self.is_demo() else "live",
            "checks": checks,
            "install_allowed": install_allowed,
            "join_allowed": join_allowed,
            "arch": p.get("arch"),
            "overlay_free_mb": round(free / 1024, 1) if isinstance(free, int) else None,
            "min_overlay_free_mb": 25,
            "passthrough_on": pt,
            "passthrough_banner": pt is True,
            "passthrough_banner_text": passthrough_banner(self._mgmt()["mgmt_ip"]) if pt is True else "",
            "mgmt_ip": self._mgmt()["mgmt_ip"],
            "default_subnet": self._mgmt()["subnet"],
        }

    # -- status --------------------------------------------------------------
    def status(self) -> dict[str, Any]:
        p = self._probe()
        pre = self.preflight(p)
        st = p.get("status") or {}
        prefs = p.get("prefs") or {}
        self_ = st.get("Self") if isinstance(st.get("Self"), dict) else {}
        ips = self_.get("TailscaleIPs") or st.get("TailscaleIPs") or []
        ip4 = next((x for x in ips if isinstance(x, str) and ":" not in x), "")
        backend = str(st.get("BackendState") or ("NoState" if p.get("installed") else "NotInstalled"))
        logged_in = backend == "Running" or (bool(ip4) and backend not in ("NeedsLogin", "NeedsMachineAuth"))
        routes = prefs.get("AdvertiseRoutes") or []
        if not isinstance(routes, list):
            routes = []
        login_url = ""
        if backend == "NeedsLogin":
            login_url = str(st.get("AuthURL") or "") or self._live_login_url
            if login_url and not LOGIN_URL_RE.fullmatch(login_url):
                login_url = ""
        return {
            "ok": True,
            "mode": "demo" if self.is_demo() else "live",
            "ssh_ok": bool(p.get("ssh_ok")),
            "ssh_detail": p.get("ssh_detail", ""),
            "installed": bool(p.get("installed")),
            "version": p.get("version", ""),
            "service_running": bool(p.get("running")),
            "logged_in": bool(logged_in and p.get("installed")),
            "backend_state": backend,
            "tailscale_ip": ip4 if logged_in else "",
            "magicdns": str(self_.get("DNSName") or "").rstrip("."),
            "subnet_routes": [str(r) for r in routes],
            "start_on_boot": bool(p.get("boot")),
            "accept_dns": bool(prefs.get("CorpDNS", False)),
            "accept_routes": bool(prefs.get("RouteAll", False)),
            "login_url": login_url,
            "passthrough_on": pre["passthrough_on"],
            "preflight": pre,
            "mgmt_ip": self._mgmt()["mgmt_ip"],
            "default_subnet": self._mgmt()["subnet"],
        }

    # -- actions -------------------------------------------------------------
    def install(self, body: dict[str, Any]) -> dict[str, Any]:
        dry = _bool(body.get("dry_run"), False)
        pre = self.preflight()
        if dry:
            return {"ok": True, "dry_run": True, "install_allowed": pre["install_allowed"],
                    "commands": ["opkg update", "opkg install tailscale"],
                    "message": "Dry run only. Nothing was installed.", "preflight": pre}
        if not pre["install_allowed"]:
            blocked = [c["detail"] for c in pre["checks"] if c["state"] != "pass"]
            raise TailscaleError("Install blocked by the preflight safety checks. " + " ".join(blocked), 409,
                                 {"preflight": pre})
        res = self._runner().run(INSTALL_SCRIPT, timeout=240)
        out = scrub(res.get("output", ""))[-4000:]
        if res.get("status") != "ok":
            raise TailscaleError("Install did not finish: " + scrub(res.get("detail") or res.get("status")), 502,
                                 {"output": out})
        st = self.status()
        return {"ok": True, "dry_run": False, "installed": st["installed"], "output": out,
                "message": "Tailscale installed." if st["installed"] else "opkg finished, but tailscale was not found afterwards.",
                "status": st}

    def _up_flags(self, body: dict[str, Any]) -> tuple[list[str], str]:
        flags = ["--accept-dns=" + ("true" if _bool(body.get("accept_dns"), False) else "false"),
                 "--accept-routes=" + ("true" if _bool(body.get("accept_routes"), False) else "false")]
        subnet = ""
        if _bool(body.get("advertise_enabled"), False) or str(body.get("advertise_subnet") or "").strip():
            subnet = validate_subnet(body.get("advertise_subnet") or self._mgmt()["subnet"])
            flags.append("--advertise-routes=" + subnet)
        else:
            flags.append("--advertise-routes=")
        return flags, subnet

    def up(self, body: dict[str, Any]) -> dict[str, Any]:
        key = body.get("auth_key")
        key = key.strip() if isinstance(key, str) else ""
        method = str(body.get("method") or ("auth_key" if key else "login_url"))
        if method not in ("login_url", "auth_key"):
            raise TailscaleError("Unknown join method.")
        if method == "auth_key":
            if not key:
                raise TailscaleError("Enter a Tailscale auth key, or use the interactive login URL.")
            if not AUTH_KEY_RE.match(key):
                # Never echo the supplied value.
                raise TailscaleError("That does not look like a Tailscale auth key (it should start with tskey-auth-).")
        flags, subnet = self._up_flags(body)
        st0 = self.status()
        if not st0["installed"]:
            raise TailscaleError("Tailscale is not installed yet. Run Install / Update first.", 409)
        pre = st0["preflight"]
        if not pre["join_allowed"]:
            raise TailscaleError("Join blocked: the Tailscale control plane is not reachable.", 409, {"preflight": pre})
        boot = body.get("start_on_boot")
        runner = self._runner()
        flag_s = " ".join(shlex.quote(f) for f in flags)
        if method == "auth_key":
            # The key travels only inside the SSH stdin stream, is written to a root-only
            # tmpfs file on the router, used via file:, and removed immediately.
            script = ("umask 077\n"
                      "trap 'rm -f /tmp/suncomm-ts-authkey' EXIT HUP INT TERM\n"
                      "TS_KEY=" + shlex.quote(key) + "\n"
                      "printf '%s' \"$TS_KEY\" > /tmp/suncomm-ts-authkey\n"
                      "unset TS_KEY\n"
                      f"tailscale up --auth-key=file:/tmp/suncomm-ts-authkey {flag_s} 2>&1\n"
                      "rc=$?\n"
                      "rm -f /tmp/suncomm-ts-authkey\n"
                      "exit $rc\n")
            res = runner.run(script, timeout=90, stdin_secret=key)
        else:
            script = (f"tailscale up {flag_s} >/tmp/suncomm-ts-up.log 2>&1 &\n"
                      "sleep 4\n"
                      "cat /tmp/suncomm-ts-up.log 2>/dev/null\n")
            res = runner.run(script, timeout=40)
        out = scrub(res.get("output", ""), [key] if key else None)
        if isinstance(boot, bool) and st0["installed"]:
            runner.run("/etc/init.d/tailscale " + ("enable" if boot else "disable") + " 2>&1\n")
        if res.get("status") != "ok":
            raise TailscaleError("Join did not finish: " + scrub(res.get("detail") or res.get("status"), [key] if key else None), 502)
        m = LOGIN_URL_RE.search(out)
        if m and method == "login_url":
            self._live_login_url = m.group(0)
        st = self.status()
        if method == "login_url" and not st["login_url"] and m:
            st["login_url"] = m.group(0)
        warn = ""
        if subnet and st["passthrough_on"] is True:
            warn = ("Passthrough is ON: the Suncomm does not route the home LAN, so advertising " + subnet +
                    " from the Suncomm will not make the home LAN reachable. Run a subnet router on your downstream router or a LAN device instead.")
        msg = ("Joined the tailnet." if st["logged_in"] else
               "Open the login URL to approve this router in your tailnet." if st["login_url"] else
               "Join started. Refresh the status in a few seconds.")
        resp = {"ok": True, "method": method, "message": msg, "login_url": st["login_url"] if method == "login_url" else "",
                "output": out[-2000:], "warning": warn, "status": st}
        key = ""
        return resp

    def down(self, body: dict[str, Any]) -> dict[str, Any]:
        if not _bool(body.get("confirm"), False):
            raise TailscaleError("Disconnect needs confirmation.")
        res = self._runner().run("tailscale down 2>&1\n")
        if res.get("status") != "ok":
            raise TailscaleError("Disconnect failed.", 502)
        return {"ok": True, "message": "Tailscale disconnected. The router stays logged in.", "status": self.status()}

    def logout(self, body: dict[str, Any]) -> dict[str, Any]:
        if not _bool(body.get("confirm"), False):
            raise TailscaleError("Logout needs confirmation.")
        res = self._runner().run("tailscale logout 2>&1\n")
        if res.get("status") != "ok":
            raise TailscaleError("Logout failed.", 502)
        self._live_login_url = ""
        return {"ok": True, "message": "Logged out of the tailnet.", "status": self.status()}

    def demo_setup(self, body: dict[str, Any]) -> dict[str, Any]:
        if not self.is_demo():
            raise TailscaleError("Demo controls exist only in demo mode.")
        d = self.demo
        if "arch" in body:
            d.arch = re.sub(r"[^A-Za-z0-9_]", "", str(body["arch"]))[:32]
        if "overlay_free_mb" in body:
            try:
                d.overlay_free_kb = max(0, int(float(body["overlay_free_mb"]) * 1024))
            except (TypeError, ValueError):
                raise TailscaleError("overlay_free_mb must be a number.")
        if "tmp_free_mb" in body:
            try:
                d.tmp_free_kb = max(0, int(float(body["tmp_free_mb"]) * 1024))
            except (TypeError, ValueError):
                raise TailscaleError("tmp_free_mb must be a number.")
        if "tun_ok" in body:
            d.tun_ok = _bool(body["tun_ok"], True)
        if "internet" in body:
            d.internet = _bool(body["internet"], True)
        if "installed" in body:
            d.installed = _bool(body["installed"])
            if not d.installed:
                d.running = False
                d.backend = "NoState"
                d.ip = ""
        if _bool(body.get("complete_login"), False):
            d.run("DEMO_COMPLETE_LOGIN")
        if _bool(body.get("reset"), False):
            self.demo = DemoTailscaleRouter()
        return {"ok": True, "status": self.status()}
