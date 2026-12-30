# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
"""
Keep Suncomm reachable (liberalis-control-center v1.2.0): pure helpers.

Written from scratch with general networking / OpenWrt knowledge. No third-party code.
No I/O with routers happens here; suncomm_ui.py wires these helpers to /wapi and the demo.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Any

MGMT_DEFAULT_IP = "192.168.88.1"
ASUS_SECONDARY_DEFAULT = "192.168.88.2"
ASUS_PREFIX_DEFAULT = 24
ROLLBACK_SECONDS_DEFAULT = 180
ROLLBACK_SECONDS_RANGE = (60, 900)

SUNCOMM_BACKUP_DIR = "/tmp/suncomm-keep-backup"
SUNCOMM_CONFIRM_FILE = "/tmp/suncomm-keep-confirmed"
SUNCOMM_TAG = "suncomm_keep"


def derive_mgmt_addrs(host: Any) -> dict[str, str]:
    """Derive the Suncomm management addresses from the configured host.

    Falls back to the factory default 192.168.88.1 when host is unset or not an IPv4 address.
      mgmt_ip            = a.b.c.d          (e.g. 192.168.50.1)
      subnet             = a.b.c.0/24       (e.g. 192.168.50.0/24)
      secondary_ip       = a.b.c.2          (a.b.c.254 when d == 2)
      fallback_client_ip = a.b.c.10         (a.b.c.20 when d == 10)
    """
    s = str(host if host is not None else "").strip()
    if s.startswith("[") and "]" in s:
        s = ""
    elif s.count(":") == 1:
        s = s.split(":", 1)[0].strip()
    octets = None
    if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", s):
        try:
            ipaddress.IPv4Address(s)
            octets = [int(x) for x in s.split(".")]
        except ValueError:
            octets = None
    if octets is None:
        octets = [192, 168, 88, 1]
    a, b, c, d = octets
    base = f"{a}.{b}.{c}"
    return {
        "mgmt_ip": f"{base}.{d}",
        "subnet": f"{base}.0/24",
        "secondary_ip": f"{base}." + ("254" if d == 2 else "2"),
        "fallback_client_ip": f"{base}." + ("20" if d == 10 else "10"),
    }


def parse_ipv4(value: Any, what: str = "address") -> ipaddress.IPv4Address:
    s = str(value if value is not None else "").strip()
    if not re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", s):
        raise ValueError(f"Invalid {what}: use four numbers separated by dots, e.g. 192.168.88.2.")
    try:
        return ipaddress.IPv4Address(s)
    except ValueError as exc:
        raise ValueError(f"Invalid {what}: {s}") from exc


def parse_prefix(value: Any, what: str = "prefix") -> int:
    s = str(value if value is not None else "").strip().lstrip("/")
    if not re.fullmatch(r"\d{1,2}", s):
        raise ValueError(f"Invalid {what}: use a number from 8 to 30.")
    n = int(s)
    if not 8 <= n <= 30:
        raise ValueError(f"Invalid {what}: use a number from 8 to 30.")
    return n


def make_network(addr: Any, prefix: Any, what: str = "subnet") -> ipaddress.IPv4Network:
    ip = parse_ipv4(addr, what + " address")
    p = parse_prefix(prefix, what + " prefix")
    net = ipaddress.IPv4Network(f"{ip}/{p}", strict=False)
    if ip == net.network_address or ip == net.broadcast_address:
        raise ValueError(f"Invalid {what}: {ip}/{p} is the network or broadcast address.")
    if ip.is_multicast or ip.is_unspecified or ip.is_loopback or ip.is_reserved:
        raise ValueError(f"Invalid {what}: {ip} is not a usable unicast address.")
    return net


def validate_keep_settings(asus_ip: Any = ASUS_SECONDARY_DEFAULT, prefix: Any = ASUS_PREFIX_DEFAULT,
                           asus_lan_ip: Any = None, asus_lan_prefix: Any = None,
                           mgmt_ip: Any = MGMT_DEFAULT_IP) -> dict[str, Any]:
    """Validate the secondary address on the ASUS and (if given) the ASUS LAN for overlap."""
    mgmt = parse_ipv4(mgmt_ip, "Suncomm management address")
    sec = parse_ipv4(asus_ip, "ASUS secondary address")
    pfx = parse_prefix(prefix, "management subnet prefix")
    net = ipaddress.IPv4Network(f"{mgmt}/{pfx}", strict=False)
    if sec not in net:
        raise ValueError(f"The ASUS secondary address {sec} is not in the Suncomm management subnet {net}.")
    if sec == mgmt:
        raise ValueError(f"The ASUS secondary address must not be the Suncomm address {mgmt}.")
    if sec in (net.network_address, net.broadcast_address):
        raise ValueError(f"{sec}/{pfx} is the network or broadcast address.")
    out: dict[str, Any] = {
        "mgmt_ip": str(mgmt), "asus_ip": str(sec), "prefix": pfx,
        "mgmt_net": str(net), "netmask": str(net.netmask),
        "asus_lan": None, "overlap_checked": False,
    }
    if asus_lan_ip not in (None, ""):
        lan_net = make_network(asus_lan_ip, asus_lan_prefix if asus_lan_prefix not in (None, "") else 24, "ASUS LAN")
        if lan_net.overlaps(net):
            raise ValueError(f"The ASUS LAN {lan_net} overlaps the Suncomm management subnet {net}. "
                             "The two subnets must be different.")
        out["asus_lan"] = str(lan_net)
        out["overlap_checked"] = True
    return out


# ---------------------------------------------------------------------------
# Redaction
# ---------------------------------------------------------------------------

_UCI_SECRET_RE = re.compile(
    r"^(\s*[\w.\-\[\]@]*\.?(?:password|passwd|key|psk|secret|private_key|preshared_key|token|pin|sae_password)\s+)(?:'[^']*'|\"[^\"]*\"|\S+)\s*$",
    re.I | re.M)
_KV_SECRET_RE = re.compile(
    r"((?:password|passwd|pwd|psk|secret|token|private_key|preshared_key|key)\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;]+)", re.I)
# "pass" must not match "passthrough_on" (v1.2.0 redacted that status flag by mistake).
_SECRET_KEY_RE = re.compile(r"(pass(?!through)|passwd|pwd|psk|secret|key|token|sid$|session|pin|puk)", re.I)
_ID_KEY_RE = re.compile(r"(imei|iccid|imsi|serial|^sn$|mac|cell_id|msisdn|phone|magicdns)", re.I)
_TSKEY_RE = re.compile(r"tskey-[A-Za-z0-9_-]+")
_TS_CGNAT_RE = re.compile(r"\b100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}\b")
_TS_MAGICDNS_RE = re.compile(r"\b[A-Za-z0-9-]+\.[A-Za-z0-9-]+\.ts\.net\b", re.I)
_IMEI_RE = re.compile(r"\b\d{15,16}\b")
_ICCID_RE = re.compile(r"\b89\d{17,18}[fF]?\b")
_PHONE_E164_RE = re.compile(r"(?<!\w)\+\d{10,15}\b")
_PHONE_FMT_RE = re.compile(r"(?<!\w)(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}\b")
_MAC_RE = re.compile(r"\b(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b")
# Spaced international numbers, e.g. "+44 20 7946 0958" or "+1 573 555 1234".
_PHONE_INTL_SPACED_RE = re.compile(r"(?<![\w+])\+\d{1,3}(?:[\s.-]+\(?\d{1,5}\)?){2,5}(?!\w)")
# Dashed MAC addresses, e.g. "aa-bb-cc-dd-ee-ff" (case-insensitive).
_MAC_DASH_RE = re.compile(r"(?<![\w-])(?:[0-9A-Fa-f]{2}-){5}[0-9A-Fa-f]{2}(?![\w-])", re.I)
_IPV4_RE = re.compile(r"\b(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})\b")
_IPV6_LOOSE_RE = re.compile(r"(?<![\w:.])[0-9A-Fa-f]{1,4}(?::[0-9A-Fa-f]{0,4}){3,}(?![\w:.])")
_IPV6_RE = re.compile(r"(?<![\w:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?:/\d{1,3})?(?![\w:])")
_CELL_ID_KV_RE = re.compile(r"(\bcell(?:_?id)?\s*(?:[=:]|\bis\b)\s*)([0-9A-Fa-f]{4,16})\b", re.I)
_CELL_ID_ARROW_RE = re.compile(r"(\bcell(?:\s+id)?\s+(?:changed\s+)?)([0-9A-Fa-f]{4,16})(\s*(?:→|->)\s*)([0-9A-Fa-f]{4,16})\b", re.I)


def redact_text(text: Any, extra_secrets: list[str] | None = None) -> str:
    """Unified sanitizer: redacts passwords/keys, auth keys, CGNAT addresses,
    IMEI/IMEISV, ICCID, phone numbers, MAC addresses, Cell IDs, and public IPv4/IPv6."""
    s = "" if text is None else str(text)
    s = _TSKEY_RE.sub("[REDACTED-TAILSCALE-KEY]", s)
    s = _TS_CGNAT_RE.sub("[REDACTED-TAILSCALE-IP]", s)
    s = _TS_MAGICDNS_RE.sub("[REDACTED-MAGICDNS]", s)
    for sec in extra_secrets or []:
        if sec and len(sec) >= 3:
            s = s.replace(sec, "[redacted]")
    s = _UCI_SECRET_RE.sub(lambda m: m.group(1) + "'[redacted]'", s)
    s = _KV_SECRET_RE.sub(lambda m: m.group(1) + "[redacted]", s)
    s = _ICCID_RE.sub("[redacted-iccid]", s)
    s = _IMEI_RE.sub("[redacted-imei]", s)
    s = _PHONE_E164_RE.sub("[redacted-phone]", s)
    s = _PHONE_FMT_RE.sub("[redacted-phone]", s)
    s = _PHONE_INTL_SPACED_RE.sub("[redacted-phone]", s)
    s = _MAC_RE.sub("[redacted-mac]", s)
    s = _MAC_DASH_RE.sub("[redacted-mac]", s)
    s = _CELL_ID_ARROW_RE.sub(lambda m: m.group(1) + "[redacted-cell-id]" + m.group(3) + "[redacted-cell-id]", s)
    s = _CELL_ID_KV_RE.sub(lambda m: m.group(1) + "[redacted-cell-id]", s)

    def v4(m: re.Match[str]) -> str:
        full = m.group(0)
        if any(int(x) > 255 for x in m.groups()):
            return full
        ip = ipaddress.IPv4Address(full)
        if ip.is_global and not ip.is_multicast:
            return "[redacted-public-ip]"
        return full

    s = _IPV4_RE.sub(v4, s)

    def v6(m: re.Match[str]) -> str:
        tok = m.group(0)
        base = tok.split("/")[0]
        try:
            ip = ipaddress.IPv6Address(base)
        except ValueError:
            return tok
        if ip.is_global:
            return "[redacted-public-ipv6]"
        # Link-local / unique-local kept only as a marker: interface IDs can embed a MAC.
        return "[ipv6]"

    s = _IPV6_RE.sub(v6, s)
    # Malformed colon-separated hex tokens (e.g. 9 groups, seen in the real netstat output)
    # are not valid IPv6, but can still carry a public prefix. Redact global-looking ones.
    s = _IPV6_LOOSE_RE.sub(lambda m: "[redacted-ipv6-like]" if m.group(0).lower().startswith(("2", "3")) else m.group(0), s)
    return s


def redact_obj(obj: Any, extra_secrets: list[str] | None = None) -> Any:
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            ks = str(k)
            if _SECRET_KEY_RE.search(ks) or _ID_KEY_RE.search(ks):
                out[ks] = "[redacted]" if v not in (None, "", [], {}) else v
            else:
                out[ks] = redact_obj(v, extra_secrets)
        return out
    if isinstance(obj, list):
        return [redact_obj(v, extra_secrets) for v in obj]
    if isinstance(obj, str):
        return redact_text(obj, extra_secrets)
    return obj


# ---------------------------------------------------------------------------
# Read-only probe: demo/router-shell inspection script and parsing
# ---------------------------------------------------------------------------

KEEP_PROBE_SCRIPT = r"""
echo '===board'; cat /tmp/sysinfo/board_name 2>/dev/null
echo '===model'; cat /tmp/sysinfo/model 2>/dev/null
echo '===release'; cat /etc/openwrt_release 2>/dev/null
echo '===osrelease'; cat /etc/os-release 2>/dev/null
echo '===tools'; for t in uci ip brctl bridge fw3 fw4 nft iptables ubus jsonfilter; do command -v $t >/dev/null 2>&1 && echo "$t yes" || echo "$t no"; done; [ -f /etc/config/network ] && echo 'config_network yes' || echo 'config_network no'
echo '===uci_network'; uci -q show network 2>/dev/null
echo '===uci_firewall'; uci -q show firewall 2>/dev/null
echo '===uci_dhcp'; uci -q show dhcp 2>/dev/null
echo '===bridges'; (brctl show 2>/dev/null || bridge link 2>/dev/null)
echo '===addrs'; ip -o addr show 2>/dev/null || ifconfig 2>/dev/null
echo '===routes'; ip -4 route show 2>/dev/null
echo '===listeners'; (netstat -lnt 2>/dev/null || ss -lnt 2>/dev/null) | head -n 40
echo '===end'
""".strip()


def split_sections(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    cur: str | None = None
    buf: list[str] = []
    for line in (text or "").splitlines():
        if line.startswith("==="):
            if cur is not None:
                out[cur] = "\n".join(buf).strip("\n")
            cur = line[3:].strip()
            buf = []
        elif cur is not None:
            buf.append(line)
    if cur is not None:
        out[cur] = "\n".join(buf).strip("\n")
    return out


def parse_uci_show(text: str) -> dict[str, dict[str, Any]]:
    """Parse the output of uci show into {section: {'.type': t, option: value or [values]}}."""
    sections: dict[str, dict[str, Any]] = {}
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or "=" not in line:
            continue
        left, val = line.split("=", 1)
        val = val.strip()
        if val.startswith("'") and val.endswith("'") and len(val) >= 2:
            val = val[1:-1]
        parts = left.split(".")
        if len(parts) < 2:
            continue
        sec = parts[1]
        if len(parts) == 2:
            sections.setdefault(sec, {})[".type"] = val
        else:
            opt = ".".join(parts[2:])
            d = sections.setdefault(sec, {})
            if val.startswith("(") and val.endswith(")"):
                d[opt] = [a or b for a, b in re.findall(r"'([^']*)'|(\S+)", val[1:-1])]
            else:
                d[opt] = val
    return sections


def parse_ip_addrs(text: str) -> list[dict[str, str]]:
    out = []
    for line in (text or "").splitlines():
        m = re.match(r"\s*\d+:\s+(\S+?)(?:@\S+)?\s+inet6?\s+([0-9A-Fa-f:.]+)/(\d+)", line)
        if m:
            out.append({"iface": m.group(1), "addr": m.group(2), "prefix": m.group(3),
                        "family": "ipv6" if ":" in m.group(2) else "ipv4"})
    return out


def parse_bridges(text: str) -> dict[str, list[str]]:
    bridges: dict[str, list[str]] = {}
    cur = None
    for line in (text or "").splitlines():
        if not line.strip() or line.lower().startswith("bridge name"):
            continue
        cols = line.split()
        m = re.match(r"\d+:\s+(\S+?):", line)
        if m and "master" in cols:
            idx = cols.index("master") + 1
            if idx < len(cols):
                bridges.setdefault(cols[idx], []).append(m.group(1))
            continue
        if line[0].isspace():
            if cur:
                bridges[cur].append(cols[0])
            continue
        cur = cols[0]
        bridges.setdefault(cur, [])
        if len(cols) >= 4:
            bridges[cur].append(cols[-1])
    return bridges


def _as_list(v: Any) -> list[str]:
    if v is None:
        return []
    if isinstance(v, list):
        return [str(x) for x in v]
    return [x for x in str(v).split() if x]


def detect_layout(sections: dict[str, str]) -> dict[str, Any]:
    """Decide whether the firmware uses an OpenWrt/uci network layout we understand."""
    tools = dict(l.split()[:2] for l in sections.get("tools", "").splitlines() if len(l.split()) >= 2)
    release = sections.get("release", "")
    net = parse_uci_show(sections.get("uci_network", ""))
    fw = parse_uci_show(sections.get("uci_firewall", ""))
    reasons: list[str] = []
    openwrt = bool(release.strip()) or tools.get("config_network") == "yes"
    if tools.get("uci") != "yes":
        reasons.append("The 'uci' tool was not found during router-shell inspection.")
    if not net:
        reasons.append("Reading the uci network config returned nothing.")
    if not openwrt:
        reasons.append("No /etc/openwrt_release and no /etc/config/network.")
    lan = net.get("lan")
    lan_dev = None
    if lan is None:
        reasons.append("No 'network.lan' interface section in uci.")
    else:
        lan_dev = lan.get("device") or lan.get("ifname")
        if isinstance(lan_dev, list):
            lan_dev = lan_dev[0] if lan_dev else None
        # OpenWrt 21.02 swconfig style: a bridged lan has type 'bridge' and a space-separated
        # ifname port list; its L3 device is br-<section>. Seen on the real O8 Ultra.
        if lan_dev and (" " in str(lan_dev) or "	" in str(lan_dev)) and str(lan.get("type", "")) == "bridge":
            lan_dev = "br-lan"
        if not lan_dev:
            reasons.append("'network.lan' has no device/ifname.")
        if str(lan.get("proto", "static")) != "static":
            reasons.append(f"'network.lan' proto is {lan.get('proto')}, not static.")
    lan_zone = None
    for name, sec in fw.items():
        if sec.get(".type") == "zone" and (sec.get("name") == "lan" or name == "lan"):
            lan_zone = name
            break
    if not fw:
        reasons.append("Reading the uci firewall config returned nothing.")
    elif lan_zone is None:
        reasons.append("No LAN firewall zone found in uci firewall.")
    return {
        "recognised": not reasons,
        "reasons": reasons,
        "openwrt_release": redact_text(release)[:600],
        "tools": tools,
        "lan_device": lan_dev,
        "lan_ipaddr": (lan or {}).get("ipaddr") if isinstance((lan or {}).get("ipaddr"), str) else None,
        "lan_netmask": (lan or {}).get("netmask"),
        "lan_zone": lan_zone,
        "network_sections": {k: v.get(".type") for k, v in net.items()},
        "firewall_zones": {k: {"name": v.get("name"), "network": _as_list(v.get("network")), "input": v.get("input")}
                           for k, v in fw.items() if v.get(".type") == "zone"},
    }


def analyse_probe(ipmode_raw: dict[str, Any] | None, ipmode_error: str | None,
                  mgmt_reachable: bool | None, shell: dict[str, Any],
                  mgmt_ip: str = MGMT_DEFAULT_IP) -> dict[str, Any]:
    """
    Case A / Case B / can't tell, strictly from evidence.
    shell = {"status": "ok"|"refused"|"unreachable"|"no_credentials"|"error"|"not_tried"|"not_used", "sections": {...}, "detail": str}
    """
    evidence: list[str] = []
    ipmode = None
    if ipmode_raw is not None:
        ipmode = str(ipmode_raw.get("ipmode")) if ipmode_raw.get("ipmode") is not None else None
        evidence.append("lte.get_ipmode returned fields: " + ", ".join(sorted(map(str, ipmode_raw.keys())))
                        + f" (ipmode={ipmode!r}).")
    elif ipmode_error:
        evidence.append(f"lte.get_ipmode could not be read: {ipmode_error}")
    pt_on = ipmode == "1"

    if mgmt_reachable is True:
        evidence.append(f"{mgmt_ip} answered (web port reachable).")
    elif mgmt_reachable is False:
        evidence.append(f"{mgmt_ip} did not answer on the web port.")

    sections = shell.get("sections") or {}
    shell_status = shell.get("status", "not_tried")
    layout = detect_layout(sections) if shell_status == "ok" else None
    addrs = parse_ip_addrs(sections.get("addrs", "")) if sections else []
    bridges = parse_bridges(sections.get("bridges", "")) if sections else {}
    mgmt_ifaces = sorted({a["iface"] for a in addrs if a["family"] == "ipv4" and a["addr"] == mgmt_ip})
    evidence.append({
        "ok": "Demo shell inspection read the configuration.",
        "refused": "Demo shell inspection was refused.",
        "unreachable": "Demo shell inspection did not answer.",
        "no_credentials": "Demo shell inspection had no credentials.",
        "error": "Demo shell inspection failed: " + str(shell.get("detail") or ""),
        "not_tried": "Router-shell inspection was not tried.",
        "not_used": "This app talks to the Suncomm only through the web API (/wapi), so router-shell inspection is not used.",
    }.get(shell_status, shell_status))
    addr_output = bool(sections.get("addrs", "").strip())
    if shell_status == "ok":
        if not addr_output:
            evidence.append("The interface address listing was empty, so the address state is unknown.")
        elif mgmt_ifaces:
            evidence.append(f"{mgmt_ip} is configured on: " + ", ".join(mgmt_ifaces) + ".")
        else:
            evidence.append(f"{mgmt_ip} is not configured on any interface right now.")
        if layout:
            evidence.append("OpenWrt/uci layout recognised." if layout["recognised"]
                            else "Layout not recognised: " + " ".join(layout["reasons"]))

    case = "cant_tell"
    if pt_on:
        if shell_status == "ok" and addr_output:
            case = "A" if mgmt_ifaces else "B"
        elif mgmt_reachable is True:
            case = "A"
    if ipmode == "0":
        evidence.append("Passthrough is off, so whether the management address survives passthrough cannot be observed yet.")
    elif ipmode not in ("0", "1"):
        evidence.append("Passthrough state is unknown.")
    elif case == "cant_tell":
        evidence.append("Passthrough is on, but the management address did not answer and the address state could not be read.")

    labels = {"A": "Case A: the management address stays in passthrough (only the ASUS side is needed).",
              "B": "Case B: the management address is gone in passthrough (the Suncomm needs a second static address).",
              "cant_tell": "Can't tell yet."}
    return {
        "case": case,
        "case_label": labels[case],
        "passthrough_on": pt_on if ipmode in ("0", "1") else None,
        "ipmode": ipmode,
        "evidence": evidence,
        "shell_status": shell_status,
        "layout": layout,
        "mgmt_interfaces": mgmt_ifaces,
        "addresses": [a for a in addrs if a["family"] == "ipv4"],
        "bridges": bridges,
    }


# ---------------------------------------------------------------------------
# Case B: Suncomm-side plan (only for a recognised OpenWrt/uci layout)
# ---------------------------------------------------------------------------

def plan_case_b(layout: dict[str, Any] | None, sections: dict[str, str], mgmt_ip: str = MGMT_DEFAULT_IP,
                prefix: int = 24) -> dict[str, Any]:
    if not layout or not layout.get("recognised"):
        why = "; ".join((layout or {}).get("reasons") or ["Router-shell inspection did not run."])
        return {"available": False, "reason": "The router's network layout was not recognised as OpenWrt/uci: " + why,
                "changes": [], "already_applied": False}
    net = parse_uci_show(sections.get("uci_network", ""))
    fw = parse_uci_show(sections.get("uci_firewall", ""))
    lan_dev = str(layout["lan_device"])
    if not re.fullmatch(r"[A-Za-z0-9_.\-]+", lan_dev):
        return {"available": False, "reason": f"Unexpected LAN device name {lan_dev!r}; not applying.",
                "changes": [], "already_applied": False}
    zone = str(layout["lan_zone"])
    if not re.fullmatch(r"[A-Za-z0-9_@\[\]\-]+", zone):
        return {"available": False, "reason": f"Unexpected firewall zone name {zone!r}; not applying.",
                "changes": [], "already_applied": False}
    mgmt_net = ipaddress.IPv4Network(f"{mgmt_ip}/{prefix}", strict=False)
    existing = net.get(SUNCOMM_TAG)
    changes: list[str] = []
    want = {"device": lan_dev, "proto": "static", "ipaddr": mgmt_ip, "netmask": str(mgmt_net.netmask)}
    if existing is None:
        changes.append(f"uci set network.{SUNCOMM_TAG}=interface")
        changes += [f"uci set network.{SUNCOMM_TAG}.{k}='{v}'" for k, v in want.items()]
    else:
        for k, v in want.items():
            if str(existing.get(k, "")) != str(v):
                changes.append(f"uci set network.{SUNCOMM_TAG}.{k}='{v}'")
    zsec = fw.get(zone) or {}
    if SUNCOMM_TAG not in _as_list(zsec.get("network")):
        note = "  (zone has no explicit network list; review before applying)" if zsec.get("network") is None else ""
        changes.append(f"uci add_list firewall.{zone}.network='{SUNCOMM_TAG}'{note}")
    addrs = parse_ip_addrs(sections.get("addrs", ""))
    runtime_present = any(a["addr"] == mgmt_ip for a in addrs if a["family"] == "ipv4")
    return {
        "available": True,
        "reason": "",
        "lan_device": lan_dev,
        "lan_zone": zone,
        "changes": changes,
        "already_applied": not changes,
        "runtime_mgmt_present": runtime_present,
        "mgmt_ip": str(mgmt_ip),
        "prefix": int(prefix),
        "commit": ["uci commit network", "uci commit firewall", "/etc/init.d/network reload", "/etc/init.d/firewall reload"],
        "backup": [f"{SUNCOMM_BACKUP_DIR}/network", f"{SUNCOMM_BACKUP_DIR}/firewall"],
    }


def _case_b_commit_lines(plan: dict[str, Any]) -> str:
    body = "\n".join(c.split("  (")[0] for c in plan["changes"])
    return body


def build_case_b_apply_script(plan: dict[str, Any], rollback_seconds: int = ROLLBACK_SECONDS_DEFAULT) -> str:
    """
    v1.2.2: add the management address at run time only (ip addr add). Nothing is written to uci,
    so a reboot drops the address by itself. The timer removes it again unless confirmed.
    """
    if not plan.get("available"):
        raise ValueError(plan.get("reason") or "Case B is not available.")
    secs = int(rollback_seconds)
    if not ROLLBACK_SECONDS_RANGE[0] <= secs <= ROLLBACK_SECONDS_RANGE[1]:
        raise ValueError("Rollback timer must be between 60 and 900 seconds.")
    dev = str(plan["lan_device"])
    if not re.fullmatch(r"[A-Za-z0-9_.\-]+", dev):
        raise ValueError(f"Unexpected LAN device name {dev!r}; not applying.")
    ip = str(parse_ipv4(plan.get("mgmt_ip") or MGMT_DEFAULT_IP, "Suncomm management address"))
    pfx = int(plan.get("prefix") or 24)
    return f"""set -e
