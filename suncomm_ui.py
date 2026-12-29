#!/usr/bin/env python3
# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
"""
Suncomm Control Center (suncomm-ui v1.6.4)
Desktop app for the Suncomm O8 Ultra
(OpenWrt MT7981BA + Quectel RM551E-GL Snapdragon X75 5G CPE).

The Python side uses only the standard library. The desktop window
(desktop_app.py) uses pywebview and a local backend on 127.0.0.1.
The optional local web server (--port, for demo checks and tests) also
binds to 127.0.0.1.
"""
from __future__ import annotations

import argparse
import base64
import copy
import datetime as dt
import ipaddress
import json
import logging
import math
import os
import random
import re
import shlex
import socket
import stat
import subprocess
import sys
import threading
import time
import secrets
import urllib.error
import wgconf
import keepreach
import v15_features
import tailscale_manager
import tempfile
import urllib.parse
import urllib.request
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

APP_VERSION = "1.6.4"

WATCHDOG_ARM_DISABLED_MSG = ("Connectivity Watchdog live arming is disabled in this release (preview only; the background "
                            "monitoring loop ships in a later release). Other preview settings can still be saved with enabled: false.")
CASEB_DISABLED_MSG = ("Automated Suncomm-side Case B apply is disabled in this release. Use the Case A downstream-router "
                      "guides on the Passthrough tab. Surgical Case B Undo is still available.")
WINDOWS_PASSWORD_SSH_MSG = "Password SSH is not supported on Windows yet. Use Web API mode or SSH key auth."


def _watchdog_wants_enable(body: Any) -> bool:
    if not isinstance(body, dict) or "enabled" not in body:
        return False
    v = body.get("enabled")
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "on")
    return bool(v)
DEFAULT_PORT = 8790
DEFAULT_HOST = "192.168.88.1"
ZERO_SID = "00000000000000000000000000000000"
def resource_root() -> Path:
    """Return the folder that holds static/ and branding.json.

    Source checkouts use the directory next to this file. PyInstaller builds
    set sys._MEIPASS to the unpacked bundle folder, so frozen apps look there.
    """
    frozen_root = getattr(sys, "_MEIPASS", None)
    if frozen_root:
        return Path(frozen_root)
    return Path(__file__).resolve().parent


STATIC_DIR = resource_root() / "static"
CONFIG_DIR = Path.home() / ".config" / "suncomm-ui"
CONFIG_PATH = CONFIG_DIR / "config.json"

NR5G_BANDS = [1, 2, 3, 5, 7, 8, 12, 13, 14, 18, 20, 25, 26, 28, 29, 30, 38, 40, 41, 48, 66, 70, 71, 75, 76, 77, 78, 79]
LTE_BANDS = [1, 2, 3, 4, 5, 7, 8, 12, 13, 14, 17, 18, 19, 20, 25, 26, 28, 29, 30, 32, 34, 38, 39, 40, 41, 42, 43, 46, 48, 66, 71]

AT_PRESETS = [
    {"label": "Serving Cell", "cmd": 'AT+QENG="servingcell"', "desc": "Active 5G SA/NSA/LTE serving cell & RF metrics"},
    {"label": "Carrier Agg", "cmd": "AT+QCAINFO", "desc": "All active PCC + SCC carrier aggregation bands"},
    {"label": "4x4 MIMO RSRP", "cmd": "AT+QRSRP", "desc": "Per-antenna RSRP (PRX, DRX, RX2, RX3)"},
    {"label": "Modem Temps", "cmd": "AT+QTEMP", "desc": "SDX75 modem, PA, PMIC & RFIC temperatures"},
    {"label": "5G NR Bands", "cmd": 'AT+QNWPREFCFG="nr5g_band"', "desc": "Enabled 5G NR band mask"},
    {"label": "LTE Bands", "cmd": 'AT+QNWPREFCFG="lte_band"', "desc": "Enabled 4G LTE band mask"},
    {"label": "Mode Pref", "cmd": 'AT+QNWPREFCFG="mode_pref"', "desc": "Preferred RAT (AUTO/NR5G/LTE)"},
    {"label": "Neighbor Scan", "cmd": "AT+QSCAN=3", "desc": "Scan nearby 5G NR & LTE towers (takes 10-30s)"},
    {"label": "Firmware", "cmd": "AT+QGMR", "desc": "Quectel RM551E-GL firmware revision"},
    {"label": "Netdev Status", "cmd": "AT+QNETDEVSTATUS", "desc": "Data bearer / RmNet / PCIe link status"},
    {"label": "PCIe / USB Bus", "cmd": 'AT+QCFG="data_interface"', "desc": "Check modem host bus interface"},
    {"label": "Carrier / PLMN", "cmd": "AT+COPS?", "desc": "Registered carrier & PLMN"},
]

NR_BW_CODE_MAP = {
    0: "5 MHz", 1: "10 MHz", 2: "15 MHz", 3: "20 MHz", 4: "25 MHz", 5: "30 MHz",
    6: "40 MHz", 7: "50 MHz", 8: "60 MHz", 9: "70 MHz", 10: "80 MHz", 11: "90 MHz",
    12: "100 MHz", 13: "200 MHz", 14: "400 MHz",
    # Quectel RG520N/RM5x0N & RG65xE/RM551E AT manual: <NR_DL_bandwidth> 15 = 35 MHz, 16 = 45 MHz.
    15: "35 MHz", 16: "45 MHz",
}
# Documented NR measurement ranges (Quectel AT manual). Anything outside is invalid -> None (shown as "—").
NR_RSRP_RANGE = (-140, -44)
NR_RSRQ_RANGE = (-43, 20)
NR_SINR_RANGE = (-23, 40)
LTE_RSRP_RANGE = (-140, -44)
LTE_RSRQ_RANGE = (-43, 20)
LTE_SINR_RANGE = (-23, 40)


def _nr_bw_label(code: int | None) -> str:
    """NR DL bandwidth code -> label. Unknown codes are never rendered as MHz."""
    if code is None:
        return ""
    return NR_BW_CODE_MAP.get(code, "")


def _checked(val: Any, rng: tuple[float, float]) -> Any:
    """Return val if it is numeric and inside rng, else None."""
    if val is None:
        return None
    try:
        v = float(val)
    except (TypeError, ValueError):
        return None
    if not (rng[0] <= v <= rng[1]):
        return None
    return val


def _nr_snr_to_db(raw: Any) -> float | int | None:
    """AT+QCAINFO <NR_SNR> is in 1/100 dB (manual: NR SNR = value / 100, range -23..40 dB)."""
    v = _to_float(raw)
    if v is None:
        return None
    db = round(v / 100.0, 2)
    if db == int(db):
        db = int(db)
    return _checked(db, NR_SINR_RANGE)


def reconcile_serving_bandwidth(serving: dict[str, Any], ca_list: list[dict[str, Any]]) -> dict[str, Any]:
    """
    AT+QENG="servingcell" <NR_DL_bandwidth> is documented as "only valid in RRC connected state".
    In idle (NOCONN etc.) prefer the PCC DL bandwidth from AT+QCAINFO for the same NR carrier.
    Unknown/undecodable serving bandwidth never shows a raw code as MHz.
    """
    rat = str(serving.get("rat") or "").upper()
    if "NR5G-SA" not in rat:
        return serving
    pcc = None
    for c in ca_list or []:
        if c.get("role") == "PCC" and c.get("rat") == "NR5G" and c.get("bandwidth"):
            same_arfcn = serving.get("arfcn") is None or c.get("arfcn") is None or serving.get("arfcn") == c.get("arfcn")
            same_band = not serving.get("band") or not c.get("band") or serving.get("band") == c.get("band")
            if same_arfcn and same_band:
                pcc = c
                break
    state = str(serving.get("state") or "").upper()
    if pcc and (state != "CONNECT" or not serving.get("bandwidth")):
        serving["bandwidth"] = pcc["bandwidth"]
        serving["bandwidth_source"] = "qcainfo_pcc"
    elif not serving.get("bandwidth"):
        serving["bandwidth"] = ""
    return serving

LTE_BW_CODE_MAP = {0: "1.4 MHz", 1: "3 MHz", 2: "5 MHz", 3: "10 MHz", 4: "15 MHz", 5: "20 MHz"}

PLMN_MAP = {
    "310260": "T-Mobile US",
    "310240": "T-Mobile US",
    "310160": "T-Mobile US",
    "310490": "T-Mobile US",
    "310410": "AT&T",
    "310280": "AT&T",
    "310380": "AT&T",
    "311480": "Verizon",
    "313100": "FirstNet",
    "313340": "Dish 5G",
    "302220": "Telus",
    "302720": "Rogers",
    "302610": "Bell",
}

# Carrier APN quick-fill presets for the Network tab (any carrier; custom APNs always work).
CARRIER_APN_PRESETS = [
    {"label": "T-Mobile 5G / Mobile", "name": "T-Mobile 5G / Mobile", "apn": "fast.t-mobile.com"},
    {"label": "T-Mobile Home Internet", "name": "T-Mobile Home Internet", "apn": "fbb.home"},
    {"label": "AT&T Broadband / 5G Data", "name": "AT&T Broadband / 5G Data", "apn": "broadband"},
    {"label": "AT&T Standard (Phone)", "name": "AT&T Standard (Phone)", "apn": "nxtgenphone"},
    {"label": "Verizon 5G / LTE", "name": "Verizon 5G / LTE", "apn": "vzwinternet"},
    {"label": "Visible", "name": "Visible", "apn": "vsblinternet"},
    {"label": "Mint Mobile / Ultra", "name": "Mint Mobile / Ultra", "apn": "Wholesale"},
    {"label": "US Mobile (Warp / Verizon)", "name": "US Mobile (Warp / Verizon)", "apn": "vzwinternet"},
    {"label": "US Mobile (Light Speed / T-Mo)", "name": "US Mobile (Light Speed / T-Mo)", "apn": "pwg"},
    {"label": "US Mobile (Dark Star / AT&T)", "name": "US Mobile (Dark Star / AT&T)", "apn": "ereseller"},
    {"label": "FirstNet", "name": "FirstNet", "apn": "firstnet-broadband"},
    {"label": "Boost / Dish", "name": "Boost / Dish", "apn": "internet"},
    {"label": "Google Fi", "name": "Google Fi", "apn": "h2g2"},
]


# ---------------------------------------------------------------------------
# Helpers & Quectel RM551E-GL AT Parsers
# ---------------------------------------------------------------------------

def _to_int(val: Any, default: int | None = None) -> int | None:
    if val is None:
        return default
    s = str(val).strip().strip('"')
    if not s or s == "-":
        return default
    try:
        return int(float(s))
    except (ValueError, TypeError):
        return default


def _to_float(val: Any, default: float | None = None) -> float | None:
    if val is None:
        return default
    s = str(val).strip().strip('"')
    if not s or s == "-":
        return default
    try:
        return float(s)
    except (ValueError, TypeError):
        return default


def encode_wapi_password(password: str) -> str:
    """Matches Suncomm O8 Ultra Vue SPA Vo(e) = btoa(utf8_bytes)."""
    return base64.b64encode(password.encode("utf-8")).decode("ascii")


def parse_wapi_json(raw_text: str) -> dict[str, Any]:
    """Parse Suncomm /wapi response, tolerating quirky error payloads like '{"errcode", "-1000"}'."""
    text = (raw_text or "").strip()
    if not text:
        return {}
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else {"result": obj}
    except json.JSONDecodeError:
        m = re.search(r'"errcode"\s*[,:]\s*"?(-?\d+)"?', text, re.IGNORECASE)
        if m:
            return {"errcode": int(m.group(1)), "raw": text}
        return {"errcode": -1005, "raw": text}


def parse_qeng_servingcell(raw: str) -> dict[str, Any]:
    """
    Parse Quectel AT+QENG="servingcell" output for 5G SA, 5G NSA (LTE+NR5G-NSA), or LTE.
    Examples:
      +QENG: "servingcell","NOCONN","NR5G-SA","TDD",310,260,12345678,412,504990,41,12,1,-86,-10,22,1,24
      +QENG: "servingcell","NOCONN"
      +QENG: "LTE","FDD",310,260,1A2B3C,105,66536,66,5,5,1234,-94,-11,-64,14,0,-,32
      +QENG: "NR5G-NSA",310,260,412,-88,18,-10,504990,41,12,1
    """
    result: dict[str, Any] = {
        "rat": "UNKNOWN",
        "state": "UNKNOWN",
        "duplex": "",
        "mcc": "",
        "mnc": "",
        "plmn": "",
        "carrier": "",
        "cell_id": "",
        "pci": None,
        "arfcn": None,
        "band": "",
        "bandwidth": "",
        "rsrp": None,
        "rsrq": None,
        "sinr": None,
        "rssi": None,
        "nsa_nr": None,
    }
    if not raw:
        return result

    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    for ln in lines:
        if not ln.startswith("+QENG:"):
            continue
        payload = ln.split(":", 1)[1].strip()
        parts = [p.strip().strip('"') for p in payload.split(",")]
        if not parts:
            continue

        tag = parts[0]
        if tag == "servingcell":
            if len(parts) >= 2:
                result["state"] = parts[1]
            if len(parts) >= 3:
                rat = parts[2]
                result["rat"] = rat
                if rat == "NR5G-SA" and len(parts) >= 15:
                    # servingcell,state,NR5G-SA,duplex,mcc,mnc,cellid,pcid,tac,arfcn,band,nr_dl_bw,rsrp,rsrq,sinr,scs,...
                    # Some firmwares omit tac (len 15) vs include tac (len 16+)
                    result["duplex"] = parts[3]
                    result["mcc"] = parts[4]
                    result["mnc"] = parts[5]
                    result["cell_id"] = parts[6]
                    result["pci"] = _to_int(parts[7])
                    # Detect whether parts[8] is TAC (hex) + parts[9] is ARFCN (>100000) or parts[8] is ARFCN directly
                    p8_int = _to_int(parts[8])
                    if p8_int is not None and p8_int > 100000 and len(parts) >= 15:
                        arfcn_idx = 8
                    else:
                        arfcn_idx = 9
                    if len(parts) > arfcn_idx + 5:
                        result["arfcn"] = _to_int(parts[arfcn_idx])
                        b = parts[arfcn_idx + 1]
                        result["band"] = f"n{b}" if b and not b.lower().startswith("n") else b
                        bw_code = _to_int(parts[arfcn_idx + 2])
                        result["bandwidth"] = _nr_bw_label(bw_code)
                        result["bandwidth_code"] = bw_code
                        # Locate RSRP (always negative -140..-30) to handle both firmware layouts (scs before or after rsrp)
                        rsrp_idx = arfcn_idx + 3
                        for cand in range(arfcn_idx + 3, min(len(parts) - 2, arfcn_idx + 6)):
                            v = _to_int(parts[cand])
                            if v is not None and -140 <= v <= -30:
                                rsrp_idx = cand
                                break
                        result["rsrp"] = _to_int(parts[rsrp_idx])
                        result["rsrq"] = _to_int(parts[rsrp_idx + 1])
                        result["sinr"] = _to_int(parts[rsrp_idx + 2])
                elif rat == "LTE" and len(parts) >= 16:
                    result["duplex"] = parts[3]
                    result["mcc"] = parts[4]
                    result["mnc"] = parts[5]
                    result["cell_id"] = parts[6]
                    result["pci"] = _to_int(parts[7])
                    result["arfcn"] = _to_int(parts[8])
                    result["band"] = f"B{parts[9]}"
                    bw_code = _to_int(parts[10])
                    result["bandwidth"] = LTE_BW_CODE_MAP.get(bw_code, "")
                    result["rsrp"] = _to_int(parts[13])
                    result["rsrq"] = _to_int(parts[14])
                    result["rssi"] = _to_int(parts[15])
                    if len(parts) >= 17:
                        result["sinr"] = _to_int(parts[16])
        elif tag == "LTE" and len(parts) >= 15:
            # Multi-line EN-DC (5G NSA) anchor
            result["rat"] = "5G-NSA"
            result["duplex"] = parts[1]
            result["mcc"] = parts[2]
            result["mnc"] = parts[3]
            result["cell_id"] = parts[4]
            result["pci"] = _to_int(parts[5])
            result["arfcn"] = _to_int(parts[6])
            result["band"] = f"B{parts[7]}"
            bw_code = _to_int(parts[8])
            result["bandwidth"] = LTE_BW_CODE_MAP.get(bw_code, "")
            result["rsrp"] = _to_int(parts[11])
            result["rsrq"] = _to_int(parts[12])
            result["rssi"] = _to_int(parts[13])
            result["sinr"] = _to_int(parts[14])
        elif tag == "NR5G-NSA" and len(parts) >= 10:
            # +QENG: "NR5G-NSA",mcc,mnc,pcid,rsrp,sinr,rsrq,arfcn,band,nr_dl_bw,scs
            result["rat"] = "NR5G-NSA"
            nr_band = parts[8]
            bw_code = _to_int(parts[9])
            nr_info = {
                "pci": _to_int(parts[3]),
                "rsrp": _to_int(parts[4]),
                "sinr": _to_int(parts[5]),
                "rsrq": _to_int(parts[6]),
                "arfcn": _to_int(parts[7]),
                "band": f"n{nr_band}" if nr_band and not nr_band.lower().startswith("n") else nr_band,
                "bandwidth": NR_BW_CODE_MAP.get(bw_code, ""),
            }
            result["nsa_nr"] = nr_info
            # Promote NR metrics as primary display for NSA
            result["band"] = f"{result['band']} + {nr_info['band']}" if result["band"] else nr_info["band"]
            result["rsrp"] = nr_info["rsrp"]
            result["sinr"] = nr_info["sinr"]
            result["rsrq"] = nr_info["rsrq"]
            result["pci"] = nr_info["pci"]
            result["arfcn"] = nr_info["arfcn"]
            result["bandwidth"] = nr_info["bandwidth"]

    nr = "NR" in str(result["rat"]).upper() or "5G" in str(result["rat"]).upper()
    rsrp_rng, rsrq_rng, sinr_rng = (NR_RSRP_RANGE, NR_RSRQ_RANGE, NR_SINR_RANGE) if nr else (LTE_RSRP_RANGE, LTE_RSRQ_RANGE, LTE_SINR_RANGE)
    result["rsrp"] = _checked(result["rsrp"], rsrp_rng)
    result["rsrq"] = _checked(result["rsrq"], rsrq_rng)
    result["sinr"] = _checked(result["sinr"], sinr_rng)
    if isinstance(result.get("nsa_nr"), dict):
        for k, rng in (("rsrp", NR_RSRP_RANGE), ("rsrq", NR_RSRQ_RANGE), ("sinr", NR_SINR_RANGE)):
            result["nsa_nr"][k] = _checked(result["nsa_nr"].get(k), rng)

    if result["mcc"] and result["mnc"]:
        plmn = f"{result['mcc']}{result['mnc']}"
        result["plmn"] = plmn
        result["carrier"] = PLMN_MAP.get(plmn, f"PLMN {plmn}")
    return result


def _scc_state_label(code: int | None, raw: str) -> str:
    # <scell_state>/<cell_state>: 0 Deconfigured, 1 Configuration deactivated, 2 Configuration activated
    return {0: "DECONFIGURED", 1: "CONFIGURED", 2: "ACTIVE"}.get(code, raw or "")


def parse_qcainfo(raw: str) -> list[dict[str, Any]]:
    """
    Parse Quectel AT+QCAINFO output into a list of carrier aggregation entries.

    Layouts (Quectel RG520N/RM5x0N AT manual V1.1, section AT+QCAINFO):
      LTE PCC:  "PCC",<freq>,<bandwidth RB>,<band>,<pcell_state>,<PCID>,<RSRP>,<RSRQ>,<RSSI>,<RSSNR>
      LTE SCC:  "SCC",<freq>,<bandwidth RB>,<band>,<scell_state>,<PCID>,<RSRP>,<RSRQ>,<RSSI>,<RSSNR>,<UL_configured>,...
      NR SA PCC: "PCC",<freq>,<NR_DL_bandwidth>,<NR_band>,<PCID>[,<NR_RSRP>,<NR_RSRQ>[,<NR_SNR>]]
      NR SA SCC: "SCC",<freq>,<NR_DL_bandwidth>,<NR_band>,<cell_state>,<PCID>,<UL_configured>,
                 <NR_UL_bandwidth>,<UL_ARFCN>[,<NR_RSRP>,<NR_RSRQ>[,<NR_SNR>]]
      NR EN-DC SCC (short): "SCC",<freq>,<NR_DL_bandwidth>,<NR_band>,<PCID>[,<NR_RSRP>,<NR_RSRQ>[,<NR_SNR>]]
    <NR_SNR> is in 1/100 dB.
    Live RM551E-GL (NR5G-SA) example, identifiers replaced:
      +QCAINFO: "PCC",<arfcn>,12,"NR5G BAND 41",868,-87,-11,1735
      +QCAINFO: "SCC",<arfcn>,3,"NR5G BAND 71",1,870,1,3,<ul_arfcn>,-91,-13,121
      +QCAINFO: "SCC",<arfcn>,11,"NR5G BAND 41",1,868,0,-,-,-88,-11,1600
    """
    carriers: list[dict[str, Any]] = []
    if not raw:
        return carriers
    # Split on the prefix as well as newlines: some RM551E firmware joins NR SCC rows without a newline.
    chunks = []
    for ln in raw.replace("+QCAINFO:", "\n+QCAINFO:").splitlines():
        ln = ln.strip()
        if ln.startswith("+QCAINFO:"):
            chunks.append(ln)
    for ln in chunks:
        payload = ln.split(":", 1)[1].strip()
        parts = [p.strip().strip('"') for p in payload.split(",")]
        if len(parts) < 4:
            continue
        role = parts[0].upper()
        if role not in ("PCC", "SCC"):
            continue
        arfcn = _to_int(parts[1])
        bw_raw = _to_int(parts[2])
        band_str = parts[3]
        is_nr = "NR5G" in band_str.upper()
        m_band = re.search(r'(?:BAND\s*|\b[nB])(\d+)|(\d+)\s*$', band_str, re.IGNORECASE)
        bnum = (m_band.group(1) or m_band.group(2)) if m_band else None
        band_short = (f"n{bnum}" if is_nr else f"B{bnum}") if bnum else band_str
        if is_nr:
            bw_label = _nr_bw_label(bw_raw)
        else:
            # LTE QCAINFO uses RB count (100=20MHz, 75=15MHz, 50=10MHz, 25=5MHz)
            rb_map = {6: "1.4 MHz", 15: "3 MHz", 25: "5 MHz", 50: "10 MHz", 75: "15 MHz", 100: "20 MHz"}
            bw_label = rb_map.get(bw_raw, "")

        pci = rsrp = rsrq = sinr = None
        state = "ACTIVE"
        ul_configured = None
        if is_nr:
            if role == "PCC":
                pci = _to_int(parts[4]) if len(parts) > 4 else None
                rsrp = _to_int(parts[5]) if len(parts) > 5 else None
                rsrq = _to_int(parts[6]) if len(parts) > 6 else None
                sinr = _nr_snr_to_db(parts[7]) if len(parts) > 7 else None
            else:
                st = _to_int(parts[4]) if len(parts) > 4 else None
                # SA SCC: parts[6] is <UL_configured> (0/1); EN-DC short SCC: parts[5] is RSRP (negative) or absent.
                sa_layout = len(parts) >= 7 and parts[6] in ("0", "1")
                if sa_layout:
                    state = _scc_state_label(st, parts[4])
                    pci = _to_int(parts[5])
                    ul_configured = parts[6] == "1"
                    rsrp = _to_int(parts[9]) if len(parts) > 9 else None
                    rsrq = _to_int(parts[10]) if len(parts) > 10 else None
                    sinr = _nr_snr_to_db(parts[11]) if len(parts) > 11 else None
                elif len(parts) >= 6 and st in (0, 1, 2) and (_to_int(parts[5]) is None or _to_int(parts[5]) >= 0) \
                        and len(parts) in (6, 9) and parts[4] in ("0", "1", "2") and \
                        (len(parts) == 6 or (_to_int(parts[6]) is not None and _to_int(parts[6]) < 0)):
                    # Legacy short SCC with state: role, freq, bw, band, state, pci, rsrp, rsrq, snr
                    state = _scc_state_label(st, parts[4])
                    pci = _to_int(parts[5])
                    rsrp = _to_int(parts[6]) if len(parts) > 6 else None
                    rsrq = _to_int(parts[7]) if len(parts) > 7 else None
                    sinr = _nr_snr_to_db(parts[8]) if len(parts) > 8 else None
                else:
                    # EN-DC short NR SCC: role, freq, bw, band, pci[, rsrp, rsrq[, snr]]
                    state = "ACTIVE"
                    pci = st
                    rsrp = _to_int(parts[5]) if len(parts) > 5 else None
                    rsrq = _to_int(parts[6]) if len(parts) > 6 else None
                    sinr = _nr_snr_to_db(parts[7]) if len(parts) > 7 else None
            rsrp = _checked(rsrp, NR_RSRP_RANGE)
            rsrq = _checked(rsrq, NR_RSRQ_RANGE)
        else:
            if role == "PCC":
                pci = _to_int(parts[5]) if len(parts) >= 10 else (_to_int(parts[4]) if len(parts) > 4 else None)
                base = 5 if len(parts) >= 10 else 4
                rsrp = _to_int(parts[base + 1]) if len(parts) > base + 1 else None
                rsrq = _to_int(parts[base + 2]) if len(parts) > base + 2 else None
                sinr = _to_int(parts[base + 4]) if len(parts) > base + 4 else None
            else:
                if len(parts) >= 6:
                    st = _to_int(parts[4])
                    state = _scc_state_label(st, parts[4]) if st in (0, 1, 2) else (parts[4] or "")
                    pci = _to_int(parts[5])
                    rsrp = _to_int(parts[6]) if len(parts) > 6 else None
                    rsrq = _to_int(parts[7]) if len(parts) > 7 else None
                    sinr = _to_int(parts[9]) if len(parts) > 9 else None
            rsrp = _checked(rsrp, LTE_RSRP_RANGE)
            rsrq = _checked(rsrq, LTE_RSRQ_RANGE)
            sinr = _checked(sinr, LTE_SINR_RANGE)

        entry = {
            "role": role,
            "rat": "NR5G" if is_nr else "LTE",
            "band": band_short,
            "band_name": band_str,
            "arfcn": arfcn,
            "bandwidth": bw_label,
            "state": state,
            "pci": pci,
            "rsrp": rsrp,
            "rsrq": rsrq,
            "sinr": sinr,
        }
        if ul_configured is not None:
            entry["ul_configured"] = ul_configured
        carriers.append(entry)
    return carriers


