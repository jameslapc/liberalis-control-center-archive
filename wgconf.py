# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
"""
WireGuard configuration (.conf) parser.

Standard wg-quick style INI only. No router-specific code, so other apps
(e.g. a planned Merlin control center) can reuse this module unchanged.

Safety: PostUp/PostDown/PreUp/PreDown and any other unrecognised keys are
recorded as ignored and are never executed or passed on.
"""
from __future__ import annotations

import base64
import binascii
import ipaddress
import re
from typing import Any

INTERFACE_KEYS = {"privatekey", "address", "listenport", "dns", "mtu", "table", "fwmark", "saveconfig"}
PEER_KEYS = {"publickey", "presharedkey", "allowedips", "endpoint", "persistentkeepalive"}
SCRIPT_KEYS = {"preup", "postup", "predown", "postdown"}


class WireGuardConfigError(ValueError):
    """Raised for malformed or unsupported WireGuard configs. Messages never include key material."""


def _valid_key(value: str) -> bool:
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        return False
    return len(raw) == 32


def mask_key(value: str | None) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "********"
    return value[:4] + "…" + value[-4:]


def _split_list(value: str) -> list[str]:
    return [p.strip() for p in value.split(",") if p.strip()]


def _check_ip_or_cidr(item: str, what: str) -> None:
    try:
        ipaddress.ip_interface(item) if "/" in item else ipaddress.ip_address(item)
    except ValueError:
        raise WireGuardConfigError(f"{what} contains an invalid IP address or prefix.") from None


def _port(value: str, what: str) -> int:
    if not value.isdigit() or not (1 <= int(value) <= 65535):
        raise WireGuardConfigError(f"{what} must be a port number from 1 to 65535.")
    return int(value)


def _endpoint(value: str) -> tuple[str, int]:
    value = value.strip()
    if value.startswith("["):
        m = re.fullmatch(r"\[([^\]]+)\]:(\d+)", value)
        if not m:
            raise WireGuardConfigError("Endpoint must be [IPv6]:port.")
        host, port = m.group(1), m.group(2)
        try:
            ipaddress.IPv6Address(host)
        except ValueError:
            raise WireGuardConfigError("Endpoint has an invalid IPv6 address.") from None
    else:
        if value.count(":") != 1:
            raise WireGuardConfigError("Endpoint must be host:port (IPv6 endpoints use [addr]:port).")
        host, port = value.split(":", 1)
        if not host or not re.fullmatch(r"[A-Za-z0-9.\-]+", host):
            raise WireGuardConfigError("Endpoint host is invalid.")
    return host, _port(port, "Endpoint port")