mkdir -p {SUNCOMM_BACKUP_DIR}
chmod 700 {SUNCOMM_BACKUP_DIR}
rm -f {SUNCOMM_CONFIRM_FILE} {SUNCOMM_BACKUP_DIR}/runtime_added
if ! ip -o -4 addr show dev {dev} 2>/dev/null | grep -q " inet {ip}/"; then
  ip addr add {ip}/{pfx} dev {dev}
  echo {dev} > {SUNCOMM_BACKUP_DIR}/runtime_added
fi
( sleep {secs}; if [ ! -f {SUNCOMM_CONFIRM_FILE} ] && [ -f {SUNCOMM_BACKUP_DIR}/runtime_added ]; then ip addr del {ip}/{pfx} dev {dev} 2>/dev/null; rm -f {SUNCOMM_BACKUP_DIR}/runtime_added; logger -t suncomm-keep 'rollback: management address not confirmed, runtime address removed'; fi ) >/dev/null 2>&1 &
echo APPLIED
"""


def build_case_b_commit_script(plan: dict[str, Any]) -> str:
    """Confirm: cancel the timer and only now save the address to uci so it survives reboots."""
    if not plan.get("available"):
        raise ValueError(plan.get("reason") or "Case B is not available.")
    body = _case_b_commit_lines(plan)
    return f"""set -e
