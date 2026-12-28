# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
"""v1.5 features for Suncomm Control Center:
- SignalHistoryStore: SQLite signal history + automatic tower/band change event log
- build_sanitized_diagnostics: strict redacting diagnostic snapshot (Markdown + JSON)
- WatchdogController: connectivity watchdog with hard anti-bootloop guardrails
"""
from __future__ import annotations

import copy
import datetime as dt
import ipaddress
import json
import math
import os
import random
import re
import sqlite3
import stat
import threading
import time

import keepreach
from pathlib import Path
from typing import Any, Callable


# ---------------------------------------------------------------------------
# 1. Signal History Store + Tower / Band Drop Log
# ---------------------------------------------------------------------------

HISTORY_WINDOWS: dict[str, int] = {
    "15m": 15 * 60,
    "1h": 60 * 60,
    "6h": 6 * 60 * 60,
    "24h": 24 * 60 * 60,
    "7d": 7 * 24 * 60 * 60,
}

DEFAULT_RETENTION_DAYS = 7
MAX_SAMPLES = 20000


def _fmt_bands(ca: Any, primary_band: str = "") -> str:
    bands: list[str] = []
    if isinstance(ca, list):
        for c in ca:
            if isinstance(c, dict):
                b = str(c.get("band") or "").strip()
                if b and b not in bands:
                    bands.append(b)
            elif isinstance(c, str) and c.strip():
                b = c.strip()
                if b not in bands:
                    bands.append(b)
    elif isinstance(ca, str) and ca.strip():
        for part in re.split(r"[,+]", ca):
            b = part.strip()
            if b and b not in bands:
                bands.append(b)
    if primary_band and primary_band not in bands:
        bands.insert(0, primary_band)
    return " + ".join(bands)