def parse_wireguard_conf(text: str) -> dict[str, Any]:
    """
    Parse a single-peer WireGuard .conf.
    Returns {"interface": {...}, "peer": {...}, "warnings": [...], "ignored": [...]}.
    Raises WireGuardConfigError with a key-free message on problems.
    """
    if not isinstance(text, str) or not text.strip():
        raise WireGuardConfigError("The configuration is empty.")
    if len(text) > 64_000:
        raise WireGuardConfigError("The configuration is too large to be a WireGuard .conf file.")

    interface: dict[str, str] = {}
    peers: list[dict[str, str]] = []
    section: str | None = None
    ignored: list[str] = []
    warnings: list[str] = []

    for lineno, raw_line in enumerate(text.replace("\r\n", "\n").replace("\r", "\n").split("\n"), 1):
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        m = re.fullmatch(r"\[([^\]]+)\]", line)
        if m:
            name = m.group(1).strip().lower()
            if name == "interface":
                if section is not None and (interface or peers):
                    if interface:
                        raise WireGuardConfigError("More than one [Interface] section; only one is supported.")
                section = "interface"
            elif name == "peer":
                peers.append({})
                section = "peer"
            else:
                raise WireGuardConfigError(f"Line {lineno}: unknown section [{m.group(1).strip()}].")
            continue
        if "=" not in line:
            raise WireGuardConfigError(f"Line {lineno}: expected Key = Value.")
        if section is None:
            raise WireGuardConfigError(f"Line {lineno}: setting outside an [Interface] or [Peer] section.")
        key, value = line.split("=", 1)
        key_l = key.strip().lower()
        value = value.strip()
        # strip inline comments only when separated by whitespace (base64 never contains spaces)
        value = re.split(r"\s+[#;]", value, maxsplit=1)[0].strip()
        target = interface if section == "interface" else peers[-1]
        allowed = INTERFACE_KEYS if section == "interface" else PEER_KEYS
        if key_l in SCRIPT_KEYS:
            ignored.append(key.strip())
            continue
        if key_l not in allowed:
            ignored.append(key.strip())
            continue
        if key_l in target and key_l not in ("address", "dns", "allowedips"):
            raise WireGuardConfigError(f"Line {lineno}: duplicate {key.strip()} entry.")
        if key_l in target:
            target[key_l] = target[key_l] + "," + value
        else:
            target[key_l] = value

    if not interface:
        raise WireGuardConfigError("Missing [Interface] section.")
    if not peers:
        raise WireGuardConfigError("Missing [Peer] section.")
    if len(peers) > 1:
        raise WireGuardConfigError(f"The configuration has {len(peers)} [Peer] sections; only a single peer is supported.")
    peer = peers[0]

    for k in ("privatekey", "address"):
        if not interface.get(k):
            raise WireGuardConfigError(f"[Interface] is missing {k}.")
    for k in ("publickey", "allowedips", "endpoint"):
        if not peer.get(k):
            raise WireGuardConfigError(f"[Peer] is missing {k}.")

    if not _valid_key(interface["privatekey"]):
        raise WireGuardConfigError("[Interface] PrivateKey is not a valid WireGuard key.")
    if not _valid_key(peer["publickey"]):
        raise WireGuardConfigError("[Peer] PublicKey is not a valid WireGuard key.")
    if peer.get("presharedkey") and not _valid_key(peer["presharedkey"]):
        raise WireGuardConfigError("[Peer] PresharedKey is not a valid WireGuard key.")

    addresses = _split_list(interface["address"])
    for a in addresses:
        _check_ip_or_cidr(a, "[Interface] Address")
    allowed_ips = _split_list(peer["allowedips"])
    for a in allowed_ips:
        _check_ip_or_cidr(a, "[Peer] AllowedIPs")
    dns = _split_list(interface.get("dns", ""))
    dns_ips: list[str] = []
    for d in dns:
        try:
            ipaddress.ip_address(d)
            dns_ips.append(d)
        except ValueError:
            warnings.append("A DNS entry is a domain name, which cannot be used as a DNS server address; it was skipped.")

    listen_port = _port(interface["listenport"], "[Interface] ListenPort") if interface.get("listenport") else None
    mtu = None
    if interface.get("mtu"):
        if not interface["mtu"].isdigit() or not (576 <= int(interface["mtu"]) <= 9200):
            raise WireGuardConfigError("[Interface] MTU must be a number between 576 and 9200.")
        mtu = int(interface["mtu"])
    keepalive = None
    if peer.get("persistentkeepalive"):
        if not peer["persistentkeepalive"].isdigit() or not (0 <= int(peer["persistentkeepalive"]) <= 65535):
            raise WireGuardConfigError("[Peer] PersistentKeepalive must be a number of seconds from 0 to 65535.")
        keepalive = int(peer["persistentkeepalive"])
    host, port = _endpoint(peer["endpoint"])

    if ignored:
        script = [k for k in ignored if k.lower() in SCRIPT_KEYS]
        if script:
            warnings.append("Ignored script lines (never executed): " + ", ".join(sorted(set(script))) + ".")
        other = [k for k in ignored if k.lower() not in SCRIPT_KEYS]
        if other:
            warnings.append("Ignored unsupported settings: " + ", ".join(sorted(set(other))) + ".")

    return {
        "interface": {
            "private_key": interface["privatekey"],
            "addresses": addresses,
            "listen_port": listen_port,
            "dns": dns_ips,
            "mtu": mtu,
        },
        "peer": {
            "public_key": peer["publickey"],
            "preshared_key": peer.get("presharedkey") or None,
            "allowed_ips": allowed_ips,
            "endpoint_host": host,
            "endpoint_port": port,
            "persistent_keepalive": keepalive,
        },
        "warnings": warnings,
        "ignored": sorted(set(ignored)),
    }