touch {SUNCOMM_CONFIRM_FILE}
mkdir -p {SUNCOMM_BACKUP_DIR}
chmod 700 {SUNCOMM_BACKUP_DIR}
[ -f {SUNCOMM_BACKUP_DIR}/network ] || cp /etc/config/network {SUNCOMM_BACKUP_DIR}/network
[ -f {SUNCOMM_BACKUP_DIR}/firewall ] || cp /etc/config/firewall {SUNCOMM_BACKUP_DIR}/firewall
{body}
uci commit network
uci commit firewall
rm -f {SUNCOMM_BACKUP_DIR}/runtime_added
echo CONFIRMED
"""


def build_case_b_rollback_script(plan: dict[str, Any]) -> str:
    """Remove the runtime address when it was not confirmed reachable."""
    dev = str(plan.get("lan_device") or "br-lan")
    ip = str(parse_ipv4(plan.get("mgmt_ip") or MGMT_DEFAULT_IP, "Suncomm management address"))
    pfx = int(plan.get("prefix") or 24)
    return f"""if [ -f {SUNCOMM_BACKUP_DIR}/runtime_added ]; then ip addr del {ip}/{pfx} dev {dev} 2>/dev/null; rm -f {SUNCOMM_BACKUP_DIR}/runtime_added; fi