def parse_qrsrp(raw: str) -> list[dict[str, Any]]:
    """
    Parse Quectel AT+QRSRP output for 4x4 MIMO per-antenna RSRP.
    Example:
      +QRSRP: -85,-88,-86,-90,NR5G
    """
    labels = ["PRX (Ant 0)", "DRX (Ant 1)", "RX2 (Ant 2)", "RX3 (Ant 3)"]
    antennas: list[dict[str, Any]] = []
    if not raw:
        return antennas
    for ln in raw.splitlines():
        ln = ln.strip()
        if not ln.startswith("+QRSRP:"):
            continue
        payload = ln.split(":", 1)[1].strip()
        parts = [p.strip().strip('"') for p in payload.split(",")]
        if len(parts) >= 4:
            rat = parts[4] if len(parts) >= 5 else "NR5G"
            for idx in range(4):
                val = _to_int(parts[idx])
                # -140 or -32768 means disconnected/unused
                active = val is not None and -139 <= val <= -30
                antennas.append({
                    "index": idx,
                    "name": labels[idx],
                    "rat": rat,
                    "rsrp": val if active else None,
                    "active": active,
                })
            break
    return antennas


def parse_qtemp(raw: str) -> dict[str, int]:
    """
    Parse Quectel AT+QTEMP output.
    Example:
      +QTEMP:"modem-ambient-usr","38"
      +QTEMP:"cpuss-0-usr","44"
      +QTEMP:"pa-therm0-usr","41"
    """
    temps: dict[str, int] = {}
    if not raw:
        return temps
    for ln in raw.splitlines():
        ln = ln.strip()
        if not ln.startswith("+QTEMP:"):
            continue
        payload = ln.split(":", 1)[1].strip()
        parts = [p.strip().strip('"') for p in payload.split(",")]
        if len(parts) >= 2:
            val = _to_int(parts[1])
            if val is not None and -20 <= val <= 140:
                temps[parts[0]] = val
    return temps


def parse_qscan(raw: str) -> list[dict[str, Any]]:
    """
    Parse neighbor tower scan output from AT+QSCAN=3 or Suncomm LTE_NCELL (+QNERBCELINFO).
    Examples:
      +QSCAN: "NR5G",310,260,504990,412,-85,-10,23,41,12,1
      +QSCAN: "LTE",310,260,66536,105,-92,-11,14,66,5
      +QNERBCELINFO: "NR",627264,619,-104,-26,5,32
    """
    cells: list[dict[str, Any]] = []
    if not raw:
        return cells
    for ln in raw.splitlines():
        ln = ln.strip()
        if ln.startswith("+QSCAN:"):
            parts = [p.strip().strip('"') for p in ln.split(":", 1)[1].split(",")]
            if len(parts) >= 7:
                rat = parts[0].upper()
                mcc, mnc = parts[1], parts[2]
                arfcn = _to_int(parts[3])
                pci = _to_int(parts[4])
                rsrp = _to_int(parts[5])
                rsrq = _to_int(parts[6])
                sinr = _to_int(parts[7]) if len(parts) >= 8 else None
                band_num = _to_int(parts[8]) if len(parts) >= 9 else None
                band = (f"n{band_num}" if "NR" in rat else f"B{band_num}") if band_num else ""
                scs = parts[10] if len(parts) >= 11 else "1"
                nr_cell = "NR" in rat
                cells.append({
                    "rat": "NR5G" if nr_cell else "LTE",
                    "plmn": f"{mcc}{mnc}",
                    "carrier": PLMN_MAP.get(f"{mcc}{mnc}", f"{mcc}-{mnc}"),
                    "arfcn": arfcn,
                    "pci": pci,
                    "band": band,
                    "band_num": band_num,
                    "scs": scs,
                    "rsrp": _checked(rsrp, NR_RSRP_RANGE if nr_cell else LTE_RSRP_RANGE),
                    "rsrq": _checked(rsrq, NR_RSRQ_RANGE if nr_cell else LTE_RSRQ_RANGE),
                    "sinr": _checked(sinr, NR_SINR_RANGE if nr_cell else LTE_SINR_RANGE),
                })
        elif ln.startswith("+QNERBCELINFO:"):
            parts = [p.strip().strip('"') for p in ln.split(":", 1)[1].split(",")]
            if len(parts) >= 6:
                rat = "NR5G" if "NR" in parts[0].upper() else "LTE"
                nr_cell = rat == "NR5G"
                cells.append({
                    "rat": rat,
                    "plmn": "",
                    "carrier": "",
                    "arfcn": _to_int(parts[1]),
                    "pci": _to_int(parts[2]),
                    "band": "",
                    "band_num": None,
                    "scs": "1",
                    "rsrp": _checked(_to_int(parts[3]), NR_RSRP_RANGE if nr_cell else LTE_RSRP_RANGE),
                    "rsrq": _checked(_to_int(parts[4]), NR_RSRQ_RANGE if nr_cell else LTE_RSRQ_RANGE),
                    "sinr": _checked(_to_int(parts[5]), NR_SINR_RANGE if nr_cell else LTE_SINR_RANGE),
                })
    cells.sort(key=lambda c: c["rsrp"] if c["rsrp"] is not None else -999, reverse=True)
    return cells


def parse_qnwprefcfg(raw: str) -> dict[str, Any]:
    """
    Parse AT+QNWPREFCFG responses, e.g.:
      +QNWPREFCFG: "nr5g_band",2:25:41:66:71:77
      +QNWPREFCFG: "lte_band",2:4:12:66:71
      +QNWPREFCFG: "mode_pref",NR5G:LTE
    """
    out: dict[str, Any] = {}
    if not raw:
        return out
    for ln in raw.splitlines():
        ln = ln.strip()
        if not ln.startswith("+QNWPREFCFG:"):
            continue
        payload = ln.split(":", 1)[1].strip()
        parts = [p.strip().strip('"') for p in payload.split(",", 1)]
        if len(parts) == 2:
            key, val = parts[0], parts[1]
            if key in ("nr5g_band", "lte_band", "nsa_nr5g_band"):
                out[key] = [int(x) for x in val.split(":") if x.isdigit()]
            else:
                out[key] = val
    return out


def parse_cops(raw: str) -> str:
    if not raw:
        return ""
    m = re.search(r'\+COPS:\s*\d+,\d+,"([^"]*)"', raw)
    return m.group(1).strip() if m else ""


def parse_qgmr(raw: str) -> str:
    if not raw:
        return ""
    for ln in raw.splitlines():
        s = ln.strip()
        if s and s != "OK" and not s.startswith("AT"):
            return s
    return ""


def parse_band_colon_str(val: str) -> list[int]:
    if not val:
        return []
    return sorted({int(x) for x in str(val).split(":") if x.strip().isdigit()})


def format_band_colon_str(bands: list[int]) -> str:
    return ":".join(str(int(b)) for b in sorted({int(x) for x in bands if str(x).isdigit()}))


def build_wapi_ttl_payload(enabled: bool, ttl: int, ttlv6: int, reapply: bool = True, interval: int = 5) -> dict[str, Any]:
    return {
        "enabled": "1" if enabled else "0",
        "ttl": max(1, min(254, int(ttl))),
        "ttlv6": max(1, min(254, int(ttlv6))),
        "reapply": "1" if reapply else "0",
        "time": max(1, min(59, int(interval))),
    }


def build_wapi_cell_lock_payload(enable: bool, arfcn: int, pci: int, band: int | None = None, scs: str = "1") -> dict[str, Any]:
    payload: dict[str, Any] = {
        "enable": 1 if enable else 0,
        "freq": int(arfcn) if enable else 0,
        "pci": int(pci) if enable else 0,
        "scs": str(scs),
    }
    if band is not None:
        payload["band"] = int(band)
    return payload


def build_at_nr5g_lock_cmd(enable: bool, pci: int = 0, arfcn: int = 0, scs: int = 30, band: int = 41) -> str:
    """Build Quectel RM551E-GL AT+QNWLOCK="common/5g" command."""
    if not enable:
        return 'AT+QNWLOCK="common/5g",0'
    return f'AT+QNWLOCK="common/5g",{int(pci)},{int(arfcn)},{int(scs)},{int(band)}'


# access values evidenced in the stock web UI mock for ntraffic.get_devices: "LAN", "2.4G".
# "5G" is deliberately not mapped: it could mean 5 GHz Wi-Fi or cellular, so it is shown raw.
DEVICE_ACCESS_MAP = {
    "LAN": ("wired", "Wired"),
    "ETH": ("wired", "Wired"),
    "2.4G": ("wifi", "Wi-Fi 2.4 GHz"),
    "2.4GHZ": ("wifi", "Wi-Fi 2.4 GHz"),
    "5GHZ": ("wifi", "Wi-Fi 5 GHz"),
    "6G": ("wifi", "Wi-Fi 6 GHz"),
    "6GHZ": ("wifi", "Wi-Fi 6 GHz"),
}
_MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$|^[0-9A-Fa-f]{12}$")


def _norm_mac(val: Any) -> str | None:
    s = str(val or "").strip()
    if not s or not _MAC_RE.match(s):
        return None
    h = s.replace(":", "").replace("-", "").upper()
    return ":".join(h[i:i + 2] for i in range(0, 12, 2))


def parse_ntraffic_devices(resp: dict[str, Any]) -> dict[str, Any]:
    """
    Parse ntraffic.get_devices.
    Shape evidenced by the stock web UI (netstat module + Home "client list"):
      {"errcode": 0, "result": {"device": [{"hostname", "ipaddr", "macaddr", "access"}, ...]}}
    Only those four fields are evidenced; per-device traffic is not part of this response,
    so it is reported as unavailable. Unknown fields are never guessed.
    """
    out: dict[str, Any] = {"ok": False, "devices": [], "error": None, "traffic_available": False}
    if not isinstance(resp, dict):
        out["error"] = "Unexpected response from ntraffic.get_devices."
        return out
    err = resp.get("errcode", 0)
    if err not in (0, None):
        out["error"] = f"ntraffic.get_devices returned errcode {err}."
        return out
    result = resp.get("result")
    if result is None:
        out["ok"] = True
        return out
    if not isinstance(result, dict):
        out["error"] = "ntraffic.get_devices result is not an object."
        return out
    devs = result.get("device")
    if devs is None:
        out["ok"] = True
        return out
    if isinstance(devs, dict):
        devs = [devs]
    if not isinstance(devs, list):
        out["error"] = "ntraffic.get_devices device list has an unexpected format."
        return out
    for d in devs:
        if not isinstance(d, dict):
            continue
        hostname = str(d.get("hostname") or "").strip()
        name = hostname if hostname and hostname.lower() != "unknown" else None
        access_raw = str(d.get("access") or "").strip()
        kind, label = DEVICE_ACCESS_MAP.get(access_raw.upper(), (None, None))
        if access_raw and label is None:
            label = access_raw  # show exactly what the router returned, unclassified
        ip = str(d.get("ipaddr") or "").strip() or None
        traffic = None
        for key in ("rxbytes", "txbytes"):
            if key in d:
                traffic = traffic or {}
                traffic[key] = _to_int(d.get(key), None)
        out["devices"].append({
            "name": name,
            "hostname_raw": hostname or None,
            "ip": ip,
            "mac": _norm_mac(d.get("macaddr")),
            "access_raw": access_raw or None,
            "conn_kind": kind,
            "conn_label": label,
            "traffic": traffic,
        })
        if traffic:
            out["traffic_available"] = True
    out["ok"] = True
    return out


def parse_dhcp_hosts(resp: dict[str, Any]) -> list[dict[str, Any]]:
    """
    Parse dhcps.get_host (static DHCP reservations, not a lease list).
    Stock LAN page reads result.host as a list of {enabled, mac, ip, comment}.
    """
    if not isinstance(resp, dict) or resp.get("errcode", 0) not in (0, None):
        return []
    result = resp.get("result")
    if not isinstance(result, dict):
        return []
    hosts = result.get("host")
    if isinstance(hosts, dict):
        # The real router returns "host": {} when there are no reservations.
        hosts = [hosts] if hosts else []
    if not isinstance(hosts, list):
        return []
    out = []
    for h in hosts:
        if isinstance(h, dict):
            out.append({
                "mac": _norm_mac(h.get("mac")),
                "ip": str(h.get("ip") or "").strip() or None,
                "comment": str(h.get("comment") or "").strip() or None,
                "enabled": str(h.get("enabled", "1")) == "1",
            })
    return out


def parse_sms_text(raw: str) -> list[dict[str, Any]]:
    """Parse +CMGL or Suncomm sms result text into structured SMS messages."""
    msgs: list[dict[str, Any]] = []
    if not raw:
        return msgs
    lines = raw.splitlines()
    i = 0
    while i < len(lines):
        ln = lines[i].strip()
        if ln.startswith("+CMGL:"):
            # +CMGL: 0,"REC READ","+15551234567","","26/12/21,14:22:10-24"
            parts = [p.strip().strip('"') for p in ln.split(":", 1)[1].split(",")]
            idx = _to_int(parts[0], 0)
            status = parts[1] if len(parts) > 1 else ""
            sender = parts[2] if len(parts) > 2 else ""
            ts = ",".join(parts[4:]).strip('"') if len(parts) > 4 else ""
            body = lines[i + 1].strip() if i + 1 < len(lines) else ""
            msgs.append({"index": idx, "status": status, "number": sender, "time": ts, "body": body})
            i += 2
            continue
        i += 1
    return msgs


# ---------------------------------------------------------------------------
# Config Store (0600 permissions, never leaks secrets)
# ---------------------------------------------------------------------------

# v1.5: interface layouts ("classic" stays default) and dark/light theme ("dark" stays default).
UI_LAYOUTS = ("classic", "merlin", "glinet", "noc", "luci")
DEFAULT_UI_LAYOUT = "classic"
UI_THEMES = ("dark", "light")
DEFAULT_UI_THEME = "dark"
THEME_COLOR_KEYS = ("accent", "bg", "surface", "text", "ok", "warn", "bad")
_HEX_COLOR_RE = re.compile(r"^#(?:[0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})$")


def clean_ui_layout(value: Any) -> str:
    """Return a known layout name, or the default for anything else."""
    if isinstance(value, str) and value.strip().lower() in UI_LAYOUTS:
        return value.strip().lower()
    return DEFAULT_UI_LAYOUT


def clean_ui_theme(value: Any) -> str:
    """Return a known theme name, or the default for anything else."""
    if isinstance(value, str) and value.strip().lower() in UI_THEMES:
        return value.strip().lower()
    return DEFAULT_UI_THEME


def normalize_hex_color(value: Any) -> str:
    """Return #rrggbb for #RGB or #RRGGBB. Raise ValueError for anything else."""
    if not isinstance(value, str) or not _HEX_COLOR_RE.match(value):
        raise ValueError("Color must be a hex value such as #RGB or #RRGGBB.")
    raw = value.lower()
    if len(raw) == 4:
        raw = "#" + "".join(ch * 2 for ch in raw[1:])
    return raw


def clean_theme_colors(value: Any) -> dict[str, Any]:
    """Keep only known layouts, light/dark modes, color keys, and valid hex values."""
    out: dict[str, Any] = {}
    if not isinstance(value, dict):
        return out
    for layout, modes in value.items():
        if layout not in UI_LAYOUTS or not isinstance(modes, dict):
            continue
        cleaned_modes: dict[str, Any] = {}
        for mode, keys in modes.items():
            if mode not in UI_THEMES or not isinstance(keys, dict):
                continue
            cleaned_keys: dict[str, str] = {}
            for key, color in keys.items():
                if key not in THEME_COLOR_KEYS:
                    continue
                try:
                    cleaned_keys[key] = normalize_hex_color(color)
                except ValueError:
                    continue
            if cleaned_keys:
                cleaned_modes[mode] = cleaned_keys
        if cleaned_modes:
            out[layout] = cleaned_modes
    return out


def validate_theme_colors_patch(value: Any) -> dict[str, Any]:
    """Strictly validate a theme_colors patch. Unknown names and bad hex raise ValueError."""
    if not isinstance(value, dict):
        raise ValueError("theme_colors must be an object of layout colors.")
    out: dict[str, Any] = {}
    for layout, modes in value.items():
        if not isinstance(layout, str) or layout.strip().lower() not in UI_LAYOUTS:
            raise ValueError("Unknown theme. Use one of: " + ", ".join(UI_LAYOUTS) + ".")
        layout_name = layout.strip().lower()
        if not isinstance(modes, dict):
            raise ValueError("Each theme must map dark and light to color values.")
        cleaned_modes: dict[str, Any] = {}
        for mode, keys in modes.items():
            if not isinstance(mode, str) or mode.strip().lower() not in UI_THEMES:
                raise ValueError("Unknown color mode. Use dark or light.")
            mode_name = mode.strip().lower()
            if not isinstance(keys, dict):
                raise ValueError("Each color mode must be an object of hex colors.")
            cleaned_keys: dict[str, str] = {}
            for key, color in keys.items():
                if not isinstance(key, str) or key not in THEME_COLOR_KEYS:
                    raise ValueError("Unknown color key. Use one of: " + ", ".join(THEME_COLOR_KEYS) + ".")
                cleaned_keys[key] = normalize_hex_color(color)
            cleaned_modes[mode_name] = cleaned_keys
        out[layout_name] = cleaned_modes
    return out


def merge_theme_colors(current: Any, patch: dict[str, Any]) -> dict[str, Any]:
    merged = clean_theme_colors(current)
    for layout, modes in patch.items():
        slot = merged.setdefault(layout, {})
        for mode, keys in modes.items():
            dest = slot.setdefault(mode, {})
            dest.update(keys)
            if not dest:
                slot.pop(mode, None)
        if not slot:
            merged.pop(layout, None)
    return merged


def apply_theme_color_reset(current: Any, spec: Any) -> dict[str, Any]:
    colors = clean_theme_colors(current)
    if spec is True:
        return {}
    if not isinstance(spec, dict):
        raise ValueError("reset_theme_colors must be true, or name a layout and dark or light.")
    layout = spec.get("layout")
    mode = spec.get("ui_theme")
    if not isinstance(layout, str) or layout.strip().lower() not in UI_LAYOUTS:
        raise ValueError("Unknown theme. Use one of: " + ", ".join(UI_LAYOUTS) + ".")
    layout_name = layout.strip().lower()
    if mode is None:
        colors.pop(layout_name, None)
        return colors
    if not isinstance(mode, str) or mode.strip().lower() not in UI_THEMES:
        raise ValueError("Unknown color mode. Use dark or light.")
    mode_name = mode.strip().lower()
    slot = colors.get(layout_name)
    if isinstance(slot, dict):
        slot.pop(mode_name, None)
        if not slot:
            colors.pop(layout_name, None)
    return colors


def theme_boot_payload(cfg: dict[str, Any]) -> dict[str, Any]:
    return {
        "layout": clean_ui_layout(cfg.get("ui_layout")),
        "ui_theme": clean_ui_theme(cfg.get("ui_theme")),
        "theme_colors": clean_theme_colors(cfg.get("theme_colors")),
    }


def inject_theme_boot(html: str, cfg: dict[str, Any]) -> str:
    payload = json.dumps(theme_boot_payload(cfg), separators=(",", ":"))
    snippet = "<script>window.__SCC_THEME_BOOT__=" + payload + ";</script>"
    if "<head>" in html:
        return html.replace("<head>", "<head>\n" + snippet, 1)
    return snippet + html


def default_config() -> dict[str, Any]:
    return {
        "mode": "demo",  # "demo", "auto", "wapi", "ssh"
        "host": DEFAULT_HOST,
        "port": 80,
        "username": "root",
        "password": "",
        "ssh_port": 22,
        "ssh_user": "root",
        "ssh_key": "",
        "at_device": "auto",
        "ui_layout": DEFAULT_UI_LAYOUT,
        "ui_theme": DEFAULT_UI_THEME,
        "theme_colors": {},
        "watchdog": v15_features.default_watchdog_config(),
    }


_SSH_USER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]{0,31}$")
_AT_DEVICE_RE = re.compile(r"^/dev/[A-Za-z0-9_]+$")
_HOSTNAME_RE = re.compile(r"^(?=.{1,253}$)(?!-)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.(?!-)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$")
_VALID_MODES = ("demo", "auto", "wapi", "ssh")


def validate_host(value: Any) -> str:
    s = str(value or "").strip()
    if not s or s.startswith("-") or any(c.isspace() for c in s):
        raise ValueError("Invalid host: must be a valid IPv4/IPv6 address or hostname and must not start with '-'.")
    # Strip optional brackets for IPv6
    candidate = s[1:-1] if (s.startswith("[") and s.endswith("]")) else s
    try:
        ipaddress.ip_address(candidate)
        return candidate
    except ValueError:
        pass
    if not _HOSTNAME_RE.match(s):
        raise ValueError("Invalid host: must be a valid IPv4/IPv6 address or RFC hostname.")
    return s


def validate_ssh_user(value: Any) -> str:
    s = str(value or "").strip()
    if not _SSH_USER_RE.match(s):
        raise ValueError("Invalid ssh_user: must match ^[A-Za-z_][A-Za-z0-9_-]{0,31}$.")
    return s


def validate_at_device(value: Any) -> str:
    s = str(value or "").strip()
    if s == "auto" or _AT_DEVICE_RE.match(s):
        return s
    raise ValueError("Invalid at_device: must be 'auto' or match ^/dev/[A-Za-z0-9_]+$.")


def validate_port(value: Any, name: str = "port") -> int:
    if isinstance(value, bool):
        raise ValueError(f"Invalid {name}: must be an integer between 1 and 65535.")
    try:
        p = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"Invalid {name}: must be an integer between 1 and 65535.")
    if p < 1 or p > 65535:
        raise ValueError(f"Invalid {name}: must be between 1 and 65535.")
    return p