def _num(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
        return None if (math.isnan(f) or math.isinf(f)) else round(f, 2)
    except (TypeError, ValueError):
        return None


def _str_or_empty(v: Any) -> str:
    if v is None:
        return ""
    return str(v).strip()


def extract_signal_sample(data: dict[str, Any]) -> dict[str, Any]:
    """Normalize either an overview payload or a flat sample dict."""
    if not isinstance(data, dict):
        return {}
    if "serving" in data and isinstance(data["serving"], dict):
        s = data["serving"]
        primary = str(s.get("band") or "").strip()
        bands = _fmt_bands(data.get("ca"), primary)
        return {
            "rsrp": _num(s.get("rsrp")),
            "rsrq": _num(s.get("rsrq")),
            "sinr": _num(s.get("sinr")),
            "rssi": _num(s.get("rssi")),
            "pci": _str_or_empty(s.get("pci")),
            "cell_id": _str_or_empty(s.get("cell_id") or s.get("cellid")),
            "mode": _str_or_empty(s.get("rat") or s.get("mode")),
            "primary_band": primary,
            "bands": bands or primary,
        }
    primary = _str_or_empty(data.get("primary_band") or data.get("band"))
    bands = _fmt_bands(data.get("bands") or data.get("ca"), primary)
    return {
        "rsrp": _num(data.get("rsrp")),
        "rsrq": _num(data.get("rsrq")),
        "sinr": _num(data.get("sinr")),
        "rssi": _num(data.get("rssi")),
        "pci": _str_or_empty(data.get("pci")),
        "cell_id": _str_or_empty(data.get("cell_id")),
        "mode": _str_or_empty(data.get("mode") or data.get("rat")),
        "primary_band": primary,
        "bands": bands or primary,
    }


def detect_tower_events(prev: dict[str, Any] | None, cur: dict[str, Any]) -> list[dict[str, Any]]:
    """Detect tower / band / mode transitions between consecutive samples."""
    if not prev:
        return []
    events: list[dict[str, Any]] = []

    p_mode, c_mode = prev.get("mode", ""), cur.get("mode", "")
    if p_mode and c_mode and p_mode != c_mode:
        if "LTE" in c_mode.upper() and "5G" in p_mode.upper():
            summary = f"Fell back to {c_mode} (from {p_mode})"
        elif "5G" in c_mode.upper() and "LTE" in p_mode.upper():
            summary = f"Upgraded to {c_mode} (from {p_mode})"
        else:
            summary = f"Mode switched {p_mode} → {c_mode}"
        events.append({
            "event_type": "mode_change",
            "summary": summary,
            "prev_val": p_mode,
            "new_val": c_mode,
        })

    p_pci, c_pci = prev.get("pci", ""), cur.get("pci", "")
    if p_pci and c_pci and p_pci != c_pci:
        events.append({
            "event_type": "pci_change",
            "summary": f"PCI switched {p_pci} → {c_pci}",
            "prev_val": p_pci,
            "new_val": c_pci,
        })

    p_cid, c_cid = prev.get("cell_id", ""), cur.get("cell_id", "")
    if p_cid and c_cid and p_cid != c_cid:
        events.append({
            "event_type": "cell_change",
            "summary": f"Cell ID changed {p_cid} → {c_cid}",
            "prev_val": p_cid,
            "new_val": c_cid,
        })

    p_bands, c_bands = prev.get("bands", ""), cur.get("bands", "")
    p_pri, c_pri = prev.get("primary_band", ""), cur.get("primary_band", "")
    if p_bands and c_bands and p_bands != c_bands:
        p_set = [b.strip() for b in p_bands.split("+") if b.strip()]
        c_set = [b.strip() for b in c_bands.split("+") if b.strip()]
        dropped = [b for b in p_set if b not in c_set]
        added = [b for b in c_set if b not in p_set]
        if dropped and not added and len(c_set) == 1:
            summary = f"Dropped {' + '.join(dropped)} CA → {c_set[0]} only"
        elif dropped and not added:
            summary = f"Dropped {' + '.join(dropped)} CA → {' + '.join(c_set)}"
        elif added and not dropped:
            summary = f"Added {' + '.join(added)} CA → {' + '.join(c_set)}"
        else:
            summary = f"CA bands changed {p_bands} → {c_bands}"
        events.append({
            "event_type": "band_change",
            "summary": summary,
            "prev_val": p_bands,
            "new_val": c_bands,
        })
    elif p_pri and c_pri and p_pri != c_pri:
        events.append({
            "event_type": "band_change",
            "summary": f"Primary band changed {p_pri} → {c_pri}",
            "prev_val": p_pri,
            "new_val": c_pri,
        })

    return events


class SignalHistoryStore:
    """Thread-safe local SQLite store for signal history and tower/band events."""

    def __init__(self, db_path: str | Path = ":memory:", retention_days: int = DEFAULT_RETENTION_DAYS) -> None:
        self.db_path = str(db_path)
        self.is_memory = self.db_path == ":memory:"
        self.retention_days = max(1, min(30, int(retention_days)))
        self._lock = threading.RLock()
        self._last_sample: dict[str, Any] | None = None
        self._insert_count = 0
        if not self.is_memory:
            parent = Path(self.db_path).parent
            parent.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(str(parent), 0o700)
            except OSError:
                pass
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()
        if not self.is_memory and Path(self.db_path).exists():
            try:
                os.chmod(self.db_path, 0o600)
            except OSError:
                pass
        self._load_last_sample()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS signal_samples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    rsrp REAL,
                    rsrq REAL,
                    sinr REAL,
                    rssi REAL,
                    pci TEXT,
                    cell_id TEXT,
                    mode TEXT,
                    primary_band TEXT,
                    bands TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_samples_ts ON signal_samples(ts);

                CREATE TABLE IF NOT EXISTS tower_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    event_type TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    prev_val TEXT,
                    new_val TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_events_ts ON tower_events(ts);
                """
            )
            self._conn.commit()

    def _load_last_sample(self) -> None:
        with self._lock:
            row = self._conn.execute(
                "SELECT rsrp, rsrq, sinr, rssi, pci, cell_id, mode, primary_band, bands "
                "FROM signal_samples ORDER BY ts DESC, id DESC LIMIT 1"
            ).fetchone()
            self._last_sample = dict(row) if row else None

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    def record_sample(self, data: dict[str, Any], ts: float | None = None) -> list[dict[str, Any]]:
        sample = extract_signal_sample(data)
        if not sample:
            return []
        now = float(ts) if ts is not None else time.time()
        with self._lock:
            events = detect_tower_events(self._last_sample, sample)
            self._conn.execute(
                """
                INSERT INTO signal_samples (ts, rsrp, rsrq, sinr, rssi, pci, cell_id, mode, primary_band, bands)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now,
                    sample["rsrp"],
                    sample["rsrq"],
                    sample["sinr"],
                    sample["rssi"],
                    sample["pci"],
                    sample["cell_id"],
                    sample["mode"],
                    sample["primary_band"],
                    sample["bands"],
                ),
            )
            recorded_events: list[dict[str, Any]] = []
            for ev in events:
                self._conn.execute(
                    """
                    INSERT INTO tower_events (ts, event_type, summary, prev_val, new_val)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (now, ev["event_type"], ev["summary"], ev["prev_val"], ev["new_val"]),
                )
                recorded_events.append({"ts": now, **ev})
            self._conn.commit()
            self._last_sample = sample
            self._insert_count += 1
            if self._insert_count % 50 == 0:
                self.prune(now=now)
            return recorded_events

    def prune(self, now: float | None = None) -> int:
        cutoff = (float(now) if now is not None else time.time()) - (self.retention_days * 86400)
        with self._lock:
            cur = self._conn.execute("DELETE FROM signal_samples WHERE ts < ?", (cutoff,))
            deleted = cur.rowcount or 0
            self._conn.execute("DELETE FROM tower_events WHERE ts < ?", (cutoff,))
            count = self._conn.execute("SELECT COUNT(*) FROM signal_samples").fetchone()[0]
            if count > MAX_SAMPLES:
                excess = count - MAX_SAMPLES
                self._conn.execute(
                    "DELETE FROM signal_samples WHERE id IN "
                    "(SELECT id FROM signal_samples ORDER BY ts ASC, id ASC LIMIT ?)",
                    (excess,),
                )
                deleted += excess
            self._conn.commit()
            return deleted

    def clear(self, reseed_demo: bool = False) -> None:
        if reseed_demo and not self.is_memory:
            raise RuntimeError("Refusing to seed demo data into a file-backed signal history store.")
        with self._lock:
            self._conn.execute("DELETE FROM signal_samples")
            self._conn.execute("DELETE FROM tower_events")
            self._conn.commit()
            self._last_sample = None
            if reseed_demo:
                self.seed_demo_data()

    def seed_demo_data(self, now: float | None = None) -> None:
        """Populate realistic 24h demo signal history with tower/band events."""
        if not self.is_memory:
            raise RuntimeError("Refusing to seed demo data into a file-backed signal history store.")
        end_ts = float(now) if now is not None else time.time()
        start_ts = end_ts - 24 * 3600
        rng = random.Random(55108)

        timestamps: list[float] = []
        t = start_ts
        while t < end_ts - 15 * 60:
            timestamps.append(t)
            t += 300.0
        t = end_ts - 15 * 60
        while t <= end_ts:
            timestamps.append(t)
            t += 60.0

        with self._lock:
            self._conn.execute("DELETE FROM signal_samples")
            self._conn.execute("DELETE FROM tower_events")
            self._last_sample = None

            for ts in timestamps:
                age_h = (end_ts - ts) / 3600.0
                mode = "NR5G-SA"
                pci = "312"
                cell_id = "00A4F102"
                primary = "n41"
                bands = "n41 + n71 + n25"
                base_rsrp = -84.0
                base_sinr = 18.5
                base_rsrq = -10.0

                if age_h > 16.5:
                    pci = "304"
                    cell_id = "00A4F088"
                    base_rsrp = -89.0
                    base_sinr = 14.0
                elif 10.4 <= age_h <= 11.2:
                    mode = "LTE"
                    pci = "118"
                    cell_id = "00B12C04"
                    primary = "B66"
                    bands = "B66 + B2"
                    base_rsrp = -94.0
                    base_sinr = 9.5
                    base_rsrq = -13.0
                elif 4.1 <= age_h <= 4.8:
                    primary = "n71"
                    bands = "n71"
                    base_rsrp = -91.0
                    base_sinr = 11.0
                    base_rsrq = -12.0
                elif 0.40 <= age_h <= 0.55:
                    primary = "n41"
                    bands = "n41 + n71"
                    base_rsrp = -86.5
                    base_sinr = 16.0

                wave = math.sin(age_h * 1.3) * 1.8
                rsrp = round(base_rsrp + wave + rng.uniform(-1.4, 1.4), 1)
                sinr = round(base_sinr - wave * 0.6 + rng.uniform(-1.8, 1.8), 1)
                rsrq = round(base_rsrq + rng.uniform(-1.2, 1.2), 1)
                rssi = round(rsrp + 26.0 + rng.uniform(-1.0, 1.0), 1)

                self.record_sample(
                    {
                        "rsrp": rsrp,
                        "rsrq": rsrq,
                        "sinr": sinr,
                        "rssi": rssi,
                        "pci": pci,
                        "cell_id": cell_id,
                        "mode": mode,
                        "primary_band": primary,
                        "bands": bands,
                    },
                    ts=ts,
                )

    def query_history(self, window: str = "1h", now: float | None = None, max_points: int = 240) -> dict[str, Any]:
        win = window if window in HISTORY_WINDOWS else "1h"
        end_ts = float(now) if now is not None else time.time()
        start_ts = end_ts - HISTORY_WINDOWS[win]

        with self._lock:
            rows = self._conn.execute(
                "SELECT ts, rsrp, rsrq, sinr, rssi, pci, cell_id, mode, primary_band, bands "
                "FROM signal_samples WHERE ts >= ? ORDER BY ts ASC, id ASC",
                (start_ts,),
            ).fetchall()
            ev_rows = self._conn.execute(
                "SELECT id, ts, event_type, summary, prev_val, new_val "
                "FROM tower_events WHERE ts >= ? ORDER BY ts DESC, id DESC LIMIT 100",
                (start_ts,),
            ).fetchall()
            recent_ev_rows = self._conn.execute(
                "SELECT id, ts, event_type, summary, prev_val, new_val "
                "FROM tower_events ORDER BY ts DESC, id DESC LIMIT 25"
            ).fetchall()

        samples = [dict(r) for r in rows]

        def _stat(key: str) -> tuple[float | None, float | None, float | None]:
            vals = [s[key] for s in samples if isinstance(s.get(key), (int, float))]
            if not vals:
                return None, None, None
            return round(min(vals), 1), round(max(vals), 1), round(sum(vals) / len(vals), 1)

        rsrp_min, rsrp_max, rsrp_avg = _stat("rsrp")
        sinr_min, sinr_max, sinr_avg = _stat("sinr")
        rsrq_min, rsrq_max, rsrq_avg = _stat("rsrq")

        if len(samples) > max_points > 2:
            step = (len(samples) - 1) / (max_points - 1)
            samples = [samples[int(round(i * step))] for i in range(max_points)]

        events = [dict(r) for r in ev_rows]
        recent_events = [dict(r) for r in recent_ev_rows]

        return {
            "ok": True,
            "window": win,
            "windows": ["15m", "1h", "6h", "24h"],
            "samples": samples,
            "events": events,
            "recent_events": recent_events,
            "stats": {
                "count": len(rows),
                "rsrp_min": rsrp_min,
                "rsrp_max": rsrp_max,
                "rsrp_avg": rsrp_avg,
                "sinr_min": sinr_min,
                "sinr_max": sinr_max,
                "sinr_avg": sinr_avg,
                "rsrq_min": rsrq_min,
                "rsrq_max": rsrq_max,
                "rsrq_avg": rsrq_avg,
            },
        }


# ---------------------------------------------------------------------------
# 2. Sanitized Diagnostic Snapshot / Export
# ---------------------------------------------------------------------------

_SENSITIVE_KEY_EXACT = {
    "imei", "imeisv", "iccid", "imsi", "msisdn", "phone", "phone_number", "number",
    "password", "passwd", "pass", "passphrase", "psk", "wifi_key", "wifi_password",
    "ssh_key", "private_key", "preshared_key", "secret", "token", "sid", "cookie",
    "ipv4", "ipv6", "wan_ip", "wan_ipv4", "wan_ipv6", "public_ip", "public_ipv4",
    "mac", "mac_address", "cell_id", "magicdns",
}

_SENSITIVE_KEY_SUBSTR = (
    "password", "passphrase", "secret", "private_key", "preshared", "ssh_key",
    "imei", "iccid", "imsi", "msisdn", "wifi_key", "psk", "magicdns",
)


def _mask_key_value(key: str) -> str:
    kl = key.lower()
    if "imei" in kl:
        return "[REDACTED-IMEI]"
    if "iccid" in kl:
        return "[REDACTED-ICCID]"
    if "imsi" in kl:
        return "[REDACTED-IMSI]"
    if "cell_id" in kl:
        return "[REDACTED-CELL-ID]"
    if "mac" in kl:
        return "[REDACTED-MAC]"
    if "magicdns" in kl:
        return "[REDACTED-MAGICDNS]"
    if any(k in kl for k in ("msisdn", "phone", "number")):
        return "[REDACTED-PHONE]"
    if any(k in kl for k in ("ipv4", "ipv6", "wan_ip", "public_ip")):
        return "[REDACTED-WAN-IP]"
    return "[REDACTED]"


def _scrub_string(text: str, extra_secrets: list[str]) -> str:
    """Delegate to the unified sanitizer in keepreach.redact_text()."""
    return keepreach.redact_text(text, extra_secrets=extra_secrets)


def _sanitize_obj(obj: Any, extra_secrets: list[str]) -> Any:
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if kl in _SENSITIVE_KEY_EXACT or any(sub in kl for sub in _SENSITIVE_KEY_SUBSTR):
                cleaned[k] = _mask_key_value(kl) if v not in (None, "", []) else ""
            else:
                cleaned[k] = _sanitize_obj(v, extra_secrets)
        return cleaned
    if isinstance(obj, list):
        return [_sanitize_obj(item, extra_secrets) for item in obj]
    if isinstance(obj, str):
        return _scrub_string(obj, extra_secrets)
    return obj


def _fmt_uptime(sec: Any) -> str:
    if not isinstance(sec, (int, float)) or sec < 0:
        return "N/A"
    s = int(sec)
    days, rem = divmod(s, 86400)
    hrs, rem = divmod(rem, 3600)
    mins, _ = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hrs or days:
        parts.append(f"{hrs}h")
    parts.append(f"{mins}m")
    return " ".join(parts)


def build_sanitized_diagnostics(
    *,
    app_version: str,
    mode: str,
    overview: dict[str, Any],
    bands: dict[str, Any] | None = None,
    cell_lock: dict[str, Any] | None = None,
    network: dict[str, Any] | None = None,
    keep: dict[str, Any] | None = None,
    tailscale: dict[str, Any] | None = None,
    watchdog: dict[str, Any] | None = None,
    recent_events: list[dict[str, Any]] | None = None,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a strictly redacted diagnostic snapshot in both JSON and Markdown."""
    ov = copy.deepcopy(overview or {})
    dev = ov.get("device") or {}
    srv = ov.get("serving") or {}
    wan = ov.get("wan") or {}
    ca = ov.get("ca") or []
    temps = ov.get("temps") or {}
    net = copy.deepcopy(network or {})
    kp = copy.deepcopy(keep or {})
    sim = kp.get("sim") or {}
    cfg_d = cfg or {}

    extra_secrets: list[str] = []
    for candidate in (
        dev.get("imei"),
        dev.get("iccid"),
        dev.get("imsi"),
        dev.get("msisdn"),
        dev.get("phone"),
        wan.get("ipv4"),
        wan.get("ipv6"),
        cfg_d.get("password"),
        cfg_d.get("ssh_key"),
        (net.get("wifi") or {}).get("password") if isinstance(net.get("wifi"), dict) else None,
        (net.get("wifi") or {}).get("passphrase") if isinstance(net.get("wifi"), dict) else None,
    ):
        if isinstance(candidate, str) and candidate.strip():
            extra_secrets.append(candidate.strip())

    ca_clean = []
    for c in ca:
        if isinstance(c, dict):
            ca_clean.append({
                "role": c.get("role") or "",
                "band": c.get("band") or "",
                "bandwidth": c.get("bandwidth") or "",
                "pci": c.get("pci"),
                "arfcn": c.get("arfcn"),
                "rsrp": c.get("rsrp"),
                "sinr": c.get("sinr"),
            })

    events_clean = []
    for ev in (recent_events or [])[:10]:
        ts = ev.get("ts")
        ts_str = (
            dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            if isinstance(ts, (int, float))
            else str(ts or "")
        )
        events_clean.append({
            "time_utc": ts_str,
            "type": ev.get("event_type") or "",
            "summary": ev.get("summary") or "",
        })

    if srv.get("cell_id") and str(srv.get("cell_id")).strip():
        extra_secrets.append(str(srv.get("cell_id")).strip())
    passthrough_on = kp.get("passthrough_on")
    if passthrough_on is None:
        passthrough_on = (net.get("ip_passthrough") or {}).get("enabled")
    sim_slot = sim.get("active_slot") or sim.get("slot") or dev.get("sim_slot")
    sim_mode = sim.get("mode") or "unknown"

    raw_doc = {
        "app": "Suncomm Control Center",
        "version": app_version,
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "connection_mode": mode,
        "redacted": True,
        "device": {
            "model": dev.get("model") or "Suncomm O8 Ultra",
            "modem": dev.get("modem") or "Quectel RM551E-GL",
            "firmware": dev.get("firmware") or "",
            "os_version": dev.get("os_version") or "",
            "uptime_sec": dev.get("uptime_sec"),
            "uptime_human": _fmt_uptime(dev.get("uptime_sec")),
            "cpu_pct": dev.get("cpu_pct"),
            "mem_pct": dev.get("mem_pct"),
            "sim_slot": sim_slot,
            "sim_lock_mode": sim_mode,
            "imei": "[REDACTED-IMEI]",
            "iccid": "[REDACTED-ICCID]",
        },
        "cellular": {
            "carrier": srv.get("carrier") or "",
            "mode": srv.get("rat") or "",
            "primary_band": srv.get("band") or "",
            "bandwidth": srv.get("bandwidth") or "",
            "duplex": srv.get("duplex") or "",
            "pci": srv.get("pci"),
            "arfcn": srv.get("arfcn"),
            "cell_id": srv.get("cell_id") or "",
            "rsrp_dbm": srv.get("rsrp"),
            "rsrq_db": srv.get("rsrq"),
            "sinr_db": srv.get("sinr"),
            "rssi_dbm": srv.get("rssi"),
            "ca": ca_clean,
        },
        "network": {
            "ip_passthrough": (None if passthrough_on is None else bool(passthrough_on)),
            "wan_proto": wan.get("proto") or "",
            "wan_ipv4": "[REDACTED-WAN-IP]" if wan.get("ipv4") else "",
            "wan_ipv6": "[REDACTED-WAN-IP]" if wan.get("ipv6") else "",
            "wan_uptime_human": _fmt_uptime(wan.get("uptime_sec")),
        },
        "temps_c": temps,
        "cell_lock": cell_lock or {},
        "watchdog": {
            "enabled": bool((watchdog or {}).get("enabled", False)),
            "action": (watchdog or {}).get("action", "log_only"),
        },
        "recent_tower_events": events_clean,
    }
    if tailscale:
        raw_doc["tailscale"] = {
            "installed": bool(tailscale.get("installed")),
            "service_running": bool(tailscale.get("service_running")),
            "logged_in": bool(tailscale.get("logged_in")),
            "backend_state": str(tailscale.get("backend_state") or ""),
            "tailscale_ip": str(tailscale.get("tailscale_ip") or ""),
            "magicdns": str(tailscale.get("magicdns") or ""),
            "subnet_routes": list(tailscale.get("subnet_routes") or []),
        }

    sanitized_json = _sanitize_obj(raw_doc, extra_secrets)

    ca_summary = (
        ", ".join(
            f"{c['band']}" + (f" ({c['bandwidth']})" if c.get("bandwidth") else "")
            for c in sanitized_json["cellular"]["ca"]
        )
        or sanitized_json["cellular"]["primary_band"]
        or "N/A"
    )
    temp_summary = (
        ", ".join(f"{k}: {v}°C" for k, v in (sanitized_json.get("temps_c") or {}).items() if v is not None)
        or "N/A"
    )

    bt = "`"
    fw_val = sanitized_json["device"]["firmware"] or "N/A"
    _pt_v = sanitized_json["network"]["ip_passthrough"]
    pt_str = "Unknown" if _pt_v is None else ("ON" if _pt_v else "OFF")
    slot_val = sanitized_json["device"]["sim_slot"] or "N/A"
    slot_mode = sanitized_json["device"]["sim_lock_mode"]
    up_str = sanitized_json["device"]["uptime_human"]
    cell = sanitized_json["cellular"]

    md_lines = [
        "### Suncomm O8 Ultra Diagnostic Summary (Sanitized)",
        f"- **Generated:** {sanitized_json['generated_at_utc']} (v{app_version}, mode: {mode})",
        f"- **Device / Modem:** {sanitized_json['device']['model']} · {sanitized_json['device']['modem']}",
        f"- **Firmware:** {bt}{fw_val}{bt}",
        f"- **Carrier & Mode:** {cell['carrier'] or 'N/A'} · **{cell['mode'] or 'N/A'}**",
        f"- **Bands / CA:** {ca_summary}",
        (
            f"- **Signal:** RSRP {bt}{cell['rsrp_dbm']} dBm{bt} · "
            f"SINR {bt}{cell['sinr_db']} dB{bt} · "
            f"RSRQ {bt}{cell['rsrq_db']} dB{bt} · "
            f"PCI {bt}{cell['pci']}{bt}"
        ),
        f"- **Passthrough & SIM:** IP Passthrough {bt}{pt_str}{bt} · SIM Slot {bt}{slot_val}{bt} ({slot_mode})",
        f"- **Uptime / Temps:** Router {bt}{up_str}{bt} · Temps: {temp_summary}",
        "- **Privacy:** IMEI, ICCID, IMSI, phone numbers, WAN IPs, passwords, SSH/VPN keys, Wi-Fi passphrases, Tailscale auth keys, and Tailscale IPs automatically redacted.",
    ]

    sanitized_events = sanitized_json.get("recent_tower_events") or []
    if sanitized_events:
        md_lines.append("")
        md_lines.append("#### Recent Tower & Band Events")
        for ev in sanitized_events[:6]:
            md_lines.append(f"- {bt}{ev['time_utc']}{bt} — {ev['summary']}")

    markdown = _scrub_string("\n".join(md_lines), extra_secrets)

    return {
        "ok": True,
        "generated_at": sanitized_json["generated_at_utc"],
        "redacted_fields": [
            "IMEI / IMEISV",
            "ICCID",
            "IMSI",
            "Cell IDs",
            "MAC Addresses",
            "Phone / MSISDN",
            "WAN / Public IPv4 & IPv6",
            "SSH / WAPI Passwords & Keys",
            "Wi-Fi / VPN Secrets",
            "Tailscale Auth Keys",
            "Tailscale IPs (100.64.0.0/10) & MagicDNS",
        ],
        "json": sanitized_json,
        "markdown": markdown,
    }


# ---------------------------------------------------------------------------
# 3. Connectivity Watchdog / Auto-Heal (Strictly OFF by Default)
# ---------------------------------------------------------------------------

WATCHDOG_COOLDOWN_SEC = 600       # Hard 10-minute minimum between resets
WATCHDOG_MAX_RESETS_PER_HOUR = 3  # Hard anti-bootloop cap per rolling 3600s
VALID_WATCHDOG_ACTIONS = ("log_only", "radio_reset", "alert", "radio_bounce")


def default_watchdog_config() -> dict[str, Any]:
    return {
        "enabled": False,
        "targets": ["1.1.1.1", "9.9.9.9"],
        "check_interval_sec": 60,
        "consecutive_failures": 3,
        "action": "log_only",
        "min_sinr": 2,
        "max_loss_pct": 20,
        "require_5g": True,
    }


def normalize_watchdog_config(patch: dict[str, Any], base: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = copy.deepcopy(default_watchdog_config())
    if isinstance(base, dict):
        cfg.update(base)
    if not isinstance(patch, dict):
        return cfg

    if "enabled" in patch:
        cfg["enabled"] = bool(patch["enabled"])
    if "targets" in patch:
        raw_t = patch["targets"]
        if isinstance(raw_t, str):
            targets = [t.strip() for t in re.split(r"[,\s]+", raw_t) if t.strip()]
        elif isinstance(raw_t, list):
            targets = [str(t).strip() for t in raw_t if str(t).strip()]
        else:
            targets = cfg["targets"]
        cfg["targets"] = targets[:5] if targets else ["1.1.1.1", "9.9.9.9"]
    if "check_interval_sec" in patch:
        try:
            cfg["check_interval_sec"] = max(15, min(3600, int(patch["check_interval_sec"])))
        except (TypeError, ValueError):
            pass
    if "consecutive_failures" in patch:
        try:
            cfg["consecutive_failures"] = max(1, min(20, int(patch["consecutive_failures"])))
        except (TypeError, ValueError):
            pass
    if "action" in patch:
        act = str(patch["action"]).strip().lower()
        if act not in VALID_WATCHDOG_ACTIONS:
            raise ValueError("Invalid watchdog action. Use 'log_only' or 'radio_reset'.")
        cfg["action"] = act
    if "min_sinr" in patch:
        try:
            cfg["min_sinr"] = int(patch["min_sinr"])
        except (TypeError, ValueError):
            pass
    if "max_loss_pct" in patch:
        try:
            cfg["max_loss_pct"] = max(0, min(100, int(patch["max_loss_pct"])))
        except (TypeError, ValueError):
            pass
    if "require_5g" in patch:
        cfg["require_5g"] = bool(patch["require_5g"])
    return cfg


class WatchdogController:
    """Server-side connectivity watchdog with hard anti-bootloop guardrails.

    v1.6.1 note: Preview only (no background monitoring loop yet; coming in v1.7).
    Guardrails are hardened now:
    - Each reset attempt is recorded BEFORE calling radio_reset_fn (so failed
      attempts still count toward cooldown and hourly cap).
    - Reset timestamps persist to disk (0600) so restarts cannot bypass caps.
    - Monotonic elapsed time is checked alongside wall-clock time so clock jumps
      cannot skip cooldown.
    - Manual radio bounces can be recorded via record_manual_reset().
    """

    COOLDOWN_SEC = WATCHDOG_COOLDOWN_SEC
    MAX_RESETS_PER_HOUR = WATCHDOG_MAX_RESETS_PER_HOUR

    def __init__(self, state_path: str | Path | None = None) -> None:
        self._lock = threading.RLock()
        self.state_path = Path(state_path) if state_path is not None else None
        self.failure_streak: int = 0
        self.reset_timestamps: list[float] = []
        self._last_reset_mono: float | None = None
        self.events: list[dict[str, Any]] = []
        self._load_state()

    def _load_state(self) -> None:
        if self.state_path is None or not self.state_path.exists():
            return
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("reset_timestamps"), list):
                self.reset_timestamps = [
                    float(x) for x in data["reset_timestamps"] if isinstance(x, (int, float))
                ]
        except Exception:
            pass

    def _save_state(self) -> None:
        if self.state_path is None:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(str(self.state_path.parent), 0o700)
            except OSError:
                pass
            tmp = self.state_path.with_suffix(".tmp")
            fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump({"reset_timestamps": self.reset_timestamps[-32:]}, fh)
            except Exception:
                if tmp.exists():
                    tmp.unlink(missing_ok=True)
                raise
            os.chmod(str(tmp), stat.S_IRUSR | stat.S_IWUSR)
            tmp.replace(self.state_path)
        except Exception:
            pass

    def _prune_resets(self, now: float) -> None:
        cutoff = now - 3600.0
        self.reset_timestamps = [t for t in self.reset_timestamps if t >= cutoff]

    def _guardrail_status(self, now: float, use_mono: bool = False) -> tuple[bool, str, int, int]:
        self._prune_resets(now)
        resets_last_hour = len(self.reset_timestamps)
        cooldown_rem = 0
        if self.reset_timestamps:
            elapsed = now - self.reset_timestamps[-1]
            if elapsed < 0:
                # Wall clock jumped backward; enforce full cooldown
                cooldown_rem = self.COOLDOWN_SEC
            elif elapsed < self.COOLDOWN_SEC:
                cooldown_rem = int(math.ceil(self.COOLDOWN_SEC - elapsed))
        if use_mono and self._last_reset_mono is not None:
            mono_elapsed = time.monotonic() - self._last_reset_mono
            if mono_elapsed < self.COOLDOWN_SEC:
                cooldown_rem = max(cooldown_rem, int(math.ceil(self.COOLDOWN_SEC - mono_elapsed)))
        if cooldown_rem > 0:
            return False, f"Cooldown active ({cooldown_rem}s remaining of {self.COOLDOWN_SEC}s minimum)", cooldown_rem, resets_last_hour
        if resets_last_hour >= self.MAX_RESETS_PER_HOUR:
            return False, f"Hourly cap reached ({resets_last_hour}/{self.MAX_RESETS_PER_HOUR} resets in last 60m)", 0, resets_last_hour
        return True, "", 0, resets_last_hour

    def record_manual_reset(self, now: float | None = None) -> None:
        """Count a manual radio bounce toward the anti-bootloop guardrails."""
        t = float(now) if now is not None else time.time()
        with self._lock:
            self._prune_resets(t)
            self.reset_timestamps.append(t)
            if now is None:
                self._last_reset_mono = time.monotonic()
            self._save_state()
            self._log(t, "warn", "manual_radio_bounce", "Manual radio bounce recorded toward anti-bootloop guardrail.")

    def _log(self, ts: float, level: str, kind: str, message: str, simulated: bool = False) -> dict[str, Any]:
        entry = {
            "ts": ts,
            "time_utc": dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
            "level": level,
            "kind": kind,
            "message": message,
            "simulated": simulated,
        }
        self.events.insert(0, entry)
        if len(self.events) > 100:
            self.events = self.events[:100]
        return entry

    def get_state(self, cfg_watchdog: dict[str, Any], now: float | None = None) -> dict[str, Any]:
        use_mono = now is None
        t = float(now) if now is not None else time.time()
        with self._lock:
            _, reason, cooldown_rem, resets_hr = self._guardrail_status(t, use_mono=use_mono)
            out = normalize_watchdog_config({}, cfg_watchdog)
            out.update({
                "ok": True,
                "preview_only": True,
                "background_loop_active": False,
                "preview_note": "Preview — Disabled in v1.6.1 (background loop coming in v1.7)",
                "failure_streak": self.failure_streak,
                "resets_last_hour": resets_hr,
                "cooldown_remaining_sec": cooldown_rem,
                "cooldown_sec": self.COOLDOWN_SEC,
                "max_resets_per_hour": self.MAX_RESETS_PER_HOUR,
                "guardrail_reason": reason,
                "events": list(self.events[:50]),
            })
            return out

    def clear_log(self) -> None:
        """Clear visible log entries without resetting anti-bootloop counters."""
        with self._lock:
            self.events = []

    def evaluate_check(
        self,
        cfg_watchdog: dict[str, Any],
        *,
        passed: bool,
        detail: str = "",
        now: float | None = None,
        simulated: bool = False,
        radio_reset_fn: Callable[[], Any] | None = None,
    ) -> dict[str, Any]:
        use_mono = now is None
        t = float(now) if now is not None else time.time()
        cfg = normalize_watchdog_config({}, cfg_watchdog)
        threshold = int(cfg.get("consecutive_failures", 3))
        action = str(cfg.get("action", "log_only"))
        prefix = "[DEMO SIM] " if simulated else ""

        with self._lock:
            if not cfg.get("enabled") and not simulated:
                return {
                    "triggered": False,
                    "action_taken": "disabled",
                    "state": self.get_state(cfg, now=t),
                }

            if passed:
                if self.failure_streak > 0:
                    self._log(
                        t,
                        "ok",
                        "recovered",
                        f"{prefix}Connectivity check passed ({detail or 'OK'}) — streak reset from {self.failure_streak} to 0.",
                        simulated=simulated,
                    )
                else:
                    self._log(
                        t,
                        "ok",
                        "check_pass",
                        f"{prefix}Connectivity check passed ({detail or 'OK'}).",
                        simulated=simulated,
                    )
                self.failure_streak = 0
                return {"triggered": False, "action_taken": "none", "state": self.get_state(cfg, now=t)}

            self.failure_streak += 1
            msg = f"{prefix}Check failed ({self.failure_streak}/{threshold})" + (f": {detail}" if detail else "")
            ev = self._log(t, "warn", "check_fail", msg, simulated=simulated)

            if self.failure_streak < threshold:
                return {"triggered": False, "action_taken": "none", "event": ev, "state": self.get_state(cfg, now=t)}

            if action in ("log_only", "alert"):
                trig = self._log(
                    t,
                    "warn",
                    "trigger_log_only",
                    f"{prefix}Threshold reached ({self.failure_streak}/{threshold}) — action is log_only; no radio reset performed.",
                    simulated=simulated,
                )
                self.failure_streak = 0
                return {"triggered": True, "action_taken": "log_only", "event": trig, "state": self.get_state(cfg, now=t)}

            allowed, reason, _, _ = self._guardrail_status(t, use_mono=use_mono)
            if not allowed:
                blk = self._log(
                    t,
                    "bad",
                    "guardrail_blocked",
                    f"{prefix}Radio reset BLOCKED by anti-bootloop guardrail: {reason}",
                    simulated=simulated,
                )
                self.failure_streak = 0
                return {"triggered": True, "action_taken": "guardrail_blocked", "event": blk, "state": self.get_state(cfg, now=t)}

            # Record attempt BEFORE calling radio_reset_fn so failed resets still count!
            self.reset_timestamps.append(t)
            if use_mono:
                self._last_reset_mono = time.monotonic()
            self.failure_streak = 0
            self._save_state()

            if not simulated and radio_reset_fn is not None:
                try:
                    radio_reset_fn()
                except Exception as exc:
                    err_ev = self._log(
                        t,
                        "bad",
                        "radio_reset_failed",
                        f"{prefix}Radio reset attempt failed ({exc}); attempt counted toward anti-bootloop guardrail.",
                        simulated=simulated,
                    )
                    return {"triggered": True, "action_taken": "radio_reset_failed", "error": str(exc), "event": err_ev, "state": self.get_state(cfg, now=t)}

            kind = "simulated_radio_reset" if simulated else "radio_reset"
            rst = self._log(
                t,
                "bad" if not simulated else "warn",
                kind,
                f"{prefix}Executed clean radio reset (AT+CFUN=0 → AT+CFUN=1). Next reset locked for {self.COOLDOWN_SEC // 60} min.",
                simulated=simulated,
            )
            return {"triggered": True, "action_taken": kind, "event": rst, "state": self.get_state(cfg, now=t)}