echo ROLLEDBACK
"""


# Surgical undo: removes ONLY the suncomm_keep interface and its firewall zone
# reference. Full backups in SUNCOMM_BACKUP_DIR are kept for manual recovery only
# so unrelated changes made after Case B are never overwritten.
SUNCOMM_UNDO_TAIL = f"""if uci -q get network.{SUNCOMM_TAG} >/dev/null; then
  uci -q delete network.{SUNCOMM_TAG} || true
  for z in $(uci -q show firewall | sed -n "s/^firewall\\.\\([^.=]*\\)=zone$/\\1/p"); do
    uci -q del_list firewall.$z.network='{SUNCOMM_TAG}' || true
  done
  uci commit network
  uci commit firewall
  /etc/init.d/network reload
  /etc/init.d/firewall reload
fi
echo UNDONE
"""



def build_undo_script(mgmt_ip: Any = MGMT_DEFAULT_IP, prefix: int = 24) -> str:
    """Undo script that removes the runtime management address for the configured Suncomm IP."""
    ip = str(parse_ipv4(mgmt_ip or MGMT_DEFAULT_IP, "Suncomm management address"))
    return f"""set -e
touch {SUNCOMM_CONFIRM_FILE}
if [ -f {SUNCOMM_BACKUP_DIR}/runtime_added ]; then
  dev=$(cat {SUNCOMM_BACKUP_DIR}/runtime_added)
  ip addr del {ip}/{int(prefix)} dev "$dev" 2>/dev/null || true
  rm -f {SUNCOMM_BACKUP_DIR}/runtime_added
