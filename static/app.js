/*
 * Copyright (C) 2026 jameslapc
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
(() => {
  "use strict";

  const VIEWS = {
    overview: "Overview & 5G RF HUD",
    aiming: "Live Aiming Mode (1 Hz)",
    bands: "Bands & Tower Lock",
    network: "Network, Passthrough & 2.5G Port",
    console: "AT Console, SMS & Snapshots",
    connection: "Connection & Transport",
    devices: "Connected Devices",
    vpn: "VPN (WireGuard)",
    passthrough: "Passthrough & Keep Suncomm Reachable",
    tailscale: "Tailscale Remote Access",
  };

  const state = {
    view: "overview",
    status: null,
    overview: null,
    aimRunning: false,
    aimTimer: null,
    aimIntervalMs: 1000,
    aimAudio: false,
    historyWindow: "1h",
    diagTab: "markdown",
    audioCtx: null,
    aimHistory: [],
    aimPeak: { rsrp: null, sinr: null, rsrq: null, ants: [null, null, null, null] },
    bands: null,
    cellLock: null,
    network: null,
    latency: null,
    sms: [],
    watchdog: null,
    atHistory: [],
    atPresets: [],
    config: null,
  };

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  // Skip a redraw when the user already left this tab (or a later navigation replaced #content).
  function stillOnView(view, main) {
    return state.view === view && $("#content") === main;
  }

  function esc(v) {
    return String(v ?? "").replace(/[&<>"']/g, m => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m]));
  }

  function toast(msg, kind = "") {
    const el = document.createElement("div");
    el.className = "toast " + kind;
    el.textContent = msg;
    $("#toasts").appendChild(el);
    setTimeout(() => el.remove(), 3800);
  }

  // ---------------------------------------------------------------------+
  // window.SCC_API: the one bridge between the pages and Python.
  //  - In the desktop window, desktop_app.py sets transport = "desktop" and the
  //    calls go straight to Python through pywebview (no local port).
  //  - With --demo --port (browser, screenshots, tests) calls go to the local
  //    server on 127.0.0.1.
  // Pages only call SCC_API.call(path, opts), so either transport works.
  // ---------------------------------------------------------------------+
  function apiError(data, status) {
    const err = new Error((data && data.error) || ("HTTP " + status));
    err.data = data || {};
    err.status = status;
    return err;
  }

  async function httpTransport(method, path, body) {
    const opts = { method: method, headers: { "Content-Type": "application/json" } };
    if (body !== undefined && body !== null) opts.body = typeof body === "string" ? body : JSON.stringify(body);
    const res = await fetch(path, opts);
    const data = await res.json().catch(() => ({}));
    return { status: res.status, data: data };
  }

  function desktopReady() {
    return new Promise((resolve) => {
      if (window.pywebview && window.pywebview.api && window.pywebview.api.call) { resolve(); return; }
      window.addEventListener("pywebviewready", () => resolve(), { once: true });
    });
  }

  async function desktopTransport(method, path, body) {
    await desktopReady();
    let payload = body;
    if (typeof payload === "string") { try { payload = JSON.parse(payload); } catch (e) { payload = {}; } }
    const r = await window.pywebview.api.call(method, path, payload === undefined ? null : payload);
    return { status: r.status, data: r.data };
  }

  window.SCC_API = {
    transport: null,
    isDesktop() {
      return this.transport === "desktop" || !!(window.pywebview);
    },
    async request(method, path, body) {
      if (this.isDesktop()) return desktopTransport(method, path, body);
      return httpTransport(method, path, body);
    },
    async call(path, opts = {}) {
      const method = String(opts.method || "GET").toUpperCase();
      const r = await this.request(method, path, opts.body);
      const data = r.data || {};
      if (r.status >= 400 || data.ok === false) throw apiError(data, r.status);
      return data;
    },
    // Save a file the backend offers (snapshot, probe report, router script).
    async download(path, filename) {
      let text, name = filename;
      if (this.isDesktop()) {
        await desktopReady();
        const r = await window.pywebview.api.download(path);
        if (!r || r.cancelled) return false;
        if (!r.ok) throw apiError({ error: r.error || "Could not save the file." }, r.status || 500);
        return true;
      }
      const res = await fetch(path);
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw apiError(data, res.status);
      }
      text = await res.blob();
      const cd = res.headers.get("Content-Disposition") || "";
      const m = /filename="?([^";]+)"?/.exec(cd);
      if (m) name = m[1];
      const url = URL.createObjectURL(text);
      const a = document.createElement("a");
      a.href = url;
      a.download = name || "download";
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 2000);
      return true;
    },
  };

  async function api(path, opts = {}) {
    return window.SCC_API.call(path, opts);
  }

  function fmtUptime(sec) {
    if (sec == null) return "—";
    const s = Math.max(0, Number(sec));
    const d = Math.floor(s / 86400);
    const h = Math.floor((s % 86400) / 3600);
    const m = Math.floor((s % 3600) / 60);
    return d > 0 ? (d + "d " + h + "h " + m + "m") : (h + "h " + m + "m");
  }

  function fmtBytes(b) {
    if (b == null) return "—";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let v = Number(b), i = 0;
    while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
    return v.toFixed(v >= 100 ? 0 : 1) + " " + units[i];
  }

  function rsrpQuality(v) {
    if (v == null) return { pct: 0, color: "var(--faint)", label: "N/A", cls: "" };
    const pct = Math.max(4, Math.min(100, Math.round(((v + 125) / 55) * 100)));
    if (v >= -85) return { pct, color: "var(--ok)", label: "Excellent", cls: "ok" };
    if (v >= -98) return { pct, color: "var(--cyan)", label: "Good", cls: "accent" };
    if (v >= -108) return { pct, color: "var(--warn)", label: "Fair", cls: "warn" };
    return { pct, color: "var(--bad)", label: "Weak", cls: "bad" };
  }

  function sinrQuality(v) {
    if (v == null) return { color: "var(--faint)", label: "N/A", cls: "", pct: 0 };
    const pct = Math.max(4, Math.min(100, Math.round(((v + 5) / 35) * 100)));
    if (v >= 20) return { color: "var(--ok)", label: "Excellent", cls: "ok", pct };
    if (v >= 12) return { color: "var(--cyan)", label: "Good", cls: "accent", pct };
    if (v >= 4) return { color: "var(--warn)", label: "Fair", cls: "warn", pct };
    return { color: "var(--bad)", label: "Noisy", cls: "bad", pct };
  }

  function confirmModal(title, body, onConfirm, danger = true) {
    const root = $("#modalRoot");
    root.innerHTML =
      '<div class="modal-bg" id="modalBg"><div class="modal" role="dialog" aria-modal="true">' +
      '<h3>' + esc(title) + '</h3>' +
      '<div class="muted">' + esc(body) + '</div>' +
      '<div class="row" style="justify-content:flex-end">' +
      '<button class="btn" id="mCancel">Cancel</button>' +
      '<button class="btn ' + (danger ? "danger" : "primary") + '" id="mOk">Confirm</button>' +
      '</div></div></div>';
    const close = () => { root.innerHTML = ""; };
    $("#mCancel").onclick = close;
    $("#modalBg").onclick = (e) => { if (e.target.id === "modalBg") close(); };
    $("#mOk").onclick = async () => { close(); await onConfirm(); };
  }

  // Branding comes from branding.json through the backend (status.branding).
  const brand = { theme: "plain", app_name: "Suncomm Control Center", brand_line: "", logo: "router", logo_file: "brand/router-icon.svg", accents: false,
    tagline: "For the Suncomm O8 Ultra. Not affiliated with Suncomm or Quectel." };

  function applyBranding(b) {
    Object.assign(brand, b || {});
    const root = document.documentElement;
    const isBrand = false;
    root.setAttribute("data-theme", isBrand ? "brand" : "plain");
    document.title = brand.app_name;
    $("#brandLine").textContent = isBrand ? (brand.brand_line || "") : "";
    $("#brandApp").textContent = brand.app_name;
    $("#legalLine").textContent = brand.tagline + " · Version " + (brand.version || "");
    const logo = $("#brandLogo");
    logo.src = "brand/router-icon.svg";
    root.removeAttribute("data-accent");
  }

  async function refreshStatus() {
    try {
      const st = await api("/api/status");
      state.status = st;
      state.atPresets = st.at_presets || [];
      if (st.branding && !state.branded) { state.branded = true; applyBranding(Object.assign({ version: st.version }, st.branding)); }
      const rm = $("#runMode");
      if (rm) rm.textContent = window.SCC_API.isDesktop() ? "Desktop app · no local port" : "Local browser mode · this computer only";
      const dot = $("#connState .dot");
      const txt = $("#connText");
      if (st.demo) {
        dot.className = "dot demo";
        txt.textContent = "Demo Simulator";
        $("#demoPill").hidden = false;
        $("#livePill").hidden = true;
      } else {
        dot.className = "dot ok";
        txt.textContent = st.mode.toUpperCase() + " · " + st.host;
        $("#demoPill").hidden = true;
        $("#livePill").hidden = false;
        $("#livePill").textContent = "LIVE · " + st.mode.toUpperCase();
      }
    } catch (err) {
      $("#connState .dot").className = "dot bad";
      $("#connText").textContent = "Backend Error";
    }
  }

  // View 1: Overview & 5G RF HUD
  async function renderOverview() {
    const main = $("#content");
    main.innerHTML = '<div class="muted">Loading 5G RF telemetry…</div>';
    try {
      const d = await api("/api/overview");
      state.overview = d;
      const s = d.serving || {};
      const rq = rsrpQuality(s.rsrp);
      const sq = sinrQuality(s.sinr);
      const ants = d.antennas && d.antennas.length ? d.antennas : [0, 1, 2, 3].map(i => ({ name: "Ant " + i, rsrp: null }));
      const ca = d.ca || [];
      const temps = d.temps || {};

      const antHtml = ants.map(a => {
        const q = rsrpQuality(a.rsrp);
        return '<div class="ant-card">' +
          '<div class="ant-name"><span>' + esc(a.name) + '</span><span class="badge ' + q.cls + '">' + q.label + '</span></div>' +
          '<div class="ant-val" style="color:' + q.color + '">' + (a.rsrp != null ? (a.rsrp + " dBm") : "N/A") + '</div>' +
          '<div class="bar-track"><div class="bar-fill" style="width:' + q.pct + '%;background:' + q.color + '"></div></div>' +
          '</div>';
      }).join("");

      const caHtml = ca.length ? ca.map(c =>
        '<tr>' +
        '<td><span class="badge ' + (c.role === "PCC" ? "accent" : "") + '">' + esc(c.role) + '</span></td>' +
        '<td class="mono">' + esc(c.rat) + '</td>' +
        '<td class="mono" style="font-weight:700">' + esc(c.band) + '</td>' +
        '<td class="mono">' + esc(c.bandwidth || "—") + '</td>' +
        '<td class="mono">' + esc(c.arfcn ?? "—") + '</td>' +
        '<td class="mono">' + esc(c.pci ?? "—") + '</td>' +
        '<td class="mono">' + (c.rsrp != null ? c.rsrp + " dBm" : "—") + '</td>' +
        '<td class="mono">' + (c.rsrq != null ? c.rsrq + " dB" : "—") + '</td>' +
        '<td class="mono">' + (c.sinr != null ? c.sinr + " dB" : "—") + '</td>' +
        '<td><span class="badge ok">' + esc(c.state) + '</span></td>' +
        '</tr>'
      ).join("") : '<tr><td colspan="10" class="muted">No carrier aggregation rows reported.</td></tr>';

      const tempEntries = Object.entries(temps);
      const tempHtml = tempEntries.length ? tempEntries.map(([k, v]) => {
        const cls = v >= 75 ? "bad" : (v >= 60 ? "warn" : "ok");
        return '<div class="ant-card"><div class="ant-name"><span>' + esc(k) + '</span><span class="badge ' + cls + '">' + v + ' °C</span></div></div>';
      }).join("") : '<div class="muted">No thermal sensors reported.</div>';

      main.innerHTML =
        '<div class="section-gap">' +
          '<div class="card"><div class="card-head">' +
            '<div><div class="card-title"><svg><use href="#i-signal"/></svg>' + esc(d.device.model) + ' · ' + esc(d.device.modem) + '</div>' +
            '<div class="card-sub mono">FW ' + esc(d.device.firmware || "—") + ' · ' + esc(d.device.os_version || "OpenWrt") + ' · Host ' + esc(d.host) + '</div></div>' +
            '<div class="row">' +
              '<span class="badge ' + (s.rat && s.rat.includes("5G") ? "ok" : "warn") + '">' + esc(s.rat || "UNKNOWN") + '</span>' +
              '<span class="badge accent">' + esc(s.carrier || "Carrier") + '</span>' +
              '<button class="btn sm" id="btnBounce"><svg><use href="#i-bolt"/></svg>5s Radio Bounce</button>' +
              '<button class="btn sm danger" id="btnReboot"><svg><use href="#i-power"/></svg>Reboot</button>' +
            '</div>' +
          '</div></div>' +

          '<div class="grid grid-4">' +
            '<div class="stat-tile"><div class="stat-label">Serving Band</div><div class="stat-val" style="color:var(--accent)">' + esc(s.band || "—") + '</div><div class="stat-sub mono">' + esc(s.bandwidth || "—") + ' · ' + esc(s.duplex || "") + ' · PCI ' + esc(s.pci ?? "—") + '</div></div>' +
            '<div class="stat-tile"><div class="stat-label">RSRP (Signal Power)</div><div class="stat-val" style="color:' + rq.color + '">' + (s.rsrp != null ? s.rsrp + " dBm" : "—") + '</div><div class="stat-sub">' + rq.label + ' · ARFCN <span class="mono">' + esc(s.arfcn ?? "—") + '</span></div></div>' +
            '<div class="stat-tile"><div class="stat-label">SINR (Signal Quality)</div><div class="stat-val" style="color:' + sq.color + '">' + (s.sinr != null ? s.sinr + " dB" : "—") + '</div><div class="stat-sub">' + sq.label + ' · RSRQ <span class="mono">' + (s.rsrq != null ? s.rsrq + " dB" : "—") + '</span></div></div>' +
            '<div class="stat-tile"><div class="stat-label">WAN IPv4 &amp; Uptime</div><div class="stat-val" style="font-size:18px;margin-top:4px">' + esc(d.wan.ipv4 || "No IP") + '</div><div class="stat-sub">Up ' + fmtUptime(d.wan.uptime_sec) + ' · ↓ ' + fmtBytes(d.wan.rx_bytes) + ' total</div></div>' +
          '</div>' +

          '<div class="card">' +
            '<div class="card-head"><div class="card-title"><svg><use href="#i-aim"/></svg>4×4 MIMO Per-Antenna RSRP</div>' +
            '<div class="row"><span class="badge">' + esc(s.mimo || "4×4 MIMO") + '</span><button class="btn sm" id="goDiag"><svg><use href="#i-shield"/></svg>Export Diagnostics</button><button class="btn sm primary" id="goAim">Open Antenna Aiming</button></div></div>' +
            '<div class="mimo-grid">' + antHtml + '</div>' +
          '</div>' +

          '<div class="card">' +
            '<div class="card-head"><div class="card-title"><svg><use href="#i-tower"/></svg>Active Carrier Aggregation (' + ca.length + ' CC)</div><span class="card-sub">Parsed from AT+QCAINFO</span></div>' +
            '<div class="table-wrap"><table><thead><tr><th>Role</th><th>RAT</th><th>Band</th><th>Bandwidth</th><th>ARFCN</th><th>PCI</th><th>RSRP</th><th>RSRQ</th><th>SINR</th><th>State</th></tr></thead><tbody>' + caHtml + '</tbody></table></div>' +
          '</div>' +

          '<div class="grid grid-2">' +
            '<div class="card"><div class="card-head"><div class="card-title"><svg><use href="#i-temp"/></svg>Modem &amp; SoC Temperatures</div><span class="card-sub">Fan target: ' + (d.device.fan_target_c != null ? d.device.fan_target_c + " °C" : "—") + '</span></div><div class="grid grid-2">' + tempHtml + '</div></div>' +
            '<div class="card"><div class="card-head"><div class="card-title"><svg><use href="#i-hud"/></svg>WAN &amp; Modem Identity</div></div><div class="kv">' +
              '<div class="k">IPv4 Address</div><div class="v">' + esc(d.wan.ipv4 || "—") + '</div>' +
              '<div class="k">IPv6 Address</div><div class="v">' + esc(d.wan.ipv6 || "—") + '</div>' +
              '<div class="k">DNS Servers</div><div class="v">' + esc([d.wan.dns1, d.wan.dns2].filter(Boolean).join(", ") || "—") + '</div>' +
              '<div class="k">Cell ID / PLMN</div><div class="v">' + esc(s.cell_id || "—") + ' / ' + esc(s.plmn || "—") + '</div>' +
              '<div class="k">SIM Slot / IMEI</div><div class="v">SIM ' + esc(d.device.sim_slot ?? "—") + ' · ' + esc(d.device.imei || "—") + '</div>' +
              '<div class="k">CPU / RAM</div><div class="v">' + (d.device.cpu_pct != null ? d.device.cpu_pct + "%" : "—") + ' / ' + (d.device.mem_pct != null ? d.device.mem_pct + "%" : "—") + '</div>' +
            '</div></div>' +
          '</div>' +
          '<div id="signalHistoryHost"></div>' +
        '</div>';

      $("#goAim").onclick = () => navigate("aiming");
      const goDiagBtn = $("#goDiag");
      if (goDiagBtn) goDiagBtn.onclick = () => navigate("console");
      const histHost = $("#signalHistoryHost");
      if (histHost) mountSignalHistory(histHost);
      $("#btnBounce").onclick = () => confirmModal(
        "5-Second Radio Bounce (CFUN=0/1)",
        "Drops and re-registers the RM551E-GL cellular radio without rebooting OpenWrt (~5-10 seconds).",
        async () => {
          const main = $("#content");
          toast("Bouncing 5G radio (AT+CFUN=0/1)…");
          try { await api("/api/action/radio-bounce", { method: "POST", body: "{}" }); toast("Radio bounce complete.", "ok"); if (stillOnView("overview", main)) renderOverview(); }
          catch (e) { toast(e.message, "bad"); }
        }, false
      );
      $("#btnReboot").onclick = () => confirmModal(
        "Reboot Suncomm O8 Ultra",
        "Full OpenWrt + modem reboot (~60 seconds offline). Continue?",
        async () => {
          try { await api("/api/action/reboot", { method: "POST", body: "{}" }); toast("Reboot command sent.", "ok"); }
          catch (e) { toast(e.message, "bad"); }
        }, true
      );
    } catch (err) {
      main.innerHTML = '<div class="card"><div class="card-title">Unable to reach Suncomm O8 Ultra</div><div class="muted">' + esc(err.message) + '</div><div><button class="btn primary" id="goConn">Open Connection Settings</button></div></div>';
      $("#goConn").onclick = () => navigate("connection");
    }
  }

  // v1.5: Signal History SVG Area Charts + Tower / Band Drop Log
  function fmtHistTime(ts, win) {
    if (!ts) return "—";
    const d = new Date(ts * 1000);
    if (win === "24h" || win === "7d") {
      return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    }
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }

  function buildHistorySvg(samples, key, minY, maxY, unit, color, chartId) {
    const W = 400, H = 132, padL = 36, padR = 8, padT = 10, padB = 20;
    const plotW = W - padL - padR, plotH = H - padT - padB;
    const pts = [];
    for (let i = 0; i < samples.length; i++) {
      const v = samples[i][key];
      if (typeof v === "number") {
        const x = padL + (samples.length > 1 ? (i / (samples.length - 1)) * plotW : plotW / 2);
        const clamped = Math.max(minY, Math.min(maxY, v));
        const y = padT + (1 - (clamped - minY) / (maxY - minY)) * plotH;
        pts.push({ x, y, v, s: samples[i], idx: i });
      }
    }
    if (!pts.length) {
      return '<svg viewBox="0 0 ' + W + ' ' + H + '"><text x="' + (W / 2) + '" y="' + (H / 2) + '" text-anchor="middle" class="hist-axis">No samples in window</text></svg>';
    }
    const ticks = [maxY, Math.round((maxY + minY) / 2), minY];
    const grid = ticks.map(tv => {
      const ty = padT + (1 - (tv - minY) / (maxY - minY)) * plotH;
      return '<line class="hist-grid" x1="' + padL + '" y1="' + ty.toFixed(1) + '" x2="' + (W - padR) + '" y2="' + ty.toFixed(1) + '"/>' +
        '<text class="hist-axis" x="' + (padL - 5) + '" y="' + (ty + 3.5).toFixed(1) + '" text-anchor="end">' + tv + '</text>';
    }).join("");
    const lineD = pts.map((p, i) => (i === 0 ? "M" : "L") + p.x.toFixed(1) + "," + p.y.toFixed(1)).join(" ");
    const areaD = lineD + " L" + pts[pts.length - 1].x.toFixed(1) + "," + (padT + plotH).toFixed(1) +
      " L" + pts[0].x.toFixed(1) + "," + (padT + plotH).toFixed(1) + " Z";
    const tFirst = fmtHistTime(pts[0].s.ts, state.historyWindow);
    const tLast = fmtHistTime(pts[pts.length - 1].s.ts, state.historyWindow);
    const xLabels =
      '<text class="hist-axis" x="' + padL + '" y="' + (H - 4) + '" text-anchor="start">' + esc(tFirst) + '</text>' +
      '<text class="hist-axis" x="' + (W - padR) + '" y="' + (H - 4) + '" text-anchor="end">' + esc(tLast) + '</text>';
    const gradId = "hg_" + chartId;
    const hitCircles = pts.map(p =>
      '<circle cx="' + p.x.toFixed(1) + '" cy="' + p.y.toFixed(1) + '" r="4.5" fill="transparent" stroke="none" class="hist-pt" ' +
      'data-val="' + p.v + '" data-unit="' + esc(unit) + '" data-ts="' + p.s.ts + '" data-band="' + esc(p.s.bands || p.s.primary_band || "") + '" data-pci="' + esc(p.s.pci || "") + '"/>'
    ).join("");
    return '<svg viewBox="0 0 ' + W + ' ' + H + '" preserveAspectRatio="none">' +
      '<defs><linearGradient id="' + gradId + '" x1="0" y1="0" x2="0" y2="1">' +
      '<stop offset="0%" stop-color="' + color + '" stop-opacity="0.28"/><stop offset="100%" stop-color="' + color + '" stop-opacity="0.02"/>' +
      '</linearGradient></defs>' +
      grid + xLabels +
      '<path d="' + areaD + '" fill="url(#' + gradId + ')" stroke="none"/>' +
      '<path d="' + lineD + '" fill="none" stroke="' + color + '" stroke-width="2" stroke-linejoin="round"/>' +
      hitCircles + '</svg>';
  }

  async function mountSignalHistory(hostEl) {
    if (!hostEl) return;
    hostEl.innerHTML = '<div class="card"><div class="muted">Loading Signal History &amp; Tower Log…</div></div>';
    try {
      const win = state.historyWindow || "1h";
      const h = await api("/api/history?window=" + encodeURIComponent(win));
      const st = h.stats || {};
      const samples = h.samples || [];
      const evs = (h.events && h.events.length) ? h.events : (h.recent_events || []);
      const evNote = (h.events && h.events.length)
        ? (h.events.length + " event" + (h.events.length === 1 ? "" : "s") + " in " + win)
        : (evs.length ? ("Showing last " + evs.length + " recorded events") : "No tower or band drops recorded yet");

      const evRows = evs.length ? evs.slice(0, 15).map(ev => {
        const t = new Date(ev.ts * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
        const lbl = ev.event_type === "mode_change" ? "Mode" : (ev.event_type === "band_change" ? "Band / CA" : (ev.event_type === "pci_change" ? "PCI" : "Cell ID"));
        return '<tr><td class="mono small muted">' + esc(t) + '</td>' +
          '<td><span class="ev-badge ' + esc(ev.event_type) + '">' + esc(lbl) + '</span></td>' +
          '<td>' + esc(ev.summary) + '</td>' +
          '<td class="mono small muted">' + esc(ev.prev_val || "—") + ' → ' + esc(ev.new_val || "—") + '</td></tr>';
      }).join("") : '<tr><td colspan="4" class="muted">No tower or band transitions logged yet.</td></tr>';

      const winBtns = ["15m", "1h", "6h", "24h"].map(w =>
        '<button type="button" data-hwin="' + w + '" class="' + (w === win ? "active" : "") + '">' + w + '</button>'
      ).join("");

      hostEl.innerHTML =
        '<div class="card" id="signalHistoryCard">' +
          '<div class="card-head">' +
            '<div><div class="card-title"><svg><use href="#i-chart"/></svg>Signal History &amp; Tower / Band Drop Log</div>' +
            '<div class="card-sub">' + esc(st.count || 0) + ' samples in ' + esc(win) + ' · Hover any graph point for exact readout</div></div>' +
            '<div class="row"><div class="win-pills" role="group" aria-label="History window">' + winBtns + '</div></div>' +
          '</div>' +
          '<div class="hist-charts">' +
            '<div class="hist-chart-card">' +
              '<div class="hist-chart-head"><span class="hist-chart-title">RSRP (dBm)</span><span class="hist-chart-stats">Min ' + (st.rsrp_min ?? "—") + ' · Avg ' + (st.rsrp_avg ?? "—") + ' · Max ' + (st.rsrp_max ?? "—") + '</span></div>' +
              '<div class="hist-svg-wrap" data-readout="hr_rsrp">' + buildHistorySvg(samples, "rsrp", -120, -65, "dBm", "var(--accent)", "rsrp") + '</div>' +
              '<div class="hist-hover-readout" id="hr_rsrp">Hover chart to inspect sample</div>' +
            '</div>' +
            '<div class="hist-chart-card">' +
              '<div class="hist-chart-head"><span class="hist-chart-title">SINR (dB)</span><span class="hist-chart-stats">Min ' + (st.sinr_min ?? "—") + ' · Avg ' + (st.sinr_avg ?? "—") + ' · Max ' + (st.sinr_max ?? "—") + '</span></div>' +
              '<div class="hist-svg-wrap" data-readout="hr_sinr">' + buildHistorySvg(samples, "sinr", -5, 35, "dB", "var(--ok)", "sinr") + '</div>' +
              '<div class="hist-hover-readout" id="hr_sinr">Hover chart to inspect sample</div>' +
            '</div>' +
            '<div class="hist-chart-card">' +
              '<div class="hist-chart-head"><span class="hist-chart-title">RSRQ (dB)</span><span class="hist-chart-stats">Min ' + (st.rsrq_min ?? "—") + ' · Avg ' + (st.rsrq_avg ?? "—") + ' · Max ' + (st.rsrq_max ?? "—") + '</span></div>' +
              '<div class="hist-svg-wrap" data-readout="hr_rsrq">' + buildHistorySvg(samples, "rsrq", -20, -3, "dB", "var(--cyan)", "rsrq") + '</div>' +
              '<div class="hist-hover-readout" id="hr_rsrq">Hover chart to inspect sample</div>' +
            '</div>' +
          '</div>' +
          '<div style="margin-top:14px">' +
            '<div class="card-head" style="margin-bottom:8px"><div class="card-title" style="font-size:14px"><svg><use href="#i-tower"/></svg>Tower &amp; Band Change Log</div><span class="small muted">' + esc(evNote) + '</span></div>' +
            '<div class="table-wrap"><table><thead><tr><th>Time</th><th>Event</th><th>Details</th><th>Transition</th></tr></thead><tbody>' + evRows + '</tbody></table></div>' +
          '</div>' +
        '</div>';

      $$("[data-hwin]", hostEl).forEach(b => {
        b.onclick = () => { state.historyWindow = b.dataset.hwin; mountSignalHistory(hostEl); };
      });
      $$(".hist-pt", hostEl).forEach(pt => {
        pt.onmouseenter = () => {
          const wrap = pt.closest(".hist-svg-wrap");
          const out = wrap && $("#" + wrap.dataset.readout, hostEl);
          if (!out) return;
          const t = fmtHistTime(Number(pt.dataset.ts), win);
          out.textContent = t + " · " + pt.dataset.val + " " + pt.dataset.unit + (pt.dataset.band ? " · " + pt.dataset.band : "") + (pt.dataset.pci ? " (PCI " + pt.dataset.pci + ")" : "");
        };
      });
    } catch (e) {
      hostEl.innerHTML = '<div class="card"><div class="muted">Signal history unavailable: ' + esc(e.message) + '</div></div>';
    }
  }

  // View 2: Live Aiming Mode (1 Hz / 2 Hz / 3 Hz)
  function stopAim() {
    state.aimRunning = false;
    if (state.aimTimer) { clearInterval(state.aimTimer); state.aimTimer = null; }
  }

  function playAimTone(sinr, rsrp) {
    if (!state.aimAudio) return;
    try {
      if (!state.audioCtx) state.audioCtx = new (window.AudioContext || window.webkitAudioContext)();
      const ctx = state.audioCtx;
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      const norm = sinr != null
        ? Math.max(0, Math.min(1, (sinr + 5) / 35))
        : Math.max(0, Math.min(1, ((rsrp ?? -110) + 120) / 50));
      osc.frequency.value = 260 + norm * 840;
      osc.type = "sine";
      gain.gain.setValueAtTime(0.06, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + 0.14);
      osc.connect(gain); gain.connect(ctx.destination);
      osc.start(); osc.stop(ctx.currentTime + 0.15);
    } catch (_) {}
  }

  function buildSparkline(values, minV, maxV, color) {
    const pts = values.filter(v => v != null);
    if (pts.length < 2) return '<svg class="spark-svg" viewBox="0 0 400 130"><text x="12" y="70" fill="#6a6a6a" font-size="13">Waiting for samples…</text></svg>';
    const w = 400, h = 130, pad = 10;
    const coords = pts.map((v, i) => {
      const x = pad + (i / Math.max(1, pts.length - 1)) * (w - pad * 2);
      const norm = Math.max(0, Math.min(1, (v - minV) / Math.max(1, maxV - minV)));
      const y = h - pad - norm * (h - pad * 2);
      return x.toFixed(1) + "," + y.toFixed(1);
    }).join(" ");
    return '<svg class="spark-svg" viewBox="0 0 400 130" preserveAspectRatio="none">' +
      '<line x1="0" y1="65" x2="400" y2="65" stroke="#26262b" stroke-dasharray="4 4"/>' +
      '<polyline fill="none" stroke="' + color + '" stroke-width="2.4" points="' + coords + '"/>' +
      '</svg>';
  }

  async function pollAimOnce() {
    try {
      const s = await api("/api/aim");
      state.aimHistory.push(s);
      if (state.aimHistory.length > 60) state.aimHistory.shift();
      if (s.rsrp != null && (state.aimPeak.rsrp == null || s.rsrp > state.aimPeak.rsrp)) state.aimPeak.rsrp = s.rsrp;
      if (s.sinr != null && (state.aimPeak.sinr == null || s.sinr > state.aimPeak.sinr)) state.aimPeak.sinr = s.sinr;
      if (s.rsrq != null && (state.aimPeak.rsrq == null || s.rsrq > state.aimPeak.rsrq)) state.aimPeak.rsrq = s.rsrq;
      (s.antennas || []).forEach((a, idx) => {
        if (a.rsrp != null && (state.aimPeak.ants[idx] == null || a.rsrp > state.aimPeak.ants[idx])) state.aimPeak.ants[idx] = a.rsrp;
      });
      playAimTone(s.sinr, s.rsrp);
      if (state.view === "aiming") paintAimBody();
    } catch (err) {
      stopAim();
      toast("Aiming poll failed: " + err.message, "bad");
    }
  }

  function fmtDelta(cur, peak, unit) {
    if (cur == null || peak == null) return '<span class="aim-delta">—</span>';
    const d = Math.round((cur - peak) * 10) / 10;
    if (d >= 0) return '<span class="aim-delta peak">AT PEAK</span>';
    return '<span class="aim-delta drop">Δ ' + d + ' ' + unit + ' from peak</span>';
  }

  function paintAimBody() {
    const latest = state.aimHistory[state.aimHistory.length - 1] || {};
    const rsrps = state.aimHistory.map(h => h.rsrp);
    const sinrs = state.aimHistory.map(h => h.sinr);
    const ants = latest.antennas || [0, 1, 2, 3].map(i => ({ name: "Ant " + i, rsrp: null }));
    const el = $("#aimBody");
    if (!el) return;

    const rq = rsrpQuality(latest.rsrp);
    const sq = sinrQuality(latest.sinr);
    const combinedPct = Math.round(((rq.pct || 0) * 0.45) + ((sq.pct || 0) * 0.55));
    const qColor = combinedPct >= 75 ? "var(--ok)" : (combinedPct >= 45 ? "var(--warn)" : "var(--bad)");
    const qLabel = combinedPct >= 75 ? "Excellent Aim" : (combinedPct >= 55 ? "Good Signal" : (combinedPct >= 35 ? "Fair — Keep Tuning" : "Weak — Rotate CPE"));

    const antHtml = ants.map((a, idx) => {
      const q = rsrpQuality(a.rsrp);
      const pk = state.aimPeak.ants[idx];
      return '<div class="ant-card">' +
        '<div class="ant-name"><span>' + esc(a.name) + '</span><span class="mono small" style="color:var(--ok)">Peak ' + (pk != null ? pk : "—") + '</span></div>' +
        '<div class="ant-val" style="color:' + q.color + '">' + (a.rsrp != null ? a.rsrp + " dBm" : "N/A") + '</div>' +
        '<div class="bar-track"><div class="bar-fill" style="width:' + q.pct + '%;background:' + q.color + '"></div></div>' +
        '</div>';
    }).join("");

    el.innerHTML =
      '<div class="aim-pill-bar">' +
        '<span class="aim-pill">Band <b>' + esc(latest.band || "—") + '</b></span>' +
        '<span class="aim-pill">PCI <b>' + esc(latest.pci ?? "—") + '</b></span>' +
        '<span class="aim-pill">Cell ID <b>' + esc(latest.cell_id || "—") + '</b></span>' +
        '<span class="aim-pill">Mode <b>' + esc(latest.rat || "—") + '</b></span>' +
        '<span class="aim-pill">RSRQ <b>' + (latest.rsrq != null ? latest.rsrq + " dB" : "—") + '</b></span>' +
      '</div>' +

      '<div class="aim-hero">' +
        '<div class="aim-giant-card">' +
          '<div class="aim-giant-label"><span>Live RSRP (Power)</span><span class="badge ' + (rq.cls || "") + '">' + esc(rq.label) + '</span></div>' +
          '<div class="aim-giant-val" style="color:' + rq.color + '">' + (latest.rsrp != null ? latest.rsrp : "—") + '<span class="aim-giant-unit">dBm</span></div>' +
          '<div class="aim-giant-meta"><span>Peak Hold: <strong style="color:var(--ok)">' + (state.aimPeak.rsrp != null ? state.aimPeak.rsrp + " dBm" : "—") + '</strong></span>' + fmtDelta(latest.rsrp, state.aimPeak.rsrp, "dB") + '</div>' +
        '</div>' +
        '<div class="aim-giant-card">' +
          '<div class="aim-giant-label"><span>Live SINR (Quality)</span><span class="badge ' + (sq.cls || "") + '">' + esc(sq.label) + '</span></div>' +
          '<div class="aim-giant-val" style="color:' + sq.color + '">' + (latest.sinr != null ? latest.sinr : "—") + '<span class="aim-giant-unit">dB</span></div>' +
          '<div class="aim-giant-meta"><span>Peak Hold: <strong style="color:var(--ok)">' + (state.aimPeak.sinr != null ? state.aimPeak.sinr + " dB" : "—") + '</strong></span>' + fmtDelta(latest.sinr, state.aimPeak.sinr, "dB") + '</div>' +
        '</div>' +
      '</div>' +

      '<div class="aim-qbar-card">' +
        '<div class="aim-qbar-head"><span>Live Composite Signal Quality</span><span class="mono" style="color:' + qColor + '">' + esc(qLabel) + ' (' + combinedPct + '%)</span></div>' +
        '<div class="aim-qbar-track"><div class="aim-qbar-fill" style="width:' + combinedPct + '%;background:' + qColor + '"></div></div>' +
      '</div>' +

      '<div class="grid grid-2">' +
        '<div class="card"><div class="card-head"><div class="card-title">RSRP Live Trace (last 60 samples)</div><span class="mono small muted">-120 to -65 dBm</span></div><div class="spark-box">' + buildSparkline(rsrps, -120, -65, "var(--accent)") + '</div></div>' +
        '<div class="card"><div class="card-head"><div class="card-title">SINR Live Trace (last 60 samples)</div><span class="mono small muted">-5 to +35 dB</span></div><div class="spark-box">' + buildSparkline(sinrs, -5, 35, "var(--ok)") + '</div></div>' +
      '</div>' +
      '<div class="card"><div class="card-head"><div class="card-title">4×4 MIMO Live Gauges &amp; Peak Hold</div></div><div class="mimo-grid">' + antHtml + '</div></div>';
  }

  async function renderAiming() {
    const main = $("#content");
    const ivSec = Math.round((state.aimIntervalMs || 1000) / 1000);
    main.innerHTML =
      '<div class="section-gap">' +
        '<div class="card"><div class="card-head">' +
          '<div><div class="card-title"><svg><use href="#i-aim"/></svg>Live Antenna-Aiming Mode</div>' +
          '<div class="card-sub">Rotate or reposition the O8 Ultra and maximize SINR first, then RSRP across all 4 MIMO paths. Audio pitch rises as signal improves.</div></div>' +
          '<div class="row">' +
            '<div class="aim-interval-group" role="group" aria-label="Polling interval">' +
              '<button type="button" data-aim-ms="1000" class="' + (ivSec === 1 ? "active" : "") + '">1s</button>' +
              '<button type="button" data-aim-ms="2000" class="' + (ivSec === 2 ? "active" : "") + '">2s</button>' +
              '<button type="button" data-aim-ms="3000" class="' + (ivSec === 3 ? "active" : "") + '">3s</button>' +
            '</div>' +
            '<button class="btn ' + (state.aimRunning ? "danger" : "primary") + '" id="btnAimToggle">' + (state.aimRunning ? "Stop Poll" : "Start Poll") + '</button>' +
            '<button class="btn" id="btnAimAudio">' + (state.aimAudio ? "Audio Pitch: ON" : "Audio Pitch: OFF") + '</button>' +
            '<button class="btn" id="btnAimReset">Reset Peak</button>' +
          '</div>' +
        '</div></div>' +
        '<div id="aimBody" class="section-gap"></div>' +
      '</div>';

    $$("[data-aim-ms]", main).forEach(b => {
      b.onclick = () => {
        state.aimIntervalMs = Number(b.dataset.aimMs) || 1000;
        $$("[data-aim-ms]", main).forEach(x => x.classList.toggle("active", x === b));
        if (state.aimRunning) {
          clearInterval(state.aimTimer);
          state.aimTimer = setInterval(pollAimOnce, state.aimIntervalMs);
        }
        toast("Aiming poll interval set to " + (state.aimIntervalMs / 1000) + "s.");
      };
    });

    $("#btnAimToggle").onclick = () => {
      if (state.aimRunning) {
        stopAim();
        $("#btnAimToggle").textContent = "Start Poll";
        $("#btnAimToggle").className = "btn primary";
      } else {
        state.aimRunning = true;
        $("#btnAimToggle").textContent = "Stop Poll";
        $("#btnAimToggle").className = "btn danger";
        pollAimOnce();
        state.aimTimer = setInterval(pollAimOnce, state.aimIntervalMs || 1000);
      }
    };
    $("#btnAimAudio").onclick = () => {
      state.aimAudio = !state.aimAudio;
      $("#btnAimAudio").textContent = state.aimAudio ? "Audio Pitch: ON" : "Audio Pitch: OFF";
      if (state.aimAudio) playAimTone(18, -85);
    };
    $("#btnAimReset").onclick = () => {
      state.aimPeak = { rsrp: null, sinr: null, rsrq: null, ants: [null, null, null, null] };
      state.aimHistory = [];
      paintAimBody();
      toast("Peak hold reset.");
    };

    if (state.aimHistory.length === 0) await pollAimOnce();
    else paintAimBody();
  }

  // View 3: Bands & Tower Lock
  async function renderBands() {
    const main = $("#content");
    main.innerHTML = '<div class="muted">Loading band masks &amp; cell lock state…</div>';
    try {
      const [b, cl, kp] = await Promise.all([api("/api/bands"), api("/api/cell-lock"), api("/api/keep").catch(() => ({}))]);
      state.bands = b;
      state.cellLock = cl;
      const nrSet = new Set(b.nr5g_bands || []);
      const lteSet = new Set(b.lte_bands || []);
      const nrLock = cl.nr5g || {};
      const neighbors = cl.neighbors || [];

      const modeOpts = ["AUTO", "NR5G-SA", "NR5G-NSA", "NR5G", "LTE"].map(m =>
        '<option value="' + m + '"' + (b.perl === m ? " selected" : "") + '>' + m + '</option>'
      ).join("");
      const nrBtns = (b.nr5g_supported || []).map(x =>
        '<button class="band-btn ' + (nrSet.has(x) ? "on" : "") + '" data-band="' + x + '">n' + x + '</button>'
      ).join("");
      const lteBtns = (b.lte_supported || []).map(x =>
        '<button class="band-btn ' + (lteSet.has(x) ? "on" : "") + '" data-band="' + x + '">B' + x + '</button>'
      ).join("");
      const nbRows = neighbors.length ? neighbors.map(n =>
        '<tr>' +
        '<td><span class="badge ' + (n.rat === "NR5G" ? "ok" : "") + '">' + esc(n.rat) + '</span></td>' +
        '<td>' + esc(n.carrier || n.plmn || "—") + '</td>' +
        '<td class="mono" style="font-weight:700">' + esc(n.band || "—") + '</td>' +
        '<td class="mono">' + esc(n.arfcn ?? "—") + '</td>' +
        '<td class="mono">' + esc(n.pci ?? "—") + '</td>' +
        '<td class="mono">' + (n.rsrp != null ? n.rsrp + " dBm" : "—") + '</td>' +
        '<td class="mono">' + (n.rsrq != null ? n.rsrq + " dB" : "—") + '</td>' +
        '<td class="mono">' + (n.sinr != null ? n.sinr + " dB" : "—") + '</td>' +
        '<td><button class="btn sm lock-row" data-rat="' + esc(n.rat) + '" data-arfcn="' + esc(n.arfcn) + '" data-pci="' + esc(n.pci) + '" data-band="' + esc(n.band_num ?? "") + '" data-scs="' + esc(n.scs ?? "1") + '">Lock</button></td>' +
        '</tr>'
      ).join("") : '<tr><td colspan="9" class="muted">No neighbor scan results yet. Click "Run Neighbor Scan".</td></tr>';

      main.innerHTML =
        '<div class="section-gap">' +
          simCardHtml(kp.sim, kp.mode === 'demo') +
          '<div class="card">' +
            '<div class="card-head">' +
              '<div><div class="card-title"><svg><use href="#i-tower"/></svg>Network Mode &amp; Band Locking</div><div class="card-sub">Force 5G SA / NSA / LTE and toggle individual NR5G &amp; LTE bands.</div></div>' +
              '<div class="row"><select id="selPerl" style="width:180px">' + modeOpts + '</select><button class="btn primary" id="btnSaveBands">Apply Mode &amp; Bands</button></div>' +
            '</div>' +
            '<div><div class="row" style="justify-content:space-between;margin-bottom:8px"><strong class="small muted">5G NR BANDS (' + nrSet.size + ' selected)</strong><div class="row"><button class="btn sm" id="nrFast">Mid-Band Fast (n41/n77/n25/n66)</button><button class="btn sm" id="nrAll">All</button></div></div><div class="band-grid" id="nrGrid">' + nrBtns + '</div></div>' +
            '<div><div class="row" style="justify-content:space-between;margin-bottom:8px"><strong class="small muted">4G LTE BANDS (' + lteSet.size + ' selected)</strong><button class="btn sm" id="lteAll">All</button></div><div class="band-grid" id="lteGrid">' + lteBtns + '</div></div>' +
          '</div>' +

          '<div class="card">' +
            '<div class="card-head"><div><div class="card-title"><svg><use href="#i-lock"/></svg>Tower / PCI Cell Lock</div><div class="card-sub">Pin modem to a specific 5G NR PCI + ARFCN so it stops hopping towers mid-session.</div></div>' +
            '<span class="badge ' + (nrLock.enabled ? "ok" : "") + '">' + (nrLock.enabled ? ("LOCKED · PCI " + nrLock.pci + " / n" + nrLock.band) : "UNLOCKED") + '</span></div>' +
            '<div class="grid grid-4">' +
              '<label class="field">NR-ARFCN<input type="number" id="lkArfcn" value="' + esc(nrLock.arfcn ?? "") + '" placeholder="e.g. 504990"></label>' +
              '<label class="field">RAT<select id="lkRat"><option value="NR5G">5G NR</option><option value="LTE">LTE (4G)</option></select></label>' +
              '<label class="field">PCI<input type="number" id="lkPci" value="' + esc(nrLock.pci ?? "") + '" placeholder="e.g. 412"></label>' +
              '<label class="field">Band #<input type="number" id="lkBand" value="' + esc(nrLock.band ?? "") + '" placeholder="e.g. 41"></label>' +
              '<label class="field">SCS<select id="lkScs">' +
                '<option value="0"' + (nrLock.scs === "0" ? " selected" : "") + '>15 kHz (FDD)</option>' +
                '<option value="1"' + (nrLock.scs === "1" ? " selected" : "") + '>30 kHz (TDD n41/n77)</option>' +
                '<option value="2"' + (nrLock.scs === "2" ? " selected" : "") + '>60 kHz</option>' +
              '</select></label>' +
            '</div>' +
            '<div class="row"><button class="btn primary" id="btnLockCell">Lock to PCI + ARFCN</button><button class="btn danger" id="btnUnlockCell">Unlock All Cells</button></div>' +
          '</div>' +

          '<div class="card">' +
            '<div class="card-head"><div><div class="card-title"><svg><use href="#i-signal"/></svg>Neighbor Tower Scanner (AT+QSCAN=3)</div><div class="card-sub">Scan nearby 5G NR &amp; LTE cells and lock onto the strongest tower in one click.</div></div><button class="btn primary" id="btnScan">Run Neighbor Scan</button></div>' +
            '<div class="table-wrap"><table><thead><tr><th>RAT</th><th>Carrier</th><th>Band</th><th>ARFCN</th><th>PCI</th><th>RSRP</th><th>RSRQ</th><th>SINR</th><th>Action</th></tr></thead><tbody>' + nbRows + '</tbody></table></div>' +
          '</div>' +
        '</div>';

      bindSim();
      $$("#nrGrid .band-btn").forEach(btn => btn.onclick = () => btn.classList.toggle("on"));
      $$("#lteGrid .band-btn").forEach(btn => btn.onclick = () => btn.classList.toggle("on"));
      $("#nrFast").onclick = () => {
        const fast = new Set([25, 41, 66, 77]);
        $$("#nrGrid .band-btn").forEach(b => b.classList.toggle("on", fast.has(Number(b.dataset.band))));
      };
      $("#nrAll").onclick = () => $$("#nrGrid .band-btn").forEach(b => b.classList.add("on"));
      $("#lteAll").onclick = () => $$("#lteGrid .band-btn").forEach(b => b.classList.add("on"));

      $("#btnSaveBands").onclick = () => {
        const nr = $$("#nrGrid .band-btn.on").map(b => Number(b.dataset.band));
        const lte = $$("#lteGrid .band-btn.on").map(b => Number(b.dataset.band));
        if (nr.length === 0 && lte.length === 0) {
          toast("Select at least one 5G NR or LTE band before applying.", "bad");
          return;
        }
        const perl = $("#selPerl").value;
        confirmModal(
          "Apply band mask & network mode?",
          "5G NR bands: " + (nr.length ? nr.join(", ") : "none") + " · LTE bands: " + (lte.length ? lte.join(", ") : "none") + " · Mode: " + perl + ". Changing bands briefly drops cellular service.",
          async () => {
            try {
              const r = await api("/api/bands", { method: "POST", body: JSON.stringify({ nr5g_bands: nr, lte_bands: lte, perl }) });
              if (r && r.ok === false) throw new Error(r.error || "Router rejected band update.");
              toast("Band mask & network mode applied.", "ok");
            } catch (e) { toast(e.message, "bad"); }
          }
        );
      };
      $("#btnLockCell").onclick = () => {
        const rat = ($("#lkRat") && $("#lkRat").value) || "NR5G";
        const arfcn = Number($("#lkArfcn").value);
        const pci = Number($("#lkPci").value);
        const band = Number($("#lkBand").value) || null;
        const scs = $("#lkScs").value;
        confirmModal(
          "Lock modem to " + rat + " tower?",
          "RAT: " + rat + " · PCI: " + pci + " · ARFCN: " + arfcn + (band ? " · Band " + band : "") + ". Locking to an unreachable cell can drop cellular service until unlocked.",
          async () => {
            const main = $("#content");
            try {
              const r = await api("/api/cell-lock", { method: "POST", body: JSON.stringify({ enable: true, rat, arfcn, pci, band, scs }) });
              if (r && r.ok === false) throw new Error(r.error || "Router rejected tower lock.");
              toast(rat + " tower lock applied.", "ok"); if (stillOnView("bands", main)) renderBands();
            } catch (e) { toast(e.message, "bad"); }
          }
        );
      };
      $("#btnUnlockCell").onclick = async () => {
        const main = $("#content");
        try {
          const r = await api("/api/cell-lock", { method: "POST", body: JSON.stringify({ enable: false, rat: "ALL" }) });
          if (r && r.ok === false) throw new Error(r.error || "Router rejected cell unlock.");
          toast("All 5G NR and LTE cell locks cleared.", "ok"); if (stillOnView("bands", main)) renderBands();
        } catch (e) { toast(e.message, "bad"); }
      };
      $$(".lock-row").forEach(btn => {
        btn.onclick = () => {
          const rawRat = String(btn.dataset.rat || "NR5G").toUpperCase();
          if ($("#lkRat")) $("#lkRat").value = rawRat.startsWith("LTE") ? "LTE" : "NR5G";
          $("#lkArfcn").value = btn.dataset.arfcn;
          $("#lkPci").value = btn.dataset.pci;
          $("#lkBand").value = btn.dataset.band;
          $("#lkScs").value = btn.dataset.scs || "1";
          $("#btnLockCell").click();
        };
      });
      $("#btnScan").onclick = async () => {
        const main = $("#content");
        $("#btnScan").disabled = true; $("#btnScan").textContent = "Scanning (10-30s)…";
        try {
          const r = await api("/api/cell-scan", { method: "POST", body: "{}" });
          toast("Found " + (r.neighbors || []).length + " neighbor cells.", "ok");
          if (stillOnView("bands", main)) renderBands();
        } catch (e) {
          toast(e.message, "bad");
          if (stillOnView("bands", main) && $("#btnScan")) { $("#btnScan").disabled = false; $("#btnScan").textContent = "Run Neighbor Scan"; }
        }
      };
    } catch (err) {
      main.innerHTML = '<div class="card"><div class="card-title">Error</div><div class="muted">' + esc(err.message) + '</div></div>';
    }
  }

  // View 4: Network, Passthrough & 2.5G Port
  function renderLatencyHtml(r) {
    return '<div class="grid grid-3" style="margin-top:8px">' +
      '<div class="ant-card"><div class="ant-name">Avg RTT</div><div class="ant-val" style="font-size:18px">' + (r.avg_ms != null ? r.avg_ms + " ms" : "—") + '</div></div>' +
      '<div class="ant-card"><div class="ant-name">Jitter</div><div class="ant-val" style="font-size:18px;color:var(--accent)">' + (r.jitter_ms != null ? r.jitter_ms + " ms" : "—") + '</div></div>' +
      '<div class="ant-card"><div class="ant-name">Loss</div><div class="ant-val" style="font-size:18px;color:' + (r.loss_pct > 0 ? "var(--bad)" : "var(--ok)") + '">' + r.loss_pct + '%</div></div>' +
      '</div><div class="small muted mono" style="margin-top:6px">Min ' + (r.min_ms ?? "—") + ' ms · Max ' + (r.max_ms ?? "—") + ' ms · ' + r.received + '/' + r.sent + ' via ' + r.method.toUpperCase() + '</div>';
  }

  // ---- v1.6: carrier-agnostic APN quick-fill presets (Network tab) ----
  const APN_PRESETS = [
    { label: "T-Mobile 5G / Mobile", name: "T-Mobile 5G / Mobile", apn: "fast.t-mobile.com" },
    { label: "T-Mobile Home Internet", name: "T-Mobile Home Internet", apn: "fbb.home" },
    { label: "AT&T Broadband / 5G Data", name: "AT&T Broadband / 5G Data", apn: "broadband" },
    { label: "AT&T Standard (Phone)", name: "AT&T Standard (Phone)", apn: "nxtgenphone" },
    { label: "Verizon 5G / LTE", name: "Verizon 5G / LTE", apn: "vzwinternet" },
    { label: "Visible", name: "Visible", apn: "vsblinternet" },
    { label: "Mint Mobile / Ultra", name: "Mint Mobile / Ultra", apn: "Wholesale" },
    { label: "US Mobile (Warp / Verizon)", name: "US Mobile (Warp / Verizon)", apn: "vzwinternet" },
    { label: "US Mobile (Light Speed / T-Mo)", name: "US Mobile (Light Speed / T-Mo)", apn: "pwg" },
    { label: "US Mobile (Dark Star / AT&T)", name: "US Mobile (Dark Star / AT&T)", apn: "ereseller" },
    { label: "FirstNet", name: "FirstNet", apn: "firstnet-broadband" },
    { label: "Boost / Dish", name: "Boost / Dish", apn: "internet" },
    { label: "Google Fi", name: "Google Fi", apn: "h2g2" },
  ];
  let apnPresetChoice = "";
  function apnPresetsHtml() {
    return '<div class="apn-presets" id="apnPresets"><label class="field">Carrier Quick-Fill Presets' +
      '<select id="apnPreset" aria-label="Carrier Quick-Fill Presets"><option value="">Choose your carrier…</option>' +
      APN_PRESETS.map((x, i) => '<option value="' + i + '"' + (apnPresetChoice === String(i) ? ' selected' : '') + '>' + esc(x.label) + ' · ' + esc(x.apn) + '</option>').join('') +
      '<option value="custom"' + (apnPresetChoice === "custom" ? ' selected' : '') + '>Custom APN</option></select></label>' +
      '<div class="small muted">Fills the name and APN below. Nothing is saved until you click Add APN. Any other carrier works too: type its APN.</div></div>';
  }
  function bindApnPresets() {
    const sel = $("#apnPreset");
    if (!sel) return;
    sel.onchange = () => {
      apnPresetChoice = sel.value;
      const name = $("#apnName"), val = $("#apnVal");
      if (!name || !val) return;
      if (sel.value === "custom" || sel.value === "") {
        name.value = "";
        val.value = "";
      } else {
        const x = APN_PRESETS[Number(sel.value)];
        if (!x) return;
        name.value = x.name;
        val.value = x.apn;
      }
      val.focus();
    };
  }

  async function renderNetwork() {
    const main = $("#content");
    main.innerHTML = '<div class="muted">Loading network, TTL &amp; 2.5G port config…</div>';
    try {
      const n = await api("/api/network");
      state.network = n;
      const ttl = n.ttl || {};
      const ip = n.ip_passthrough || {};
      const off = n.offload || {};

      const portRows = (n.ports || []).map(p => {
        const rated = p.speed_kind === "rated";
        const speed = p.speed ? (esc(p.speed) + (rated ? ' <span class="badge">rated</span>' : (p.speed_kind === "live" ? ' <span class="badge ok">live</span>' : ""))) : "Unavailable";
        const duplex = p.duplex ? esc(p.duplex) : (rated ? "Unavailable" : "—");
        const status = p.link == null ? '<span class="badge">Unavailable</span>' : '<span class="badge ' + (p.link ? "ok" : "") + '">' + (p.link ? "LINK UP" : "DOWN") + '</span>';
        return '<tr><td class="mono" style="font-weight:650">' + esc(p.name) + '</td><td><span class="badge accent">' + esc(p.role) + '</span></td><td class="mono">' + speed + '</td><td>' + duplex + '</td><td>' + status + '</td></tr>';
      }).join("");

      const apnRows = (n.apns || []).map(a =>
        '<tr><td>' + esc(a.name) + (String(a.id) === String(n.current_apn) ? ' <span class="badge ok">ACTIVE</span>' : '') + '</td>' +
        '<td class="mono">' + esc(a.apn || "(carrier default)") + '</td>' +
        '<td class="row"><button class="btn sm apn-use" data-id="' + esc(a.id) + '">Use</button>' + (!a.default ? '<button class="btn sm danger apn-del" data-id="' + esc(a.id) + '">Del</button>' : '') + '</td></tr>'
      ).join("");

      main.innerHTML =
        '<div class="section-gap">' +
          '<div class="grid grid-2">' +
            '<div class="card">' +
              '<div class="card-head"><div class="card-title"><svg><use href="#i-net"/></svg>IPv4 TTL &amp; IPv6 Hop Limit</div><span class="badge ' + (ttl.enabled ? "ok" : "") + '">' + (ttl.enabled == null ? "UNKNOWN" : (ttl.enabled ? ("ON · TTL " + ttl.ttl + " / HL " + ttl.ttlv6) : "OFF")) + '</span></div>' +
              '<div class="row"><button class="btn sm" data-ttl="off">Off</button><button class="btn sm" data-ttl="64">64</button><button class="btn sm primary" data-ttl="65">65 (Recommended)</button><button class="btn sm" data-ttl="117">117</button></div>' +
              '<div class="grid grid-3">' +
                '<label class="field">Enable<select id="ttlEn"><option value="1"' + (ttl.enabled ? " selected" : "") + '>Enabled</option><option value="0"' + (!ttl.enabled ? " selected" : "") + '>Disabled</option></select></label>' +
                '<label class="field">IPv4 TTL<input type="number" id="ttlV4" value="' + esc(ttl.ttl ?? 65) + '" min="1" max="254"></label>' +
                '<label class="field">IPv6 Hop Limit<input type="number" id="ttlV6" value="' + esc(ttl.ttlv6 ?? 65) + '" min="1" max="254"></label>' +
              '</div><div><button class="btn primary" id="btnSaveTtl">Apply TTL / Hop Limit</button></div>' +
            '</div>' +

            '<div class="card">' +
              '<div class="card-head"><div class="card-title"><svg><use href="#i-bolt"/></svg>IP Passthrough &amp; Cooling Fan</div><span class="badge ' + (ip.enabled ? "ok" : "") + '">' + (ip.enabled == null ? "UNKNOWN" : (ip.enabled ? "PASSTHROUGH ON" : "ROUTER / NAT")) + '</span></div>' +
              '<div class="row" style="justify-content:space-between"><div><div style="font-weight:650">IP Passthrough Mode</div><div class="small muted">Hands carrier WAN IP directly to your downstream router.</div></div>' +
              '<button class="btn ' + (ip.enabled ? "danger" : "primary") + '" id="btnToggleIppass">' + "Manage on the Passthrough page" + '</button></div>' +
              '<div class="callout"><strong>Keep Control in Passthrough:</strong> To keep reaching <span class="mono">' + esc(ip.lan_ip || "192.168.88.1") + '</span> while in IP Passthrough:<br>1) Use the <a href="#passthrough">Passthrough</a> page (Keep Suncomm Reachable section): check the router, then generate the Asuswrt-Merlin script or copy the OpenWrt / pfSense snippets, <em>or</em><br>2) Run a spare cable from the O8 Ultra <strong>1G LAN port</strong> to a secondary port on your switch/router.</div>' +
              '<div class="row" style="justify-content:space-between;padding-top:4px;border-top:1px solid var(--border)"><label class="field" style="flex:1">Hardware Fan Target Temp (°C)<input type="number" id="fanTemp" value="' + esc(n.fan_target_c ?? 75) + '" min="40" max="150"></label><button class="btn" id="btnSaveFan" style="margin-top:18px">Set Fan Temp</button></div>' +
            '</div>' +
          '</div>' +

          '<div class="card">' +
            '<div class="card-head"><div><div class="card-title"><svg><use href="#i-net"/></svg>2.5G Port &amp; Ethernet Link Inspector</div><div class="card-sub">Bypass Suncomm UI quirks to switch the 2.5G port between LAN (downstream router) and Ethernet WAN.</div></div>' +
            '<div class="row"><button class="btn sm ' + (n.wan_mode_disabled ? "primary" : "") + '" id="btnPortLan">2.5G as LAN (5G Primary)</button><button class="btn sm ' + (!n.wan_mode_disabled ? "primary" : "") + '" id="btnPortWan">2.5G as Ethernet WAN</button></div></div>' +
            '<div class="table-wrap"><table><thead><tr><th>Interface</th><th>Role</th><th>Speed</th><th>Duplex</th><th>Link</th></tr></thead><tbody>' + portRows + '</tbody></table></div>' +
            (n.ports_note ? '<div class="card-sub" style="margin-top:8px">' + esc(n.ports_note) + '</div>' : "") +
            '<div class="row small muted"><span>TCP BBR: <strong>' + (off.tcp_bbr ? "ON" : "OFF") + '</strong></span><span>· 464XLAT: <strong>' + (off.xlat_464 ? "ON" : "OFF") + '</strong></span><span>· MTU: <strong class="mono">' + esc(off.mtu ?? 1500) + '</strong></span><span>· Flow Offload: <strong>' + (off.flow_offloading ? "ON" : "Default") + '</strong></span></div>' +
          '</div>' +

          '<div class="grid grid-2">' +
            '<div class="card"><div class="card-head"><div class="card-title">APN / PDP Profiles</div></div>' +
              '<div class="table-wrap"><table><thead><tr><th>Name</th><th>APN</th><th>Action</th></tr></thead><tbody>' + apnRows + '</tbody></table></div>' +
              apnPresetsHtml() +
              '<div class="grid grid-3"><input type="text" id="apnName" placeholder="Profile name"><input type="text" id="apnVal" placeholder="APN (e.g. fast.t-mobile.com)"><button class="btn primary" id="btnAddApn">Add APN</button></div>' +
            '</div>' +
            '<div class="card"><div class="card-head"><div class="card-title">Quick Latency &amp; Jitter Check</div><button class="btn sm primary" id="btnRunLat">Run Probe</button></div>' +
              '<div class="row"><input type="text" id="latTarget" value="1.1.1.1" style="max-width:200px"><span class="small muted">Compare RTT &amp; jitter after band/tower locks.</span></div>' +
              '<div id="latResult">' + (state.latency ? renderLatencyHtml(state.latency) : '<div class="muted small">Click "Run Probe" to measure RTT, jitter, and packet loss.</div>') + '</div>' +
            '</div>' +
          '</div>' +
        '</div>';

      $$("[data-ttl]").forEach(btn => {
        btn.onclick = () => {
          const v = btn.dataset.ttl;
          if (v === "off") $("#ttlEn").value = "0";
          else { $("#ttlEn").value = "1"; $("#ttlV4").value = v; $("#ttlV6").value = v; }
        };
      });
      $("#btnSaveTtl").onclick = async () => {
        const main = $("#content");
        try { await api("/api/network/ttl", { method: "POST", body: JSON.stringify({ enabled: $("#ttlEn").value === "1", ttl: Number($("#ttlV4").value), ttlv6: Number($("#ttlV6").value) }) }); toast("TTL & Hop Limit saved.", "ok"); if (stillOnView("network", main)) renderNetwork(); }
        catch (e) { toast(e.message, "bad"); }
      };
      $("#btnToggleIppass").onclick = async () => { navigate("passthrough"); return; };
      $("#btnPortLan").onclick = () => confirmModal("Switch 2.5G port to LAN?", "Changing the 2.5G Ethernet port role can interrupt wired access if you are connected through that port.", async () => {
        const main = $("#content");
        try { await api("/api/network/port", { method: "POST", body: JSON.stringify({ role: "LAN" }) }); toast("2.5G port set to LAN.", "ok"); if (stillOnView("network", main)) renderNetwork(); }
        catch (e) { toast(e.message, "bad"); }
      });
      $("#btnPortWan").onclick = () => confirmModal("Switch 2.5G port to WAN?", "Changing the 2.5G Ethernet port role can interrupt wired access if you are connected through that port.", async () => {
        const main = $("#content");
        try { await api("/api/network/port", { method: "POST", body: JSON.stringify({ role: "WAN" }) }); toast("2.5G port set to WAN.", "ok"); if (stillOnView("network", main)) renderNetwork(); }
        catch (e) { toast(e.message, "bad"); }
      });
      $("#btnSaveFan").onclick = async () => {
        try { await api("/api/network/fan", { method: "POST", body: JSON.stringify({ temp: Number($("#fanTemp").value) }) }); toast("Fan target temp saved.", "ok"); }
        catch (e) { toast(e.message, "bad"); }
      };
      bindApnPresets();
      $("#btnAddApn").onclick = async () => {
        const main = $("#content");
        try { await api("/api/network/apn", { method: "POST", body: JSON.stringify({ action: "add", name: $("#apnName").value, apn: $("#apnVal").value }) }); toast("APN added.", "ok"); if (stillOnView("network", main)) renderNetwork(); }
        catch (e) { toast(e.message, "bad"); }
      };
      $$(".apn-use").forEach(b => b.onclick = () => confirmModal("Activate this APN profile?", "Switching the active APN will reconnect the cellular data session.", async () => {
        const main = $("#content");
        try { await api("/api/network/apn", { method: "POST", body: JSON.stringify({ action: "select", id: b.dataset.id }) }); toast("APN activated.", "ok"); if (stillOnView("network", main)) renderNetwork(); }
        catch (e) { toast(e.message, "bad"); }
      }));
      $$(".apn-del").forEach(b => b.onclick = () => confirmModal("Delete this APN profile?", "Remove APN profile #" + b.dataset.id + " from the router?", async () => {
        const main = $("#content");
        try { await api("/api/network/apn", { method: "POST", body: JSON.stringify({ action: "delete", id: b.dataset.id }) }); toast("APN deleted.", "ok"); if (stillOnView("network", main)) renderNetwork(); }
        catch (e) { toast(e.message, "bad"); }
      }));
      $("#btnRunLat").onclick = async () => {
        $("#btnRunLat").disabled = true; $("#btnRunLat").textContent = "Probing…";
        try {
          const r = await api("/api/network/latency", { method: "POST", body: JSON.stringify({ target: $("#latTarget").value, count: 6 }) });
          state.latency = r;
          $("#latResult").innerHTML = renderLatencyHtml(r);
        } catch (e) { toast(e.message, "bad"); }
        finally { $("#btnRunLat").disabled = false; $("#btnRunLat").textContent = "Run Probe"; }
      };
    } catch (err) {
      main.innerHTML = '<div class="card"><div class="card-title">Error</div><div class="muted">' + esc(err.message) + '</div></div>';
    }
  }

  // View 5: Diagnostics Export, Connectivity Watchdog, AT Console & SMS
  async function renderConsole() {
    const main = $("#content");
    main.innerHTML = '<div class="muted">Loading Diagnostics, Watchdog &amp; AT Console…</div>';
    try {
      const [hist, smsRes, wd] = await Promise.all([
        api("/api/at/history"),
        api("/api/sms").catch(() => ({ messages: [] })),
        api("/api/watchdog"),
      ]);
      let diag = state.diagCache || null;
      state.atHistory = hist.history || [];
      state.atPresets = hist.presets || state.atPresets;
      state.sms = smsRes.messages || [];
      state.watchdog = wd;
      const isDemo = !!(state.status && state.status.demo);

      const presetBtns = state.atPresets.map(p =>
        '<button class="btn sm at-preset" data-cmd="' + esc(p.cmd) + '" title="' + esc(p.desc) + '">' + esc(p.label) + '</button>'
      ).join("");
      const termHtml = state.atHistory.length ? state.atHistory.map(h =>
        '<div><span class="term-cmd">[' + esc(h.time) + '] &gt; ' + esc(h.cmd) + '</span>\n<div class="term-out">' + esc(h.output) + '</div></div>'
      ).join("") : '<span class="muted">Click any preset above or type an AT command to begin.</span>';
      const smsRows = state.sms.length ? state.sms.map(m =>
        '<tr><td class="mono">' + esc(m.number) + '</td><td class="mono small muted">' + esc(m.time) + '</td><td>' + esc(m.body) + '</td>' +
        '<td><button class="btn sm danger sms-del" data-idx="' + esc(m.index) + '"><svg><use href="#i-trash"/></svg></button></td></tr>'
      ).join("") : '<tr><td colspan="4" class="muted">No SMS messages on SIM.</td></tr>';

      const wdAct = (wd.action === "radio_reset" || wd.action === "radio_bounce") ? "radio_reset" : "log_only";
      const wdTargets = Array.isArray(wd.targets) ? wd.targets.join(", ") : "1.1.1.1, 9.9.9.9";
      const wdEvents = wd.events || [];
      const wdLogRows = wdEvents.length ? wdEvents.slice(0, 20).map(ev =>
        '<tr><td class="mono small muted">' + esc(ev.time_utc || "") + '</td>' +
        '<td><span class="badge ' + esc(ev.level || "") + '">' + esc(ev.kind || "") + '</span></td>' +
        '<td>' + esc(ev.message || "") + '</td></tr>'
      ).join("") : '<tr><td colspan="3" class="muted">No watchdog events logged yet. Watchdog stays OFF unless explicitly enabled.</td></tr>';

      const diagPreviewText = diag ? (state.diagTab === "json" ? JSON.stringify(diag.json, null, 2) : diag.markdown) : "Click \"Load Redacted Preview\" to generate the sanitized diagnostic snapshot on demand.";

      main.innerHTML =
        '<div class="section-gap">' +
          '<div class="grid grid-2">' +
            '<div class="card" id="diagExportCard">' +
              '<div class="card-head">' +
                '<div><div class="card-title"><svg><use href="#i-shield"/></svg>Sanitized Diagnostic Export</div>' +
                '<div class="card-sub">Safe to share in forums or support groups. Inspect the redacted preview below before copying or downloading.</div></div>' +
                '<div class="diag-tabs" role="group">' +
                  '<button type="button" data-dtab="markdown" class="' + (state.diagTab === "markdown" ? "active" : "") + '">Forum Markdown</button>' +
                  '<button type="button" data-dtab="json" class="' + (state.diagTab === "json" ? "active" : "") + '">Sanitized JSON</button>' +
                '</div>' +
              '</div>' +
              '<div class="diag-redacted-strip" id="diagRedactedStrip">Auto-Redacted: ' + esc(((diag && diag.redacted_fields) || ["IMEI / IMEISV", "ICCID", "IMSI", "Cell IDs", "MAC Addresses", "Phone / MSISDN", "Public IPv4 & IPv6", "Passwords & Keys", "Tailscale Keys/IPs/MagicDNS"]).join(" · ")) + '</div>' +
              '<pre class="diag-preview" id="diagPreview">' + esc(diagPreviewText) + '</pre>' +
              '<div class="small muted">Check the preview before you post it.</div>' +
              '<div class="row" style="margin-top:10px">' +
                '<button class="btn primary" id="btnLoadDiag">Load Redacted Preview</button>' +
                '<button class="btn" id="btnCopyDiagMd"><svg><use href="#i-copy"/></svg>Copy Markdown</button>' +
                '<button class="btn" id="btnDlDiagJson"><svg><use href="#i-download"/></svg>Download JSON</button>' +
                '<button class="btn" id="btnDlDiagMd"><svg><use href="#i-download"/></svg>Download Markdown</button>' +
              '</div>' +
            '</div>' +

            '<div class="card" id="watchdogCard">' +
              '<div class="card-head">' +
                '<div><div class="card-title"><svg><use href="#i-bolt"/></svg>Connectivity Watchdog / Auto-Heal</div>' +
                '<div class="card-sub">Preview — Disabled in v1.6.2 (background loop coming in v1.7). Hard anti-bootloop guardrails enforced server-side.</div></div>' +
                '<span class="badge warn">PREVIEW (DISABLED)</span>' +
              '</div>' +
              '<div class="wd-guardrails">' +
                '<span>Cooldown: <strong class="mono">' + Math.round((wd.cooldown_sec || 600) / 60) + ' min</strong>' + (wd.cooldown_remaining_sec > 0 ? ' (' + wd.cooldown_remaining_sec + 's left)' : ' (ready)') + '</span>' +
                '<span>·</span>' +
                '<span>Hourly Cap: <strong class="mono">' + esc(wd.resets_last_hour ?? 0) + '/' + esc(wd.max_resets_per_hour ?? 3) + '</strong></span>' +
                '<span>·</span>' +
                '<span>Failure Streak: <strong class="mono">' + esc(wd.failure_streak ?? 0) + '/' + esc(wd.consecutive_failures ?? 3) + '</strong></span>' +
              '</div>' +
              '<div class="grid grid-2">' +
                '<label class="field">Watchdog State<select id="wdEn" disabled title="Disabled in v1.6.2 — background loop coming in v1.7"><option value="0" selected>Disabled (Preview — v1.7)</option></select></label>' +
                '<label class="field">Recovery Action<select id="wdAct"><option value="log_only"' + (wdAct === "log_only" ? " selected" : "") + '>Log Only (Safe Default)</option><option value="radio_reset"' + (wdAct === "radio_reset" ? " selected" : "") + '>Radio Reset (AT+CFUN=0/1)</option></select></label>' +
                '<label class="field">Ping Targets<input type="text" id="wdTargets" class="mono" value="' + esc(wdTargets) + '"></label>' +
                '<label class="field">Check Interval (sec)<input type="number" id="wdInterval" min="15" max="3600" value="' + esc(wd.check_interval_sec ?? 60) + '"></label>' +
                '<label class="field">Consecutive Failures<input type="number" id="wdFails" min="1" max="20" value="' + esc(wd.consecutive_failures ?? 3) + '"></label>' +
                '<label class="field">Min SINR Alert (dB)<input type="number" id="wdSinr" value="' + esc(wd.min_sinr ?? 2) + '"></label>' +
              '</div>' +
              '<div class="row" style="margin-top:10px">' +
                '<button class="btn primary" id="btnSaveWd">Save Watchdog</button>' +
                (isDemo ? '<button class="btn" id="btnSimFail">Simulate Check Fail</button><button class="btn" id="btnSimPass">Simulate Check Pass</button>' : '') +
                '<button class="btn ghost sm" id="btnClearWdLog">Clear Log</button>' +
              '</div>' +
              '<div class="wd-log-wrap" style="margin-top:10px"><table><thead><tr><th>Time (UTC)</th><th>Event</th><th>Message</th></tr></thead><tbody>' + wdLogRows + '</tbody></table></div>' +
            '</div>' +
          '</div>' +

          '<div class="card">' +
            '<div class="card-head"><div><div class="card-title"><svg><use href="#i-term"/></svg>Raw Quectel AT Command Console</div><div class="card-sub">Sends AT directly over Suncomm /wapi (lte.at_cmd) or OpenWrt SSH.</div></div>' +
            '<div class="row" style="gap:8px;align-items:center"><span class="small muted">Raw snapshot includes unredacted identifiers (IMEI)</span><button class="btn sm" id="btnSnap"><svg><use href="#i-download"/></svg>Raw Snapshot JSON</button></div></div>' +
            '<div class="row">' + presetBtns + '</div>' +
            '<div class="row"><input type="text" id="atInput" class="mono" placeholder="Enter AT command, e.g. AT+QENG=&quot;servingcell&quot;" style="flex:1"><button class="btn primary" id="btnSendAt">Send AT</button></div>' +
            '<div class="terminal" id="atTerm">' + termHtml + '</div>' +
          '</div>' +

          '<div class="card"><div class="card-head"><div class="card-title">SIM SMS Inbox (' + state.sms.length + ')</div><button class="btn sm" id="btnReloadSms">Refresh</button></div>' +
            '<div class="table-wrap"><table><thead><tr><th>From</th><th>Time</th><th>Message</th><th></th></tr></thead><tbody>' + smsRows + '</tbody></table></div>' +
          '</div>' +
        '</div>';

      $$("[data-dtab]", main).forEach(b => {
        b.onclick = () => {
          state.diagTab = b.dataset.dtab;
          $$("[data-dtab]", main).forEach(x => x.classList.toggle("active", x === b));
          $("#diagPreview").textContent = state.diagTab === "json" ? JSON.stringify(diag.json, null, 2) : diag.markdown;
        };
      });
      $("#btnCopyDiagMd").onclick = async () => {
        try {
          await navigator.clipboard.writeText(diag.markdown);
          toast("Sanitized Markdown copied to clipboard.", "ok");
        } catch (e) {
          toast("Could not copy automatically — select from the preview box.", "warn");
        }
      };
      $("#btnDlDiagJson").onclick = async () => { try { await window.SCC_API.download("/api/diagnostics/export.json", "suncomm-diagnostics-sanitized.json"); } catch (e) { toast(e.message, "bad"); } };
      $("#btnDlDiagMd").onclick = async () => { try { await window.SCC_API.download("/api/diagnostics/export.md", "suncomm-diagnostics-sanitized.md"); } catch (e) { toast(e.message, "bad"); } };

      const _AT_WRITE_RE = /^AT\+(?:CFUN|QCFG|EGMR|CGDCONT|QNWPREFCFG|QNWLOCK)\b/i;
      async function _execAt(cmd) {
        $("#btnSendAt").disabled = true;
        try {
          const r = await api("/api/at", { method: "POST", body: JSON.stringify({ cmd }) });
          state.atHistory.push(r);
          const term = $("#atTerm");
          const div = document.createElement("div");
          div.innerHTML = '<span class="term-cmd">[' + esc(r.time) + '] &gt; ' + esc(r.cmd) + '</span>\n<div class="term-out">' + esc(r.output) + '</div>';
          if (term.querySelector(".muted")) term.innerHTML = "";
          term.appendChild(div);
          term.scrollTop = term.scrollHeight;
        } catch (e) { toast(e.message, "bad"); }
        finally { $("#btnSendAt").disabled = false; }
      }

      function sendAt(cmd) {
        const c = (cmd || "").trim();
        if (!c) return;
        if (_AT_WRITE_RE.test(c) && !c.endsWith("?") && !c.endsWith("=?")) {
          confirmModal("Send write AT command?", "This command (" + c + ") can modify modem settings or drop cellular service. Continue?", () => _execAt(c));
          return;
        }
        _execAt(c);
      }
      $("#btnSendAt").onclick = () => sendAt($("#atInput").value);
      $("#atInput").onkeydown = (e) => { if (e.key === "Enter") sendAt($("#atInput").value); };
      $$(".at-preset").forEach(b => b.onclick = () => { $("#atInput").value = b.dataset.cmd; sendAt(b.dataset.cmd); });
      $("#btnSnap").onclick = async () => { try { await window.SCC_API.download("/api/snapshot", "suncomm-snapshot.json"); } catch (e) { toast(e.message, "bad"); } };
      $("#btnReloadSms").onclick = () => renderConsole();
      $$(".sms-del").forEach(b => b.onclick = async () => {
        const main = $("#content");
        try { await api("/api/sms/delete", { method: "POST", body: JSON.stringify({ index: Number(b.dataset.idx) }) }); toast("SMS deleted.", "ok"); if (stillOnView("console", main)) renderConsole(); }
        catch (e) { toast(e.message, "bad"); }
      });
      $("#btnSaveWd").onclick = async () => {
        const main = $("#content");
        try {
          await api("/api/watchdog", {
            method: "POST",
            body: JSON.stringify({
              enabled: $("#wdEn").value === "1",
              action: $("#wdAct").value,
              targets: $("#wdTargets").value,
              check_interval_sec: Number($("#wdInterval").value),
              consecutive_failures: Number($("#wdFails").value),
              min_sinr: Number($("#wdSinr").value),
            }),
          });
          toast("Watchdog settings saved.", "ok");
          if (stillOnView("console", main)) renderConsole();
        } catch (e) { toast(e.message, "bad"); }
      };
      const simFail = $("#btnSimFail");
      if (simFail) simFail.onclick = async () => {
        const main = $("#content");
        try {
          const r = await api("/api/watchdog/simulate", { method: "POST", body: JSON.stringify({ outcome: "fail", count: 1 }) });
          toast(r.event ? r.event.message : "Simulated failure check.", r.triggered ? "warn" : "ok");
          if (stillOnView("console", main)) renderConsole();
        } catch (e) { toast(e.message, "bad"); }
      };
      const simPass = $("#btnSimPass");
      if (simPass) simPass.onclick = async () => {
        const main = $("#content");
        try {
          const r = await api("/api/watchdog/simulate", { method: "POST", body: JSON.stringify({ outcome: "pass", count: 1 }) });
          toast(r.event ? r.event.message : "Simulated pass check.", "ok");
          if (stillOnView("console", main)) renderConsole();
        } catch (e) { toast(e.message, "bad"); }
      };
      $("#btnClearWdLog").onclick = async () => {
        const main = $("#content");
        try { await api("/api/watchdog/clear-log", { method: "POST", body: "{}" }); toast("Watchdog log cleared."); if (stillOnView("console", main)) renderConsole(); }
        catch (e) { toast(e.message, "bad"); }
      };
    } catch (err) {
      main.innerHTML = '<div class="card"><div class="card-title">Error</div><div class="muted">' + esc(err.message) + '</div></div>';
    }
  }

  // View 6: Connection & Transport
  async function renderConnection() {
    const main = $("#content");
    const cfg = await api("/api/config");
    state.config = cfg;
    try { state.updates = await api("/api/updates"); } catch (e) { /* settings card still renders */ }

    main.innerHTML =
      '<div class="section-gap"><div class="card">' +
        '<div class="card-head"><div><div class="card-title"><svg><use href="#i-conn"/></svg>Suncomm O8 Ultra Connection</div><div class="card-sub">Stored locally in <span class="mono">~/.config/suncomm-ui/config.json</span> with <span class="mono">0600</span> permissions.</div></div>' +
        '<span class="badge ' + (cfg.mode === "demo" ? "warn" : "ok") + '">' + esc(cfg.mode.toUpperCase()) + '</span></div>' +
        '<div class="grid grid-2">' +
          '<label class="field">Transport Mode<select id="cMode">' +
            '<option value="auto"' + (cfg.mode === "auto" ? " selected" : "") + '>Auto (Web API /wapi, SSH fallback)</option>' +
            '<option value="wapi"' + (cfg.mode === "wapi" ? " selected" : "") + '>Suncomm Web API (/wapi + HTTP AT)</option>' +
            '<option value="ssh"' + (cfg.mode === "ssh" ? " selected" : "") + '>Direct OpenWrt SSH + Quectel AT</option>' +
            '<option value="demo"' + (cfg.mode === "demo" ? " selected" : "") + '>Interactive Demo Simulator</option>' +
          '</select></label>' +
          '<label class="field">Suncomm Host / IP<input type="text" id="cHost" class="mono" value="' + esc(cfg.host || "192.168.88.1") + '"></label>' +
          '<label class="field">Web UI Password ' + (cfg.has_password ? '<span class="badge ok">Saved</span>' : '') + '<input type="password" id="cPass" placeholder="' + (cfg.has_password ? "Leave blank to keep saved password" : "Enter Suncomm admin password") + '"></label>' +
          '<label class="field">Web Port<input type="number" id="cPort" value="' + esc(cfg.port || 80) + '"></label>' +
          '<label class="field">SSH Username<input type="text" id="cSshUser" class="mono" value="' + esc(cfg.ssh_user || "root") + '"></label>' +
          '<label class="field">SSH Private Key Path (optional)<input type="text" id="cSshKey" class="mono" value="' + esc(cfg.ssh_key || "") + '" placeholder="~/.ssh/id_ed25519"></label>' +
        '</div>' +
        '<div class="row"><button class="btn primary" id="btnSaveConn">Save &amp; Apply</button><button class="btn" id="btnTestConn">Test Connection</button><button class="btn sm" id="btnQuickDemo">Switch to Demo</button></div>' +
        '<div id="testResult" class="small muted"></div>' +
      '</div>' +
      updateSettingsCardHtml() +
      '</div>';

    $("#btnSaveConn").onclick = async () => {
      const main = $("#content");
      try {
        const body = { mode: $("#cMode").value, host: $("#cHost").value.trim() || "192.168.88.1", port: Number($("#cPort").value) || 80, ssh_user: $("#cSshUser").value.trim() || "root", ssh_key: $("#cSshKey").value.trim() };
        if ($("#cPass").value) body.password = $("#cPass").value;
        await api("/api/config", { method: "POST", body: JSON.stringify(body) });
        await refreshStatus();
        // The Suncomm address may have changed: Passthrough snippets and the Tailscale
        // default subnet follow it (unless the Tailscale subnet was edited by hand).
        if (!tsUi.subnetEdited) tsUi.subnet = deriveSuncommAddrs(configuredSuncommHost()).subnet;
        toast("Connection settings saved (0600).", "ok");
        if (stillOnView("connection", main)) renderConnection();
      } catch (e) { toast(e.message, "bad"); }
    };
    $("#btnTestConn").onclick = async () => {
      $("#testResult").textContent = "Testing connection…";
      try {
        const r = await api("/api/config/test", { method: "POST", body: "{}" });
        $("#testResult").innerHTML = '<span class="badge ok">OK</span> ' + esc(r.message);
        toast(r.message, "ok");
      } catch (e) {
        $("#testResult").innerHTML = '<span class="badge bad">FAILED</span> ' + esc(e.message);
        toast(e.message, "bad");
      }
    };
    $("#btnQuickDemo").onclick = async () => {
      const main = $("#content");
      await api("/api/config", { method: "POST", body: JSON.stringify({ mode: "demo" }) });
      await refreshStatus();
      toast("Switched to Interactive Demo mode.", "ok");
      if (stillOnView("connection", main)) renderConnection();
    };
    bindUpdateSettings();
  }


  // View: Connected Devices
  async function renderDevices() {
    const main = $("#content");
    main.innerHTML = '<div class="muted">Loading connected devices…</div>';
    try {
      const d = await api("/api/devices");
      const devs = d.devices || [];
      const NA = '<span class="muted">Unavailable</span>';
      const rows = devs.length ? devs.map(x => {
        const kindBadge = x.conn_kind === "wired" ? "accent" : (x.conn_kind === "wifi" ? "ok" : "");
        const traffic = x.traffic ? ('↓ ' + fmtBytes(x.traffic.rxbytes) + ' · ↑ ' + fmtBytes(x.traffic.txbytes)) : NA;
        return '<tr>' +
          '<td style="font-weight:650">' + (x.name ? esc(x.name) : NA) + '</td>' +
          '<td class="mono">' + (x.ip ? esc(x.ip) : NA) + '</td>' +
          '<td class="mono">' + (x.mac ? esc(x.mac) : NA) + '</td>' +
          '<td>' + (x.conn_label ? '<span class="badge ' + kindBadge + '">' + esc(x.conn_label) + '</span>' : NA) + '</td>' +
          '<td class="mono">' + traffic + '</td>' +
          '<td>' + (x.reserved_ip ? '<span class="badge">Reserved ' + esc(x.reserved_ip) + '</span>' : '<span class="muted">—</span>') + '</td>' +
          '</tr>';
      }).join("") : '<tr><td colspan="6" class="muted">' + (d.ok ? "No connected devices reported." : "Device list unavailable.") + '</td></tr>';
      const res = d.reservations || [];
      const resRows = res.length ? res.map(r =>
        '<tr><td>' + (r.comment ? esc(r.comment) : NA) + '</td><td class="mono">' + (r.ip ? esc(r.ip) : NA) + '</td><td class="mono">' + (r.mac ? esc(r.mac) : NA) + '</td><td>' + (r.enabled ? '<span class="badge ok">Enabled</span>' : '<span class="badge">Disabled</span>') + '</td></tr>'
      ).join("") : '<tr><td colspan="4" class="muted">No static DHCP reservations reported.</td></tr>';
      main.innerHTML =
        '<div class="section-gap">' +
          '<div class="card">' +
            '<div class="card-head"><div><div class="card-title"><svg><use href="#i-devices"/></svg>Connected Devices (' + devs.length + ')</div>' +
            '<div class="card-sub">From ntraffic.get_devices' + (d.example ? ' · <span class="badge warn">Example data (demo mode)</span>' : "") + '. Fields the router does not return are shown as Unavailable.</div></div>' +
            '<button class="btn sm" id="devRefresh"><svg><use href="#i-refresh"/></svg>Refresh</button></div>' +
            (d.ok ? "" : '<div class="badge bad" style="margin-bottom:8px">' + esc(d.error || "Device list unavailable.") + '</div>') +
            '<div class="table-wrap"><table><thead><tr><th>Device Name</th><th>IP Address</th><th>MAC Address</th><th>Connection</th><th>Traffic</th><th>DHCP Reservation</th></tr></thead><tbody>' + rows + '</tbody></table></div>' +
          '</div>' +
          '<div class="card">' +
            '<div class="card-head"><div class="card-title"><svg><use href="#i-lock"/></svg>Static DHCP Reservations (' + res.length + ')</div><span class="card-sub">From dhcps.get_host · reserved addresses, not a lease list</span></div>' +
            '<div class="table-wrap"><table><thead><tr><th>Comment</th><th>IP Address</th><th>MAC Address</th><th>State</th></tr></thead><tbody>' + resRows + '</tbody></table></div>' +
          '</div>' +
        '</div>';
      $("#devRefresh").onclick = () => renderDevices();
    } catch (err) {
      main.innerHTML = '<div class="card"><span class="badge bad">Error loading devices: ' + esc(err.message) + '</span></div>';
    }
  }

  // View: VPN (WireGuard)
  const vpnState = { token: null, preview: null };

  function vpnStatusHtml(st) {
    if (!st || !st.ok) return '<span class="badge bad">' + esc((st && st.error) || "VPN status unavailable") + '</span>';
    const en = st.enabled == null ? '<span class="badge">Unknown</span>' : (st.enabled ? '<span class="badge ok">Enabled</span>' : '<span class="badge">Off</span>');
    const conn = st.connected == null ? "Unknown" : (st.connected ? "Connected" : "Not connected");
    return en +
      '<div class="kv" style="margin-top:10px">' +
        '<div class="k">Protocol</div><div class="v">' + esc(st.proto || "—") + '</div>' +
        '<div class="k">Mode</div><div class="v">' + esc(st.mode || "—") + (st.mode ? ' <span class="muted small">(local/global meaning not documented in saved UI)</span>' : "") + '</div>' +
        '<div class="k">Tunnel status</div><div class="v">' + esc(conn) + '</div>' +
        '<div class="k">Tunnel IP</div><div class="v mono">' + esc(st.ipaddr || "—") + '</div>' +
        '<div class="k">Endpoint</div><div class="v mono">' + esc(st.endpoint_host ? (st.endpoint_host + ":" + (st.endpoint_port || "?")) : "—") + '</div>' +
        '<div class="k">Saved previous settings</div><div class="v">' + (st.has_backup ? ("Yes · " + esc(st.backup_saved_at || "")) : "None") + '</div>' +
      '</div>';
  }

  function vpnPreviewHtml(pv) {
    const list = (arr) => (arr && arr.length ? arr.map(esc).join(", ") : "—");
    const notes = (pv.warnings || []).concat(pv.notes || []);
    return '<div class="kv">' +
      '<div class="k">Addresses</div><div class="v mono">' + list(pv.addresses) + '</div>' +
      '<div class="k">Private key</div><div class="v mono">' + esc(pv.private_key_masked) + ' <span class="muted small">(masked)</span></div>' +
      '<div class="k">Peer public key</div><div class="v mono">' + esc(pv.peer_public_key_masked) + ' <span class="muted small">(masked)</span></div>' +
      '<div class="k">Preshared key</div><div class="v">' + (pv.has_preshared_key ? "Present (hidden)" : "None in file") + '</div>' +
      '<div class="k">Endpoint</div><div class="v mono">' + esc(pv.endpoint_host) + ":" + esc(pv.endpoint_port) + '</div>' +
      '<div class="k">Allowed IPs</div><div class="v mono">' + list(pv.allowed_ips) + '</div>' +
      '<div class="k">Listen port</div><div class="v mono">' + (pv.listen_port != null ? esc(pv.listen_port) : '<span class="muted">Not in file</span>') + '</div>' +
      '<div class="k">Keepalive</div><div class="v mono">' + (pv.persistent_keepalive != null ? esc(pv.persistent_keepalive) + " s" : '<span class="muted">Not in file</span>') + '</div>' +
      '<div class="k">MTU</div><div class="v mono">' + (pv.mtu != null ? esc(pv.mtu) : '<span class="muted">Not in file</span>') + '</div>' +
      '<div class="k">DNS</div><div class="v mono">' + list(pv.dns) + '</div>' +
      '<div class="k">Mode to apply</div><div class="v">' + esc(pv.mode || "—") + '</div>' +
      '</div>' +
      (notes.length ? '<ul class="muted small" style="margin:10px 0 0 18px">' + notes.map(n => '<li>' + esc(n) + '</li>').join("") + '</ul>' : "");
  }

  async function renderVpn() {
    const main = $("#content");
    main.innerHTML = '<div class="muted">Loading VPN status…</div>';
    let st;
    try { st = await api("/api/vpn"); } catch (err) { st = { ok: false, error: err.message }; }
    main.innerHTML =
      '<div class="section-gap">' +
        '<div class="grid grid-2">' +
          '<div class="card"><div class="card-head"><div class="card-title"><svg><use href="#i-vpn"/></svg>VPN Status</div><button class="btn sm" id="vpnRefresh"><svg><use href="#i-refresh"/></svg>Refresh</button></div>' +
            vpnStatusHtml(st) +
            '<div class="row" style="margin-top:12px">' +
              '<button class="btn sm danger" id="vpnOff">Turn VPN Off</button>' +
              '<button class="btn sm" id="vpnRestore"' + (st && st.has_backup ? "" : " disabled") + '>Restore Previous Settings</button>' +
            '</div>' +
          '</div>' +
          '<div class="card"><div class="card-head"><div><div class="card-title"><svg><use href="#i-download"/></svg>Import WireGuard Config</div>' +
            '<div class="card-sub">Pick a WireGuard .conf (e.g. from Proton VPN). It is parsed locally in this app and previewed with keys masked. Nothing is written until you confirm.</div></div></div>' +
            '<div class="row"><input type="file" id="vpnFile" accept=".conf,text/plain">' +
              '<label class="field">Mode<select id="vpnMode"><option value="global">Global</option><option value="local">Local</option></select></label>' +
              '<button class="btn sm primary" id="vpnPreviewBtn">Preview</button></div>' +
            '<div class="muted small" style="margin-top:6px">Mode labels come from the stock VPN page; their exact routing meaning is not documented there.</div>' +
            '<div id="vpnPreviewBox" style="margin-top:12px"></div>' +
          '</div>' +
        '</div>' +
      '</div>';
    $("#vpnRefresh").onclick = () => renderVpn();
    $("#vpnOff").onclick = () => confirmModal("Turn VPN off?", "The current VPN settings are saved first (0600) so they can be restored.", async () => {
      const main = $("#content");
      try { const r = await api("/api/vpn/disable", { method: "POST", body: JSON.stringify({ confirm: true }) }); toast(r.ok ? "VPN turned off." : (r.error || "Failed"), r.ok ? "ok" : "bad"); } catch (e) { toast(e.message, "bad"); }
      if (stillOnView("vpn", main)) renderVpn();
    });
    $("#vpnRestore").onclick = () => confirmModal("Restore previous VPN settings?", "Writes back the VPN settings saved before the first change made by this app.", async () => {
      const main = $("#content");
      try { const r = await api("/api/vpn/restore", { method: "POST", body: JSON.stringify({ confirm: true }) }); toast(r.ok ? "Previous VPN settings restored." : (r.error || "Failed"), r.ok ? "ok" : "bad"); } catch (e) { toast(e.message, "bad"); }
      if (stillOnView("vpn", main)) renderVpn();
    });
    $("#vpnPreviewBtn").onclick = async () => {
      const box = $("#vpnPreviewBox");
      const f = $("#vpnFile").files && $("#vpnFile").files[0];
      if (!f) { box.innerHTML = '<span class="badge warn">Choose a .conf file first.</span>'; return; }
      const text = await f.text();
      vpnState.token = null;
      try {
        const r = await api("/api/vpn/preview", { method: "POST", body: JSON.stringify({ conf: text, mode: $("#vpnMode").value }) });
        vpnState.token = r.token;
        box.innerHTML = vpnPreviewHtml(r.preview) +
          '<div class="row" style="margin-top:12px"><button class="btn sm primary" id="vpnApply">Apply to Router…</button></div>';
        $("#vpnApply").onclick = () => confirmModal("Apply this WireGuard config?", "The current VPN settings are saved first (0600). The router VPN settings will be replaced with this WireGuard configuration.", async () => {
          const main = $("#content");
          try {
            const res = await api("/api/vpn/apply", { method: "POST", body: JSON.stringify({ token: vpnState.token, confirm: true }) });
            toast(res.ok ? "WireGuard settings applied." : (res.error || "Apply failed"), res.ok ? "ok" : "bad");
          } catch (e) { toast(e.message, "bad"); }
          vpnState.token = null;
          if (stillOnView("vpn", main)) renderVpn();
        }, true);
      } catch (err) {
        box.innerHTML = '<span class="badge bad">' + esc(err.message) + '</span>';
      }
    };
  }



  function showOffDone(r) {
    const box = $("#keepPreflight");
    const main = $("#content");
    if (!box) { if (stillOnView("passthrough", main)) renderKeep(); return; }
    box.innerHTML = '<div class="callout" style="margin-top:10px"><strong>Passthrough is off</strong><div class="small">' + esc(r.off_warning || '') + '</div>' +
      '<div class="small">The SIM was on automatic before passthrough. Restore that saved setting?</div>' +
      '<div class="row"><button class="btn primary" id="keepRestoreSaved">Restore automatic SIM</button><button class="btn" id="keepKeepFixed">Keep fixed slot</button></div></div>';
    $("#keepRestoreSaved").onclick = async () => {
      const pageMain = $("#content");
      try { const x = await api("/api/sim/restore", { method: "POST", body: JSON.stringify({ confirm: true }) }); toast(x.message, "ok"); }
      catch (e) { toast(e.message, "bad"); }
      if (stillOnView("passthrough", pageMain)) renderKeep();
    };
    $("#keepKeepFixed").onclick = () => renderKeep();
  }

  // v1.6: the SIM slot lock lives on Bands & Tower Lock (cellular/modem settings).
  function simCardHtml(sim, demo) {
    sim = sim || {};
    return '<div class="card" id="simCard"><div class="card-head"><div class="card-title"><svg><use href="#i-sim"/></svg>SIM slot</div>' +
        (sim.mode === 'fixed' ? '<span class="badge ok">' + esc(sim.label.toUpperCase()) + '</span>' : sim.mode === 'auto' ? '<span class="badge ' + (sim.passthrough_on ? 'bad' : 'warn') + '">AUTOMATIC</span>' : '<span class="badge">UNKNOWN</span>') + '</div>' +
        '<div class="kv"><span>SIM slot setting</span><span id="simLabel">' + esc(sim.label ? sim.label.charAt(0).toUpperCase() + sim.label.slice(1) : 'Unknown') + '</span></div>' +
        '<div class="kv"><span>Slot in use</span><span>' + (sim.active_slot ? (sim.active_slot === '3' ? 'eSIM' : 'Slot ' + esc(sim.active_slot)) : kv(null)) + '</span></div>' +
        '<p class="small muted">' + esc(sim.lock_sentence) + '</p>' +
        '<div class="row"><label class="small">Change to <select id="simTarget"><option value="0">Automatic</option><option value="1">Fixed slot 1</option><option value="2">Fixed slot 2</option><option value="3">Fixed eSIM (slot 3)</option></select></label><button class="btn" id="simChange">Change…</button>' +
        (sim.saved_automatic && sim.mode === 'fixed' && sim.passthrough_on === false ? '<button class="btn" id="simRestore">Restore automatic (saved ' + esc(sim.saved_at || '') + ')…</button>' : '') + '</div>' +
        '<div id="simOut"></div>' +
      (demo ? '<div class="row" style="margin-top:8px"><label class="small muted">Demo SIM <select id="keepSimDemo"><option value="fixed2">Fixed slot 2</option><option value="auto">Automatic</option><option value="auto_unknown">Automatic, slot unknown</option><option value="lock_fail">Lock fails</option><option value="readback_fail">Readback fails</option></select></label></div>' : '') +
      '</div>';
  }

  function simTipHtml(sim) {
    sim = sim || {};
    const warn = !!sim.warn_auto_in_passthrough;
    return '<div class="callout sim-tip" id="simTip"' + (warn ? ' role="alert"' : '') + ' style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;padding:8px 12px">' +
      '<span>' + (warn
        ? '<svg style="width:16px;height:16px;vertical-align:-3px"><use href="#i-bolt"/></svg> <strong>Warning:</strong> Passthrough is on and the SIM slot is automatic, so the modem can hunt empty SIM slots and drop the internet. Lock your active SIM slot under <strong>Bands &amp; Tower Lock</strong>.'
        : '<strong>Tip:</strong> If your modem hunts empty SIM slots in Passthrough mode, lock your active SIM slot under <strong>Bands &amp; Tower Lock</strong>.') + '</span>' +
      '<button type="button" class="btn sm" id="simTipGo"><svg><use href="#i-sim"/></svg>Open SIM Slot Lock</button></div>';
  }

  function refreshSimHost() {
    if (state.view === 'bands') return renderBands();
    if (state.view === 'passthrough') return renderKeep();
  }

  function bindSim() {
    if ($("#keepSimDemo")) {
      $("#keepSimDemo").onchange = async () => {
        const main = $("#content");
        const view = state.view;
        try { await api("/api/sim/demo-setup", { method: "POST", body: JSON.stringify({ sim: $("#keepSimDemo").value }) }); if (stillOnView(view, main)) refreshSimHost(); }
        catch (e) { toast(e.message, "bad"); }
      };
    }
    if ($("#simChange")) $("#simChange").onclick = async () => {
      try {
        const p = await api("/api/sim/preview", { method: "POST", body: JSON.stringify({ target: $("#simTarget").value }) });
        confirmModal(p.question, (p.warnings || []).join(' ') || 'The change takes effect right away, without a reboot.', async () => {
          const main = $("#content");
          const view = state.view;
          try { const r = await api("/api/sim/apply", { method: "POST", body: JSON.stringify({ token: p.token, confirm: true }) }); toast(r.message, "ok"); }
          catch (e) { toast(e.message, "bad"); }
          if (stillOnView(view, main)) refreshSimHost();
        }, (p.warnings || []).length > 0);
      } catch (e) { toast(e.message, "bad"); }
    };
    if ($("#simRestore")) $("#simRestore").onclick = () => {
      confirmModal("Restore the saved automatic SIM setting?", "Uses the values saved before passthrough was turned on.", async () => {
        const main = $("#content");
        const view = state.view;
        try { const r = await api("/api/sim/restore", { method: "POST", body: JSON.stringify({ confirm: true }) }); toast(r.message, "ok"); }
        catch (e) { toast(e.message, "bad"); }
        if (stillOnView(view, main)) refreshSimHost();
      }, false);
    };
  }

  // ---- Keep Suncomm Reachable (v1.2.0) ----
  function kv(v) { return v === null || v === undefined ? '<span class="unavail">Unavailable</span>' : esc(v); }

  async function renderKeep() {
    const box = $("#content");
    box.innerHTML = '<div class="muted">Loading…</div>';
    let s;
    try { s = await api("/api/keep"); } catch (e) { box.innerHTML = '<div class="callout">' + esc(e.message) + '</div>'; return; }
    const on = s.passthrough_on;
    const sim = s.sim || {};
    const stateBadge = on === true ? '<span class="badge warn">PASSTHROUGH ON</span>' : on === false ? '<span class="badge ok">ROUTER / NAT</span>' : '<span class="badge">UNKNOWN</span>';
    const probe = s.last_probe;
    const recovery = '<ol class="small">' + s.recovery_steps.map(x => '<li>' + esc(x) + '</li>').join('') + '</ol>';
    box.innerHTML =
      '<div class="section-gap">' +
      (s.mode === 'demo' ? '<div class="row"><span class="badge warn">Example data (demo mode)</span><label class="small muted">Demo scenario <select id="keepScenario" data-current="' + (on === true ? 'case_a' : 'cant_tell') + '"><option value="cant_tell">Passthrough off (can\'t tell)</option><option value="case_a">Case A</option><option value="case_b">Case B</option><option value="unrecognised">Unrecognised layout</option><option value="ssh_refused">SSH refused</option></select></label></div>' : '') +
      '<div class="grid grid-2">' +
        '<div class="card"><div class="card-head"><div class="card-title"><svg><use href="#i-link"/></svg>IP Passthrough</div>' + stateBadge + '</div>' +
          '<div class="kv"><span>Passthrough (lte.get_ipmode)</span><span class="mono">' + (s.ipmode === null ? kv(null) : esc(s.ipmode)) + '</span></div>' +
          '<div class="kv"><span>Suncomm admin address ' + esc(s.mgmt_ip) + '</span><span>' + (s.mgmt_reachable === true ? '<span class="badge ok">Answers</span>' : s.mgmt_reachable === false ? '<span class="badge bad">No answer</span>' : kv(null)) + '</span></div>' +
          '<div class="kv"><span>Settings backup</span><span>' + (s.backup.saved ? 'Saved · ' + esc(s.backup.saved_at) : 'None') + '</span></div>' +
          '<p class="small muted">' + esc(s.explanation) + '</p>' +
          '<div class="row">' + (on ? '<button class="btn primary" id="keepOff">Turn Passthrough Off…</button>' : '<button class="btn danger" id="keepOn">Turn Passthrough On…</button>') + '<button class="btn" id="keepRefresh">Refresh</button></div>' +
          '<div id="keepPreflight"></div>' +
        '</div>' +
        '<div class="card"><div class="card-head"><div class="card-title"><svg><use href="#i-lock"/></svg>If the admin page cannot be reached</div></div>' + recovery + '</div>' +
      '</div>' +
      simTipHtml(sim) +
      '<div class="grid grid-2">' +
      '<div class="card"><div class="card-head"><div><div class="card-title"><svg><use href="#i-aim"/></svg>Check my router (read-only)</div><div class="card-sub">Reads lte.get_ipmode, checks whether ' + esc(s.mgmt_ip) + ' answers and, if SSH login works, reads the board, OS release, network/firewall/DHCP config and addresses. Nothing is changed. Passwords, keys, IMEI, ICCID, MACs and public IPs are removed from the report.</div></div>' +
        '<div class="row"><button class="btn primary" id="keepProbe">Check my router</button><a class="btn" id="keepReportDl" href="#" download>Download report</a></div></div>' +
        '<div id="keepProbeOut">' + (probe ? renderProbeHtml(probe) : '<div class="muted small">No check run yet.</div>') + '</div>' +
      '</div>' +
      '<div class="card" id="keepCaseB"><div class="card-head"><div><div class="card-title"><svg><use href="#i-net"/></svg>Suncomm side: second management address (only needed if ' + esc(suncommAddrs(s).mgmt_ip) + ' goes away)</div><div class="card-sub">Only needed if ' + esc(suncommAddrs(s).mgmt_ip) + ' stops answering in passthrough. On this router it kept answering (Case A), so this is not needed now. The address is added only for now with ip addr; it is saved to uci only after ' + esc(suncommAddrs(s).mgmt_ip) + ' answers, so a reboot drops it by itself if it is not confirmed.</div></div></div>' +
        '<div id="keepCaseBOut">' + renderCaseBHtml(probe) + '</div>' +
      '</div>' +
      '<div class="card"><div class="card-head"><div><div class="card-title"><svg><use href="#i-download"/></svg>ASUS side: Merlin script</div><div class="card-sub">Adds a secondary address on the ASUS WAN interface and source-NATs only ASUS LAN traffic going to the Suncomm management subnet. No default route changes, nothing opened to the internet.</div></div></div>' +
        '<div class="grid grid-3">' +
          '<label class="field">ASUS secondary address<input type="text" id="keepAsusIp" value="' + esc(s.defaults.asus_ip) + '"></label>' +
          '<label class="field">Prefix<input type="text" id="keepPrefix" value="' + esc(s.defaults.prefix) + '"></label>' +
          '<label class="field">ASUS LAN address (for overlap check)<input type="text" id="keepLanIp" placeholder="e.g. 192.168.50.1"></label>' +
          '<label class="field">ASUS LAN prefix<input type="text" id="keepLanPrefix" value="24"></label>' +
        '</div>' +
        '<div class="row"><button class="btn primary" id="keepMerlin">Generate script</button><a class="btn" id="keepMerlinDl" style="display:none" download="keep-suncomm-reachable.sh">Download script</a></div>' +
        '<div id="keepMerlinOut"></div>' +
      '</div>' +
      '</div>' +
      reachSectionHtml(s);

    if ($("#keepScenario")) {
      $("#keepScenario").onchange = async () => {
        const main = $("#content");
        try { await api("/api/keep/demo-scenario", { method: "POST", body: JSON.stringify({ scenario: $("#keepScenario").value }) }); const sc = $("#keepScenario").value; if (stillOnView("passthrough", main)) renderKeep().then(() => { const sel = $("#keepScenario"); if (sel) sel.value = sc; }); }
        catch (e) { toast(e.message, "bad"); }
      };
    }
    if ($("#keepScenario")) { const ks = $("#keepScenario"); if ([...ks.options].some(o => o.value === ks.dataset.current)) ks.value = ks.dataset.current; }
    bindSim();
    if ($("#simTipGo")) $("#simTipGo").onclick = () => navigate("bands");
    $("#keepRefresh").onclick = () => renderKeep();
    const startPreflight = async (enable) => {
      try {
        const p = await api("/api/keep/preflight", { method: "POST", body: JSON.stringify({ enable }) });
        $("#keepPreflight").innerHTML =
          '<div class="callout" style="margin-top:10px"><strong>' + (enable ? 'Before turning passthrough on' : 'Before turning passthrough off') + '</strong>' +
          '<div class="small">Settings backup saved (' + esc(p.backup_saved_at) + ', owner-only file).</div>' +
          '<ul class="small">' + p.warnings.map(w => '<li>' + esc(w) + '</li>').join('') + '</ul>' +
          (p.recovery_steps.length ? '<div class="small"><strong>Recovery:</strong></div><ol class="small">' + p.recovery_steps.map(x => '<li>' + esc(x) + '</li>').join('') + '</ol>' : '') +
          '<label class="small"><input type="checkbox" id="keepAck"> I understand and want to ' + (enable ? 'turn passthrough on' : 'turn passthrough off') + '.</label>' +
          '<div class="row"><button class="btn ' + (enable ? 'danger' : 'primary') + '" id="keepConfirm" disabled>Confirm</button><button class="btn" id="keepCancel">Cancel</button></div></div>';
        $("#keepAck").onchange = () => { $("#keepConfirm").disabled = !$("#keepAck").checked; };
        $("#keepCancel").onclick = () => { $("#keepPreflight").innerHTML = ""; };
        $("#keepConfirm").onclick = async () => {
          const main = $("#content");
          try {
            const r = await api("/api/keep/passthrough", { method: "POST", body: JSON.stringify({ token: p.token, confirm: $("#keepAck").checked }) });
            toast(r.message + (r.sim_message ? ' ' + r.sim_message : ''), "ok");
            if (!stillOnView("passthrough", main)) return;
            if (!enable && r.restore_available) { showOffDone(r); return; }
            renderKeep();
          } catch (e) {
            toast(e.message, "bad");
            if (e.data && e.data.needs_slot_choice) {
              if (!stillOnView("passthrough", main)) return;
              const box = $("#keepPreflight");
              box.innerHTML += '<div class="callout" id="keepSlotAsk" style="margin-top:8px"><strong>Choose the SIM slot to lock</strong><div class="small">' + esc(e.message) + '</div>' +
                '<div class="row"><select id="keepSlotChoice"><option value="">Choose…</option><option value="1">Slot 1</option><option value="2">Slot 2</option><option value="3">eSIM (slot 3)</option></select><button class="btn danger" id="keepSlotRetry">Lock this slot and turn passthrough on</button></div></div>';
              $("#keepSlotRetry").onclick = async () => {
                const pageMain = $("#content");
                const v = $("#keepSlotChoice").value;
                if (!v) { toast('Choose a slot first.', 'bad'); return; }
                try {
                  const np = await api("/api/keep/preflight", { method: "POST", body: JSON.stringify({ enable: true, sim_slot: v }) });
                  const r = await api("/api/keep/passthrough", { method: "POST", body: JSON.stringify({ token: np.token, confirm: true }) });
                  toast(r.message + (r.sim_message ? ' ' + r.sim_message : ''), "ok"); if (stillOnView("passthrough", pageMain)) renderKeep();
                } catch (e2) { toast(e2.message, "bad"); }
              };
            }
          }
        };
      } catch (e) { toast(e.message, "bad"); }
    };
    if ($("#keepOn")) $("#keepOn").onclick = () => startPreflight(true);
    if ($("#keepOff")) $("#keepOff").onclick = () => startPreflight(false);

    $("#keepProbe").onclick = async () => {
      $("#keepProbe").disabled = true; $("#keepProbe").textContent = "Checking…";
      try {
        const r = await api("/api/keep/probe", { method: "POST", body: "{}" });
        $("#keepProbeOut").innerHTML = renderProbeHtml(r.report);
        $("#keepCaseBOut").innerHTML = renderCaseBHtml(r.report);
        bindCaseB();
      } catch (e) { toast(e.message, "bad"); }
      $("#keepProbe").disabled = false; $("#keepProbe").textContent = "Check my router";
    };
    bindCaseB();
    bindSnippetCopy();
    const rep = $("#keepReportDl");
    if (rep) rep.onclick = async (ev) => { ev.preventDefault(); try { await window.SCC_API.download("/api/keep/report", "suncomm-probe-report.json"); } catch (e) { toast(e.message, "bad"); } };

    $("#keepMerlin").onclick = async () => {
      const q = new URLSearchParams({ asus_ip: $("#keepAsusIp").value, prefix: $("#keepPrefix").value, asus_lan_ip: $("#keepLanIp").value, asus_lan_prefix: $("#keepLanPrefix").value });
      try {
        const r = await api("/api/keep/merlin?" + q.toString());
        const dl = $("#keepMerlinDl");
        dl.style.display = "";
        dl.href = "#";
        dl.onclick = async (ev) => { ev.preventDefault(); try { await window.SCC_API.download("/api/keep/merlin?download=1&" + q.toString(), "keep-suncomm-reachable.sh"); } catch (e) { toast(e.message, "bad"); } };
        const warn = r.settings.overlap_checked ? '' : '<div class="callout small">ASUS LAN address not entered: overlap not checked here. The script checks the real ASUS LAN itself and refuses if it overlaps.</div>';
        $("#keepMerlinOut").innerHTML = warn +
          '<ol class="small">' + r.instructions.map(x => '<li>' + esc(x) + '</li>').join('') + '</ol>' +
          '<pre class="code-block" id="keepMerlinScript">' + esc(r.script) + '</pre>';
      } catch (e) {
        $("#keepMerlinDl").style.display = "none";
        $("#keepMerlinOut").innerHTML = '<div class="callout"><span class="badge bad">Refused</span> ' + esc(e.message) + '</div>';
      }
    };
  }

  // ---- v1.6: addresses derived from the configured Suncomm host ----
  // Mirrors keepreach.derive_mgmt_addrs() on the server. Falls back to the factory
  // default when the host is unset or not an IPv4 address.
  function deriveSuncommAddrs(host) {
    let s = String(host == null ? "" : host).trim();
    if (s.startsWith("[")) s = "";
    else if ((s.match(/:/g) || []).length === 1) s = s.split(":")[0].trim();
    let octets = null;
    if (/^\d{1,3}(\.\d{1,3}){3}$/.test(s)) {
      const parts = s.split(".").map(Number);
      if (parts.every(n => n >= 0 && n <= 255)) octets = parts;
    }
    if (!octets) octets = [192, 168, 88, 1];
    const [a, b, c, d] = octets;
    const base = a + "." + b + "." + c;
    return {
      mgmt_ip: base + "." + d,
      subnet: base + ".0/24",
      secondary_ip: base + "." + (d === 2 ? "254" : "2"),
      fallback_client_ip: base + "." + (d === 10 ? "20" : "10"),
    };
  }
  function configuredSuncommHost() {
    return (state.status && state.status.host) || "";
  }
  function suncommAddrs(s) {
    const d = deriveSuncommAddrs((s && s.mgmt_ip) || configuredSuncommHost());
    if (s && s.mgmt_ip) {
      if (s.subnet) d.subnet = s.subnet;
      if (s.secondary_ip || s.asus_secondary) d.secondary_ip = s.secondary_ip || s.asus_secondary;
      if (s.fallback_client_ip) d.fallback_client_ip = s.fallback_client_ip;
    }
    return d;
  }

  // ---- v1.6: Keep Suncomm Reachable, folded into the Passthrough tab ----
  function snippetBlock(id, title, note, code) {
    return '<div class="card snippet-card"><div class="card-head"><div class="card-title">' + esc(title) + '</div>' +
      '<button class="btn sm" type="button" data-copy="' + id + '"><svg><use href="#i-copy"/></svg>Copy</button></div>' +
      '<p class="small muted">' + note + '</p><pre class="code-block" id="' + id + '">' + esc(code) + '</pre></div>';
  }

  function buildKeepSnippets(addrs) {
    const mgmt = addrs.mgmt_ip;
    const sec = addrs.secondary_ip;
    const subnet = addrs.subnet;
    const client = addrs.fallback_client_ip;
    const merlin =
      "# Asuswrt-Merlin: run over SSH on your downstream router (kept across reboots via /jffs/scripts)\n" +
      "# 1) Give the WAN port that faces the Suncomm a second address in " + subnet + "\n" +
      "WAN=$(nvram get wan0_ifname); [ -n \"$WAN\" ] || WAN=$(nvram get wan_ifname)\n" +
      "ip addr add " + sec + "/24 dev \"$WAN\"\n\n" +
      "# 2) Source-NAT only LAN traffic headed to the Suncomm, so replies come back to " + sec + "\n" +
      "iptables -t nat -I POSTROUTING -o \"$WAN\" -d " + subnet + " -j SNAT --to-source " + sec + "\n\n" +
      "# Make it permanent: put the same lines in /jffs/scripts/wan-event and /jffs/scripts/nat-start,\n" +
      "# or use the generated script above (install | apply | remove | status).\n" +
      "# Check: ping " + mgmt + ", then open the admin page at " + mgmt + " from a device on your LAN.";
    const openwrt =
      "# OpenWrt on your downstream router (SSH)\n" +
      "# Add " + sec + "/24 as an alias on the WAN device that faces the Suncomm\n" +
      "uci set network.suncomm_alias=interface\n" +
      "uci set network.suncomm_alias.proto='static'\n" +
      "uci set network.suncomm_alias.device=\"$(uci -q get network.wan.device || uci -q get network.wan.ifname)\"\n" +
      "uci set network.suncomm_alias.ipaddr='" + sec + "'\n" +
      "uci set network.suncomm_alias.netmask='255.255.255.0'\n\n" +
      "# Allow LAN -> alias and masquerade LAN traffic going out through the alias\n" +
      "uci add firewall zone\n" +
      "uci set firewall.@zone[-1].name='suncomm'\n" +
      "uci set firewall.@zone[-1].network='suncomm_alias'\n" +
      "uci set firewall.@zone[-1].input='REJECT'\n" +
      "uci set firewall.@zone[-1].output='ACCEPT'\n" +
      "uci set firewall.@zone[-1].forward='REJECT'\n" +
      "uci set firewall.@zone[-1].masq='1'\n" +
      "uci add firewall forwarding\n" +
      "uci set firewall.@forwarding[-1].src='lan'\n" +
      "uci set firewall.@forwarding[-1].dest='suncomm'\n" +
      "uci commit network; uci commit firewall\n" +
      "/etc/init.d/network reload; /etc/init.d/firewall reload";
    const pfsense =
      "# pfSense / OPNsense on your downstream router (web UI)\n" +
      "# 1) Interfaces > Assignments: make sure the WAN interface facing the Suncomm is assigned.\n" +
      "# 2) Firewall > Virtual IPs > Add:\n" +
      "#      Type: IP Alias    Interface: WAN    Address: " + sec + " / 24\n" +
      "# 3) Firewall > NAT > Outbound:\n" +
      "#      Switch to Hybrid Outbound NAT, then Add:\n" +
      "#      Interface: WAN    Source: LAN net    Destination: " + subnet + "\n" +
      "#      Translation / Address: " + sec + " (the IP Alias)\n" +
      "# 4) Apply changes. Check: Diagnostics > Ping " + mgmt + ", then open the admin page at " + mgmt;
    const direct =
      "# Fallback: direct access without the downstream router\n" +
      "# - Plug a computer into one of the Suncomm 1G LAN ports (not the 2.5G port used for passthrough).\n" +
      "# - Give that computer a static address such as " + client + " / 255.255.255.0, no gateway needed.\n" +
      "# - Open the admin page at " + mgmt + " or SSH to root@" + mgmt + "\n" +
      "# - USB tethering / USB network from the Suncomm, if enabled, also lands on the management network.";
    return { merlin, openwrt, pfsense, direct };
  }

  function reachSectionHtml(s) {
    const addrs = suncommAddrs(s);
    const mgmt = addrs.mgmt_ip;
    const sec = addrs.secondary_ip;
    const subnet = addrs.subnet;
    const snips = buildKeepSnippets(addrs);
    return '<div class="card reach-head" id="keepReachable"><div class="card-head"><div><div class="card-title"><svg><use href="#i-link"/></svg>Keep Suncomm Reachable</div>' +
      '<div class="card-sub">How to keep reaching the Suncomm admin page at <span class="mono">' + esc(mgmt) + '</span> from your home LAN while IP Passthrough is on. ' +
      'Your downstream router holds the internet address in passthrough, so it needs a second address, <span class="mono">' + esc(sec) + '/24</span>, on the port that faces the Suncomm, plus source NAT for traffic going to <span class="mono">' + esc(subnet) + '</span>. Pick the snippet for your downstream router.</div></div></div>' +
      '<div class="grid grid-2 snippet-grid">' +
      snippetBlock("snipMerlin", "Asuswrt-Merlin: secondary WAN IP + NAT", "Secondary WAN IP <span class=\"mono\">" + esc(sec) + "/24</span> and SNAT for the Suncomm management subnet. The generated script above does the same and survives reboots.", snips.merlin) +
      snippetBlock("snipOpenwrt", "OpenWrt: WAN alias", "Adds a static alias interface on the WAN device and a masqueraded firewall zone reachable from LAN.", snips.openwrt) +
      snippetBlock("snipPfsense", "pfSense / OPNsense: Virtual IP + Outbound NAT", "An IP Alias virtual IP on WAN plus a hybrid outbound NAT rule that translates LAN traffic to the Suncomm subnet.", snips.pfsense) +
      snippetBlock("snipDirect", "Fallback: direct LAN / USB access", "Always works, even if the downstream router cannot be changed.", snips.direct) +
      '</div>';
  }

  function bindSnippetCopy() {
    $$("[data-copy]").forEach(b => b.onclick = async () => {
      const el = document.getElementById(b.dataset.copy);
      if (!el) return;
      try { await navigator.clipboard.writeText(el.textContent); toast("Snippet copied.", "ok"); }
      catch (e) {
        const r = document.createRange(); r.selectNodeContents(el);
        const sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(r);
        toast("Press Ctrl+C to copy the selected snippet.", "ok");
      }
    });
  }

  function renderProbeHtml(rep) {
    const a = rep.analysis || {};
    const cls = a.case === 'A' ? 'ok' : a.case === 'B' ? 'warn' : '';
    const lay = a.layout;
    return '<div class="row"><span class="badge ' + cls + '">' + esc(a.case_label || '') + '</span>' + (rep.example ? '<span class="badge warn">Example data (demo mode)</span>' : '') + '<span class="small muted">Checked ' + esc(rep.generated_at) + '</span></div>' +
      '<ul class="small">' + (a.evidence || []).map(x => '<li>' + esc(x) + '</li>').join('') + '</ul>' +
      (lay ? '<div class="kv"><span>Layout</span><span>' + (lay.recognised ? 'OpenWrt/uci recognised' : 'Not recognised') + '</span></div>' +
        '<div class="kv"><span>LAN device</span><span class="mono">' + kv(lay.lan_device) + '</span></div>' +
        '<div class="kv"><span>LAN firewall zone</span><span class="mono">' + kv(lay.lan_zone) + '</span></div>' : '') +
      ((a.addresses || []).length ? '<div class="table-wrap"><table><thead><tr><th>Interface</th><th>IPv4 address</th></tr></thead><tbody>' + a.addresses.map(x => '<tr><td class="mono">' + esc(x.iface) + '</td><td class="mono">' + esc(x.addr + '/' + x.prefix) + '</td></tr>').join('') + '</tbody></table></div>' : '') +
      '<details><summary class="small">Redacted raw readings</summary><pre class="code-block">' + esc(JSON.stringify({ get_ipmode: rep.get_ipmode, ssh: rep.ssh_sections }, null, 2)) + '</pre></details>';
  }

  function renderCaseBHtml(rep) {
    if (!rep) return '<div class="muted small">Run "Check my router" first.</div>';
    const plan = rep.case_b_plan || {};
    const a = rep.analysis || {};
    if (a.case !== 'B') {
      return '<div class="small muted">Not needed unless the check reports Case B. Current result: ' + esc(a.case_label || '') + '</div>' +
        (plan.available === false ? '<div class="small muted">' + esc(plan.reason || '') + '</div>' : '');
    }
    if (!plan.available) {
      return '<div class="callout"><span class="badge bad">Disabled</span> ' + esc(plan.reason || 'Layout not recognised.') + '</div>';
    }
    return '<div class="callout small"><strong>Hidden in v1.6.2:</strong> Automated Suncomm-side (Case B) address changes are disabled in this release while the downstream-router (Case A) guides above remain active. If you previously applied Case B, you can still run surgical Undo below.</div><div class="row"><button class="btn" id="keepCbUndo">Undo Previous Case B</button></div><div id="keepCbPlan"></div>';
  }

  function bindCaseB() {
    if ($("#keepCbUndo")) $("#keepCbUndo").onclick = () => confirmModal("Undo the Suncomm-side change?", "Surgically removes only the suncomm_keep interface and its firewall zone entry without overwriting other router settings.", async () => {
      try { const r = await api("/api/keep/caseb/undo", { method: "POST", body: JSON.stringify({ confirm: true }) }); toast(r.message, "ok"); }
      catch (e) { toast(e.message, "bad"); }
    });
    if (!$("#keepCbPreview")) return;
    $("#keepCbPreview").onclick = async () => {
      try {
        const p = await api("/api/keep/caseb/preview", { method: "POST", body: "{}" });
        if (!p.available) { $("#keepCbPlan").innerHTML = '<div class="callout"><span class="badge bad">Disabled</span> ' + esc(p.reason) + '</div>'; return; }
        $("#keepCbPlan").innerHTML = '<div class="callout" style="margin-top:10px"><strong>Exact changes</strong>' +
          (p.plan.already_applied ? '<div class="small">Already applied; nothing to change.</div>' : '<pre class="code-block">' + esc(p.plan.changes.concat(p.plan.commit).join('\n')) + '</pre>') +
          '<div class="small">Backup on the router: ' + esc(p.plan.backup.join(', ')) + '</div><div class="small">' + esc(p.note) + '</div>' +
          (p.plan.already_applied ? '' : '<div class="row"><button class="btn danger" id="keepCbApply">Apply with rollback timer…</button></div>') + '</div>';
        if ($("#keepCbApply")) $("#keepCbApply").onclick = () => confirmModal("Apply the Suncomm-side change?", "The address is added for now only, with ip addr. Nothing is saved to uci until " + suncommAddrs(p).mgmt_ip + " answers; if it does not, the address is removed, and a reboot removes it anyway. The rollback timer is " + p.rollback_seconds + " s.", async () => {
          try { const r = await api("/api/keep/caseb/apply", { method: "POST", body: JSON.stringify({ token: p.token, confirm: true }) }); toast(r.message, r.confirmed ? "ok" : "bad"); }
          catch (e) { toast(e.message, "bad"); }
        });
      } catch (e) { toast(e.message, "bad"); }
    };
  }

  // ---- Plain verdict at the top of each page (v1.3) ----
  function verdictHtml(kind, title, text) {
    const word = { ok: "Good", warn: "Check this", bad: "Problem", info: "Info" }[kind] || "Info";
    return '<div class="verdict ' + kind + '" role="status"><span class="v-dot" aria-hidden="true"></span><div>' +
      '<div class="v-state">' + word + '</div><div class="v-title">' + esc(title) + '</div>' +
      (text ? '<div class="v-text">' + esc(text) + '</div>' : '') + '</div></div>';
  }
  function putVerdict(view, html) {
    if (state.view !== view) return;
    const main = $("#content");
    const old = main.querySelector(":scope > .verdict");
    if (old) old.remove();
    if (!main.querySelector(".section-gap")) return;
    main.insertAdjacentHTML("afterbegin", html);
  }
  async function showVerdict(view) {
    try {
      if (view === "overview") {
        const d = state.overview;
        if (!d) return;
        const s = d.serving || {};
        const q = rsrpQuality(s.rsrp);
        const sq = sinrQuality(s.sinr);
        if (s.rsrp == null) putVerdict(view, verdictHtml("info", "No signal reading yet", "The router did not report a signal strength. Try Refresh."));
        else if (q.label === "Weak" || sq.label === "Noisy") putVerdict(view, verdictHtml("warn", "Your signal is weak", "Signal strength is " + q.label.toLowerCase() + " and signal quality is " + sq.label.toLowerCase() + ". Try Live Aiming to find a better spot for the router."));
        else putVerdict(view, verdictHtml("ok", "Your connection looks good", "Signal strength is " + q.label.toLowerCase() + " and signal quality is " + sq.label.toLowerCase() + ". Details are below."));
      } else if (view === "aiming") {
        putVerdict(view, verdictHtml("info", "Find the best spot for your router", "Press Start, then slowly turn or move the router. Higher bars and a higher peak mean a better spot. Nothing on this page changes the router."));
      } else if (view === "bands") {
        const c = await api("/api/cell-lock");
        const locked = !!((c.nr5g && c.nr5g.enabled) || (c.lte && c.lte.enabled));
        if (locked) putVerdict(view, verdictHtml("warn", "The router is locked to one tower", "A tower lock can help in some spots, but the router will not move to another tower if this one gets worse. You can turn the lock off below."));
        else putVerdict(view, verdictHtml("ok", "The router picks its tower automatically", "Most people should leave this page as it is. Changing bands or locking a tower can drop the connection for a short time."));
      } else if (view === "network") {
        const n = state.network || await api("/api/network");
        const on = n.ip_passthrough && n.ip_passthrough.enabled;
        if (on == null) putVerdict(view, verdictHtml("info", "Could not tell if passthrough is on", "This connection mode cannot read the passthrough state. Use Web API mode to check it."));
        else if (on) putVerdict(view, verdictHtml("info", "IP passthrough is on", "Your own router gets the internet address directly. To turn passthrough on or off safely, use the Passthrough page."));
        else putVerdict(view, verdictHtml("info", "IP passthrough is off", "The Suncomm is sharing its connection like a normal router. To turn passthrough on safely, use the Passthrough page."));
      } else if (view === "devices") {
        putVerdict(view, verdictHtml("info", "Devices the router can see", "This list is read-only. Nothing here changes the router."));
      } else if (view === "vpn") {
        const v = await api("/api/vpn");
        if (v.enabled && v.connected) putVerdict(view, verdictHtml("ok", "The VPN is on and connected", "You can turn it off or go back to the previous settings below."));
        else if (v.enabled) putVerdict(view, verdictHtml("warn", "The VPN is on but not connected", "Check the VPN file and the server address below."));
        else putVerdict(view, verdictHtml("info", "The VPN is off", "To set up a VPN, choose a WireGuard file below. You will see exactly what changes before anything is saved."));
      } else if (view === "passthrough") {
        const k = await api("/api/keep");
        const sim = k.sim || {};
        if (k.passthrough_on === true && sim.warn_auto_in_passthrough) putVerdict(view, verdictHtml("warn", "Passthrough is on, but the SIM slot is automatic", "Automatic SIM selection can drop the connection. Lock the SIM slot under Bands & Tower Lock."));
        else if (k.passthrough_on === true) putVerdict(view, verdictHtml("ok", "Passthrough is on", "On this router, the Suncomm stayed reachable at its own address while passthrough was on."));
        else if (k.passthrough_on === false) putVerdict(view, verdictHtml("info", "Passthrough is off", "Before turning it on, the app locks the SIM slot and saves the old settings. You confirm every change first."));
        else putVerdict(view, verdictHtml("info", "Could not tell if passthrough is on", "Use Check my router below for more details."));
      } else if (view === "tailscale") {
        const t = await api("/api/tailscale/status");
        if (t.logged_in) putVerdict(view, verdictHtml("ok", "Tailscale is connected", "This router is on your tailnet" + (t.tailscale_ip ? " as " + t.tailscale_ip : "") + "."));
        else if (!t.preflight || !t.preflight.install_allowed) putVerdict(view, verdictHtml("warn", "Tailscale is not ready to install", "One or more preflight safety checks did not pass. See the checks below."));
        else putVerdict(view, verdictHtml("info", "Tailscale is not connected", "Install Tailscale, then join your tailnet with the login URL or an auth key. The safety checks run first."));
      } else if (view === "console") {
        putVerdict(view, verdictHtml("info", "Advanced tools", "AT commands talk straight to the modem. Read-only commands are safe. Only send a command that changes settings if you know what it does."));
      } else if (view === "connection") {
        const c = state.config || await api("/api/config");
        if (c.mode === "demo") putVerdict(view, verdictHtml("info", "You are in demo mode", "Everything here is example data. Nothing reaches a real router. Pick a connection type below to use your own Suncomm."));
        else putVerdict(view, verdictHtml("ok", "Set up to talk to your Suncomm", "Use Test connection to check it. Your password is saved only on this computer."));
      }
    } catch (e) { /* the page itself already shows any error */ }
  }

  // ---- v1.6: Tailscale ----
  const tsUi = { method: "login_url", advertise: false, subnet: "", subnetEdited: false, acceptDns: false, acceptRoutes: false, boot: null, output: "" };
  function tsDefaultSubnet(st) {
    if (st && st.default_subnet) return st.default_subnet;
    if (st && st.preflight && st.preflight.default_subnet) return st.preflight.default_subnet;
    return deriveSuncommAddrs(configuredSuncommHost()).subnet;
  }

  function tsBadge(state) {
    if (state === "pass") return '<span class="badge ok">PASS</span>';
    if (state === "block") return '<span class="badge bad">BLOCKED</span>';
    return '<span class="badge warn">UNKNOWN</span>';
  }

  function tsBannerHtml(pre) {
    if (!pre || !pre.passthrough_banner) return "";
    return '<div class="callout ts-banner" id="tsPassthroughBanner" role="note"><strong>IP Passthrough is ON</strong><div class="small">' + esc(pre.passthrough_banner_text) + '</div></div>';
  }

  async function renderTailscale() {
    const box = $("#content");
    box.innerHTML = '<div class="muted">Loading…</div>';
    let st;
    try { st = await api("/api/tailscale/status"); } catch (e) { box.innerHTML = '<div class="callout">' + esc(e.message) + '</div>'; return; }
    if (state.view !== "tailscale") return;
    const pre = st.preflight || {};
    const demo = st.mode === "demo";
    if (tsUi.boot === null) tsUi.boot = !!st.start_on_boot;
    const tsSubnetDefault = tsDefaultSubnet(st);
    if (!tsUi.subnetEdited || !tsUi.subnet) tsUi.subnet = tsSubnetDefault;
    const yn = (v, yes, no) => v ? '<span class="badge ok">' + yes + '</span>' : '<span class="badge">' + no + '</span>';
    const checks = (pre.checks || []).map(c =>
      '<div class="ts-check" data-check="' + esc(c.id) + '"><div class="ts-check-head"><strong>' + esc(c.label) + '</strong>' + tsBadge(c.state) + '</div><div class="small muted">' + esc(c.detail) + '</div></div>').join('');
    const loginBox = st.login_url && !st.logged_in ?
      '<div class="callout ts-login" id="tsLoginBox"><strong>Approve this router in your tailnet</strong>' +
      '<div class="row" style="margin-top:6px"><code class="mono ts-url" id="tsLoginUrl">' + esc(st.login_url) + '</code>' +
      '<button class="btn sm" id="tsCopyUrl" type="button"><svg><use href="#i-copy"/></svg>Copy</button>' +
      '<a class="btn sm primary" id="tsOpenUrl" target="_blank" rel="noopener noreferrer" href="' + esc(st.login_url) + '">Open</a>' +
      (demo ? '<button class="btn sm" id="tsDemoApprove" type="button">Simulate approval (demo)</button>' : '') +
      '</div></div>' : '';
    box.innerHTML =
      '<div class="section-gap ts-page">' +
      (demo ? '<div class="row"><span class="badge warn">Example data (demo mode)</span>' +
        '<label class="small muted">Demo flash free <select id="tsDemoFlash"><option value="86">86 MB</option><option value="30">30 MB</option><option value="18">18 MB (too small)</option></select></label>' +
        '<label class="small muted">Demo arch <select id="tsDemoArch"><option value="aarch64">aarch64</option><option value="armv7l">armv7l</option><option value="x86_64">x86_64</option><option value="mips">mips (unknown)</option></select></label>' +
        '<label class="small muted">Demo passthrough <select id="tsDemoPt"><option value="case_a">ON</option><option value="cant_tell">OFF</option></select></label>' +
        '<button class="btn sm" id="tsDemoReset" type="button">Reset demo</button></div>' : '') +
      tsBannerHtml(pre) +
      (st.ssh_ok ? '' : '<div class="callout" role="alert"><span class="badge bad">SSH</span> ' + esc(st.ssh_detail || 'SSH is unavailable.') + '</div>') +
      '<div class="grid grid-2">' +
        '<div class="card" id="tsPreflightCard"><div class="card-head"><div class="card-title"><svg><use href="#i-shield"/></svg>Preflight Safety Checks</div>' +
          (pre.install_allowed ? '<span class="badge ok">READY</span>' : '<span class="badge bad">INSTALL BLOCKED</span>') + '</div>' +
          '<p class="small muted">These checks always run before Tailscale is installed or the router joins a tailnet.</p>' +
          '<div class="ts-checks">' + checks + '</div>' +
          '<div class="row" style="margin-top:10px"><button class="btn" id="tsPreflightRun" type="button">Run checks again</button></div>' +
        '</div>' +
        '<div class="card" id="tsStatusCard"><div class="card-head"><div class="card-title"><svg><use href="#i-tailscale"/></svg>Tailscale Status</div>' +
          (st.logged_in ? '<span class="badge ok">CONNECTED</span>' : st.installed ? '<span class="badge warn">' + esc(String(st.backend_state || '').toUpperCase()) + '</span>' : '<span class="badge">NOT INSTALLED</span>') + '</div>' +
          '<div class="kv"><span>Installed</span><span>' + yn(st.installed, 'Yes' + (st.version ? ' · ' + esc(st.version) : ''), 'No') + '</span></div>' +
          '<div class="kv"><span>Service running</span><span>' + yn(st.service_running, 'Running', 'Stopped') + '</span></div>' +
          '<div class="kv"><span>Logged in</span><span>' + yn(st.logged_in, 'Yes', 'No') + '</span></div>' +
          '<div class="kv"><span>Backend state</span><span class="mono">' + esc(st.backend_state || '—') + '</span></div>' +
          '<div class="kv"><span>Tailscale IP</span><span class="mono">' + (st.tailscale_ip ? esc(st.tailscale_ip) : '<span class="muted">—</span>') + '</span></div>' +
          '<div class="kv"><span>MagicDNS name</span><span class="mono">' + (st.magicdns ? esc(st.magicdns) : '<span class="muted">—</span>') + '</span></div>' +
          '<div class="kv"><span>Subnet routes</span><span class="mono">' + ((st.subnet_routes || []).length ? esc(st.subnet_routes.join(', ')) : '<span class="muted">None</span>') + '</span></div>' +
          '<div class="kv"><span>Start on boot</span><span>' + yn(st.start_on_boot, 'Enabled', 'Disabled') + '</span></div>' +
          '<div class="row" style="margin-top:10px">' +
            '<button class="btn primary" id="tsInstall" type="button"' + (pre.install_allowed ? '' : ' disabled') + '>' + (st.installed ? 'Update Tailscale' : 'Install Tailscale') + '</button>' +
            '<button class="btn" id="tsDryRun" type="button">Dry run</button>' +
            '<button class="btn" id="tsRefresh" type="button">Refresh</button>' +
          '</div>' +
          (pre.install_allowed ? '' : '<p class="small muted">Install is disabled until every preflight check passes.</p>') +
          '<div id="tsInstallOut">' + (tsUi.output ? '<pre class="code-block">' + esc(tsUi.output) + '</pre>' : '') + '</div>' +
        '</div>' +
      '</div>' +
      '<div class="grid grid-2">' +
        '<div class="card" id="tsJoinCard"><div class="card-head"><div class="card-title"><svg><use href="#i-link"/></svg>Join Tailnet</div></div>' +
          '<div class="ts-methods" role="radiogroup" aria-label="Join method">' +
            '<label class="ts-method"><input type="radio" name="tsMethod" value="login_url"' + (tsUi.method === 'login_url' ? ' checked' : '') + '> <span><strong>Interactive login URL</strong> <span class="badge accent">Recommended</span><br><span class="small muted">Runs <span class="mono">tailscale up</span> and shows a login link to approve in your browser.</span></span></label>' +
            '<label class="ts-method"><input type="radio" name="tsMethod" value="auth_key"' + (tsUi.method === 'auth_key' ? ' checked' : '') + '> <span><strong>Auth key</strong><br><span class="small muted">Optional. Used once, never saved, never logged.</span></span></label>' +
          '</div>' +
          '<label class="field" id="tsKeyField"' + (tsUi.method === 'auth_key' ? '' : ' hidden') + '>Auth key<input type="password" id="tsAuthKey" autocomplete="off" spellcheck="false" placeholder="tskey-auth-…"></label>' +
          '<div class="row"><button class="btn primary" id="tsJoin" type="button"' + (st.installed && pre.join_allowed ? '' : ' disabled') + '>' + (st.logged_in ? 'Apply Options' : 'Join Tailnet') + '</button></div>' +
          (st.installed ? '' : '<p class="small muted">Install Tailscale first.</p>') +
          loginBox +
        '</div>' +
        '<div class="card" id="tsOptionsCard"><div class="card-head"><div class="card-title"><svg><use href="#i-conn"/></svg>Safe Router Options</div></div>' +
          '<label class="ts-opt"><input type="checkbox" id="tsAcceptDns"' + (tsUi.acceptDns ? ' checked' : '') + '> <span><strong>Accept DNS</strong> <span class="badge">OFF by default</span><br><span class="small muted">Leave off so Tailscale does not override the router\'s DNS.</span></span></label>' +
          '<label class="ts-opt"><input type="checkbox" id="tsAcceptRoutes"' + (tsUi.acceptRoutes ? ' checked' : '') + '> <span><strong>Accept Routes</strong> <span class="badge">OFF by default</span><br><span class="small muted">Leave off so routes advertised by other devices do not change the router\'s routing.</span></span></label>' +
          '<label class="ts-opt"><input type="checkbox" id="tsAdvEnable"' + (tsUi.advertise ? ' checked' : '') + '> <span><strong>Advertise Subnet</strong></span></label>' +
          '<label class="field">Subnet<input type="text" id="tsAdvSubnet" value="' + esc(tsUi.subnet) + '" placeholder="' + esc(tsSubnetDefault) + '"></label>' +
          (st.passthrough_on === true ? '<div class="callout small" id="tsAdvWarn"><strong>Passthrough is ON:</strong> the Suncomm does not route the home LAN, so advertising a subnet from the Suncomm will not make your home LAN reachable. Run a subnet router on your downstream router or a LAN device instead.</div>' : '') +
          '<label class="ts-opt"><input type="checkbox" id="tsBoot"' + (tsUi.boot ? ' checked' : '') + '> <span><strong>Start on Boot</strong><br><span class="small muted">Enables or disables the Tailscale init script.</span></span></label>' +
          '<div class="row" style="margin-top:10px">' +
            '<button class="btn danger" id="tsDown" type="button"' + (st.installed ? '' : ' disabled') + '>Disconnect</button>' +
            '<button class="btn danger" id="tsLogout" type="button"' + (st.installed ? '' : ' disabled') + '>Logout</button>' +
          '</div>' +
        '</div>' +
      '</div>' +
      '</div>';

    const pageMain = box;
    const rerender = () => { if (stillOnView("tailscale", pageMain)) renderTailscale(); };
    $("#tsRefresh").onclick = rerender;
    $("#tsPreflightRun").onclick = async () => { try { await api("/api/tailscale/preflight"); } catch (e) { toast(e.message, "bad"); } rerender(); };
    const remember = () => {
      tsUi.acceptDns = $("#tsAcceptDns").checked;
      tsUi.acceptRoutes = $("#tsAcceptRoutes").checked;
      tsUi.advertise = $("#tsAdvEnable").checked;
      tsUi.subnet = $("#tsAdvSubnet").value.trim() || tsSubnetDefault;
      tsUi.boot = $("#tsBoot").checked;
      const m = document.querySelector('input[name="tsMethod"]:checked');
      if (m) tsUi.method = m.value;
    };
    $$('input[name="tsMethod"]').forEach(r => r.onchange = () => { remember(); $("#tsKeyField").hidden = tsUi.method !== "auth_key"; });
    $("#tsAdvSubnet").oninput = () => {
      const v = $("#tsAdvSubnet").value.trim();
      tsUi.subnetEdited = !!v && v !== tsSubnetDefault;
      tsUi.subnet = v || tsSubnetDefault;
    };
    $("#tsInstall").onclick = async () => {
      $("#tsInstall").disabled = true;
      try {
        const r = await api("/api/tailscale/install", { method: "POST", body: JSON.stringify({ dry_run: false }) });
        tsUi.output = "$ opkg update && opkg install tailscale\n" + (r.output || "") ;
        toast(r.message, "ok");
      } catch (e) { tsUi.output = (e.data && e.data.output) || ""; toast(e.message, "bad"); }
      rerender();
    };
    $("#tsDryRun").onclick = async () => {
      try {
        const r = await api("/api/tailscale/install", { method: "POST", body: JSON.stringify({ dry_run: true }) });
        tsUi.output = "Dry run (nothing installed):\n$ " + r.commands.join("\n$ ") + "\n" + (r.install_allowed ? "Preflight: all checks pass." : "Preflight: install would be blocked.");
      } catch (e) { toast(e.message, "bad"); }
      rerender();
    };
    $("#tsJoin").onclick = async () => {
      remember();
      const body = { method: tsUi.method, accept_dns: tsUi.acceptDns, accept_routes: tsUi.acceptRoutes,
        advertise_enabled: tsUi.advertise, advertise_subnet: tsUi.advertise ? tsUi.subnet : "", start_on_boot: tsUi.boot };
      const keyEl = $("#tsAuthKey");
      if (tsUi.method === "auth_key") body.auth_key = keyEl ? keyEl.value : "";
      if (keyEl) keyEl.value = "";
      $("#tsJoin").disabled = true;
      try {
        const r = await api("/api/tailscale/up", { method: "POST", body: JSON.stringify(body) });
        toast(r.message, "ok");
        if (r.warning) toast(r.warning, "warn");
      } catch (e) { toast(e.message, "bad"); }
      body.auth_key = "";
      rerender();
    };
    if ($("#tsCopyUrl")) $("#tsCopyUrl").onclick = async () => {
      try { await navigator.clipboard.writeText($("#tsLoginUrl").textContent); toast("Login URL copied.", "ok"); } catch (e) { toast("Copy failed. Select the URL and copy it.", "bad"); }
    };
    if ($("#tsDemoApprove")) $("#tsDemoApprove").onclick = async () => {
      try { await api("/api/tailscale/demo-setup", { method: "POST", body: JSON.stringify({ complete_login: true }) }); } catch (e) { toast(e.message, "bad"); }
      rerender();
    };
    $("#tsDown").onclick = () => confirmModal("Disconnect Tailscale?", "Runs tailscale down. The router stays logged in and can reconnect later.", async () => {
      try { const r = await api("/api/tailscale/down", { method: "POST", body: JSON.stringify({ confirm: true }) }); toast(r.message, "ok"); } catch (e) { toast(e.message, "bad"); }
      rerender();
    });
    $("#tsLogout").onclick = () => confirmModal("Log out of Tailscale?", "Runs tailscale logout. You will need a new login or auth key to join again.", async () => {
      try { const r = await api("/api/tailscale/logout", { method: "POST", body: JSON.stringify({ confirm: true }) }); toast(r.message, "ok"); } catch (e) { toast(e.message, "bad"); }
      rerender();
    });
    if (demo) {
      const setup = async (b) => { try { await api("/api/tailscale/demo-setup", { method: "POST", body: JSON.stringify(b) }); } catch (e) { toast(e.message, "bad"); } rerender(); };
      $("#tsDemoFlash").onchange = () => setup({ overlay_free_mb: Number($("#tsDemoFlash").value) });
      $("#tsDemoArch").onchange = () => setup({ arch: $("#tsDemoArch").value });
      $("#tsDemoPt").onchange = async () => { try { await api("/api/keep/demo-scenario", { method: "POST", body: JSON.stringify({ scenario: $("#tsDemoPt").value }) }); } catch (e) { toast(e.message, "bad"); } rerender(); };
      $("#tsDemoReset").onclick = () => setup({ reset: true });
      try {
        const k = await api("/api/keep");
        $("#tsDemoPt").value = k.passthrough_on === true ? "case_a" : "cant_tell";
        const fm = pre.overlay_free_mb;
        if (fm !== null && fm !== undefined) $("#tsDemoFlash").value = fm < 25 ? "18" : fm < 60 ? "30" : "86";
        if (pre.arch) $("#tsDemoArch").value = ["aarch64", "armv7l", "x86_64"].includes(pre.arch) ? pre.arch : "mips";
      } catch (e) { /* demo selectors are optional */ }
    }
  }

  // v1.6: the old "keep" view lives inside the unified Passthrough tab.
  const VIEW_ALIASES = { keep: "passthrough", "keep-reachable": "passthrough" };
  function canonView(v) { return VIEW_ALIASES[v] || v; }

  async function navigate(view) {
    view = canonView(view);
    if (!VIEWS[view]) view = "overview";
    if (state.view === "aiming" && view !== "aiming") stopAim();
    state.view = view;
    location.hash = "#" + view;
    $("#viewTitle").textContent = VIEWS[view];
    $$("#nav a").forEach(a => a.classList.toggle("active", a.dataset.view === view));

    // Fresh container per navigation: a slow render from the previous tab keeps writing
    // to its own detached node, never to the page now on screen.
    const oldMain = $("#content");
    const main = oldMain.cloneNode(false);
    oldMain.replaceWith(main);

    if (view === "overview") await renderOverview();
    else if (view === "aiming") await renderAiming();
    else if (view === "bands") await renderBands();
    else if (view === "network") await renderNetwork();
    else if (view === "console") await renderConsole();
    else if (view === "connection") await renderConnection();
    else if (view === "devices") await renderDevices();
    else if (view === "vpn") await renderVpn();
    else if (view === "passthrough") await renderKeep();
    else if (view === "tailscale") await renderTailscale();
    if ($("#content") !== main) return;  // user already moved to another tab
    await showVerdict(view);
    if ($("#content") !== main) return;
    // v1.4: let the layout module add its layout-specific panels.
    document.dispatchEvent(new CustomEvent("scc:rendered", { detail: { view: view } }));
    if (state.view === view && state.status && state.status.demo) {
      const pill = $("#demoPill");
      if (pill) pill.hidden = false;
    }
  }

  window.addEventListener("hashchange", () => {
    const v = canonView(location.hash.replace(/^#/, ""));
    if (VIEWS[v] && v !== state.view) navigate(v);
  });

  document.addEventListener("keydown", (e) => {
    if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement && document.activeElement.tagName)) return;
    // Number keys follow the sidebar order on screen.
    const order = $$("#nav a").map(a => a.dataset.view);
    const keys = {};
    order.forEach((v, i) => { keys[String((i + 1) % 10)] = v; });
    if (keys[e.key]) navigate(keys[e.key]);
    else if (e.key === "r" || e.key === "R") navigate(state.view);
  });

  $("#refreshBtn").onclick = () => navigate(state.view);
  $("#demoPill").onclick = () => navigate("connection");
  $$("#nav a").forEach(a => a.onclick = (e) => { e.preventDefault(); navigate(a.dataset.view); });

  // v1.4: small bridge for layouts.js (layout switcher and layout panels).
  window.SCC_UI = {
    state: state,
    api: api,
    navigate: navigate,
    toast: toast,
    confirmModal: confirmModal,
    esc: esc,
    fmtUptime: fmtUptime,
    fmtBytes: fmtBytes,
    rsrpQuality: rsrpQuality,
    sinrQuality: sinrQuality,
    refreshStatus: refreshStatus,
    mountSignalHistory: mountSignalHistory,
  };

  function updateSettingsCardHtml() {
    const st = state.updates || {};
    const current = (state.status && state.status.version) || st.current || "";
    const badge = st.notify ? '<span class="update-dot" title="A newer version is available" aria-label="A newer version is available"></span>' : "";
    return '<div class="card update-settings" id="updateSettings">' +
      '<div class="card-head"><div><div class="card-title"><svg><use href="#i-update"/></svg>About and updates' + badge + '</div>' +
      '<div class="card-sub">Suncomm Control Center ' + esc(current) + '.</div></div></div>' +
      '<label class="ts-opt"><input type="checkbox" id="updateAuto"' + (st.check_enabled !== false ? " checked" : "") + '> Check for updates automatically</label>' +
      '<p class="muted small update-note">This only asks GitHub for the latest version number.</p>' +
      '<label class="ts-opt"><input type="checkbox" id="updatePrerelease"' + (st.include_prereleases ? " checked" : "") + '> Include test versions</label>' +
      '<div class="update-check-row"><button class="btn" type="button" id="updateCheckNow">Check now</button>' +
      '<span class="small" id="updateCheckResult" role="status"></span></div>' +
      '<div class="row"><button class="btn ghost" type="button" id="whatsNewThisVersion">What\'s new in this version</button></div>' +
      '</div>';
  }

  function bindUpdateSettings() {
    const auto = $("#updateAuto");
    const pre = $("#updatePrerelease");
    const save = async () => {
      try {
        state.updates = await api("/api/updates/settings", { method: "POST", body: JSON.stringify({
          check_enabled: !!(auto && auto.checked),
          include_prereleases: !!(pre && pre.checked),
        }) });
        paintUpdateChrome();
      } catch (e) { toast(e.message, "bad"); }
    };
    if (auto) auto.onchange = save;
    if (pre) pre.onchange = save;
    const now = $("#updateCheckNow");
    if (now) now.onclick = async () => {
      const out = $("#updateCheckResult");
      if (out) out.textContent = "Checking…";
      try {
        state.updates = await api("/api/updates/check", { method: "POST", body: "{}" });
        if (out) out.textContent = state.updates.message || "";
        paintUpdateChrome();
      } catch (e) {
        if (out) out.textContent = "Couldn't check, try again later";
      }
    };
    const local = $("#whatsNewThisVersion");
    if (local) local.onclick = () => openWhatsNew({ bundled: true });
  }

  function setNavUpdateDot(on) {
    $$("#nav a[data-view='connection']").forEach(a => {
      let dot = a.querySelector(".update-dot");
      if (on && !dot) {
        dot = document.createElement("span");
        dot.className = "update-dot";
        dot.title = "A newer version is available";
        dot.setAttribute("aria-label", "A newer version is available");
        a.appendChild(dot);
      } else if (!on && dot) {
        dot.remove();
      }
    });
  }

  function paintUpdateChrome() {
    const st = state.updates || {};
    const banner = $("#updateBanner");
    setNavUpdateDot(!!st.notify);
    if (!banner) return;
    if (!st.notify) {
      banner.hidden = true;
      banner.innerHTML = "";
      return;
    }
    banner.hidden = false;
    banner.innerHTML =
      '<div class="ub-main"><svg aria-hidden="true"><use href="#i-update"/></svg><div>' +
      '<div class="ub-title">Version ' + esc(st.latest) + ' is out. You have ' + esc(st.current) + '.</div>' +
      (st.notes_plain ? '<div class="ub-notes">' + esc(st.notes_plain) + '</div>' : "") +
      '</div></div>' +
      '<div class="ub-actions">' +
      '<button class="btn primary" type="button" id="updateDownload">Download</button>' +
      '<button class="btn" type="button" id="updateWhatsNew">What\'s new</button>' +
      '<button class="btn" type="button" id="updateRemind">Remind me later</button>' +
      '<button class="btn ghost" type="button" id="updateSkip">Skip this version</button>' +
      '</div>';
    $("#updateDownload").onclick = () => openReleasePage(st.html_url);
    $("#updateWhatsNew").onclick = () => openWhatsNew({ bundled: false });
    $("#updateRemind").onclick = async () => {
      try { state.updates = await api("/api/updates/remind", { method: "POST", body: "{}" }); paintUpdateChrome(); }
      catch (e) { toast(e.message, "bad"); }
    };
    $("#updateSkip").onclick = async () => {
      try { state.updates = await api("/api/updates/skip", { method: "POST", body: JSON.stringify({ version: st.latest }) }); paintUpdateChrome(); }
      catch (e) { toast(e.message, "bad"); }
    };
  }

  async function openReleasePage(url) {
    try {
      const checked = await api("/api/updates/open", { method: "POST", body: JSON.stringify({ url: url, open: true }) });
      if (!window.SCC_API.isDesktop()) {
        window.open(checked.url || url, "_blank", "noopener,noreferrer");
      }
    } catch (e) { toast(e.message || "That download link is not allowed.", "bad"); }
  }

  function closeWhatsNew() {
    const root = $("#whatsNewRoot");
    if (root) root.innerHTML = "";
  }

  async function openWhatsNew(opts) {
    const root = $("#whatsNewRoot");
    if (!root) return;
    root.innerHTML = '<div class="modal-bg" id="whatsNewBg"><div class="modal whats-new-panel" id="whatsNewPanel" role="dialog" aria-modal="true" aria-labelledby="whatsNewTitle">' +
      '<h3 id="whatsNewTitle">What\'s new</h3><div class="muted">Loading…</div></div></div>';
    const closeBtn = () => closeWhatsNew();
    $("#whatsNewBg").onclick = (e) => { if (e.target.id === "whatsNewBg") closeBtn(); };
    try {
      let html = "";
      if (opts && opts.bundled) {
        const data = await api("/api/changelog");
        html = '<div class="whats-new-version" data-version="' + esc(data.version) + '"><h4>Version ' + esc(data.version) + '</h4>' +
          '<div class="whats-new-body">' + (data.html || "") + "</div></div>";
      } else {
        const data = await api("/api/updates/notes");
        html = (data.versions || []).map(v =>
          '<div class="whats-new-version" data-version="' + esc(v.version) + '"><h4>Version ' + esc(v.version) + '</h4>' +
          '<div class="whats-new-body">' + (v.html || "") + "</div></div>"
        ).join("") || '<div class="muted">No notes are available for this update.</div>';
      }
      const panel = $("#whatsNewPanel");
      if (!panel) return;
      panel.innerHTML = '<h3 id="whatsNewTitle">What\'s new</h3>' + html +
        '<div class="row" style="justify-content:flex-end"><button class="btn primary" type="button" id="whatsNewClose">Close</button></div>';
      panel.querySelectorAll(".whats-new-body a").forEach(a => {
        a.addEventListener("click", (e) => {
          e.preventDefault();
          openReleasePage(a.getAttribute("href"));
        });
      });
      $("#whatsNewClose").onclick = closeBtn;
      $("#whatsNewClose").focus();
    } catch (e) {
      const panel = $("#whatsNewPanel");
      if (panel) panel.innerHTML = '<h3 id="whatsNewTitle">What\'s new</h3><div class="muted">' + esc(e.message) + '</div>' +
        '<div class="row" style="justify-content:flex-end"><button class="btn" type="button" id="whatsNewClose">Close</button></div>';
      const btn = $("#whatsNewClose");
      if (btn) btn.onclick = closeBtn;
    }
  }

  async function refreshUpdates() {
    try {
      state.updates = await api("/api/updates");
      paintUpdateChrome();
    } catch (e) { /* update checks never break the rest of the app */ }
  }

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && $("#whatsNewPanel")) closeWhatsNew();
  });

  (async () => {
    const wanted = canonView(location.hash.replace(/^#/, "") || "overview");
    const initial = VIEWS[wanted] ? wanted : "overview";
    state.view = initial;  // set before anything async, so a saved layout cannot re-render Overview over it
    await refreshStatus();
    navigate(state.view);
    setTimeout(() => { refreshUpdates(); }, 1200);
    setTimeout(() => { refreshUpdates(); }, 2800);
  })();
})();