def _sanitize_loaded_config(cfg: dict[str, Any]) -> dict[str, Any]:
    defaults = default_config()
    if cfg.get("mode") not in _VALID_MODES:
        cfg["mode"] = defaults["mode"]
    try:
        cfg["host"] = validate_host(cfg.get("host"))
    except ValueError:
        cfg["host"] = defaults["host"]
    try:
        cfg["port"] = validate_port(cfg.get("port"), "port")
    except ValueError:
        cfg["port"] = defaults["port"]
    try:
        cfg["ssh_port"] = validate_port(cfg.get("ssh_port"), "ssh_port")
    except ValueError:
        cfg["ssh_port"] = defaults["ssh_port"]
    try:
        cfg["ssh_user"] = validate_ssh_user(cfg.get("ssh_user"))
    except ValueError:
        cfg["ssh_user"] = defaults["ssh_user"]
    try:
        cfg["at_device"] = validate_at_device(cfg.get("at_device"))
    except ValueError:
        cfg["at_device"] = defaults["at_device"]
    cfg["ui_layout"] = clean_ui_layout(cfg.get("ui_layout"))
    cfg["ui_theme"] = clean_ui_theme(cfg.get("ui_theme"))
    cfg["theme_colors"] = clean_theme_colors(cfg.get("theme_colors"))
    cfg["watchdog"] = v15_features.normalize_watchdog_config(cfg.get("watchdog") if isinstance(cfg.get("watchdog"), dict) else {})
    return cfg


def load_config() -> dict[str, Any]:
    cfg = default_config()
    if CONFIG_PATH.exists():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for k, v in data.items():
                    if k == "watchdog" and isinstance(v, dict):
                        cfg["watchdog"].update(v)
                    elif k in cfg:
                        cfg[k] = v
        except Exception:
            pass
    return _sanitize_loaded_config(cfg)