fi
""" + SUNCOMM_UNDO_TAIL


SUNCOMM_UNDO_SCRIPT = f"""set -e
touch {SUNCOMM_CONFIRM_FILE}
if [ -f {SUNCOMM_BACKUP_DIR}/runtime_added ]; then
  dev=$(cat {SUNCOMM_BACKUP_DIR}/runtime_added)
  ip addr del {MGMT_DEFAULT_IP}/24 dev "$dev" 2>/dev/null || true
  rm -f {SUNCOMM_BACKUP_DIR}/runtime_added
fi
""" + SUNCOMM_UNDO_TAIL

# ---------------------------------------------------------------------------
# ASUS / Merlin half
# ---------------------------------------------------------------------------

_MERLIN_TEMPLATE = r"""#!/bin/sh
# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
# keep-suncomm-reachable.sh - generated by Liberalis Control Center
# Adds a secondary address on the ASUS WAN interface so a device on the ASUS LAN can
# reach the Suncomm O8 Ultra management address while the Suncomm is in IP passthrough.
# Only LAN traffic to the Suncomm management subnet is source-NATed to that address.
# No default route changes. Nothing is opened toward the internet.
#
# Usage:  sh keep-suncomm-reachable.sh install | apply | remove | status
#
# Hook names/arguments follow the Asuswrt-Merlin "User scripts" documentation:
#   services-start            after boot services start
#   wan-event  $1=unit $2=event (init/connecting/connected/...)
#   nat-start                 after NAT rules are applied