def save_config(cfg: dict[str, Any]) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_suffix(".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, indent=2)
    except Exception:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        raise
    os.chmod(str(tmp), stat.S_IRUSR | stat.S_IWUSR)
    tmp.replace(CONFIG_PATH)


def redact_config(cfg: dict[str, Any]) -> dict[str, Any]:
    safe = copy.deepcopy(cfg)
    safe["has_password"] = bool(safe.get("password"))
    safe["password"] = ""
    return safe


# ---------------------------------------------------------------------------
# Latency & Jitter Probe (stdlib)
# ---------------------------------------------------------------------------

def ping_command(target: str, count: int, platform: str | None = None) -> list[str]:
    """Return the OS-specific ping argv. macOS -W is milliseconds; Windows uses -n/-w."""
    plat = platform or sys.platform
    if plat == "win32":
        return ["ping", "-n", str(count), "-w", "2000", target]
    if plat == "darwin":
        return ["ping", "-c", str(count), "-W", "2000", target]
    return ["ping", "-c", str(count), "-W", "2", target]


def parse_ping_output(stdout: str, count: int, platform: str | None = None) -> tuple[list[float], float]:
    """Parse ping stdout into (samples_ms, loss_pct) for Linux, macOS, and Windows."""
    plat = platform or sys.platform
    samples: list[float] = []
    text = stdout or ""
    if plat == "win32":
        for m in re.finditer(r"time[=<]\s*([\d.]+)\s*ms", text, re.I):
            samples.append(float(m.group(1)))
        m_avg = re.search(r"Average\s*=\s*([\d.]+)\s*ms", text, re.I)
        m_loss = re.search(r"\((\d+)%\s*loss\)", text, re.I)
        if m_loss:
            loss_pct = float(m_loss.group(1))
        elif samples:
            loss_pct = round((1.0 - len(samples) / count) * 100.0, 1)
        else:
            loss_pct = 100.0
        if not samples and m_avg:
            samples.append(float(m_avg.group(1)))
        return samples, loss_pct
    for m in re.finditer(r"time=([\d.]+)\s*ms", text):
        samples.append(float(m.group(1)))
    m_loss = re.search(r"([\d.]+)%\s+packet loss", text)
    if m_loss:
        loss_pct = float(m_loss.group(1))
    elif samples:
        loss_pct = round((1.0 - len(samples) / count) * 100.0, 1)
    else:
        loss_pct = 100.0
    return samples, loss_pct


def run_latency_probe(target: str = "1.1.1.1", count: int = 6) -> dict[str, Any]:
    """Run quick ICMP ping probe (falls back to TCP connect timing if ping unavailable)."""
    target = re.sub(r"[^a-zA-Z0-9.:_-]", "", target.strip()) or "1.1.1.1"
    count = max(3, min(12, int(count)))
    samples: list[float] = []
    loss_pct = 0.0
    method = "icmp"
    try:
        proc = subprocess.run(
            ping_command(target, count),
            capture_output=True, text=True, timeout=15,
        )
        samples, loss_pct = parse_ping_output(proc.stdout, count)
    except Exception:
        method = "tcp"
        lost = 0
        for _ in range(count):
            t0 = time.perf_counter()
            try:
                with socket.create_connection((target, 443), timeout=2.0):
                    samples.append(round((time.perf_counter() - t0) * 1000.0, 2))
            except OSError:
                lost += 1
            time.sleep(0.12)
        loss_pct = round((lost / count) * 100.0, 1)

    if samples:
        avg_ms = round(sum(samples) / len(samples), 2)
        min_ms = round(min(samples), 2)
        max_ms = round(max(samples), 2)
        diffs = [abs(samples[i] - samples[i - 1]) for i in range(1, len(samples))]
        jitter_ms = round(sum(diffs) / len(diffs), 2) if diffs else 0.0
    else:
        avg_ms = min_ms = max_ms = jitter_ms = None

    return {
        "target": target,
        "method": method,
        "sent": count,
        "received": len(samples),
        "loss_pct": loss_pct,
        "min_ms": min_ms,
        "avg_ms": avg_ms,
        "max_ms": max_ms,
        "jitter_ms": jitter_ms,
        "samples_ms": [round(s, 2) for s in samples],
        "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(),
    }


# ---------------------------------------------------------------------------
# Transport 1: Suncomm O8 Ultra Web API (/wapi)
# ---------------------------------------------------------------------------

def _band_set(values: Any) -> set[int] | None:
    if values is None:
        return None
    out: set[int] = set()
    try:
        for v in values:
            out.add(int(v))
    except (TypeError, ValueError):
        return None
    return out


def _norm_perl(value: Any, ssh_style: bool = False) -> str:
    v = str(value or "").strip().upper().replace(" ", "")
    if ssh_style:
        # AT+QNWPREFCFG="mode_pref" reports e.g. "NR5G", "LTE:NR5G", "LTE", "AUTO".
        v = {"NR5G-SA": "NR5G", "NR5G-NSA": "LTE:NR5G", "NR5G:LTE": "LTE:NR5G"}.get(v, v)
    return v


def _check_band_readback(client: Any, res: dict[str, Any], nr5g_bands: list[int] | None,
                         lte_bands: list[int] | None, perl: str | None, ssh_style: bool = False) -> dict[str, Any]:
    """Read the bands/mode back after a write and compare with what was requested.

    Mismatch -> ok False with an explanation of what the router stayed on.
    Readback failure -> ok False, confirmed False, "sent, not confirmed".
    """
    try:
        rb = client.get_bands()
        if not isinstance(rb, dict):
            raise RuntimeError("unexpected readback")
    except Exception as exc:
        res["ok"] = False
        res["confirmed"] = False
        res["warning"] = f"Band/mode update was sent, not confirmed: readback failed ({str(exc)[:160]})."
        res["error"] = res["warning"]
        return res
    res["readback"] = rb
    diffs: list[str] = []
    for label, req, key in (("5G NR bands", nr5g_bands, "nr5g_bands"), ("LTE bands", lte_bands, "lte_bands")):
        if req is None:
            continue
        want = _band_set(req)
        got = _band_set(rb.get(key))
        if got is None:
            res["ok"] = False
            res["confirmed"] = False
            res["warning"] = f"Band/mode update was sent, not confirmed: the readback did not include {label}."
            res["error"] = res["warning"]
            return res
        if want != got:
            fmt = (lambda xs: ", ".join(("n" if key == "nr5g_bands" else "B") + str(x) for x in sorted(xs)) or "none")
            diffs.append(f"{label}: requested {fmt(want)}, router stayed on {fmt(got)}")
    if perl is not None:
        got_p = rb.get("perl")
        if got_p is None or str(got_p).strip() == "":
            res["ok"] = False
            res["confirmed"] = False
            res["warning"] = "Band/mode update was sent, not confirmed: the readback did not include the network mode."
            res["error"] = res["warning"]
            return res
        if _norm_perl(perl, ssh_style) != _norm_perl(got_p, ssh_style):
            diffs.append(f"network mode: requested {perl}, router stayed on {got_p}")
    if diffs:
        res["ok"] = False
        res["confirmed"] = False
        res["error"] = "Router did not apply the requested bands/mode. " + "; ".join(diffs) + "."
        return res
    res["confirmed"] = True
    return res


def _wapi_result(resp: dict[str, Any], action: str = "request") -> dict[str, Any]:
    err = resp.get("errcode", 0)
    ok = (err == 0 or str(err) == "0")
    if ok:
        return {"ok": True, "resp": resp}
    detail = resp.get("errmsg") or resp.get("msg") or ""
    if isinstance(resp.get("result"), str) and not detail:
        detail = resp["result"]
    err_str = f"Suncomm /wapi {action} failed (errcode {err})"
    if detail:
        err_str += f": {detail}"
    return {"ok": False, "error": err_str, "errcode": err, "resp": resp}


class SuncommWapiClient:
    """Client for Suncomm O8 Ultra Vue SPA /wapi JSON RPC interface."""

    def __init__(self, host: str, port: int = 80, password: str = "", timeout: float = 12.0):
        self.host = host.strip()
        self.port = int(port or 80)
        self.password = password
        self.timeout = timeout
        self.sid = ZERO_SID
        self._lock = threading.Lock()

    @property
    def base_url(self) -> str:
        if self.port == 80:
            return f"http://{self.host}/wapi"
        return f"http://{self.host}:{self.port}/wapi"

    def _raw_post(self, module: str, api: str, param: dict[str, Any] | None = None,
                  mid: int | None = None, sid: str | None = None, timeout: float | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {
            "ver": "1.0",
            "version": "1.0",
            "sid": sid if sid is not None else self.sid,
            "module": module,
            "api": api,
        }
        if mid is not None:
            body["mid"] = mid
        if param is not None:
            body["param"] = param

        req = urllib.request.Request(
            self.base_url,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return parse_wapi_json(raw)
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            parsed = parse_wapi_json(raw)
            parsed.setdefault("errcode", -exc.code)
            return parsed
        except Exception as exc:
            raise RuntimeError(f"Suncomm WAPI unreachable at {self.base_url}: {exc}") from exc

    def login(self) -> None:
        if not self.password:
            raise RuntimeError("Suncomm web password is not configured.")
        resp = self._raw_post(
            "login", "login",
            param={"password": encode_wapi_password(self.password)},
            sid=ZERO_SID,
        )
        if resp.get("errcode", -1) != 0:
            raise RuntimeError(f"Suncomm login rejected (errcode={resp.get('errcode')}).")
        sid = (resp.get("result") or {}).get("sid")
        if not sid:
            raise RuntimeError("Suncomm login succeeded but returned no session id.")
        self.sid = sid

    def call(self, module: str, api: str, param: dict[str, Any] | None = None,
             mid: int | None = None, timeout: float | None = None) -> dict[str, Any]:
        with self._lock:
            if self.sid == ZERO_SID:
                self.login()
            resp = self._raw_post(module, api, param=param, mid=mid, timeout=timeout)
            if resp.get("errcode") in (-1006, -1000):
                self.sid = ZERO_SID
                self.login()
                resp = self._raw_post(module, api, param=param, mid=mid, timeout=timeout)
            return resp

    def at_cmd(self, cmd: str, timeout: float = 15.0) -> str:
        resp = self.call("lte", "at_cmd", param={"cmd": cmd.strip()}, mid=0, timeout=timeout)
        res = resp.get("result")
        if isinstance(res, dict):
            return str(res.get("result", ""))
        return str(res or "")

    def get_overview(self) -> dict[str, Any]:
        sys_info = (self.call("system", "get_info").get("result") or {})
        lte_rt = (self.call("lte", "get_runtime", mid=0).get("result") or {})
        fan_res = (self.call("lte", "get_fan", mid=0).get("result") or {})
        ntraf = (self.call("ntraffic", "get_total").get("result") or {})

        # Pull rich Quectel RM551E-GL telemetry via lte.at_cmd
        qeng_raw = self.at_cmd('AT+QENG="servingcell"')
        qca_raw = self.at_cmd("AT+QCAINFO")
        qrsrp_raw = self.at_cmd("AT+QRSRP")
        qtemp_raw = self.at_cmd("AT+QTEMP")
        qgmr_raw = self.at_cmd("AT+QGMR")

        serving = parse_qeng_servingcell(qeng_raw)
        ca_list = parse_qcainfo(qca_raw)
        antennas = parse_qrsrp(qrsrp_raw)
        temps = parse_qtemp(qtemp_raw)
        modem_fw = parse_qgmr(qgmr_raw)

        info = lte_rt.get("info") or {}
        status = lte_rt.get("status") or {}
        v6 = lte_rt.get("ipv6status") or {}

        if not serving["carrier"] and info.get("LTE_COPS"):
            serving["carrier"] = parse_cops(info.get("LTE_COPS", "")) or serving["carrier"]
        # Suncomm reports 2147483647 (INT32_MAX) for LTE_RSRQ/LTE_SINR when unavailable; range checks drop it.
        if serving["rsrp"] is None and isinstance(info.get("LTE_RSRP"), (int, float)):
            serving["rsrp"] = _checked(int(info["LTE_RSRP"]), NR_RSRP_RANGE)
        if serving["rsrq"] is None and isinstance(info.get("LTE_RSRQ"), (int, float)):
            serving["rsrq"] = _checked(int(info["LTE_RSRQ"]), NR_RSRQ_RANGE)
        if serving["sinr"] is None and isinstance(info.get("LTE_SINR"), (int, float)):
            serving["sinr"] = _checked(int(info["LTE_SINR"]), NR_SINR_RANGE)
        reconcile_serving_bandwidth(serving, ca_list)

        return {
            "transport": "wapi",
            "host": self.host,
            "device": {
                "model": "Suncomm O8 Ultra",
                "modem": "Quectel RM551E-GL (SDX75)",
                "firmware": modem_fw or info.get("LTE_VER", ""),
                "os_version": sys_info.get("soft_version", ""),
                "imei": info.get("LTE_IMEI", ""),
                "iccid": info.get("LTE_ICCID", ""),
                "sim_slot": info.get("LTE_SIMSLOT"),  # None when missing; never assume slot 1
                # Router (system) uptime only; never fall back to the WAN session uptime.
                "uptime_sec": _to_int(sys_info.get("uptime"), None),
                "cpu_pct": _to_int(sys_info.get("cpu_percent"), None),
                "mem_pct": _to_int(sys_info.get("mem_percent"), None),
                "fan_target_c": _to_int(fan_res.get("temp"), None),
            },
            "wan": {
                "ipv4": status.get("ipv4addr", ""),
                "ipv6": v6.get("ipv6addr", ""),
                "dns1": status.get("ipv4dns1", ""),
                "dns2": status.get("ipv4dns2", ""),
                "proto": lte_rt.get("proto", "dhcp"),
                # O8 Ultra ntraffic.get_total uses "rxbytes"/"txbytes" (no underscore).
                "rx_bytes": _to_int(ntraf.get("rxbytes", ntraf.get("rx_bytes")), None),
                "tx_bytes": _to_int(ntraf.get("txbytes", ntraf.get("tx_bytes")), None),
                # WAN session uptime (what the stock UI shows as WAN uptime); None -> "—", never router uptime.
                "uptime_sec": _to_int(status.get("uptime"), None),
            },
            "serving": serving,
            "antennas": antennas,
            "ca": ca_list,
            "temps": temps,
            "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(),
        }

    def get_aim_sample(self) -> dict[str, Any]:
        qeng = parse_qeng_servingcell(self.at_cmd('AT+QENG="servingcell"', timeout=6.0))
        antennas = parse_qrsrp(self.at_cmd("AT+QRSRP", timeout=6.0))
        return {
            "rat": qeng["rat"],
            "band": qeng["band"],
            "pci": qeng["pci"],
            "cell_id": qeng.get("cell_id") or "",
            "arfcn": qeng["arfcn"],
            "rsrp": qeng["rsrp"],
            "rsrq": qeng["rsrq"],
            "sinr": qeng["sinr"],
            "antennas": antennas,
            "ts": time.time(),
        }

    def radio_bounce(self) -> dict[str, Any]:
        # A timeout or error from AT+CFUN=0 does not prove the radio stayed on,
        # so ALWAYS continue to the AT+CFUN=1 recovery loop below.
        cfun0_note = ""
        try:
            r0 = self.at_cmd("AT+CFUN=0", timeout=15.0)
            if "ERROR" in r0.upper():
                cfun0_note = f"AT+CFUN=0 reported an error: {r0.strip()}"
        except Exception as exc:
            r0 = f"ERROR: {exc}"
            cfun0_note = f"AT+CFUN=0 timed out or failed: {str(exc)[:160]}"
        time.sleep(2.0)
        r1 = ""
        last_err = ""
        for attempt in range(3):
            try:
                r1 = self.at_cmd("AT+CFUN=1", timeout=15.0)
                if "ERROR" not in r1.upper():
                    break
                last_err = r1.strip()
            except Exception as exc:
                last_err = str(exc)
            if attempt < 2:
                time.sleep(1.5)
        cfun_q = ""
        try:
            cfun_q = self.at_cmd("AT+CFUN?", timeout=10.0).strip()
        except Exception as exc:
            cfun_q = f"ERROR: {exc}"
        radio_on = ("+CFUN: 1" in cfun_q) or ("+CFUN:1" in cfun_q) or (
            "ERROR" not in r1.upper() and "OK" in r1.upper() and "+CFUN: 0" not in cfun_q and "+CFUN:0" not in cfun_q
        )
        if not radio_on:
            return {
                "ok": False,
                "error": (cfun0_note + "; " if cfun0_note else "") + f"Modem radio may still be OFF after AT+CFUN=0; AT+CFUN=1 recovery failed ({last_err or cfun_q}). Reboot the router or send AT+CFUN=1 manually.",
                "cfun0": r0.strip(),
                "cfun1": r1.strip(),
                "cfun_check": cfun_q,
            }
        out: dict[str, Any] = {"ok": True, "cfun0": r0.strip(), "cfun1": r1.strip(), "cfun_check": cfun_q}
        if cfun0_note:
            out["note"] = cfun0_note + "; radio was brought back up and verified with AT+CFUN?."
        return out

    def reboot(self) -> dict[str, Any]:
        resp = self.call("system", "reboot")
        return _wapi_result(resp, "reboot")

    def get_bands(self) -> dict[str, Any]:
        b = (self.call("lte", "get_band", mid=0).get("result") or {})
        m = (self.call("lte", "get_mode", mid=0).get("result") or {})
        return {
            "nr5g_bands": parse_band_colon_str(b.get("nr5g_band", "")),
            "nr5g_supported": parse_band_colon_str(b.get("def_nr5g_band", "")) or NR5G_BANDS,
            "lte_bands": parse_band_colon_str(b.get("lte_band", "")),
            "lte_supported": parse_band_colon_str(b.get("def_lte_band", "")) or LTE_BANDS,
            "mode": m.get("mode", "auto"),
            "perl": m.get("perl", "AUTO"),
        }

    def set_bands(self, nr5g_bands: list[int] | None = None, lte_bands: list[int] | None = None,
                  perl: str | None = None) -> dict[str, Any]:
        if nr5g_bands is not None and lte_bands is not None and len(nr5g_bands) == 0 and len(lte_bands) == 0:
            raise ValueError("Select at least one 5G NR or LTE band before applying.")
        res: dict[str, Any] = {"ok": True}
        errors: list[str] = []
        if nr5g_bands is not None:
            r = self.call("lte", "set_band", param={"nr5g_band": format_band_colon_str(nr5g_bands)}, mid=0)
            res["nr5g"] = r
            chk = _wapi_result(r, "5G NR band update")
            if not chk["ok"]:
                errors.append(chk["error"])
        if lte_bands is not None:
            r = self.call("lte", "set_band", param={"lte_band": format_band_colon_str(lte_bands)}, mid=0)
            res["lte"] = r
            chk = _wapi_result(r, "LTE band update")
            if not chk["ok"]:
                errors.append(chk["error"])
        if perl is not None:
            mode_val = "auto" if perl == "AUTO" else ("5g" if "NR5G" in perl else "4g")
            r = self.call("lte", "set_mode", param={"mode": mode_val, "perl": perl}, mid=0)
            res["mode"] = r
            chk = _wapi_result(r, "network mode update")
            if not chk["ok"]:
                errors.append(chk["error"])
        if errors:
            res["ok"] = False
            res["error"] = "; ".join(errors)
            return res
        return _check_band_readback(self, res, nr5g_bands, lte_bands, perl)

    def get_cell_lock(self) -> dict[str, Any]:
        nr = (self.call("lte", "get_cell", mid=0).get("result") or {})
        lte = (self.call("lte", "get_cell4g", mid=0).get("result") or {})
        scan = (self.call("lte", "get_cell_scan", mid=0).get("result") or {})
        return {
            "nr5g": {
                "enabled": _to_int(nr.get("enable"), 0) == 1,
                "arfcn": _to_int(nr.get("freq")),
                "pci": _to_int(nr.get("pci")),
                "band": _to_int(nr.get("band")),
                "scs": str(nr.get("scs", "1")),
            },
            "lte": {
                "enabled": str(lte.get("enable", "0")) == "1",
                "arfcn": _to_int(lte.get("freq")),
                "pci": _to_int(lte.get("pci")),
                "band": _to_int(lte.get("band")),
            },
            "neighbors": parse_qscan(scan.get("LTE_NCELL", "")),
        }

    def set_cell_lock(self, enable: bool, rat: str = "NR5G", arfcn: int = 0, pci: int = 0,
                      band: int | None = None, scs: str = "1") -> dict[str, Any]:
        rat_u = str(rat or "NR5G").upper()
        if not enable and rat_u == "ALL":
            r_nr = _wapi_result(
                self.call("lte", "set_cell", param=build_wapi_cell_lock_payload(False, 0, 0), mid=0),
                "NR5G cell unlock",
            )
            r_lte = _wapi_result(
                self.call("lte", "set_cell4g", param={"enable": "0", "freq": 0, "pci": 0, "entry": "1"}, mid=0),
                "LTE cell unlock",
            )
            if not r_nr["ok"] or not r_lte["ok"]:
                errs = [x["error"] for x in (r_nr, r_lte) if not x["ok"]]
                return {"ok": False, "error": "; ".join(errs), "nr5g": r_nr, "lte": r_lte}
            return {"ok": True, "nr5g": r_nr, "lte": r_lte}
        if rat_u.startswith("NR"):
            payload = build_wapi_cell_lock_payload(enable, arfcn, pci, band=band, scs=scs)
            resp = self.call("lte", "set_cell", param=payload, mid=0)
        else:
            payload = {"enable": "1" if enable else "0", "freq": int(arfcn) if enable else 0,
                       "pci": int(pci) if enable else 0, "entry": "1"}
            if band is not None:
                payload["band"] = int(band)
            resp = self.call("lte", "set_cell4g", param=payload, mid=0)
        return _wapi_result(resp, "cell lock")

    def scan_neighbors(self) -> list[dict[str, Any]]:
        # Try AT+QSCAN=3 first for full 5G+LTE details, fallback to lte.cell_scan
        try:
            raw = self.at_cmd("AT+QSCAN=3", timeout=45.0)
            cells = parse_qscan(raw)
            if cells:
                return cells
        except Exception:
            pass
        resp = self.call("lte", "cell_scan", param={}, mid=0, timeout=90.0)
        ncell = (resp.get("result") or {}).get("LTE_NCELL", "")
        if not ncell:
            ncell = (self.call("lte", "get_cell_scan", mid=0).get("result") or {}).get("LTE_NCELL", "")
        return parse_qscan(ncell)

    def get_network(self) -> dict[str, Any]:
        ttl = (self.call("ttl", "get", mid=0).get("result") or {})
        ipm = (self.call("lte", "get_ipmode", mid=0).get("result") or {})
        wan = (self.call("wan", "get").get("result") or {})
        wan_rt = (self.call("wan", "get_runtime").get("result") or {})
        lan = (self.call("lan", "get").get("result") or {})
        lte_cfg = (self.call("lte", "get", mid=0).get("result") or {})
        fan = (self.call("lte", "get_fan", mid=0).get("result") or {})
        return {
            "ttl": {
                "enabled": str(ttl.get("enabled", "0")) == "1",
                "ttl": _to_int(ttl.get("ttl"), 65),
                "ttlv6": _to_int(ttl.get("ttlv6"), 65),
                "reapply": str(ttl.get("reapply", "1")) == "1",
                "time": _to_int(ttl.get("time"), 5),
            },
            "ip_passthrough": {
                "enabled": str(ipm.get("ipmode", "0")) == "1",
                "lan_ip": lan.get("ipv4addr", self.host),
            },
            # No /wapi read in the saved web UI reports Ethernet link state, speed or duplex,
            # so these are the ports' rated speeds and link/duplex are reported as unknown.
            "ports": [
                {"name": "2.5G WAN/LAN", "role": "LAN" if str(wan.get("disabled", "1")) == "1" else "WAN",
                 "speed": "2500 Mbps", "speed_kind": "rated", "duplex": None, "link": None, "proto": wan.get("proto", "dhcp")},
                {"name": "1G LAN 1", "role": "LAN", "speed": "1000 Mbps", "speed_kind": "rated", "duplex": None, "link": None},
                {"name": "1G LAN 2", "role": "LAN", "speed": "1000 Mbps", "speed_kind": "rated", "duplex": None, "link": None},
            ],
            "ports_note": "Rated port speeds. Live link state and negotiated speed are not reported by the router web API.",
            "wan_mode_disabled": str(wan.get("disabled", "1")) == "1",
            "wan_proto": wan.get("proto", "dhcp"),
            "wan_runtime": wan_rt,
            "offload": {
                "tcp_bbr": str(lte_cfg.get("tcp_bbr", "0")) == "1",
                "xlat_464": str(lte_cfg.get("lte_464xlat", "0")) == "1",
                "mtu": _to_int(lte_cfg.get("mtu"), 1500),
                "roaming": str(lte_cfg.get("roam", "1")) == "1",
            },
            "fan_target_c": _to_int(fan.get("temp"), 75),
            "apns": lte_cfg.get("list") or [],
            "current_apn": str(lte_cfg.get("current_apn", "0")),
        }

    def set_ttl(self, enabled: bool, ttl: int, ttlv6: int, reapply: bool = True, interval: int = 5) -> dict[str, Any]:
        payload = build_wapi_ttl_payload(enabled, ttl, ttlv6, reapply, interval)
        resp = self.call("ttl", "set", param=payload, mid=0)
        return _wapi_result(resp, "TTL update")

    def set_ip_passthrough(self, enabled: bool) -> dict[str, Any]:
        resp = self.call("lte", "set_ipmode", param={"ipmode": "1" if enabled else "0"}, mid=0)
        return _wapi_result(resp, "IP passthrough")

    def set_port_mode(self, port_role: str) -> dict[str, Any]:
        # Suncomm O8 Ultra WanPage expects wan.set param {"network": "lan" | "wan"}
        net = "lan" if port_role.strip().upper() == "LAN" else "wan"
        resp = self.call("wan", "set", param={"network": net})
        return _wapi_result(resp, f"port role -> {net.upper()}")

    def set_fan_temp(self, temp_c: int) -> dict[str, Any]:
        t = max(40, min(150, int(temp_c)))
        resp = self.call("lte", "set_fan", param={"temp": t}, mid=0)
        return _wapi_result(resp, "fan target")

    def save_apn(self, action: str, data: dict[str, Any]) -> dict[str, Any]:
        if action == "add":
            param = {
                "lteName": data.get("name", "Custom"),
                "lteApn": data.get("apn", ""),
                "authType": str(data.get("auth_type", "0")),
            }
            if data.get("username"):
                param["lteAccount"] = data["username"]
            if data.get("password"):
                param["ltePwd"] = data["password"]
            resp = self.call("lte", "add_apn", param=param, mid=0)
        elif action == "delete":
            resp = self.call("lte", "del_apn", param={"id": str(data.get("id", ""))}, mid=0)
        elif action == "select":
            resp = self.call("lte", "set", param={"current_apn": str(data.get("id", "0"))}, mid=0)
        else:
            raise ValueError(f"Unknown APN action: {action}")
        return _wapi_result(resp, f"APN {action}")

    def get_devices(self) -> dict[str, Any]:
        parsed = parse_ntraffic_devices(self.call("ntraffic", "get_devices", mid=0))
        reservations: list[dict[str, Any]] = []
        try:
            reservations = parse_dhcp_hosts(self.call("dhcps", "get_host", mid=0))
        except Exception:
            reservations = []
        by_mac = {r["mac"]: r for r in reservations if r.get("mac")}
        for d in parsed["devices"]:
            res = by_mac.get(d["mac"]) if d.get("mac") else None
            d["reserved_ip"] = res["ip"] if res else None
            d["reservation_comment"] = res["comment"] if res else None
        parsed["reservations"] = reservations
        parsed["source"] = "ntraffic.get_devices"
        parsed["transport"] = "wapi"
        return parsed

    # -- SIM slot (v1.2.2) ---------------------------------------------------
    def simslot_get(self) -> dict[str, Any] | None:
        resp = self.call("lte", "get_simslot", mid=0)
        res = resp.get("result")
        return res if isinstance(res, dict) else None

    def simslot_set(self, param: dict[str, Any]) -> dict[str, Any]:
        resp = self.call("lte", "set_simslot", param=param, mid=0)
        return _wapi_result(resp, "SIM slot")

    def active_simslot(self) -> Any:
        # lte.get_runtime info.LTE_SIMSLOT is the slot in use (stock Home page shows it as SIM1/SIM2/ESIM).
        # No default: a missing value stays unknown.
        rt = (self.call("lte", "get_runtime", mid=0).get("result") or {})
        info = rt.get("info") if isinstance(rt, dict) else None
        return info.get("LTE_SIMSLOT") if isinstance(info, dict) else None

    def vpn_read_raw(self) -> dict[str, Any]:
        return self.call("vpn", "get", mid=0)

    def vpn_write_raw(self, param: dict[str, Any]) -> dict[str, Any]:
        return self.call("vpn", "set", param=param, mid=0)

    def get_sms(self) -> list[dict[str, Any]]:
        resp = self.call("lte", "get_sms", mid=0)
        raw = (resp.get("result") or {}).get("result", "")
        return parse_sms_text(raw)

    def delete_sms(self, index: int) -> dict[str, Any]:
        resp = self.call("lte", "del_sms", param={"index": int(index)}, mid=0)
        return _wapi_result(resp, "SMS delete")


# ---------------------------------------------------------------------------
# Transport 2: Direct SSH + Quectel AT Mode
# ---------------------------------------------------------------------------

class SuncommSshClient:
    """Direct OpenWrt SSH + Quectel AT command client."""

    def __init__(self, host: str, port: int = 22, user: str = "root", key_path: str = "", at_device: str = "auto"):
        self.host = host.strip()
        self.port = int(port or 22)
        self.user = user.strip() or "root"
        self.key_path = key_path.strip()
        self.at_device = at_device.strip() or "auto"

    def _run_ssh(self, remote_cmd: str, timeout: float = 15.0) -> str:
        cmd = [
            "ssh",
            "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=6",
            "-o", "StrictHostKeyChecking=accept-new",
            "-p", str(self.port),
        ]
        if self.key_path:
            cmd.extend(["-i", os.path.expanduser(self.key_path)])
        cmd.append("--")
        cmd.append(f"{self.user}@{self.host}")
        cmd.append(remote_cmd)
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout).strip()
            raise RuntimeError(f"SSH command failed (rc={proc.returncode}): {err}")
        return proc.stdout

    def at_cmd(self, cmd: str, timeout: float = 18.0) -> str:
        q_cmd = shlex.quote(cmd.strip())
        dev = validate_at_device(self.at_device)
        q_dev = shlex.quote("" if dev == "auto" else dev)
        script = (
            f"CMD={q_cmd}; DEV={q_dev}; "
            "if [ -z \"$DEV\" ]; then "
            "  for d in /dev/ttyUSB2 /dev/ttyUSB3 /dev/mhi_DUN /dev/ttyUSB1; do [ -e \"$d\" ] && DEV=\"$d\" && break; done; "
            "fi; "
            "if command -v sms_tool >/dev/null 2>&1 && [ -n \"$DEV\" ]; then sms_tool -d \"$DEV\" at \"$CMD\"; "
            "elif command -v atcmd >/dev/null 2>&1; then atcmd \"$CMD\"; "
            "elif [ -n \"$DEV\" ]; then printf '%s\\r\\n' \"$CMD\" > \"$DEV\" && head -n 25 \"$DEV\"; "
            "else echo 'ERROR: No AT device or sms_tool found'; exit 1; fi"
        )
        return self._run_ssh(script, timeout=timeout)

    def get_overview(self) -> dict[str, Any]:
        qeng = parse_qeng_servingcell(self.at_cmd('AT+QENG="servingcell"'))
        ca = parse_qcainfo(self.at_cmd("AT+QCAINFO"))
        reconcile_serving_bandwidth(qeng, ca)
        antennas = parse_qrsrp(self.at_cmd("AT+QRSRP"))
        temps = parse_qtemp(self.at_cmd("AT+QTEMP"))
        fw = parse_qgmr(self.at_cmd("AT+QGMR"))
        sys_out = self._run_ssh(
            "cat /proc/uptime; echo '---'; uname -r; echo '---'; "
            "ip -4 -o addr show | grep -E 'rmnet|wwan|usb|eth' | head -n 4; echo '---'; "
            "cat /sys/class/thermal/thermal_zone0/temp 2>/dev/null || echo 0"
        )
        parts = sys_out.split("---")
        uptime_sec = int(float(parts[0].strip().split()[0])) if parts and parts[0].strip() else 0
        kernel = parts[1].strip() if len(parts) > 1 else ""
        wan_ip = ""
        if len(parts) > 2:
            m = re.search(r"inet\s+(\d+\.\d+\.\d+\.\d+)", parts[2])
            if m:
                wan_ip = m.group(1)
        if len(parts) > 3:
            soc_raw = _to_int(parts[3].strip(), 0)
            if soc_raw and soc_raw > 1000:
                temps["soc-mt7981"] = soc_raw // 1000

        return {
            "transport": "ssh",
            "host": self.host,
            "device": {
                "model": "Suncomm O8 Ultra",
                "modem": "Quectel RM551E-GL (SDX75)",
                "firmware": fw,
                "os_version": f"OpenWrt ({kernel})",
                "imei": "",
                "iccid": "",
                "sim_slot": 1,
                "uptime_sec": uptime_sec,
                "cpu_pct": None,
                "mem_pct": None,
                "fan_target_c": None,
            },
            "wan": {"ipv4": wan_ip, "ipv6": "", "dns1": "", "dns2": "", "proto": "rmnet/ssh", "rx_bytes": None, "tx_bytes": None,
                    "uptime_sec": None},
            "serving": qeng,
            "antennas": antennas,
            "ca": ca,
            "temps": temps,
            "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(),
        }

    def get_aim_sample(self) -> dict[str, Any]:
        qeng = parse_qeng_servingcell(self.at_cmd('AT+QENG="servingcell"', timeout=8.0))
        antennas = parse_qrsrp(self.at_cmd("AT+QRSRP", timeout=8.0))
        return {
            "rat": qeng["rat"], "band": qeng["band"], "pci": qeng["pci"], "arfcn": qeng["arfcn"],
            "rsrp": qeng["rsrp"], "rsrq": qeng["rsrq"], "sinr": qeng["sinr"], "antennas": antennas,
            "ts": time.time(),
        }

    def radio_bounce(self) -> dict[str, Any]:
        # A timeout or error from AT+CFUN=0 does not prove the radio stayed on,
        # so ALWAYS continue to the AT+CFUN=1 recovery loop below.
        cfun0_note = ""
        try:
            r0 = self.at_cmd("AT+CFUN=0")
            if "ERROR" in r0.upper():
                cfun0_note = f"AT+CFUN=0 reported an error: {r0.strip()}"
        except Exception as exc:
            r0 = f"ERROR: {exc}"
            cfun0_note = f"AT+CFUN=0 timed out or failed: {str(exc)[:160]}"
        time.sleep(2.0)
        r1 = ""
        last_err = ""
        for attempt in range(3):
            try:
                r1 = self.at_cmd("AT+CFUN=1")
                if "ERROR" not in r1.upper():
                    break
                last_err = r1.strip()
            except Exception as exc:
                last_err = str(exc)
            if attempt < 2:
                time.sleep(1.5)
        cfun_q = ""
        try:
            cfun_q = self.at_cmd("AT+CFUN?").strip()
        except Exception as exc:
            cfun_q = f"ERROR: {exc}"
        radio_on = ("+CFUN: 1" in cfun_q) or ("+CFUN:1" in cfun_q) or (
            "ERROR" not in r1.upper() and "OK" in r1.upper() and "+CFUN: 0" not in cfun_q and "+CFUN:0" not in cfun_q
        )
        if not radio_on:
            return {
                "ok": False,
                "error": (cfun0_note + "; " if cfun0_note else "") + f"Modem radio may still be OFF after AT+CFUN=0; AT+CFUN=1 recovery failed ({last_err or cfun_q}). Reboot the router or send AT+CFUN=1 manually.",
                "cfun0": r0.strip(),
                "cfun1": r1.strip(),
                "cfun_check": cfun_q,
            }
        out: dict[str, Any] = {"ok": True, "cfun0": r0.strip(), "cfun1": r1.strip(), "cfun_check": cfun_q}
        if cfun0_note:
            out["note"] = cfun0_note + "; radio was brought back up and verified with AT+CFUN?."
        return out

    def reboot(self) -> dict[str, Any]:
        self._run_ssh("reboot &", timeout=8.0)
        return {"ok": True}

    def get_bands(self) -> dict[str, Any]:
        nr = parse_qnwprefcfg(self.at_cmd('AT+QNWPREFCFG="nr5g_band"'))
        lte = parse_qnwprefcfg(self.at_cmd('AT+QNWPREFCFG="lte_band"'))
        mp = parse_qnwprefcfg(self.at_cmd('AT+QNWPREFCFG="mode_pref"'))
        return {
            "nr5g_bands": nr.get("nr5g_band", []),
            "nr5g_supported": NR5G_BANDS,
            "lte_bands": lte.get("lte_band", []),
            "lte_supported": LTE_BANDS,
            "mode": mp.get("mode_pref", "AUTO"),
            "perl": mp.get("mode_pref", "AUTO"),
        }

    def set_bands(self, nr5g_bands: list[int] | None = None, lte_bands: list[int] | None = None,
                  perl: str | None = None) -> dict[str, Any]:
        if nr5g_bands is not None and lte_bands is not None and len(nr5g_bands) == 0 and len(lte_bands) == 0:
            raise ValueError("Select at least one 5G NR or LTE band before applying.")
        res: dict[str, Any] = {"ok": True}
        errors: list[str] = []
        if nr5g_bands is not None:
            out = self.at_cmd(f'AT+QNWPREFCFG="nr5g_band",{format_band_colon_str(nr5g_bands)}')
            res["nr5g"] = out
            if "ERROR" in out.upper():
                errors.append(f"NR5G band AT error: {out.strip()}")
        if lte_bands is not None:
            out = self.at_cmd(f'AT+QNWPREFCFG="lte_band",{format_band_colon_str(lte_bands)}')
            res["lte"] = out
            if "ERROR" in out.upper():
                errors.append(f"LTE band AT error: {out.strip()}")
        if perl is not None:
            mode_map = {"AUTO": "AUTO", "NR5G": "NR5G", "NR5G-SA": "NR5G", "NR5G-NSA": "LTE:NR5G", "LTE": "LTE"}
            out = self.at_cmd(f'AT+QNWPREFCFG="mode_pref",{mode_map.get(perl, "AUTO")}')
            res["mode"] = out
            if "ERROR" in out.upper():
                errors.append(f"Mode AT error: {out.strip()}")
        if errors:
            res["ok"] = False
            res["error"] = "; ".join(errors)
            return res
        return _check_band_readback(self, res, nr5g_bands, lte_bands, perl, ssh_style=True)

    def get_cell_lock(self) -> dict[str, Any]:
        raw = self.at_cmd('AT+QNWLOCK="common/5g"')
        enabled = False
        pci = arfcn = band = None
        m = re.search(r'"common/5g",(\d+),(\d+),(\d+),(\d+)', raw)
        if m:
            enabled = True
            pci, arfcn, band = int(m.group(1)), int(m.group(2)), int(m.group(4))
        return {
            "nr5g": {"enabled": enabled, "arfcn": arfcn, "pci": pci, "band": band, "scs": "1"},
            "lte": {"enabled": False, "arfcn": None, "pci": None, "band": None},
            "neighbors": [],
        }

    def set_cell_lock(self, enable: bool, rat: str = "NR5G", arfcn: int = 0, pci: int = 0,
                      band: int | None = None, scs: str = "1") -> dict[str, Any]:
        rat_u = str(rat or "NR5G").upper()
        if enable and not rat_u.startswith("NR"):
            raise RuntimeError("LTE cell lock is not supported in SSH mode yet; use Web API mode")
        scs_khz = {"0": 15, "1": 30, "2": 60, "3": 120}.get(str(scs), 30)
        cmd = build_at_nr5g_lock_cmd(enable, pci=pci, arfcn=arfcn, scs=scs_khz, band=band or 41)
        out = self.at_cmd(cmd)
        if "ERROR" in out.upper():
            return {"ok": False, "error": f"AT cell lock failed: {out.strip()}", "raw": out.strip()}
        return {"ok": True, "raw": out.strip()}

    def scan_neighbors(self) -> list[dict[str, Any]]:
        return parse_qscan(self.at_cmd("AT+QSCAN=3", timeout=50.0))

    def get_network(self) -> dict[str, Any]:
        out = self._run_ssh(
            "for p in /sys/class/net/eth* /sys/class/net/lan* /sys/class/net/wan*; do "
            "  [ -d \"$p\" ] || continue; n=$(basename \"$p\"); "
            "  s=$(cat \"$p/speed\" 2>/dev/null || echo -1); "
            "  d=$(cat \"$p/duplex\" 2>/dev/null || echo unknown); "
            "  c=$(cat \"$p/carrier\" 2>/dev/null || echo 0); "
            "  echo \"PORT:$n:$s:$d:$c\"; "
            "done; "
            "uci get firewall.@defaults[0].flow_offloading 2>/dev/null || echo 0"
        )
        ports = []
        offload_flag = False
        for ln in out.splitlines():
            if ln.startswith("PORT:"):
                _, name, spd, dup, car = ln.split(":", 4)
                link = car.strip() == "1"
                spd_int = _to_int(spd, -1)
                ports.append({
                    "name": name,
                    "role": "WAN" if "wan" in name else "LAN",
                    "speed": f"{spd_int} Mbps" if link and spd_int and spd_int > 0 else None,
                    "speed_kind": "live",
                    "duplex": dup.title() if link else None,
                    "link": link,
                })
            elif ln.strip() == "1":
                offload_flag = True
        return {
            "ttl": {"enabled": None, "ttl": None, "ttlv6": None, "reapply": None, "time": None},
            "ip_passthrough": {"enabled": None, "lan_ip": self.host},
            "ports": ports,
            "wan_mode_disabled": None,
            "wan_proto": "ssh",
            "offload": {"tcp_bbr": None, "xlat_464": None, "mtu": None, "roaming": None, "flow_offloading": offload_flag},
            "fan_target_c": None,
            "apns": [],
            "current_apn": None,
        }

    def set_ttl(self, enabled: bool, ttl: int, ttlv6: int, reapply: bool = True, interval: int = 5) -> dict[str, Any]:
        ttl_v = max(1, min(254, int(ttl)))
        hl_v = max(1, min(254, int(ttlv6)))
        if enabled:
            cmd = (
                f"nft add table inet suncomm_ttl 2>/dev/null || true; "
                f"nft flush table inet suncomm_ttl 2>/dev/null || true; "
                f"nft 'add chain inet suncomm_ttl postrouting {{ type filter hook postrouting priority 300; policy accept; }}'; "
                f"nft 'add rule inet suncomm_ttl postrouting ip ttl set {ttl_v}'; "
                f"nft 'add rule inet suncomm_ttl postrouting ip6 hoplimit set {hl_v}'"
            )
        else:
            cmd = "nft delete table inet suncomm_ttl 2>/dev/null || true"
        self._run_ssh(cmd)
        return {"ok": True}

    def set_ip_passthrough(self, enabled: bool) -> dict[str, Any]:
        raise RuntimeError("Toggle IP Passthrough using Web API mode so OpenWrt bridge/VLAN hooks stay in sync.")

    def set_port_mode(self, port_role: str) -> dict[str, Any]:
        raise RuntimeError("Toggle 2.5G WAN/LAN role using Web API mode so Suncomm switch config stays in sync.")

    def set_fan_temp(self, temp_c: int) -> dict[str, Any]:
        raise RuntimeError("Fan target temperature is managed via Web API mode (lte.set_fan).")

    def save_apn(self, action: str, data: dict[str, Any]) -> dict[str, Any]:
        if action == "add":
            apn = str(data.get("apn", "")).replace('"', "")
            self.at_cmd(f'AT+CGDCONT=1,"IPV4V6","{apn}"')
            return {"ok": True}
        raise RuntimeError("Use Web API mode for full APN profile management.")

    def get_devices(self) -> dict[str, Any]:
        return {"ok": False, "devices": [], "reservations": [], "traffic_available": False,
                "source": None, "transport": "ssh",
                "error": "Connected devices are only available through the router web API (/wapi) in this version."}

    # -- SIM slot (v1.2.2): only through the router web API -------------------
    def simslot_get(self) -> dict[str, Any] | None:
        raise RuntimeError("SIM slot settings are only available through the router web API (/wapi).")

    def simslot_set(self, param: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("SIM slot settings are only available through the router web API (/wapi).")

    def active_simslot(self) -> Any:
        return None

    def vpn_read_raw(self) -> dict[str, Any]:
        raise RuntimeError("VPN settings are only available through the router web API (/wapi).")

    def vpn_write_raw(self, param: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("VPN settings are only available through the router web API (/wapi).")

    def get_sms(self) -> list[dict[str, Any]]:
        self.at_cmd("AT+CMGF=1")
        return parse_sms_text(self.at_cmd('AT+CMGL="ALL"'))

    def delete_sms(self, index: int) -> dict[str, Any]:
        out = self.at_cmd(f"AT+CMGD={int(index)}")
        return {"ok": "OK" in out.upper()}


# ---------------------------------------------------------------------------
# Transport 3: Interactive Demo Provider (RM551E-GL 5G SA 3CC)
# ---------------------------------------------------------------------------

class DemoModemClient:
    """Realistic interactive Quectel RM551E-GL (Snapdragon X75) simulator."""

    def __init__(self) -> None:
        self._start = time.time()
        self._nr5g_bands = [2, 25, 41, 66, 71, 77]
        self._lte_bands = [2, 4, 12, 66, 71]
        self._perl = "NR5G-SA"
        self._cell_lock = {"enabled": False, "arfcn": 504990, "pci": 412, "band": 41, "scs": "1"}
        self._ttl = {"enabled": True, "ttl": 65, "ttlv6": 65, "reapply": True, "time": 5}
        self._ippass = False
        self._port_role = "LAN"
        self._fan_c = 68
        self._apns = [
            {"id": "0", "default": True, "name": "T-Mobile 5G (fast.t-mobile.com)", "apn": "fast.t-mobile.com", "auth_type": "0"},
            {"id": "1", "default": False, "name": "FBB Home Internet (fbb.home)", "apn": "fbb.home", "auth_type": "0"},
        ]
        self._current_apn = "0"
        self._vpn: dict[str, Any] = {"disabled": "1", "proto": "l2tp", "mode": "local", "status": "0", "ipaddr": ""}
        self.vpn_writes: list[dict[str, Any]] = []
        self._sms = [
            {"index": 0, "status": "REC READ", "number": "456", "time": "26/12/21,14:12:08-24",
             "body": "T-Mobile: Your 5G Home Internet line is active. No data cap applies."},
            {"index": 1, "status": "REC READ", "number": "2220", "time": "26/12/20,09:44:19-24",
             "body": "SIM provisioning update completed successfully."},
        ]
        self._neighbors = [
            {"rat": "NR5G", "plmn": "310260", "carrier": "T-Mobile US", "arfcn": 504990, "pci": 412, "band": "n41", "band_num": 41, "scs": "1", "rsrp": -84, "rsrq": -10, "sinr": 23},
            {"rat": "NR5G", "plmn": "310260", "carrier": "T-Mobile US", "arfcn": 524000, "pci": 412, "band": "n41", "band_num": 41, "scs": "1", "rsrp": -86, "rsrq": -11, "sinr": 21},
            {"rat": "NR5G", "plmn": "310260", "carrier": "T-Mobile US", "arfcn": 389000, "pci": 118, "band": "n25", "band_num": 25, "scs": "0", "rsrp": -89, "rsrq": -11, "sinr": 18},
            {"rat": "NR5G", "plmn": "310260", "carrier": "T-Mobile US", "arfcn": 124410, "pci": 304, "band": "n71", "band_num": 71, "scs": "0", "rsrp": -78, "rsrq": -9, "sinr": 25},
            {"rat": "NR5G", "plmn": "310260", "carrier": "T-Mobile US", "arfcn": 504990, "pci": 219, "band": "n41", "band_num": 41, "scs": "1", "rsrp": -95, "rsrq": -13, "sinr": 12},
            {"rat": "LTE", "plmn": "310260", "carrier": "T-Mobile US", "arfcn": 66536, "pci": 105, "band": "B66", "band_num": 66, "scs": "0", "rsrp": -91, "rsrq": -11, "sinr": 15},
        ]

    def _rf_jitter(self) -> tuple[int, int, int, list[int]]:
        t = time.time()
        wave = math.sin(t * 0.7) * 1.8
        rsrp = int(round(-84 + wave + random.uniform(-1.2, 1.2)))
        sinr = int(round(22.5 + math.cos(t * 0.5) * 2.0 + random.uniform(-1.0, 1.0)))
        rsrq = int(round(-10 + random.uniform(-1.0, 1.0)))
        ants = [
            rsrp,
            rsrp - random.randint(1, 3),
            rsrp - random.randint(0, 2),
            rsrp - random.randint(2, 4),
        ]
        return rsrp, rsrq, sinr, ants

    def get_overview(self) -> dict[str, Any]:
        rsrp, rsrq, sinr, ants = self._rf_jitter()
        labels = ["PRX (Ant 0)", "DRX (Ant 1)", "RX2 (Ant 2)", "RX3 (Ant 3)"]
        uptime = int(48215 + (time.time() - self._start))
        wan_uptime = int(9120 + (time.time() - self._start))
        return {
            "transport": "demo",
            "host": f"{keepreach.derive_mgmt_addrs(getattr(self, 'cfg_host', None))['mgmt_ip']} (Demo)",
            "device": {
                "model": "Suncomm O8 Ultra",
                "modem": "Quectel RM551E-GL (SDX75)",
                "firmware": "RM551EGLAAR01A04M8G",
                "os_version": "OpenWrt 23.05 · MT7981BA",
                "imei": "123456789012345 (Demo)",
                "iccid": "8901260000000000000F",
                "sim_slot": 1,
                "uptime_sec": uptime,
                "cpu_pct": random.randint(7, 16),
                "mem_pct": 34,
                "fan_target_c": self._fan_c,
            },
            "wan": {
                "ipv4": "203.0.113.82",
                "ipv6": "2001:db8:8a12:4c10::2f",
                "dns1": "1.1.1.1",
                "dns2": "9.9.9.9",
                "proto": "rmnet_mhi0 · 5G SA",
                "rx_bytes": 184_920_441_200,
                "tx_bytes": 29_410_882_100,
                "uptime_sec": wan_uptime,
            },
            "serving": {
                "rat": "NR5G-SA" if self._perl != "LTE" else "LTE",
                "state": "NOCONN",
                "duplex": "TDD",
                "mcc": "310",
                "mnc": "260",
                "plmn": "310260",
                "carrier": "T-Mobile US",
                "cell_id": "01A4F8201",
                "pci": self._cell_lock["pci"] if self._cell_lock["enabled"] else 412,
                "arfcn": self._cell_lock["arfcn"] if self._cell_lock["enabled"] else 504990,
                "band": f"n{self._cell_lock['band']}" if self._cell_lock["enabled"] else "n41",
                "bandwidth": "100 MHz",
                "rsrp": rsrp,
                "rsrq": rsrq,
                "sinr": sinr,
                "rssi": rsrp + 27,
                "mimo": "4x4 MIMO · 256-QAM",
            },
            "antennas": [
                {"index": i, "name": labels[i], "rat": "NR5G", "rsrp": ants[i], "active": True}
                for i in range(4)
            ],
            "ca": [
                {"role": "PCC", "rat": "NR5G", "band": "n41", "band_name": "NR5G BAND 41", "arfcn": 504990, "bandwidth": "100 MHz", "state": "ACTIVE", "pci": 412, "rsrp": rsrp, "rsrq": rsrq, "sinr": sinr},
                {"role": "SCC", "rat": "NR5G", "band": "n41", "band_name": "NR5G BAND 41", "arfcn": 524000, "bandwidth": "90 MHz", "state": "ACTIVE", "pci": 412, "rsrp": rsrp - 2, "rsrq": rsrq - 1, "sinr": sinr - 2},
                {"role": "SCC", "rat": "NR5G", "band": "n25", "band_name": "NR5G BAND 25", "arfcn": 389000, "bandwidth": "20 MHz", "state": "ACTIVE", "pci": 118, "rsrp": rsrp - 5, "rsrq": rsrq - 1, "sinr": sinr - 4},
            ],
            "temps": {
                "modem-ambient-usr": 41 + random.randint(0, 2),
                "pa-therm0-usr": 45 + random.randint(0, 2),
                "cpuss-0-usr": 48 + random.randint(0, 2),
                "soc-mt7981": 46 + random.randint(0, 1),
            },
            "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(),
        }

    def get_aim_sample(self) -> dict[str, Any]:
        rsrp, rsrq, sinr, ants = self._rf_jitter()
        labels = ["PRX (Ant 0)", "DRX (Ant 1)", "RX2 (Ant 2)", "RX3 (Ant 3)"]
        return {
            "rat": "NR5G-SA",
            "band": f"n{self._cell_lock['band']}" if self._cell_lock["enabled"] else "n41",
            "pci": self._cell_lock["pci"] if self._cell_lock["enabled"] else 412,
            "cell_id": "00A4F102",
            "arfcn": self._cell_lock["arfcn"] if self._cell_lock["enabled"] else 504990,
            "rsrp": rsrp, "rsrq": rsrq, "sinr": sinr,
            "antennas": [{"index": i, "name": labels[i], "rat": "NR5G", "rsrp": ants[i], "active": True} for i in range(4)],
            "ts": time.time(),
        }

    def radio_bounce(self) -> dict[str, Any]:
        return {"ok": True, "cfun0": "OK (demo)", "cfun1": "OK (demo)"}

    def reboot(self) -> dict[str, Any]:
        return {"ok": True, "note": "Simulated reboot in demo mode"}

    def get_bands(self) -> dict[str, Any]:
        return {
            "nr5g_bands": list(self._nr5g_bands),
            "nr5g_supported": NR5G_BANDS,
            "lte_bands": list(self._lte_bands),
            "lte_supported": LTE_BANDS,
            "mode": "auto" if self._perl == "AUTO" else "5g",
            "perl": self._perl,
        }

    def set_bands(self, nr5g_bands: list[int] | None = None, lte_bands: list[int] | None = None,
                  perl: str | None = None) -> dict[str, Any]:
        if nr5g_bands is not None and lte_bands is not None and len(nr5g_bands) == 0 and len(lte_bands) == 0:
            raise ValueError("Select at least one 5G NR or LTE band before applying.")
        if nr5g_bands is not None:
            self._nr5g_bands = sorted(nr5g_bands)
        if lte_bands is not None:
            self._lte_bands = sorted(lte_bands)
        if perl is not None:
            self._perl = perl
        return {"ok": True}

    def get_cell_lock(self) -> dict[str, Any]:
        lte_lk = getattr(self, "_lte_cell_lock", {"enabled": False, "arfcn": None, "pci": None, "band": None})
        return {
            "nr5g": copy.deepcopy(self._cell_lock),
            "lte": copy.deepcopy(lte_lk),
            "neighbors": copy.deepcopy(self._neighbors),
        }

    def set_cell_lock(self, enable: bool, rat: str = "NR5G", arfcn: int = 0, pci: int = 0,
                      band: int | None = None, scs: str = "1") -> dict[str, Any]:
        rat_u = str(rat or "NR5G").upper()
        if not enable and rat_u == "ALL":
            self._cell_lock = {"enabled": False, "arfcn": 0, "pci": 0, "band": None, "scs": "1"}
            self._lte_cell_lock = {"enabled": False, "arfcn": None, "pci": None, "band": None}
            return {"ok": True}
        if rat_u.startswith("NR"):
            self._cell_lock = {"enabled": bool(enable), "arfcn": int(arfcn), "pci": int(pci),
                               "band": int(band or 41), "scs": str(scs)}
        else:
            self._lte_cell_lock = {"enabled": bool(enable), "arfcn": int(arfcn) if enable else None,
                                   "pci": int(pci) if enable else None, "band": int(band) if (enable and band) else None}
        return {"ok": True}

    def scan_neighbors(self) -> list[dict[str, Any]]:
        return copy.deepcopy(self._neighbors)

    def get_network(self) -> dict[str, Any]:
        return {
            "ttl": copy.deepcopy(self._ttl),
            "ip_passthrough": {"enabled": self._ippass, "lan_ip": keepreach.derive_mgmt_addrs(getattr(self, "cfg_host", None))["mgmt_ip"]},
            "ports": [
                {"name": "2.5G WAN/LAN (eth1)", "role": self._port_role, "speed": "2500 Mbps", "speed_kind": "rated", "duplex": None, "link": None, "proto": "dhcp"},
                {"name": "1G LAN 1 (lan1)", "role": "LAN", "speed": "1000 Mbps", "speed_kind": "rated", "duplex": None, "link": None},
                {"name": "1G LAN 2 (lan2)", "role": "LAN", "speed": "1000 Mbps", "speed_kind": "rated", "duplex": None, "link": None},
            ],
            "ports_note": "Example data. Rated port speeds; live link state is not reported by the router web API.",
            "wan_mode_disabled": self._port_role == "LAN",
            "wan_proto": "dhcp",
            "offload": {"tcp_bbr": True, "xlat_464": False, "mtu": 1500, "roaming": True, "flow_offloading": True},
            "fan_target_c": self._fan_c,
            "apns": copy.deepcopy(self._apns),
            "current_apn": self._current_apn,
        }

    def set_ttl(self, enabled: bool, ttl: int, ttlv6: int, reapply: bool = True, interval: int = 5) -> dict[str, Any]:
        self._ttl = {"enabled": bool(enabled), "ttl": int(ttl), "ttlv6": int(ttlv6), "reapply": bool(reapply), "time": int(interval)}
        return {"ok": True}

    def set_ip_passthrough(self, enabled: bool) -> dict[str, Any]:
        self.write_log = getattr(self, "write_log", []) + [("set_ipmode", bool(enabled))]
        self._ippass = bool(enabled)
        return {"ok": True}

    def set_port_mode(self, port_role: str) -> dict[str, Any]:
        self._port_role = "LAN" if port_role.upper() == "LAN" else "WAN"
        return {"ok": True}

    def set_fan_temp(self, temp_c: int) -> dict[str, Any]:
        self._fan_c = max(40, min(150, int(temp_c)))
        return {"ok": True}

    def save_apn(self, action: str, data: dict[str, Any]) -> dict[str, Any]:
        if action == "add":
            nid = str(max([int(a["id"]) for a in self._apns] or [0]) + 1)
            self._apns.append({"id": nid, "default": False, "name": data.get("name", "Custom"),
                               "apn": data.get("apn", ""), "auth_type": str(data.get("auth_type", "0"))})
        elif action == "delete":
            self._apns = [a for a in self._apns if str(a["id"]) != str(data.get("id"))]
        elif action == "select":
            self._current_apn = str(data.get("id", "0"))
        return {"ok": True}

    def at_cmd(self, cmd: str, timeout: float = 10.0) -> str:
        c = cmd.strip().upper()
        if "QENG" in c:
            return '+QENG: "servingcell","NOCONN","NR5G-SA","TDD",310,260,1A4F8201,412,1A2B3C,504990,41,16,-84,-10,23,1,-\r\n\r\nOK'
        if "QCAINFO" in c:
            return '+QCAINFO: "PCC",504990,12,"NR5G BAND 41",412,-84,-10,2310\r\n+QCAINFO: "SCC",124410,3,"NR5G BAND 71",1,304,1,3,124410,-89,-12,1180\r\n+QCAINFO: "SCC",524000,11,"NR5G BAND 41",1,412,0,-,-,-86,-11,2050\r\n\r\nOK'
        if "QRSRP" in c:
            return "+QRSRP: -84,-86,-85,-88,NR5G\r\n\r\nOK"
        if "QTEMP" in c:
            return '+QTEMP: "sdr0","41"\r\n+QTEMP: "aoss-0","45"\r\n+QTEMP: "cpuss-0","48"\r\n\r\nOK'
        if "QGMR" in c:
            return "RM551EGLAAR01A04M8G\r\n\r\nOK"
        if "NR5G_BAND" in c:
            return f'+QNWPREFCFG: "nr5g_band",{format_band_colon_str(self._nr5g_bands)}\r\n\r\nOK'
        if "LTE_BAND" in c:
            return f'+QNWPREFCFG: "lte_band",{format_band_colon_str(self._lte_bands)}\r\n\r\nOK'
        if "QSCAN" in c:
            return '+QSCAN: "NR5G",310,260,504990,412,-84,-10,23,41,12,1\r\n+QSCAN: "NR5G",310,260,389000,118,-89,-11,18,25,3,0\r\n+QSCAN: "NR5G",310,260,124410,304,-78,-9,25,71,3,0\r\n\r\nOK'
        if "COPS" in c:
            return '+COPS: 0,0,"T-Mobile US",13\r\n\r\nOK'
        if "QNETDEVSTATUS" in c:
            return '+QNETDEVSTATUS: 1,1,1,"203.0.113.82","2001:db8:8a12:4c10::2f"\r\n\r\nOK'
        if "DATA_INTERFACE" in c:
            return '+QCFG: "data_interface",1,0 (PCIe Gen3 x1)\r\n\r\nOK'
        return f"{cmd.strip()}\r\nOK (demo simulator)"

    def get_devices(self) -> dict[str, Any]:
        sample = {"errcode": 0, "result": {"device": [
            {"hostname": "example-laptop", "ipaddr": "192.168.88.21", "macaddr": "02:00:00:00:00:21", "access": "LAN"},
            {"hostname": "unknown", "ipaddr": "192.168.88.34", "macaddr": "02:00:00:00:00:34", "access": "2.4G"},
            {"hostname": "example-tablet", "ipaddr": "192.168.88.47", "macaddr": "02:00:00:00:00:47", "access": "2.4G"},
        ]}}
        base = keepreach.derive_mgmt_addrs(getattr(self, "cfg_host", None))["mgmt_ip"].rsplit(".", 1)[0]
        for dev in sample["result"]["device"]:
            dev["ipaddr"] = base + "." + dev["ipaddr"].rsplit(".", 1)[1]
        parsed = parse_ntraffic_devices(sample)
        for d in parsed["devices"]:
            d["reserved_ip"] = None
            d["reservation_comment"] = None
        parsed.update({"reservations": [], "source": "ntraffic.get_devices", "transport": "demo", "example": True})
        return parsed

    # -- SIM slot (v1.2.2) demo model -----------------------------------------
    def simslot_get(self) -> dict[str, Any] | None:
        if getattr(self, "_sim", None) is None:
            self._sim = {"simsw_rsrp_enable": "0", "simsw_time": "60", "simslot": "2", "simsw_rsrp_check_count": "3",
                         "simsw_rsrp": "-95", "pre_simslot": "2"}
            self._sim_active = "2"
        if getattr(self, "sim_read_fail", False):
            return None
        return dict(self._sim)

    def simslot_set(self, param: dict[str, Any]) -> dict[str, Any]:
        self.simslot_get()
        self.sim_writes = getattr(self, "sim_writes", []) + [dict(param)]
        self.write_log = getattr(self, "write_log", []) + [("set_simslot", dict(param))]
        if getattr(self, "sim_set_fail", False):
            return {"ok": False, "error": "demo: set_simslot failed"}
        if not getattr(self, "sim_ignore_set", False):
            for k, v in param.items():
                self._sim[k] = str(v)
            if str(param.get("simslot")) in ("1", "2", "3"):
                self._sim_active = str(param.get("simslot"))
        return {"ok": True}

    def active_simslot(self) -> Any:
        self.simslot_get()
        if getattr(self, "sim_active_unknown", False):
            return None
        return self._sim_active

    def vpn_read_raw(self) -> dict[str, Any]:
        return {"errcode": 0, "result": copy.deepcopy(self._vpn)}

    def vpn_write_raw(self, param: dict[str, Any]) -> dict[str, Any]:
        self.vpn_writes.append({k: v for k, v in param.items() if k not in VPN_SECRET_KEYS})
        self._vpn = copy.deepcopy(param)
        self._vpn["status"] = "0"
        self._vpn.setdefault("ipaddr", "")
        return {"errcode": 0}

    def get_sms(self) -> list[dict[str, Any]]:
        return copy.deepcopy(self._sms)

    def delete_sms(self, index: int) -> dict[str, Any]:
        self._sms = [m for m in self._sms if m["index"] != int(index)]
        return {"ok": True}


# ---------------------------------------------------------------------------
# App State & Transport Router
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# VPN (WireGuard) — Suncomm /wapi vpn.get / vpn.set
# Wire keys from the stock VPN page save function (diag asset VpnPage):
#   disabled "0"/"1", proto (l2tp|pptp|wireguard|gre), mode (local|global),
#   peerdns "0" (manual DNS) / "1", addresses, port (listen port; read back as listen_port),
#   public_key, private_key, preshared_key, persistent_keepalive, allowed_ips,
#   endpoint_host, endpoint_port, mtu, ipv4dns1, ipv4dns2. Status: status == "1" + ipaddr.
# ---------------------------------------------------------------------------

VPN_BACKUP_PATH = CONFIG_DIR / "vpn-previous.json"
VPN_SECRET_KEYS = ("private_key", "preshared_key", "password")


def parse_vpn_status(resp: dict[str, Any]) -> dict[str, Any]:
    """Summarise vpn.get without exposing secrets."""
    out: dict[str, Any] = {"ok": False, "error": None}
    if not isinstance(resp, dict):
        out["error"] = "Unexpected vpn.get response."
        return out
    if resp.get("errcode", 0) not in (0, None):
        out["error"] = f"vpn.get returned errcode {resp.get('errcode')}."
        return out
    r = resp.get("result")
    if not isinstance(r, dict):
        out["error"] = "vpn.get returned no settings."
        return out
    status = r.get("status")
    out.update({
        "ok": True,
        "enabled": (str(r.get("disabled")) != "1") if "disabled" in r else None,
        "proto": r.get("proto") or None,
        "mode": r.get("mode") or None,
        "connected": (str(status) == "1") if status is not None else None,
        "ipaddr": r.get("ipaddr") or None,
        "endpoint_host": r.get("endpoint_host") or None,
        "endpoint_port": r.get("endpoint_port") or None,
        "addresses": r.get("addresses") or None,
        "has_private_key": bool(r.get("private_key")),
        "has_preshared_key": bool(r.get("preshared_key")),
    })
    return out


def build_wireguard_vpn_param(parsed: dict[str, Any], mode: str = "global",
                              previous: dict[str, Any] | None = None) -> tuple[dict[str, Any], list[str]]:
    """
    Map a parsed WireGuard config to a vpn.set param.
    Missing optional values are never invented:
      - ListenPort / MTU / keepalive: omitted when absent from the .conf (router default unknown).
      - PresharedKey: omitted when absent; if the router currently holds one, it is cleared with ""
        so an old key is not silently reused (whether the router accepts "" is unverified).
      - DNS: manual DNS (peerdns "0") only when the .conf lists DNS servers; dns2 repeats dns1 when
        only one is given because the stock form requires both manual DNS entries.
    """
    notes: list[str] = []
    iface, peer = parsed["interface"], parsed["peer"]
    mode = "local" if str(mode).lower() == "local" else "global"
    param: dict[str, Any] = {
        "disabled": "0",
        "proto": "wireguard",
        "mode": mode,
        "addresses": ",".join(iface["addresses"]),
        "private_key": iface["private_key"],
        "public_key": peer["public_key"],
        "allowed_ips": ",".join(peer["allowed_ips"]),
        "endpoint_host": peer["endpoint_host"],
        "endpoint_port": str(peer["endpoint_port"]),
    }
    if iface.get("listen_port"):
        param["port"] = str(iface["listen_port"])
    else:
        notes.append("ListenPort not in .conf: omitted; the router's default is unverified.")
    if iface.get("mtu"):
        param["mtu"] = str(iface["mtu"])
    else:
        notes.append("MTU not in .conf: omitted; the router's default is unverified.")
    if peer.get("persistent_keepalive") is not None:
        param["persistent_keepalive"] = str(peer["persistent_keepalive"])
    else:
        notes.append("PersistentKeepalive not in .conf: omitted; the router's default is unverified.")
    if peer.get("preshared_key"):
        param["preshared_key"] = peer["preshared_key"]
    else:
        if previous and previous.get("preshared_key"):
            param["preshared_key"] = ""
            notes.append("No PresharedKey in .conf: clearing the preshared key currently stored on the router (never reusing or inventing one).")
        else:
            notes.append("No PresharedKey in .conf: none sent (never invented).")
    dns = list(iface.get("dns") or [])
    if dns:
        param["peerdns"] = "0"
        param["ipv4dns1"] = dns[0]
        param["ipv4dns2"] = dns[1] if len(dns) > 1 else dns[0]
        if len(dns) == 1:
            notes.append("Only one DNS server in .conf: DNS 2 repeats DNS 1 because the stock form requires both.")
        if len(dns) > 2:
            notes.append("More than two DNS servers in .conf: only the first two are used.")
    else:
        param["peerdns"] = "1"
        notes.append("No DNS in .conf: manual DNS off (peerdns=1).")
    return param, notes


def vpn_preview(parsed: dict[str, Any], param: dict[str, Any], notes: list[str]) -> dict[str, Any]:
    """Preview for the browser: keys masked, never the private or preshared key itself."""
    iface, peer = parsed["interface"], parsed["peer"]
    return {
        "addresses": iface["addresses"],
        "private_key_masked": wgconf.mask_key(iface["private_key"]),
        "listen_port": iface.get("listen_port"),
        "dns": iface.get("dns"),
        "mtu": iface.get("mtu"),
        "peer_public_key_masked": wgconf.mask_key(peer["public_key"]),
        "has_preshared_key": bool(peer.get("preshared_key")),
        "allowed_ips": peer["allowed_ips"],
        "endpoint_host": peer["endpoint_host"],
        "endpoint_port": peer["endpoint_port"],
        "persistent_keepalive": peer.get("persistent_keepalive"),
        "mode": param.get("mode"),
        "warnings": list(parsed.get("warnings") or []),
        "notes": notes,
        "wire_keys": sorted(k for k in param.keys()),
    }


def save_vpn_backup(settings: dict[str, Any], path: Path | None = None) -> None:
    path = path or VPN_BACKUP_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"saved_at": dt.datetime.now().isoformat(timespec="seconds"), "settings": settings}, f)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    os.chmod(path, 0o600)


def load_vpn_backup(path: Path | None = None) -> dict[str, Any] | None:
    path = path or VPN_BACKUP_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and isinstance(data.get("settings"), dict) else None
    except (OSError, json.JSONDecodeError):
        return None




VPN_PENDING: dict[str, dict[str, Any]] = {}
VPN_PENDING_TTL = 600


class VpnController:
    """VPN page operations. Reads vpn.get; writes only vpn.set, always after saving the previous settings."""

    def __init__(self, app: "SuncommApp") -> None:
        self.app = app

    def _client(self) -> Any:
        return self.app.get_client()

    def status(self) -> dict[str, Any]:
        try:
            st = parse_vpn_status(self._client().vpn_read_raw())
        except Exception as exc:
            st = {"ok": False, "error": str(exc)}
        backup = load_vpn_backup()
        st["has_backup"] = backup is not None
        st["backup_saved_at"] = backup.get("saved_at") if backup else None
        st["mode_meaning"] = "unknown"  # saved UI strings only say "Local" / "Global"
        return st

    def _read_settings(self) -> dict[str, Any]:
        resp = self._client().vpn_read_raw()
        if not isinstance(resp, dict) or resp.get("errcode", 0) not in (0, None) or not isinstance(resp.get("result"), dict):
            raise RuntimeError("Could not read current VPN settings (vpn.get); nothing was changed.")
        return copy.deepcopy(resp["result"])

    def preview(self, conf_text: str, mode: str = "global") -> dict[str, Any]:
        try:
            parsed = wgconf.parse_wireguard_conf(conf_text)
        except wgconf.WireGuardConfigError as exc:
            return {"ok": False, "error": str(exc)}
        try:
            current = self._read_settings()
        except Exception:
            current = None
        param, notes = build_wireguard_vpn_param(parsed, mode=mode, previous=current)
        token = secrets.token_urlsafe(18)
        now = time.time()
        for k in [k for k, v in VPN_PENDING.items() if now - v["ts"] > VPN_PENDING_TTL]:
            VPN_PENDING.pop(k, None)
        VPN_PENDING[token] = {"ts": now, "param": param}
        return {"ok": True, "token": token, "preview": vpn_preview(parsed, param, notes),
                "current": self.status()}

    def _backup_before_write(self, current: dict[str, Any]) -> None:
        if load_vpn_backup() is None:
            save_vpn_backup(current)

    def apply(self, token: str, confirm: bool) -> dict[str, Any]:
        if not confirm:
            return {"ok": False, "error": "Confirmation required before changing VPN settings."}
        pending = VPN_PENDING.pop(str(token or ""), None)
        if not pending or time.time() - pending["ts"] > VPN_PENDING_TTL:
            return {"ok": False, "error": "Preview expired or missing. Load the .conf again."}
        current = self._read_settings()
        self._backup_before_write(current)
        resp = self._client().vpn_write_raw(copy.deepcopy(pending["param"]))
        res = _wapi_result(resp, "VPN update")
        res.pop("resp", None)
        res["status"] = self.status()
        return res

    def disable(self, confirm: bool) -> dict[str, Any]:
        if not confirm:
            return {"ok": False, "error": "Confirmation required before turning the VPN off."}
        current = self._read_settings()
        self._backup_before_write(current)
        param = {k: v for k, v in current.items() if k not in ("status", "ipaddr")}
        param["disabled"] = "1"
        res = _wapi_result(self._client().vpn_write_raw(param), "VPN off")
        res.pop("resp", None)
        res["status"] = self.status()
        return res

    def restore(self, confirm: bool) -> dict[str, Any]:
        if not confirm:
            return {"ok": False, "error": "Confirmation required before restoring VPN settings."}
        backup = load_vpn_backup()
        if not backup:
            return {"ok": False, "error": "No saved VPN settings to restore."}
        settings = {k: v for k, v in backup["settings"].items() if k not in ("status", "ipaddr")}
        res = _wapi_result(self._client().vpn_write_raw(settings), "VPN restore")
        res.pop("resp", None)
        if res.get("ok"):
            try:
                VPN_BACKUP_PATH.unlink()
            except OSError:
                pass
        res["status"] = self.status()
        return res

# ---------------------------------------------------------------------------
# Keep Suncomm reachable (v1.2.0)
# ---------------------------------------------------------------------------

KEEP_BACKUP_PATH = CONFIG_DIR / "passthrough-backup.json"
KEEP_REPORT_PATH = CONFIG_DIR / "keep-probe-report.json"
KEEP_CASEB_STATE_PATH = CONFIG_DIR / "keep-caseb-state.json"

def keep_recovery_steps(host: Any = DEFAULT_HOST) -> list[str]:
    """Recovery steps written for the configured Suncomm address."""
    m = keepreach.derive_mgmt_addrs(host)
    return [
    "Plug the laptop straight into a Suncomm LAN port with a cable (not through the downstream router).",
    f"Give the laptop a manual IPv4 address such as {m['fallback_client_ip']}, mask 255.255.255.0, no gateway needed.",
    f"Open http://{m['mgmt_ip']}/ and turn IP passthrough off (stock page or this app).",
    "If the Suncomm still cannot be reached, a factory reset is the last resort; it erases all Suncomm settings.",
    ]


KEEP_RECOVERY_STEPS = keep_recovery_steps(DEFAULT_HOST)


def _write_private_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    os.chmod(path, 0o600)


def _read_json_file(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def tcp_reachable(host: str, port: int = 80, timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


class SshInspector:
    """Runs fixed read-only or keep-reachable scripts on the Suncomm over SSH.

    The stored admin password is passed to ssh through SSH_ASKPASS and the environment,
    never on the command line, and is never logged.
    """

    def __init__(self, host: str, port: int = 22, user: str = "root", password: str = "", key_path: str = ""):
        self.host = host
        self.port = int(port or 22)
        self.user = user or "root"
        self._password = password or ""
        self.key_path = key_path or ""

    def run(self, script: str, timeout: float = 25.0) -> dict[str, Any]:
        if not self._password and not self.key_path:
            return {"status": "no_credentials", "output": ""}
        if sys.platform == "win32" and self._password and not self.key_path:
            return {"status": "error", "output": "", "detail": WINDOWS_PASSWORD_SSH_MSG}
        env = dict(os.environ)
        cmd = ["ssh", "-p", str(self.port), "-o", "ConnectTimeout=6",
               "-o", "StrictHostKeyChecking=accept-new",
               "-o", "NumberOfPasswordPrompts=1"]
        askpass_path = None
        try:
            if self.key_path:
                cmd += ["-i", os.path.expanduser(self.key_path), "-o", "BatchMode=yes",
                        "-o", "PreferredAuthentications=publickey"]
            else:
                fd, askpass_path = tempfile.mkstemp(prefix="suncomm-askpass-", suffix=".sh")
                with os.fdopen(fd, "w") as f:
                    f.write('#!/bin/sh\nprintf "%s\\n" "$SUNCOMM_UI_ASKPASS"\n')
                os.chmod(askpass_path, 0o700)
                env["SUNCOMM_UI_ASKPASS"] = self._password
                env["SSH_ASKPASS"] = askpass_path
                env["SSH_ASKPASS_REQUIRE"] = "force"
                env.setdefault("DISPLAY", ":0")
                cmd += ["-o", "PreferredAuthentications=password,keyboard-interactive",
                        "-o", "PubkeyAuthentication=no"]
            cmd += ["--", f"{self.user}@{self.host}", "sh -s"]
            try:
                proc = subprocess.run(cmd, input=script, capture_output=True, text=True, timeout=timeout,
                                      env=env, start_new_session=True)
            except subprocess.TimeoutExpired:
                return {"status": "error", "output": "", "detail": "SSH timed out."}
            except OSError as exc:
                return {"status": "error", "output": "", "detail": f"ssh could not be started: {exc.__class__.__name__}"}
            if proc.returncode == 0:
                return {"status": "ok", "output": proc.stdout}
            err = (proc.stderr or "") + (proc.stdout or "")
            low = err.lower()
            if "permission denied" in low or "authentication fail" in low:
                return {"status": "refused", "output": ""}
            if any(x in low for x in ("connection refused", "timed out", "no route", "unreachable", "could not resolve")):
                return {"status": "unreachable", "output": ""}
            return {"status": "error", "output": proc.stdout,
                    "detail": keepreach.redact_text(err.strip()[:300], [self._password])}
        finally:
            env.pop("SUNCOMM_UI_ASKPASS", None)
            if askpass_path:
                try:
                    os.unlink(askpass_path)
                except OSError:
                    pass


# ---- demo model of a Suncomm shell (mock only) -----------------------------

DEMO_UCI_NETWORK = """network.loopback=interface
network.loopback.device='lo'
network.loopback.proto='static'
network.lan=interface
network.lan.device='br-lan'
network.lan.proto='static'
network.lan.ipaddr='192.168.88.1'
network.lan.netmask='255.255.255.0'
network.@device[0]=device
network.@device[0].name='br-lan'
network.@device[0].type='bridge'
"""
DEMO_UCI_FIREWALL = """firewall.@defaults[0]=defaults
firewall.@zone[0]=zone
firewall.@zone[0].name='lan'
firewall.@zone[0].network='lan'
firewall.@zone[0].input='ACCEPT'
firewall.@zone[1]=zone
firewall.@zone[1].name='wan'
firewall.@zone[1].network='wan'
firewall.@zone[1].input='REJECT'
"""


class DemoSuncommShell:
    """Very small model of the Suncomm over SSH for demo mode and tests.

    scenario: case_a | case_b | cant_tell | unrecognised | ssh_refused
    """

    def __init__(self, scenario: str = "cant_tell", mgmt_ip: str = keepreach.MGMT_DEFAULT_IP):
        self.scenario = scenario
        self.mgmt_ip = keepreach.derive_mgmt_addrs(mgmt_ip)["mgmt_ip"]
        self.network = DEMO_UCI_NETWORK.replace(keepreach.MGMT_DEFAULT_IP, self.mgmt_ip)
        self.firewall = DEMO_UCI_FIREWALL
        self.backup: dict[str, str] = {}
        self.confirmed = False
        self.rollback_timer: threading.Timer | None = None
        self.rollback_fired = False
        self.commands: list[str] = []
        self.passthrough = scenario in ("case_a", "case_b", "unrecognised")

    def _sections(self) -> dict[str, str]:
        if self.scenario == "unrecognised":
            return {"board": "unknown", "release": "", "tools": "uci no\nip yes\nconfig_network no",
                    "addrs": f"2: eth0    inet {self.mgmt_ip}/24 brd {self.mgmt_ip.rsplit('.', 1)[0]}.255 scope global eth0"
                    if not self.passthrough else "2: eth0    inet 100.64.0.10/24 scope global eth0",
                    "bridges": ""}
        lan_has_mgmt = not (self.passthrough and self.scenario == "case_b")
        keep = "suncomm_keep" in self.network or getattr(self, "runtime_addr", False)
        addrs = ["1: lo    inet 127.0.0.1/8 scope host lo"]
        if lan_has_mgmt or keep:
            addrs.append(f"5: br-lan    inet {self.mgmt_ip}/24 brd {self.mgmt_ip.rsplit('.', 1)[0]}.255 scope global br-lan")
        return {
            "board": "suncomm,o8-ultra-demo", "model": "Suncomm O8 Ultra (demo)",
            "release": "DISTRIB_ID='OpenWrt'\nDISTRIB_RELEASE='demo'",
            "tools": "uci yes\nip yes\nbrctl yes\nfw3 yes\niptables yes\nconfig_network yes",
            "uci_network": self.network, "uci_firewall": self.firewall,
            "uci_dhcp": "dhcp.lan=dhcp\ndhcp.lan.interface='lan'",
            "bridges": "bridge name\tbridge id\t\tSTP enabled\tinterfaces\nbr-lan\t\t7fff.020000000001\tno\t\tlan1\n\t\t\t\t\t\t\tlan2",
            "addrs": "\n".join(addrs), "routes": "", "listeners": "",
        }

    def run(self, script: str, timeout: float = 25.0) -> dict[str, Any]:
        self.commands.append("probe" if "===board" in script else "script")
        if self.scenario == "ssh_refused":
            return {"status": "refused", "output": ""}
        if "===board" in script:
            secs = self._sections()
            return {"status": "ok", "output": "\n".join(f"==={k}\n{v}" for k, v in secs.items()) + "\n===end\n"}
        if "APPLIED" in script and "ip addr add" in script:
            # v1.2.2 runtime-only apply: no uci change.
            self.confirmed = False
            self.runtime_scripts = getattr(self, "runtime_scripts", []) + [script]
            if "suncomm_keep" not in self.network:
                self.runtime_addr = True
            m = re.search(r"sleep (\d+(?:\.\d+)?);", script)
            secs = float(m.group(1)) if m else 180
            if self.rollback_timer:
                self.rollback_timer.cancel()
            self.rollback_timer = threading.Timer(secs, self._rollback_runtime)
            self.rollback_timer.daemon = True
            self.rollback_timer.start()
            return {"status": "ok", "output": "APPLIED\n"}
        if "CONFIRMED" in script and "uci commit" in script:
            self.confirmed = True
            self.backup.setdefault("network", self.network)
            self.backup.setdefault("firewall", self.firewall)
            if "network.suncomm_keep=interface" not in self.network:
                self.network += ("network.suncomm_keep=interface\nnetwork.suncomm_keep.device='br-lan'\n"
                                 "network.suncomm_keep.proto='static'\n" f"network.suncomm_keep.ipaddr='{self.mgmt_ip}'\n"
                                 "network.suncomm_keep.netmask='255.255.255.0'\n")
            for m in re.finditer(r"uci add_list firewall\.(\S+)\.network='suncomm_keep'", script):
                if "network='suncomm_keep'" not in self.firewall:
                    self.firewall += f"firewall.{m.group(1)}.network='suncomm_keep'\n"
            self.runtime_addr = False
            return {"status": "ok", "output": "CONFIRMED\n"}
        if "ROLLEDBACK" in script:
            self.runtime_addr = False
            return {"status": "ok", "output": "ROLLEDBACK\n"}
        if "APPLIED" in script:
            self.backup.setdefault("network", self.network)
            self.backup.setdefault("firewall", self.firewall)
            self.confirmed = False
            for line in script.splitlines():
                line = line.strip()
                m = re.match(r"uci set network\.suncomm_keep=interface$", line)
                if m:
                    if "network.suncomm_keep=interface" not in self.network:
                        self.network += "network.suncomm_keep=interface\n"
                    continue
                m = re.match(r"uci set network\.suncomm_keep\.(\w+)='([^']*)'$", line)
                if m:
                    key = f"network.suncomm_keep.{m.group(1)}="
                    self.network = "\n".join(l for l in self.network.splitlines() if not l.startswith(key)) + "\n"
                    self.network += f"{key}'{m.group(2)}'\n"
                    continue
                m = re.match(r"uci add_list firewall\.(\S+)\.network='suncomm_keep'", line)
                if m and "network='suncomm_keep'" not in self.firewall:
                    self.firewall += f"firewall.{m.group(1)}.network='suncomm_keep'\n"
            m = re.search(r"sleep (\d+(?:\.\d+)?);", script)
            secs = float(m.group(1)) if m else 180
            if self.rollback_timer:
                self.rollback_timer.cancel()
            self.rollback_timer = threading.Timer(secs, self._rollback)
            self.rollback_timer.daemon = True
            self.rollback_timer.start()
            return {"status": "ok", "output": "APPLIED\n"}
        if "CONFIRMED" in script:
            self.confirmed = True
            return {"status": "ok", "output": "CONFIRMED\n"}
        if "UNDONE" in script:
            self.confirmed = True
            self.runtime_addr = False
            self._restore()
            return {"status": "ok", "output": "UNDONE\n"}
        return {"status": "error", "output": "", "detail": "demo: unknown script"}

    def _restore(self) -> None:
        if "network" in self.backup:
            self.network = self.backup["network"]
            self.firewall = self.backup["firewall"]
        else:
            self.network = "\n".join(l for l in self.network.splitlines() if not l.startswith("network.suncomm_keep")) + "\n"
            self.firewall = "\n".join(l for l in self.firewall.splitlines() if "suncomm_keep" not in l) + "\n"

    def _rollback_runtime(self) -> None:
        if not self.confirmed and getattr(self, "runtime_addr", False):
            self.runtime_addr = False
            self.rollback_fired = True

    def reboot_sim(self) -> None:
        """A reboot drops runtime-only addresses and /tmp state."""
        self.runtime_addr = False
        self.confirmed = False

    def _rollback(self) -> None:
        if not self.confirmed:
            self._restore()
            self.rollback_fired = True


# ---- SIM slot control and SIM lock before passthrough (v1.2.2) -----------------

SIM_SAVED_PATH = CONFIG_DIR / "simslot-before.json"


def _saved_sim_values(saved: Any) -> dict[str, Any]:
    """Accepts {values: {...}} or the flat get_simslot result saved earlier."""
    if not isinstance(saved, dict):
        return {}
    v = saved.get("values")
    if isinstance(v, dict):
        return v
    return saved if "simslot" in saved else {}


def _sim_saved_path() -> Path:
    return CONFIG_DIR / "simslot-before.json"


def _keep_backup_path() -> Path:
    return CONFIG_DIR / "passthrough-backup.json"


def _keep_report_path() -> Path:
    return CONFIG_DIR / "keep-probe-report.json"


def _keep_caseb_state_path() -> Path:
    return CONFIG_DIR / "keep-caseb-state.json"
SIM_PENDING: dict[str, dict[str, Any]] = {}
SIM_SLOTS = ("1", "2", "3")
SIM_AUTO_FIELDS = ("simsw_time", "simsw_rsrp_enable", "simsw_rsrp", "simsw_rsrp_check_count")
SIM_LOCK_SENTENCE = ("Before passthrough is turned on, the SIM slot is locked to the slot in use, because in automatic mode the Suncomm "
                     "keeps switching slots in passthrough and drops the internet.")
SIM_OFF_WARNING = ("Turning passthrough off reboots the Suncomm, and the 2.5G port leaves its LAN. Move your downstream router's cable to a 1G port "
                   "on the Suncomm, or the ASUS loses its internet.")


def _slot_name(s: Any) -> str:
    s = str(s)
    return "eSIM" if s == "3" else f"slot {s}"


def _norm_slot(v: Any) -> str | None:
    if isinstance(v, bool) or v is None:
        return None
    s = str(v).strip()
    return s if s in SIM_SLOTS else None


def _sim_client_get(c: Any) -> dict[str, Any] | None:
    try:
        res = c.simslot_get()
    except Exception:
        return None
    return res if isinstance(res, dict) else None


def sim_describe(raw: dict[str, Any] | None) -> dict[str, Any]:
    if raw is None or raw.get("simslot") is None:
        return {"mode": "unknown", "slot": None, "label": "unknown"}
    cfg = str(raw.get("simslot")).strip()
    if cfg == "0":
        return {"mode": "auto", "slot": None, "label": "automatic"}
    if cfg in SIM_SLOTS:
        return {"mode": "fixed", "slot": cfg, "label": f"fixed {_slot_name(cfg)}"}
    return {"mode": "unknown", "slot": None, "label": "unknown"}


def determine_active_slot(c: Any, raw: dict[str, Any] | None) -> tuple[str | None, str]:
    """Which slot to lock to. Never falls back to a default."""
    d = sim_describe(raw)
    if d["mode"] == "fixed":
        return d["slot"], "already fixed"
    if d["mode"] != "auto":
        return None, "the SIM slot setting could not be read"
    try:
        act = c.active_simslot()
    except Exception:
        act = None
    s = _norm_slot(act)
    if s:
        return s, "LTE_SIMSLOT (slot in use, reported by the modem)"
    return None, "the slot in use (LTE_SIMSLOT) was not reported, so the active slot is unknown"


class SimController:
    def __init__(self, app: Any) -> None:
        self.app = app

    def _client(self) -> Any:
        return self.app.get_client()

    def _passthrough(self) -> bool | None:
        raw, _ = KeepController(self.app).read_ipmode()
        v = str(raw.get("ipmode")) if raw and raw.get("ipmode") is not None else None
        return (v == "1") if v in ("0", "1") else None

    def status(self) -> dict[str, Any]:
        c = self._client()
        raw = _sim_client_get(c)
        d = sim_describe(raw)
        pt = self._passthrough()
        act = None
        try:
            act = _norm_slot(c.active_simslot())
        except Exception:
            pass
        saved = _read_json_file(_sim_saved_path())
        saved_auto = bool(saved and str(_saved_sim_values(saved).get("simslot")) == "0")
        return {
            "ok": True, "mode": d["mode"], "slot": d["slot"], "label": d["label"],
            "active_slot": act, "passthrough_on": pt,
            "warn_auto_in_passthrough": bool(pt is True and d["mode"] == "auto"),
            "saved_automatic": saved_auto,
            "saved_at": (saved or {}).get("saved_at"),
            "writable": not isinstance(c, SuncommSshClient),
            "lock_sentence": SIM_LOCK_SENTENCE,
            "off_warning": SIM_OFF_WARNING,
        }

    def preview(self, target: Any) -> dict[str, Any]:
        t = str(target).strip()
        if t not in ("0",) + SIM_SLOTS:
            return {"ok": False, "error": "Choose automatic or slot 1, 2 or 3."}
        raw = _sim_client_get(self._client())
        cur = sim_describe(raw)
        if cur["mode"] == "unknown":
            return {"ok": False, "error": "Could not read the current SIM slot setting."}
        pt = self._passthrough()
        token = secrets.token_urlsafe(16)
        SIM_PENDING[token] = {"target": t, "created": time.time()}
        label = "automatic" if t == "0" else f"fixed {_slot_name(t)}"
        warnings = []
        if t == "0" and pt is True:
            warnings.append("Passthrough is on. Automatic SIM switching drops the internet about every 75 seconds in passthrough.")
        return {"ok": True, "token": token, "target": t, "current": cur["label"], "new": label,
                "warnings": warnings, "question": f"Change the SIM slot from {cur['label']} to {label}?"}

    def _write(self, param: dict[str, Any], expect: str) -> tuple[bool, str]:
        c = self._client()
        try:
            res = c.simslot_set(param)
        except Exception as e:
            return False, f"SIM slot change failed: {e}"
        if not res.get("ok", True):
            return False, "SIM slot change failed: " + str(res.get("error", "rejected"))
        back = _sim_client_get(c)
        if back is None or str(back.get("simslot")).strip() != expect:
            return False, "The SIM slot readback did not match the requested setting."
        return True, ""

    def apply(self, token: str, confirm: bool) -> dict[str, Any]:
        pend = SIM_PENDING.get(token or "")
        if not pend or time.time() - pend["created"] > 600:
            return {"ok": False, "error": "Preview the change first; the confirmation expired or is missing."}
        if confirm is not True:
            return {"ok": False, "error": "Explicit confirmation is required."}
        SIM_PENDING.pop(token, None)
        t = pend["target"]
        raw = _sim_client_get(self._client()) or {}
        if t == "0":
            param: dict[str, Any] = {"simslot": "0",
                                     "pre_simslot": str(raw.get("pre_simslot")) if _norm_slot(raw.get("pre_simslot")) else "1"}
            for k in SIM_AUTO_FIELDS:
                if raw.get(k) is not None:
                    param[k] = raw[k]
        else:
            param = {"simslot": t, "pre_simslot": t}
        ok, err = self._write(param, t)
        if not ok:
            return {"ok": False, "error": err}
        return {"ok": True, "message": "SIM slot set to " + ("automatic." if t == "0" else f"fixed {_slot_name(t)}.")}

    # -- passthrough ON: lock first -------------------------------------------
    def lock_before_passthrough(self, chosen: Any = None) -> dict[str, Any]:
        c = self._client()
        raw = _sim_client_get(c)
        if raw is None:
            return {"ok": False, "error": "Passthrough was not turned on: the SIM slot setting could not be read.", "sim_lock": "read_failed"}
        saved_at = dt.datetime.now().isoformat(timespec="seconds")
        _write_private_json(_sim_saved_path(), {"saved_at": saved_at, "values": copy.deepcopy(raw), "reason": "before passthrough"})
        d = sim_describe(raw)
        if d["mode"] == "fixed":
            return {"ok": True, "sim_lock": "already_fixed", "slot": d["slot"],
                    "message": f"SIM was already on fixed {_slot_name(d['slot'])}; left unchanged."}
        if chosen not in (None, ""):
            slot = _norm_slot(chosen)
            if not slot:
                return {"ok": False, "error": "Choose slot 1, 2 or 3.", "sim_lock": "bad_choice"}
            why = "chosen by the user"
        else:
            slot, why = determine_active_slot(c, raw)
        if not slot:
            return {"ok": False, "needs_slot_choice": True, "sim_lock": "unknown",
                    "error": f"Passthrough was not turned on: {why}. Choose the SIM slot to lock, then try again."}
        ok, err = self._write({"simslot": slot, "pre_simslot": slot}, slot)
        if not ok:
            return {"ok": False, "sim_lock": "failed",
                    "error": f"Passthrough was not turned on: locking the SIM to {_slot_name(slot)} failed. {err}"}
        return {"ok": True, "sim_lock": "locked", "slot": slot, "source": why,
                "message": f"SIM locked to {_slot_name(slot)} ({why})."}

    def restore_saved(self, confirm: bool) -> dict[str, Any]:
        if confirm is not True:
            return {"ok": False, "error": "Explicit confirmation is required."}
        saved = _read_json_file(_sim_saved_path())
        vals = _saved_sim_values(saved)
        if not isinstance(vals, dict) or str(vals.get("simslot")) != "0":
            return {"ok": False, "error": "No saved automatic SIM setting to restore."}
        param: dict[str, Any] = {"simslot": "0", "pre_simslot": str(vals.get("pre_simslot", "1"))}
        for k in SIM_AUTO_FIELDS:
            if vals.get(k) is not None:
                v = vals[k]
                try:
                    v = int(v) if k != "simsw_rsrp_enable" else str(v)
                except (TypeError, ValueError):
                    pass
                param[k] = v
        ok, err = self._write(param, "0")
        if not ok:
            return {"ok": False, "error": err}
        return {"ok": True, "message": "SIM slot set back to automatic with the saved settings."}


class KeepController:
    def __init__(self, app: Any, ssh_factory: Any = None, reach_fn: Any = None):
        self.app = app
        self._ssh_factory = ssh_factory
        self._reach = reach_fn

    # -- helpers -------------------------------------------------------------
    def _mode(self) -> str:
        return "demo" if self.app.cfg.get("mode") == "demo" else "live"

    def _client(self) -> Any:
        return self.app.get_client()

    def _host(self) -> str:
        return str(self.app.cfg.get("host") or DEFAULT_HOST)

    def _mgmt(self) -> dict[str, str]:
        """Management addresses derived from the configured Suncomm host."""
        return keepreach.derive_mgmt_addrs(self._host())

    def _secrets(self) -> list[str]:
        return [s for s in (self.app.cfg.get("password"),) if s]

    def read_ipmode(self) -> tuple[dict[str, Any] | None, str | None]:
        c = self._client()
        try:
            if isinstance(c, DemoModemClient):
                shell = self._demo_shell()
                return {"ipmode": "1" if (shell.passthrough or c._ippass) else "0"}, None
            if isinstance(c, SuncommWapiClient):
                resp = c.call("lte", "get_ipmode", mid=0)
                res = resp.get("result")
                if not isinstance(res, dict):
                    return None, f"unexpected response (errcode={resp.get('errcode')})"
                return res, None
            net = c.get_network()
            enabled = (net.get("ip_passthrough") or {}).get("enabled")
            if enabled is None:
                return None, "passthrough state is not available in this connection mode"
            return {"ipmode": "1" if enabled else "0"}, None
        except Exception as exc:
            return None, keepreach.redact_text(str(exc)[:200], self._secrets())

    def _demo_shell(self) -> DemoSuncommShell:
        if getattr(self.app, "_keep_demo_shell", None) is None:
            self.app._keep_demo_shell = DemoSuncommShell(getattr(self.app, "keep_demo_scenario", "cant_tell"),
                                                         self._mgmt()["mgmt_ip"])
        shell = self.app._keep_demo_shell
        want = self._mgmt()["mgmt_ip"]
        if getattr(shell, "mgmt_ip", want) != want:
            # The configured Suncomm address changed: rebuild the demo model around it.
            shell = DemoSuncommShell(shell.scenario, want)
            self.app._keep_demo_shell = shell
        return shell

    def _ssh(self) -> Any:
        if self._ssh_factory:
            return self._ssh_factory()
        if self._mode() == "demo":
            return self._demo_shell()
        cfg = self.app.cfg
        return SshInspector(self._host(), int(cfg.get("ssh_port", 22)), cfg.get("ssh_user", "root"),
                            cfg.get("password", ""), cfg.get("ssh_key", ""))

    def _mgmt_reachable(self) -> bool | None:
        if self._reach:
            return self._reach(self._mgmt()["mgmt_ip"])
        if self._mode() == "demo":
            shell = self._demo_shell()
            if shell.passthrough and shell.scenario in ("case_b", "unrecognised"):
                return "suncomm_keep" in shell.network or getattr(shell, "runtime_addr", False)
            return True
        return tcp_reachable(self._mgmt()["mgmt_ip"], 80)

    # -- status / passthrough ------------------------------------------------
    def status(self) -> dict[str, Any]:
        raw, err = self.read_ipmode()
        ipmode = str(raw.get("ipmode")) if raw and raw.get("ipmode") is not None else None
        backup = _read_json_file(_keep_backup_path())
        report = _read_json_file(_keep_report_path())
        state = _read_json_file(_keep_caseb_state_path()) or {}
        m = self._mgmt()
        mgmt = m["mgmt_ip"]
        return {
            "ok": True,
            "mode": self._mode(),
            "passthrough_on": (ipmode == "1") if ipmode in ("0", "1") else None,
            "ipmode": ipmode,
            "ipmode_fields": keepreach.redact_obj(raw, self._secrets()) if raw else None,
            "ipmode_error": err,
            "mgmt_ip": mgmt,
            "subnet": m["subnet"],
            "secondary_ip": m["secondary_ip"],
            "asus_secondary": m["secondary_ip"],
            "fallback_client_ip": m["fallback_client_ip"],
            "mgmt_reachable": self._mgmt_reachable(),
            "explanation": ("IP passthrough gives the cellular IP address straight to the device on the Suncomm's LAN port "
                            "(your downstream router) and turns off the Suncomm's own DHCP server, according to the vendor's text. "
                            f"On a Suncomm behind a downstream router, the admin page at {mgmt} stayed reachable "
                            "after passthrough was turned on (Dec 23, 2026), so only the ASUS side is needed."),
            "recovery_steps": keep_recovery_steps(self._host()),
            "backup": {"saved": bool(backup), "saved_at": (backup or {}).get("saved_at")},
            "last_probe": report,
            "case_b_state": state,
            "defaults": {"asus_ip": m["secondary_ip"], "prefix": keepreach.ASUS_PREFIX_DEFAULT},
        }

    def preflight(self, enable: bool, chosen_slot: Any = None) -> dict[str, Any]:
        raw, err = self.read_ipmode()
        if raw is None:
            return {"ok": False, "error": f"Could not read the current passthrough state: {err}"}
        saved_at = dt.datetime.now().isoformat(timespec="seconds")
        _write_private_json(_keep_backup_path(), {"saved_at": saved_at, "get_ipmode": keepreach.redact_obj(raw, self._secrets()),
                                              "requested": "on" if enable else "off"})
        token = secrets.token_urlsafe(16)
        KEEP_PENDING[token] = {"enable": bool(enable), "created": time.time(), "chosen_slot": chosen_slot}
        mgmt = self._mgmt()["mgmt_ip"]
        return {
            "ok": True, "token": token, "enable": bool(enable), "backup_saved_at": saved_at,
            "mgmt_ip": mgmt,
            "warnings": ([SIM_LOCK_SENTENCE,
                          f"On a Suncomm behind a downstream router, {mgmt} stayed reachable in passthrough (checked Dec 23, 2026).",
                          "Devices on the Suncomm LAN will get the cellular address and the Suncomm DHCP server is turned off."]
                         if enable else ["Passthrough will be turned off and the Suncomm goes back to routing (NAT) mode.", SIM_OFF_WARNING]),
            "sim": SimController(self.app).status(),
            "recovery_steps": keep_recovery_steps(self._host()) if enable else [],
        }

    def set_passthrough(self, token: str, confirm: bool) -> dict[str, Any]:
        pend = KEEP_PENDING.get(token or "")
        if not pend or time.time() - pend["created"] > 600:
            return {"ok": False, "error": "Run the preflight first; the confirmation expired or is missing."}
        if confirm is not True:
            return {"ok": False, "error": "Explicit confirmation is required."}
        if not _keep_backup_path().exists():
            return {"ok": False, "error": "No settings backup was saved; run the preflight again."}
        KEEP_PENDING.pop(token, None)
        enable = pend["enable"]
        sim_info: dict[str, Any] = {}
        if enable:
            lock = SimController(self.app).lock_before_passthrough(pend.get("chosen_slot"))
            if not lock.get("ok"):
                out = {"ok": False, "enabled": False, "error": lock.get("error")}
                if lock.get("needs_slot_choice"):
                    out["needs_slot_choice"] = True
                out["sim_lock"] = lock.get("sim_lock")
                return out
            sim_info = {"sim_lock": lock.get("sim_lock"), "sim_message": lock.get("message"), "sim_slot": lock.get("slot")}
        c = self._client()
        if isinstance(c, DemoModemClient):
            c.write_log = getattr(c, "write_log", []) + [("set_ipmode", enable)]
            c._ippass = enable
            self._demo_shell().passthrough = enable
            res = {"ok": True}
        else:
            res = c.set_ip_passthrough(enable)
            if not res.get("ok"):
                err_msg = res.get("error") or "Router rejected the IP passthrough change."
                out = {"ok": False, "enabled": not enable, "error": err_msg}
                out.update(sim_info)
                return out
            raw_rb, rb_err = self.read_ipmode()
            expected = "1" if enable else "0"
            actual = str(raw_rb.get("ipmode")) if (raw_rb and raw_rb.get("ipmode") is not None) else None
            if actual is not None and actual != expected:
                out = {
                    "ok": False,
                    "enabled": actual == "1",
                    "error": f"Router accepted the request but readback still reports ipmode={actual} (expected {expected}).",
                }
                out.update(sim_info)
                return out
        out = {"ok": bool(res.get("ok", True)), "enabled": enable,
                "message": ("IP passthrough turned on." if enable else "IP passthrough turned off.")}
        out.update(sim_info)
        if not enable:
            saved = _read_json_file(_sim_saved_path())
            out["restore_available"] = bool(saved and str(_saved_sim_values(saved).get("simslot")) == "0")
            out["off_warning"] = SIM_OFF_WARNING
        return out

    # -- probe -----------------------------------------------------------------
    def probe(self) -> dict[str, Any]:
        raw, err = self.read_ipmode()
        reachable = self._mgmt_reachable()
        ssh_res = self._ssh().run(keepreach.SSH_PROBE_SCRIPT)
        ssh = {"status": ssh_res.get("status", "error"), "detail": ssh_res.get("detail", ""),
               "sections": keepreach.split_sections(ssh_res.get("output", "")) if ssh_res.get("status") == "ok" else {}}
        analysis = keepreach.analyse_probe(raw, err, reachable, ssh, self._mgmt()["mgmt_ip"])
        secs = ssh["sections"]
        plan = keepreach.plan_case_b(analysis.get("layout"), secs, self._mgmt()["mgmt_ip"]) if analysis.get("layout") else \
            {"available": False, "reason": "SSH inspection did not run, so the layout is unknown: "
             + {"refused": "SSH login was refused.", "unreachable": "SSH port did not answer.",
                "no_credentials": "no stored admin password or SSH key."}.get(ssh["status"], "SSH failed."),
             "changes": [], "already_applied": False}
        secrets_ = self._secrets()
        report = {
            "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
            "mode": self._mode(),
            "example": self._mode() == "demo",
            "get_ipmode": keepreach.redact_obj(raw, secrets_) if raw else None,
            "mgmt_reachable": reachable,
            "analysis": analysis,
            "ssh_sections": {k: keepreach.redact_text(v, secrets_) for k, v in secs.items()},
            "case_b_plan": plan,
        }
        report = keepreach.redact_obj(report, secrets_)
        _write_private_json(_keep_report_path(), report)
        return {"ok": True, "report": report}

    # -- case B ----------------------------------------------------------------
    def _fresh_plan(self) -> tuple[dict[str, Any], dict[str, Any]]:
        ssh_res = self._ssh().run(keepreach.SSH_PROBE_SCRIPT)
        if ssh_res.get("status") != "ok":
            return {"available": False, "reason": "SSH inspection did not run: " + str(ssh_res.get("status")),
                    "changes": [], "already_applied": False}, {}
        secs = keepreach.split_sections(ssh_res.get("output", ""))
        return keepreach.plan_case_b(keepreach.detect_layout(secs), secs, self._mgmt()["mgmt_ip"]), secs

    def case_b_preview(self, rollback_seconds: Any = keepreach.ROLLBACK_SECONDS_DEFAULT) -> dict[str, Any]:
        try:
            secs_n = int(rollback_seconds)
        except (TypeError, ValueError):
            return {"ok": False, "error": "Rollback timer must be a number of seconds."}
        if not keepreach.ROLLBACK_SECONDS_RANGE[0] <= secs_n <= keepreach.ROLLBACK_SECONDS_RANGE[1]:
            return {"ok": False, "error": "Rollback timer must be between 60 and 900 seconds."}
        plan, _ = self._fresh_plan()
        if not plan.get("available"):
            return {"ok": True, "available": False, "reason": plan.get("reason")}
        token = secrets.token_urlsafe(16)
        KEEP_CASEB_PENDING[token] = {"created": time.time(), "rollback": secs_n}
        mgmt = self._mgmt()["mgmt_ip"]
        return {"ok": True, "available": True, "token": token, "plan": plan, "rollback_seconds": secs_n,
                "mgmt_ip": mgmt,
                "note": (f"Only needed if {mgmt} goes away. The address is added for now only (ip addr), not saved. "
                         f"It is saved to uci, after a backup of /etc/config/network and firewall, only once {mgmt} answers. "
                         f"If it does not answer within {secs_n} s the address is removed, and a reboot removes it anyway.")}

    def case_b_apply(self, token: str, confirm: bool) -> dict[str, Any]:
        pend = KEEP_CASEB_PENDING.pop(token or "", None)
        if not pend or time.time() - pend["created"] > 600:
            return {"ok": False, "error": "Preview the changes first; the confirmation expired or is missing."}
        if confirm is not True:
            return {"ok": False, "error": "Explicit confirmation is required."}
        plan, _ = self._fresh_plan()
        if not plan.get("available"):
            return {"ok": False, "error": plan.get("reason")}
        if plan.get("already_applied"):
            return {"ok": True, "changed": False, "message": "Already applied; nothing to change."}
        # v1.2.2: runtime-only address. Nothing is committed to uci until 192.168.88.1 is confirmed reachable.
        script = keepreach.build_case_b_apply_script(plan, pend["rollback"])
        res = self._ssh().run(script, timeout=40)
        if res.get("status") != "ok" or "APPLIED" not in res.get("output", ""):
            return {"ok": False, "error": "Apply failed: " + str(res.get("status")) + " " + str(res.get("detail", ""))}
        deadline = time.time() + min(pend["rollback"] - 20, 60)
        answered = False
        while time.time() < deadline:
            if self._mgmt_reachable():
                answered = True
                break
            time.sleep(3)
        state = {"applied_at": dt.datetime.now().isoformat(timespec="seconds"), "rollback_seconds": pend["rollback"],
                 "runtime_only": True}
        if answered:
            cres = self._ssh().run(keepreach.build_case_b_commit_script(plan))
            confirmed = cres.get("status") == "ok" and "CONFIRMED" in cres.get("output", "")
            state.update({"confirmed": confirmed, "mgmt_answered": True, "committed": confirmed})
            _write_private_json(_keep_caseb_state_path(), state)
            mgmt = self._mgmt()["mgmt_ip"]
            return {"ok": True, "changed": True, "confirmed": confirmed,
                    "message": f"Applied and confirmed: {mgmt} answers, and the address is now saved." if confirmed else
                    f"{mgmt} answers, but saving the address failed; it stays only until the next reboot or rollback."}
        self._ssh().run(keepreach.build_case_b_rollback_script(plan))
        state.update({"confirmed": False, "mgmt_answered": False, "committed": False})
        _write_private_json(_keep_caseb_state_path(), state)
        return {"ok": True, "changed": True, "confirmed": False,
                "message": f"{self._mgmt()['mgmt_ip']} did not answer in time. The temporary address was removed and nothing was saved."}

    def case_b_undo(self, confirm: bool) -> dict[str, Any]:
        if confirm is not True:
            return {"ok": False, "error": "Explicit confirmation is required."}
        res = self._ssh().run(keepreach.build_undo_script(self._mgmt()["mgmt_ip"]), timeout=40)
        if res.get("status") != "ok" or "UNDONE" not in res.get("output", ""):
            return {"ok": False, "error": "Undo failed: " + str(res.get("status"))}
        _write_private_json(_keep_caseb_state_path(), {"undone_at": dt.datetime.now().isoformat(timespec="seconds")})
        return {"ok": True, "message": "Undo done: the backed-up network and firewall config were restored."}

    # -- ASUS half -------------------------------------------------------------
    def merlin(self, q: dict[str, Any]) -> dict[str, Any]:
        m = self._mgmt()
        settings = keepreach.validate_keep_settings(
            q.get("asus_ip") or m["secondary_ip"],
            q.get("prefix") or keepreach.ASUS_PREFIX_DEFAULT,
            q.get("asus_lan_ip"), q.get("asus_lan_prefix"),
            mgmt_ip=m["mgmt_ip"])
        out = {"ok": True, "settings": settings, "script": keepreach.generate_merlin_script(settings),
                "instructions": keepreach.merlin_instructions(settings),
                "filename": "keep-suncomm-reachable.sh"}
        out.update({"mgmt_ip": m["mgmt_ip"], "subnet": m["subnet"], "secondary_ip": m["secondary_ip"],
                    "asus_secondary": m["secondary_ip"], "fallback_client_ip": m["fallback_client_ip"]})
        return out


KEEP_PENDING: dict[str, dict[str, Any]] = {}
KEEP_CASEB_PENDING: dict[str, dict[str, Any]] = {}


class SuncommApp:
    def __init__(self, force_demo: bool = False):
        self.cfg = load_config()
        self._forced_demo = bool(force_demo)
        self._persisted_mode = self.cfg.get("mode", "demo")
        if force_demo:
            self.cfg["mode"] = "demo"
        self.demo = DemoModemClient()
        self._wapi: SuncommWapiClient | None = None
        self._ssh: SuncommSshClient | None = None
        self._lock = threading.Lock()
        self.at_history: list[dict[str, Any]] = []
        self._last_hist_ts = 0.0
        self._demo_history: v15_features.SignalHistoryStore | None = None
        self._live_history: v15_features.SignalHistoryStore | None = None
        self.signal_history: v15_features.SignalHistoryStore
        self._sync_history_store()
        is_demo = self.cfg.get("mode", "demo") == "demo"
        self.watchdog_ctl = v15_features.WatchdogController(
            state_path=None if is_demo else (CONFIG_DIR / "watchdog_state.json")
        )
        self.tailscale = tailscale_manager.TailscaleManager(self, self._passthrough_state)

    def _sync_history_store(self) -> None:
        is_demo = self.cfg.get("mode", "demo") == "demo"
        if is_demo:
            if self._demo_history is None:
                self._demo_history = v15_features.SignalHistoryStore(":memory:")
                self._demo_history.seed_demo_data()
            self.signal_history = self._demo_history
        else:
            if self._live_history is None:
                self._live_history = v15_features.SignalHistoryStore(CONFIG_DIR / "signal_history.db")
            self.signal_history = self._live_history
        wd = getattr(self, "watchdog_ctl", None)
        if wd is not None:
            want = None if is_demo else (CONFIG_DIR / "watchdog_state.json")
            if wd.state_path != want:
                with wd._lock:
                    wd.state_path = want
                    wd.reset_timestamps = []
                    if want is not None:
                        wd._load_state()

    def record_overview_history(self, overview: dict[str, Any], force: bool = False) -> None:
        if self.cfg.get("mode", "demo") == "demo" and not force:
            return
        now = time.time()
        if not force and (now - self._last_hist_ts) < 15.0:
            return
        self._last_hist_ts = now
        try:
            self.signal_history.record_sample(overview, ts=now)
        except Exception:
            pass

    def build_sanitized_diagnostics(self) -> dict[str, Any]:
        c = self.get_client()
        ov = c.get_overview()
        try:
            keep = KeepController(self).status()
            keep["sim"] = SimController(self).status()
        except Exception as exc:
            logging.warning("build_sanitized_diagnostics: KeepController.status() failed: %s", exc)
            keep = {}
        hist = self.signal_history.query_history("24h")
        return v15_features.build_sanitized_diagnostics(
            app_version=APP_VERSION,
            mode=self.cfg.get("mode", "demo"),
            overview=ov,
            bands=c.get_bands(),
            cell_lock=c.get_cell_lock(),
            network=c.get_network(),
            keep=keep,
            watchdog=self.cfg.get("watchdog", {}),
            recent_events=hist.get("recent_events") or [],
            cfg=self.cfg,
            tailscale=self._tailscale_diag(),
        )

    def _passthrough_state(self) -> bool | None:
        raw, _ = KeepController(self).read_ipmode()
        v = str(raw.get("ipmode")) if raw and raw.get("ipmode") is not None else None
        return (v == "1") if v in ("0", "1") else None

    def _tailscale_diag(self) -> dict[str, Any]:
        try:
            st = self.tailscale.status()
        except Exception:
            return {}
        return {k: st.get(k) for k in ("installed", "service_running", "logged_in", "backend_state",
                                      "tailscale_ip", "magicdns", "subnet_routes")}

    def get_ui_settings(self) -> dict[str, Any]:
        return {
            "ok": True,
            "ui_layout": clean_ui_layout(self.cfg.get("ui_layout")),
            "layouts": list(UI_LAYOUTS),
            "default_layout": DEFAULT_UI_LAYOUT,
            "ui_theme": clean_ui_theme(self.cfg.get("ui_theme")),
            "themes": list(UI_THEMES),
            "default_theme": DEFAULT_UI_THEME,
            "theme_colors": clean_theme_colors(self.cfg.get("theme_colors")),
            "theme_color_keys": list(THEME_COLOR_KEYS),
            "host": self.cfg.get("host", DEFAULT_HOST),
            "mgmt": keepreach.derive_mgmt_addrs(self.cfg.get("host", DEFAULT_HOST)),
        }

    def _save_cfg_preserving_forced_demo(self) -> None:
        if self._forced_demo:
            to_save = copy.deepcopy(self.cfg)
            to_save["mode"] = self._persisted_mode
            save_config(to_save)
        else:
            save_config(self.cfg)

    def set_ui_settings(self, body: dict[str, Any]) -> dict[str, Any]:
        if isinstance(body, dict) and "host" in body:
            host = validate_host(body.get("host") or DEFAULT_HOST)
            with self._lock:
                if host != self.cfg.get("host"):
                    self.cfg["password"] = ""
                self.cfg["host"] = host
                self._save_cfg_preserving_forced_demo()
                self._wapi = None
                self._ssh = None
            if ("ui_layout" not in body and "ui_theme" not in body
                    and "theme_colors" not in body and "reset_theme_colors" not in body):
                out = self.get_ui_settings()
                out["host"] = host
                out["mgmt"] = keepreach.derive_mgmt_addrs(host)
                return out
        if not isinstance(body, dict) or (
            "ui_layout" not in body and "ui_theme" not in body
            and "theme_colors" not in body and "reset_theme_colors" not in body
        ):
            raise ValueError(
                "Send ui_layout (" + ", ".join(UI_LAYOUTS) + "), ui_theme (" + ", ".join(UI_THEMES)
                + "), theme_colors, and/or reset_theme_colors."
            )
        new_layout = None
        if "ui_layout" in body:
            value = body.get("ui_layout")
            if not isinstance(value, str) or value.strip().lower() not in UI_LAYOUTS:
                raise ValueError("Unknown layout. Use one of: " + ", ".join(UI_LAYOUTS) + ".")
            new_layout = value.strip().lower()
        new_theme = None
        if "ui_theme" in body:
            tval = body.get("ui_theme")
            if not isinstance(tval, str) or tval.strip().lower() not in UI_THEMES:
                raise ValueError("Unknown theme. Use one of: " + ", ".join(UI_THEMES) + ".")
            new_theme = tval.strip().lower()
        color_patch = None
        if "theme_colors" in body:
            color_patch = validate_theme_colors_patch(body.get("theme_colors"))
        reset_spec = body.get("reset_theme_colors") if "reset_theme_colors" in body else None
        if "reset_theme_colors" in body and reset_spec is not True and not isinstance(reset_spec, dict):
            raise ValueError("reset_theme_colors must be true, or name a layout and dark or light.")
        with self._lock:
            if new_layout is not None:
                self.cfg["ui_layout"] = new_layout
            if new_theme is not None:
                self.cfg["ui_theme"] = new_theme
            colors = clean_theme_colors(self.cfg.get("theme_colors"))
            if reset_spec is not None:
                colors = apply_theme_color_reset(colors, reset_spec)
            if color_patch is not None:
                colors = merge_theme_colors(colors, color_patch)
            if reset_spec is not None or color_patch is not None:
                self.cfg["theme_colors"] = colors
            self._save_cfg_preserving_forced_demo()
        return self.get_ui_settings()

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, dict):
            raise ValueError("Config patch must be a JSON object.")
        validated: dict[str, Any] = {}
        if "mode" in patch:
            m = str(patch["mode"] or "").strip().lower()
            if m not in _VALID_MODES:
                raise ValueError(f"Invalid mode: {m}. Expected one of {_VALID_MODES}.")
            validated["mode"] = m
        if "host" in patch:
            validated["host"] = validate_host(patch["host"])
        if "port" in patch:
            validated["port"] = validate_port(patch["port"], "port")
        if "ssh_port" in patch:
            validated["ssh_port"] = validate_port(patch["ssh_port"], "ssh_port")
        if "ssh_user" in patch:
            validated["ssh_user"] = validate_ssh_user(patch["ssh_user"])
        if "at_device" in patch:
            validated["at_device"] = validate_at_device(patch["at_device"])
        if "username" in patch:
            validated["username"] = str(patch["username"] or "root").strip() or "root"
        if "ssh_key" in patch:
            validated["ssh_key"] = str(patch["ssh_key"] or "").strip()

        with self._lock:
            old_host = self.cfg.get("host")
            old_mode = self.cfg.get("mode")
            for k, v in validated.items():
                self.cfg[k] = v
            new_pw = patch.get("password")
            has_new_pw = isinstance(new_pw, str) and len(new_pw) > 0
            # Blocker #1: clear saved password whenever host changes unless a new password is sent
            if "host" in validated and validated["host"] != old_host and not has_new_pw:
                self.cfg["password"] = ""
            if has_new_pw:
                self.cfg["password"] = new_pw
            if patch.get("clear_password"):
                self.cfg["password"] = ""
            if isinstance(patch.get("watchdog"), dict):
                if _watchdog_wants_enable(patch["watchdog"]):
                    raise ValueError(WATCHDOG_ARM_DISABLED_MSG)
                self.cfg["watchdog"] = v15_features.normalize_watchdog_config(
                    patch["watchdog"], self.cfg.get("watchdog")
                )
            if "mode" in validated:
                self._forced_demo = False
                self._persisted_mode = validated["mode"]
            self._save_cfg_preserving_forced_demo()
            self._wapi = None
            self._ssh = None
            if self.cfg.get("mode") != old_mode:
                self._sync_history_store()
            return redact_config(self.cfg)

    def get_client(self) -> Any:
        mode = self.cfg.get("mode", "demo")
        if mode == "demo":
            # Demo answers use the configured Suncomm address, not a hardcoded one.
            self.demo.cfg_host = self.cfg.get("host", DEFAULT_HOST)
            return self.demo
        if mode == "wapi":
            if self._wapi is None:
                self._wapi = SuncommWapiClient(
                    host=self.cfg.get("host", DEFAULT_HOST),
                    port=int(self.cfg.get("port", 80)),
                    password=self.cfg.get("password", ""),
                )
            return self._wapi
        if mode == "ssh":
            if self._ssh is None:
                self._ssh = SuncommSshClient(
                    host=self.cfg.get("host", DEFAULT_HOST),
                    port=int(self.cfg.get("ssh_port", 22)),
                    user=self.cfg.get("ssh_user", "root"),
                    key_path=self.cfg.get("ssh_key", ""),
                    at_device=self.cfg.get("at_device", "auto"),
                )
            return self._ssh
        # Auto mode: prefer WAPI if password set, else SSH
        if self.cfg.get("password"):
            if self._wapi is None:
                self._wapi = SuncommWapiClient(
                    host=self.cfg.get("host", DEFAULT_HOST),
                    port=int(self.cfg.get("port", 80)),
                    password=self.cfg.get("password", ""),
                )
            return self._wapi
        if self._ssh is None:
            self._ssh = SuncommSshClient(
                host=self.cfg.get("host", DEFAULT_HOST),
                port=int(self.cfg.get("ssh_port", 22)),
                user=self.cfg.get("ssh_user", "root"),
                key_path=self.cfg.get("ssh_key", ""),
                at_device=self.cfg.get("at_device", "auto"),
            )
        return self._ssh

    def test_connection(self) -> dict[str, Any]:
        mode = self.cfg.get("mode", "demo")
        if mode == "demo":
            return {"ok": True, "mode": "demo", "message": "Demo simulator active (RM551E-GL 5G SA 3CC)."}
        client = self.get_client()
        if isinstance(client, SuncommWapiClient):
            client.sid = ZERO_SID
            client.login()
            fw = parse_qgmr(client.at_cmd("AT+QGMR", timeout=10.0))
            return {"ok": True, "mode": "wapi", "message": f"Connected via Suncomm /wapi ({fw or 'RM551E-GL'})."}
        fw = parse_qgmr(client.at_cmd("AT+QGMR", timeout=10.0))
        return {"ok": True, "mode": "ssh", "message": f"Connected via SSH + AT ({fw or 'OpenWrt'})."}

    def build_snapshot(self) -> dict[str, Any]:
        c = self.get_client()
        return {
            "app": "suncomm-ui",
            "version": APP_VERSION,
            "exported_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "mode": self.cfg.get("mode", "demo"),
            "host": self.cfg.get("host", DEFAULT_HOST),
            "overview": c.get_overview(),
            "bands": c.get_bands(),
            "cell_lock": c.get_cell_lock(),
            "network": c.get_network(),
            "watchdog": self.cfg.get("watchdog", {}),
        }




# ---------------------------------------------------------------------------
# Branding: one file, branding.json, picks the edition look.
# ---------------------------------------------------------------------------
DEFAULT_BRANDING = {
    "theme": "plain",
    "app_name": "Suncomm Control Center",
    "brand_line": "",
    "tagline": "For the Suncomm O8 Ultra. Not affiliated with Suncomm or Quectel.",
    "logo": "router",
    "logo_file": "brand/router-icon.svg",
    "accents": False,
}


def load_branding() -> dict[str, Any]:
    b = dict(DEFAULT_BRANDING)
    try:
        data = json.loads((STATIC_DIR.parent / "branding.json").read_text(encoding="utf-8"))
        if isinstance(data, dict):
            for k in DEFAULT_BRANDING:
                if k in data:
                    b[k] = data[k]
    except Exception:
        pass
    return b


# ---------------------------------------------------------------------------
# Shared API dispatch (v1.3)
#
# Every page action goes through dispatch_api(). The optional local web server
# (kept for --demo --port and tests) and the desktop window bridge
# (desktop_app.py, pywebview, no port) both call it, so both behave the same.
# ---------------------------------------------------------------------------

class ApiReply:
    """One API answer: JSON payload, or a downloadable file (raw bytes)."""

    def __init__(self, status: int = 200, payload: Any = None, raw: bytes | None = None,
                 content_type: str = "application/json; charset=utf-8",
                 disposition: str | None = None, static: str | None = None) -> None:
        self.status = status
        self.payload = payload
        self.raw = raw
        self.content_type = content_type
        self.disposition = disposition
        self.static = static


def _reply(obj: Any, status: int = 200, extra_headers: dict[str, str] | None = None) -> ApiReply:
    disp = (extra_headers or {}).get("Content-Disposition")
    return ApiReply(status, payload=obj, disposition=disp)


def _dispatch_get(app: "SuncommApp", path: str, query: str) -> ApiReply:
    parsed = urllib.parse.urlparse(path + ("?" + query if query else ""))
    try:
        if path == "/api/status":
            return _reply({
                "ok": True,
                "app": "suncomm-ui",
                "version": APP_VERSION,
                "mode": app.cfg.get("mode", "demo"),
                "host": app.cfg.get("host", DEFAULT_HOST),
                "mgmt": keepreach.derive_mgmt_addrs(app.cfg.get("host", DEFAULT_HOST)),
                "demo": app.cfg.get("mode", "demo") == "demo",
                "at_presets": AT_PRESETS,
                "apn_presets": CARRIER_APN_PRESETS,
                "branding": load_branding(),
            })

        if path == "/api/overview":
            ov = app.get_client().get_overview()
            app.record_overview_history(ov)
            return _reply(ov)
        if path == "/api/aim":
            return _reply(app.get_client().get_aim_sample())
        if path == "/api/bands":
            return _reply(app.get_client().get_bands())
        if path == "/api/cell-lock":
            return _reply(app.get_client().get_cell_lock())
        if path == "/api/network":
            return _reply(app.get_client().get_network())
        if path == "/api/devices":
            return _reply(app.get_client().get_devices())
        if path == "/api/keep":
            st = KeepController(app).status()
            st["sim"] = SimController(app).status()
            return _reply(st)
        if path == "/api/sim":
            return _reply(SimController(app).status())
        if path == "/api/keep/report":
            rep = _read_json_file(_keep_report_path())
            if not rep:
                return _reply({"ok": False, "error": "No probe report saved yet."}, status=404)
            raw = json.dumps(rep, indent=2).encode("utf-8")
            return ApiReply(200, raw=raw, content_type="application/json; charset=utf-8",
                            disposition='attachment; filename="suncomm-probe-report.json"')
        if path == "/api/keep/merlin":
            q = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
            out = KeepController(app).merlin(q)
            if q.get("download") == "1":
                raw = out["script"].encode("utf-8")
                return ApiReply(200, raw=raw, content_type="text/x-shellscript; charset=utf-8",
                                disposition='attachment; filename="keep-suncomm-reachable.sh"')
            return _reply(out)
        if path == "/api/vpn":
            return _reply(VpnController(app).status())
        if path == "/api/sms":
            return _reply({"messages": app.get_client().get_sms()})
        if path == "/api/watchdog":
            return _reply(app.watchdog_ctl.get_state(app.cfg.get("watchdog", {})))
        if path == "/api/history":
            qs = urllib.parse.parse_qs(query or "")
            win = (qs.get("window") or ["1h"])[0]
            return _reply(app.signal_history.query_history(win))
        if path == "/api/diagnostics/preview":
            return _reply(app.build_sanitized_diagnostics())
        if path == "/api/diagnostics/export.json":
            diag = app.build_sanitized_diagnostics()
            ts = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            return _reply(
                diag["json"],
                extra_headers={"Content-Disposition": f'attachment; filename="suncomm-diagnostics-sanitized-{ts}.json"'},
            )

        if path == "/api/diagnostics/export.md":
            diag = app.build_sanitized_diagnostics()
            ts = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            return ApiReply(
                200,
                raw=diag["markdown"].encode("utf-8"),
                content_type="text/markdown; charset=utf-8",
                disposition=f'attachment; filename="suncomm-diagnostics-sanitized-{ts}.md"',
            )

        if path in ("/api/tailscale/status", "/api/tailscale/preflight"):
            try:
                return _reply(app.tailscale.status() if path.endswith("status") else app.tailscale.preflight())
            except Exception as exc:
                return _reply({"ok": False, "error": tailscale_manager.scrub(str(exc)[:200])}, status=502)
        if path == "/api/config":
            return _reply(redact_config(app.cfg))
        if path == "/api/settings":
            return _reply(app.get_ui_settings())
        if path == "/api/snapshot":
            snap = app.build_snapshot()
            ts = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            return _reply(
                snap,
                extra_headers={"Content-Disposition": f'attachment; filename="suncomm-snapshot-{ts}.json"'},
            )

        if path == "/api/at/history":
            return _reply({"history": app.at_history[-50:], "presets": AT_PRESETS})
        return ApiReply(404, static=path)
    except ValueError as exc:
        return _reply({"ok": False, "error": str(exc)}, status=400)
    except Exception as exc:
        return _reply({"ok": False, "error": str(exc)}, status=502)


def _dispatch_post(app: "SuncommApp", path: str, body: dict[str, Any]) -> ApiReply:
    try:
        # Handle config/settings BEFORE constructing a router client so a bad
        # saved setting (e.g. port="abc") can never lock the user out.
        if path == "/api/config":
            updated = app.update_config(body)
            return _reply({"ok": True, "config": updated})
        if path == "/api/settings":
            return _reply(app.set_ui_settings(body))
        if path == "/api/config/test":
            return _reply(app.test_connection())
        c = app.get_client()
        if path == "/api/action/radio-bounce":
            app.watchdog_ctl.record_manual_reset()
            return _reply(c.radio_bounce())
        if path == "/api/action/reboot":
            return _reply(c.reboot())
        if path == "/api/bands":
            return _reply(c.set_bands(
                nr5g_bands=body.get("nr5g_bands"),
                lte_bands=body.get("lte_bands"),
                perl=body.get("perl"),
            ))

        if path == "/api/cell-lock":
            return _reply(c.set_cell_lock(
                enable=bool(body.get("enable", False)),
                rat=str(body.get("rat", "NR5G")),
                arfcn=int(body.get("arfcn") or 0),
                pci=int(body.get("pci") or 0),
                band=int(body["band"]) if body.get("band") not in (None, "") else None,
                scs=str(body.get("scs", "1")),
            ))

        if path == "/api/cell-scan":
            return _reply({"neighbors": c.scan_neighbors()})
        if path == "/api/network/ttl":
            return _reply(c.set_ttl(
                enabled=bool(body.get("enabled", False)),
                ttl=int(body.get("ttl", 65)),
                ttlv6=int(body.get("ttlv6", 65)),
                reapply=bool(body.get("reapply", True)),
                interval=int(body.get("time", 5)),
            ))

        if path == "/api/network/port":
            return _reply(c.set_port_mode(str(body.get("role", "LAN"))))
        if path == "/api/network/fan":
            return _reply(c.set_fan_temp(int(body.get("temp", 75))))
        if path == "/api/network/apn":
            return _reply(c.save_apn(str(body.get("action", "add")), body))
        if path == "/api/network/latency":
            target = str(body.get("target", "1.1.1.1"))
            count = int(body.get("count", 6))
            return _reply(run_latency_probe(target=target, count=count))
        if path == "/api/at":
            cmd = str(body.get("cmd", "")).strip()
            if not cmd:
                return _reply({"ok": False, "error": "AT command is required"}, status=400)
            out = c.at_cmd(cmd)
            entry = {
                "cmd": cmd,
                "output": out,
                "time": dt.datetime.now().strftime("%H:%M:%S"),
            }
            app.at_history.append(entry)
            app.at_history = app.at_history[-50:]
            return _reply({"ok": True, **entry})
        if path == "/api/keep/preflight":
            return _reply(KeepController(app).preflight(bool(body.get("enable", False)), body.get("sim_slot")))
        if path == "/api/keep/passthrough":
            return _reply(KeepController(app).set_passthrough(str(body.get("token", "")), body.get("confirm") is True))
        if path == "/api/keep/probe":
            return _reply(KeepController(app).probe())
        if path in ("/api/keep/caseb/preview", "/api/keep/caseb/apply"):
            return _reply({"ok": False, "error": CASEB_DISABLED_MSG}, status=400)
        if path == "/api/keep/caseb/undo":
            return _reply(KeepController(app).case_b_undo(body.get("confirm") is True))
        if path == "/api/sim/preview":
            return _reply(SimController(app).preview(body.get("target", "")))
        if path == "/api/sim/apply":
            return _reply(SimController(app).apply(str(body.get("token", "")), body.get("confirm") is True))
        if path == "/api/sim/restore":
            return _reply(SimController(app).restore_saved(body.get("confirm") is True))
        if path == "/api/sim/demo-setup":
            if app.cfg.get("mode") != "demo":
                return _reply({"ok": False, "error": "Demo setup exists only in demo mode."}, status=400)
            d = app.demo
            d.simslot_get()
            mode = str(body.get("sim", "fixed2"))
            d.sim_read_fail = d.sim_set_fail = d.sim_ignore_set = d.sim_active_unknown = False
            if mode == "auto":
                d._sim["simslot"] = "0"; d._sim_active = "2"
            elif mode == "auto_unknown":
                d._sim["simslot"] = "0"; d.sim_active_unknown = True
            elif mode == "lock_fail":
                d._sim["simslot"] = "0"; d.sim_set_fail = True
            elif mode == "readback_fail":
                d._sim["simslot"] = "0"; d.sim_ignore_set = True
            else:
                d._sim["simslot"] = "2"; d._sim_active = "2"
            return _reply({"ok": True, "sim": SimController(app).status()})
        if path == "/api/keep/demo-scenario":
            if app.cfg.get("mode") != "demo":
                return _reply({"ok": False, "error": "Demo scenarios exist only in demo mode."}, status=400)
            sc = str(body.get("scenario", ""))
            if sc not in ("case_a", "case_b", "cant_tell", "unrecognised", "ssh_refused"):
                return _reply({"ok": False, "error": "Unknown demo scenario."}, status=400)
            app.keep_demo_scenario = sc
            app._keep_demo_shell = DemoSuncommShell(sc)
            app.demo._ippass = sc in ("case_a", "case_b")
            return _reply({"ok": True, "scenario": sc})
        if path == "/api/network/ippass":
            # v1.2.0: passthrough changes go through the preflight + confirmation flow.
            return _reply({"ok": False, "error": "Use the Passthrough page: passthrough changes need the preflight and confirmation."}, status=400)
        if path == "/api/vpn/preview":
            return _reply(VpnController(app).preview(str(body.get("conf", "")), str(body.get("mode", "global"))))
        if path == "/api/vpn/apply":
            return _reply(VpnController(app).apply(str(body.get("token", "")), body.get("confirm") is True))
        if path == "/api/vpn/disable":
            return _reply(VpnController(app).disable(body.get("confirm") is True))
        if path == "/api/vpn/restore":
            return _reply(VpnController(app).restore(body.get("confirm") is True))
        if path == "/api/sms/delete":
            return _reply(c.delete_sms(int(body.get("index", 0))))
        if path in ("/api/watchdog", "/api/watchdog/config"):
            if _watchdog_wants_enable(body):
                return _reply({"ok": False, "error": WATCHDOG_ARM_DISABLED_MSG}, status=400)
            updated = app.update_config({"watchdog": body})
            return _reply({"ok": True, "watchdog": app.watchdog_ctl.get_state(updated["watchdog"])})
        if path == "/api/watchdog/simulate":
            outcome = str(body.get("outcome", "fail")).strip().lower()
            if outcome not in ("pass", "fail"):
                raise ValueError("outcome must be 'pass' or 'fail'")
            count = max(1, min(10, int(body.get("count", 1))))
            detail = str(body.get("detail") or ("Simulated target timeout" if outcome == "fail" else "Simulated ICMP reply 18ms"))
            last = None
            for _ in range(count):
                last = app.watchdog_ctl.evaluate_check(
                    app.cfg.get("watchdog", {}),
                    passed=(outcome == "pass"),
                    detail=detail,
                    simulated=True,
                )
            return _reply({"ok": True, **(last or {})})
        if path == "/api/watchdog/clear-log":
            app.watchdog_ctl.clear_log()
            return _reply({"ok": True, "watchdog": app.watchdog_ctl.get_state(app.cfg.get("watchdog", {}))})
        if path == "/api/history/clear":
            reseed = bool(body.get("reseed", False)) and app.cfg.get("mode", "demo") == "demo"
            app.signal_history.clear(reseed_demo=reseed)
            return _reply({"ok": True, "reseeded": reseed})
        if path.startswith("/api/tailscale/"):
            action = path[len("/api/tailscale/"):]
            fn = {"install": app.tailscale.install, "up": app.tailscale.up, "down": app.tailscale.down,
                  "logout": app.tailscale.logout, "demo-setup": app.tailscale.demo_setup}.get(action)
            if fn is None:
                return _reply({"ok": False, "error": "Unknown endpoint."}, status=404)
            try:
                return _reply(fn(body))
            except ValueError as exc:
                return _reply({"ok": False, "error": tailscale_manager.scrub(str(exc))}, status=400)
            except tailscale_manager.TailscaleError as exc:
                payload = {"ok": False, "error": tailscale_manager.scrub(str(exc))}
                payload.update(exc.extra)
                return _reply(payload, status=exc.status)
            except Exception as exc:
                return _reply({"ok": False, "error": tailscale_manager.scrub(str(exc)[:200])}, status=502)

        return _reply({"ok": False, "error": f"Unknown route: {path}"}, status=404)
    except ValueError as exc:
        return _reply({"ok": False, "error": str(exc)}, status=400)
    except Exception as exc:
        return _reply({"ok": False, "error": str(exc)}, status=502)


def dispatch_api(app: "SuncommApp", method: str, path: str, body: Any = None) -> ApiReply:
    """Run one API call. `path` may carry a query string. Never raises."""
    method = (method or "GET").upper()
    parsed = urllib.parse.urlparse(str(path or "/"))
    p = parsed.path
    if not p.startswith("/api/"):
        return ApiReply(404, payload={"ok": False, "error": "Unknown route: " + p})
    if method == "GET":
        rep = _dispatch_get(app, p, parsed.query)
        if rep.static is not None:
            return ApiReply(404, payload={"ok": False, "error": "Unknown route: " + p})
        return rep
    if method == "POST":
        if body is None:
            body = {}
        if not isinstance(body, dict):
            return ApiReply(400, payload={"ok": False, "error": "Request body must be a JSON object"})
        return _dispatch_post(app, p, body)
    return ApiReply(405, payload={"ok": False, "error": "Method not allowed"})

# ---------------------------------------------------------------------------
# HTTP Server
# ---------------------------------------------------------------------------

MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ttf": "font/ttf",
    ".json": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
}


def make_handler(app: SuncommApp):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            # Quiet, never log secrets
            return

        def _send_json(self, obj: Any, status: int = 200, extra_headers: dict[str, str] | None = None) -> None:
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0:
                return {}
            if length > 1_000_000:
                raise ValueError("Request body too large")
            raw = self.rfile.read(length).decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {}

        def _serve_static(self, rel_path: str) -> None:
            rel = rel_path.lstrip("/") or "index.html"
            target = (STATIC_DIR / rel).resolve()
            if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            data = target.read_bytes()
            if target.name == "index.html":
                html = inject_theme_boot(data.decode("utf-8"), app.cfg)
                data = html.encode("utf-8")
            ctype = MIME_TYPES.get(target.suffix.lower(), "application/octet-stream")
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

        def _write(self, rep: "ApiReply") -> None:
            if rep.raw is not None:
                raw = rep.raw
                ctype = rep.content_type
            else:
                raw = json.dumps(rep.payload).encode("utf-8")
                ctype = "application/json; charset=utf-8"
            self.send_response(rep.status)
            self.send_header("Content-Type", ctype)
            if rep.disposition:
                self.send_header("Content-Disposition", rep.disposition)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _local_request_ok(self) -> bool:
            port = self.server.server_address[1]
            hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
            if (self.headers.get("Host") or "").lower() not in hosts:
                return False
            origin = self.headers.get("Origin")
            if origin and origin.lower() not in {f"http://{h}" for h in hosts}:
                return False
            if self.command == "POST":
                ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                return ctype == "application/json"
            return True

        def do_GET(self) -> None:
            if not self._local_request_ok():
                self.close_connection = True
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            path = urllib.parse.urlparse(self.path).path
            if path.startswith("/api/"):
                self._write(dispatch_api(app, "GET", self.path))
                return
            self._serve_static(path)

        def do_POST(self) -> None:
            if not self._local_request_ok():
                self.close_connection = True
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            try:
                body = self._read_json()
            except ValueError as exc:
                self._write(ApiReply(400, payload={"ok": False, "error": str(exc)}))
                return
            except Exception:
                self._write(ApiReply(400, payload={"ok": False, "error": "Bad request body"}))
                return
            self._write(dispatch_api(app, "POST", self.path, body))

    return Handler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Suncomm Control Center")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Local port (default {DEFAULT_PORT})")
    parser.add_argument("--demo", action="store_true", help="Start in interactive demo mode")
    parser.add_argument("--open", action="store_true", help="Open browser automatically")
    args = parser.parse_args(argv)

    app = SuncommApp(force_demo=args.demo)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(app))
    url = f"http://127.0.0.1:{args.port}"
    print(f"Suncomm Control Center v{APP_VERSION} listening on {url} (mode={app.cfg.get('mode')})", flush=True)
    if args.open:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