MGMT_NET="@@MGMT_NET@@"
SEC_IP="@@SEC_IP@@"
SEC_PREFIX="@@SEC_PREFIX@@"
SEC_MASK="@@SEC_MASK@@"
TAG="SUNCOMM_KEEP"
DIR="/jffs/scripts"
RUN="$DIR/suncomm-keep-run"

log() { logger -t suncomm-keep "$*" 2>/dev/null; echo "$*"; }

ip2int() {
  IFS=. read -r a b c d <<EOF2
$1
EOF2
  echo $(( (a << 24) + (b << 16) + (c << 8) + d ))
}

# Detect the WAN interface that faces the Suncomm at run time.
detect_wan_if() {
  w=$(nvram get wan0_ifname 2>/dev/null)
  [ -n "$w" ] || w=$(nvram get wan_ifname 2>/dev/null)
  case "$w" in
    ""|*[!A-Za-z0-9_.:-]*) return 1 ;;
  esac
  echo "$w"
}

check_overlap() {
  lan_ip=$(nvram get lan_ipaddr 2>/dev/null)
  lan_mask=$(nvram get lan_netmask 2>/dev/null)
  [ -n "$lan_ip" ] && [ -n "$lan_mask" ] || { log "Cannot read the ASUS LAN address; refusing."; return 1; }
  mgmt_net_ip=${MGMT_NET%/*}
  l=$(ip2int "$lan_ip"); lm=$(ip2int "$lan_mask")
  s=$(ip2int "$mgmt_net_ip"); sm=$(ip2int "$SEC_MASK")
  if [ $(( l & sm )) -eq $(( s & sm )) ] || [ $(( l & lm )) -eq $(( s & lm )) ]; then
    log "REFUSED: the ASUS LAN $lan_ip/$lan_mask overlaps the Suncomm management subnet $MGMT_NET."
    return 1
  fi
  return 0
}

apply() {
  check_overlap || return 1
  wan=$(detect_wan_if) || { log "Could not detect the WAN interface; nothing changed."; return 1; }
  if ! ip -o -4 addr show dev "$wan" 2>/dev/null | grep -q " inet $SEC_IP/"; then
    ip addr add "$SEC_IP/$SEC_PREFIX" dev "$wan" || { log "Could not add $SEC_IP/$SEC_PREFIX on $wan."; return 1; }
    log "Added $SEC_IP/$SEC_PREFIX on $wan."
  fi
  lan_ip=$(nvram get lan_ipaddr 2>/dev/null)
  lan_mask=$(nvram get lan_netmask 2>/dev/null)
  # Source-NAT only traffic coming from the ASUS LAN and going to the management subnet.
  # POSTROUTING cannot match an incoming interface, so match the LAN source subnet instead.
  set -- -s "$lan_ip/$lan_mask" -o "$wan" -d "$MGMT_NET" -j SNAT --to-source "$SEC_IP" -m comment --comment "$TAG"
  # Merlin does not load the comment match by itself.
  modprobe xt_comment 2>/dev/null
  if ! iptables -t nat -C POSTROUTING "$@" 2>/dev/null; then
    iptables -t nat -I POSTROUTING 1 "$@" || { log "Could not add the NAT rule."; return 1; }
    log "Added NAT rule for LAN traffic to $MGMT_NET."
  fi
  return 0
}

remove_runtime() {
  n=0
  while iptables -t nat -S POSTROUTING 2>/dev/null | grep -q -- "$TAG"; do
    line=$(iptables -t nat -S POSTROUTING | grep -- "$TAG" | head -n 1 | sed 's/^-A /-D /')
    # shellcheck disable=SC2086
    iptables -t nat $line || break
    n=$((n+1)); [ "$n" -gt 20 ] && break
  done
  for d in $(ip -o -4 addr show 2>/dev/null | awk -v want="$SEC_IP" '{ for (i = 1; i < NF; i++) if ($i == "inet") { split($(i+1), p, "/"); if (p[1] == want) print $2 } }'); do
    ip addr del "$SEC_IP/$SEC_PREFIX" dev "$d" 2>/dev/null && log "Removed $SEC_IP/$SEC_PREFIX from $d."
  done
  return 0
}

add_hook() {
  hook="$DIR/$1"; shift
  if [ ! -f "$hook" ]; then
    printf '#!/bin/sh\n' > "$hook"
  fi
  if ! grep -qF "# $TAG" "$hook"; then
    # Append; never overwrite existing content. Make sure the file ends with a newline first.
    [ -n "$(tail -c 1 "$hook")" ] && printf '\n' >> "$hook"
    printf '%s\n' "$* # $TAG" >> "$hook"
  fi
  chmod a+rx "$hook"
}

remove_hook_lines() {
  hook="$DIR/$1"
  [ -f "$hook" ] || return 0
  grep -vF "# $TAG" "$hook" > "$hook.skeep.tmp" || true
  mv "$hook.skeep.tmp" "$hook"
  chmod a+rx "$hook"
}

install_all() {
  [ -d "$DIR" ] || { log "/jffs/scripts not found. Enable JFFS custom scripts under Administration > System."; return 1; }
  if [ "$(nvram get jffs2_scripts 2>/dev/null)" != "1" ]; then
    log "WARNING: user scripts look disabled. Enable JFFS custom scripts under Administration > System."
  fi
  check_overlap || return 1
  if [ "$(readlink -f "$0" 2>/dev/null)" != "$RUN" ]; then
    cp "$0" "$RUN" 2>/dev/null || cat "$0" > "$RUN"
  fi
  chmod a+rx "$RUN"
  add_hook services-start "$RUN apply"
  add_hook nat-start "$RUN apply"
  add_hook wan-event '[ "$1" = "0" ] && [ "$2" = "connected" ] && '"$RUN"' apply'
  apply
}

uninstall_all() {
  remove_hook_lines services-start
  remove_hook_lines nat-start
  remove_hook_lines wan-event
  remove_runtime
  rm -f "$RUN"
  log "Uninstalled."
}

status() {
  if wan=$(detect_wan_if); then
    echo "WAN interface: $wan"
    ip -o -4 addr show dev "$wan" | grep " inet " || true
  else
    echo "WAN interface: not detected"
  fi
  iptables -t nat -S POSTROUTING 2>/dev/null | grep -- "$TAG" || echo "No $TAG NAT rule."
  for h in services-start nat-start wan-event; do
    if [ -f "$DIR/$h" ] && grep -qF "# $TAG" "$DIR/$h"; then echo "hook $h: installed"; else echo "hook $h: not installed"; fi
  done
}

case "$1" in
  install) install_all ;;
  apply) apply ;;
  remove|uninstall) uninstall_all ;;
  status) status ;;
  *) echo "Usage: sh $0 install | apply | remove | status"; exit 2 ;;
esac
"""


def generate_merlin_script(settings: dict[str, Any]) -> str:
    """Return the Merlin installer script. settings comes from validate_keep_settings."""
    return (_MERLIN_TEMPLATE
            .replace("@@MGMT_NET@@", settings["mgmt_net"])
            .replace("@@SEC_IP@@", settings["asus_ip"])
            .replace("@@SEC_PREFIX@@", str(settings["prefix"]))
            .replace("@@SEC_MASK@@", settings["netmask"]))


def merlin_instructions(settings: dict[str, Any]) -> list[str]:
    return [
        "On the ASUS, open Administration > System and make sure 'Enable JFFS custom scripts and configs' is Yes.",
        "Copy the downloaded keep-suncomm-reachable.sh to the ASUS, e.g. with scp, into /jffs/.",
        "SSH into the ASUS and run: sh /jffs/keep-suncomm-reachable.sh install",
        f"Check with: sh /jffs/keep-suncomm-reachable.sh status, then open http://{settings['mgmt_ip']}/ from a device on the ASUS LAN.",
        "To undo everything: sh /jffs/keep-suncomm-reachable.sh remove",
        "If the script says REFUSED because of an overlap, the ASUS LAN uses the same subnet as the Suncomm; do not force it.",
    ]
