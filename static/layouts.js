/*
 * Copyright (C) 2026 jameslapc
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
/* Liberalis Control Center v1.4: switchable interface layouts.
   classic = the v1.3 layout. merlin, glinet and noc are structural layouts:
   they change the frame (navigation, spacing, panels) and add their own
   Overview panels built from the same live API data. */
(() => {
  "use strict";

  const LAYOUTS = ["classic", "merlin", "glinet", "noc", "luci"];
  const LAYOUT_INFO = {
    classic: { name: "Classic", desc: "The original Liberalis Control Center layout." },
    merlin: { name: "Merlin", desc: "Compact router-console layout with a status strip and key-value tables." },
    glinet: { name: "GL.iNet", desc: "Airy cards, a connection-flow banner and quick toggles." },
    noc: { name: "Signal Wall", desc: "Dense single-screen telemetry wall with a top navigation bar." },
    luci: { name: "LuCI", desc: "Classic OpenWrt technical minimalism: striped tables and flat progress bars." },
  };
  const STORE_KEY = "liberalis_ui_layout";
  const LEGACY_STORE_KEY = "suncomm_ui_layout";
  const THEMES = ["dark", "light"];
  const THEME_STORE_KEY = "liberalis_ui_theme";
  const LEGACY_THEME_STORE_KEY = "suncomm_ui_theme";
  const root = document.documentElement;
  const $ = (sel, r = document) => r.querySelector(sel);
  const $$ = (sel, r = document) => Array.from(r.querySelectorAll(sel));

  let current = "classic";
  let currentTheme = "dark";
  let chosenByUser = false;
  let themeChosenByUser = false;
  let decorateSeq = 0;
  const extra = { keep: null, vpn: null, lock: null, at: 0 };

  function ui() { return window.SCC_UI; }
  function esc(v) { return ui().esc(v); }
  function valid(v) { return typeof v === "string" && LAYOUTS.includes(v.trim().toLowerCase()); }
  function norm(v) { return valid(v) ? v.trim().toLowerCase() : "classic"; }

  function readStored(key, legacyKey, isValid, normalize) {
    try {
      const current = localStorage.getItem(key);
      if (isValid(current)) return normalize(current);
      const legacy = localStorage.getItem(legacyKey);
      if (isValid(legacy)) {
        localStorage.setItem(key, legacy);
        return normalize(legacy);
      }
    } catch (e) { /* storage blocked */ }
    return null;
  }
  function readLocal() {
    return readStored(STORE_KEY, LEGACY_STORE_KEY, valid, norm);
  }
  function writeLocal(v) {
    try { localStorage.setItem(STORE_KEY, v); } catch (e) { /* storage blocked */ }
  }
  function validTheme(v) { return typeof v === "string" && THEMES.includes(v.trim().toLowerCase()); }
  function normTheme(v) { return validTheme(v) ? v.trim().toLowerCase() : "dark"; }
  function readLocalTheme() {
    return readStored(THEME_STORE_KEY, LEGACY_THEME_STORE_KEY, validTheme, normTheme);
  }
  function writeLocalTheme(v) {
    try { localStorage.setItem(THEME_STORE_KEY, v); } catch (e) { /* storage blocked */ }
  }
  function markThemeControls() {
    const btn = $("#themeToggle");
    if (btn) {
      const next = currentTheme === "dark" ? "light" : "dark";
      const use = btn.querySelector("use");
      if (use) use.setAttribute("href", currentTheme === "dark" ? "#i-sun" : "#i-moon");
      const lbl = $("#themeToggleLabel");
      if (lbl) lbl.textContent = currentTheme === "dark" ? "Light" : "Dark";
      btn.title = "Switch to " + (next === "light" ? "Light" : "Dark") + " Mode";
      btn.setAttribute("aria-pressed", currentTheme === "light" ? "true" : "false");
    }
    $$("#themeSettings [data-ui-theme]").forEach(b => {
      const on = b.dataset.uiTheme === currentTheme;
      b.classList.toggle("active", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
    });
  }
  function applyTheme(name) {
    currentTheme = normTheme(name);
    root.setAttribute("data-ui-theme", currentTheme);
    markThemeControls();
  }
  async function chooseTheme(name) {
    if (!validTheme(name)) return;
    themeChosenByUser = true;
    const next = normTheme(name);
    writeLocalTheme(next);
    applyTheme(next);
    try {
      const r = await ui().api("/api/settings", { method: "POST", body: JSON.stringify({ ui_theme: next }) });
      if (r && validTheme(r.ui_theme) && normTheme(r.ui_theme) !== next) applyTheme(r.ui_theme);
    } catch (e) {
      ui().toast("Theme changed, but could not be saved in settings: " + e.message, "bad");
    }
  }

  function markControls() {
    $$("#layoutSwitch button").forEach(b => {
      const on = b.dataset.layout === current;
      b.classList.toggle("active", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
    });
    $$("#layoutSettings [data-layout]").forEach(b => {
      const on = b.dataset.layout === current;
      b.classList.toggle("active", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
    });
    const note = $("#layoutSaved");
    if (note) note.textContent = "Current layout: " + LAYOUT_INFO[current].name + ". Saved on this computer.";
  }

  function applyLayout(name, opts = {}) {
    current = norm(name);
    root.setAttribute("data-layout", current);
    markControls();
    if (opts.rerender && ui()) ui().navigate(ui().state.view);
  }

  async function chooseLayout(name) {
    if (!valid(name)) return;
    chosenByUser = true;
    const next = norm(name);
    writeLocal(next);
    applyLayout(next, { rerender: next !== current || true });
    try {
      const r = await ui().api("/api/settings", { method: "POST", body: JSON.stringify({ ui_layout: next }) });
      if (r && valid(r.ui_layout) && norm(r.ui_layout) !== next) applyLayout(r.ui_layout, { rerender: true });
    } catch (e) {
      ui().toast("Layout changed, but it could not be saved in settings: " + e.message, "bad");
    }
  }

  async function initLayout() {
    const local = readLocal();
    if (local) applyLayout(local);
    try {
      const s = await ui().api("/api/settings");
      if (chosenByUser) return;
      if (s && valid(s.ui_layout)) {
        const pick = norm(s.ui_layout);
        writeLocal(pick);
        if (pick !== current) applyLayout(pick, { rerender: true });
        else markControls();
      }
      if (!themeChosenByUser && s && validTheme(s.ui_theme)) {
        const tpick = normTheme(s.ui_theme);
        writeLocalTheme(tpick);
        applyTheme(tpick);
      }
    } catch (e) { /* backend settings unavailable: local choice stays */ }
  }

  // ---------------------------------------------------------------- helpers
  function dash(v, suffix = "") { return (v === null || v === undefined || v === "") ? "—" : esc(v) + suffix; }
  function led(kind) { return '<span class="led ' + kind + '" aria-hidden="true"></span>'; }
  function kvTable(title, icon, rows) {
    return '<section class="ml-panel"><h3 class="ml-head">' + (icon ? '<svg><use href="#' + icon + '"/></svg>' : "") + esc(title) + '</h3>' +
      '<table class="ml-kv"><tbody>' + rows.map(r =>
        '<tr><th scope="row">' + esc(r[0]) + '</th><td>' + (r[2] ? led(r[2]) : "") + r[1] + '</td></tr>').join("") +
      '</tbody></table></section>';
  }
  function sigKind(q) { return q.cls === "bad" ? "bad" : (q.cls === "warn" ? "warn" : "ok"); }

  async function loadExtra(force) {
    if (!force && Date.now() - extra.at < 8000) return extra;
    const get = async (p) => { try { return await ui().api(p); } catch (e) { return null; } };
    const [k, v, l] = await Promise.all([get("/api/keep"), get("/api/vpn"), get("/api/cell-lock")]);
    extra.keep = k; extra.vpn = v; extra.lock = l; extra.at = Date.now();
    return extra;
  }

  function facts() {
    const st = ui().state;
    const d = st.overview || {};
    const s = d.serving || {};
    const dev = d.device || {};
    const wan = d.wan || {};
    const k = extra.keep || {};
    const sim = k.sim || {};
    const v = extra.vpn || {};
    const lock = extra.lock || {};
    const ca = d.ca || [];
    const pt = k.passthrough_on;
    const simSlot = sim.active_slot || sim.slot || dev.sim_slot;
    const simLocked = sim.mode === "fixed";
    const nrLocked = !!(lock.nr5g && lock.nr5g.enabled);
    const lteLocked = !!(lock.lte && lock.lte.enabled);
    const vpnOn = !!v.enabled;
    const caText = ca.length ? ca.map(c => c.band + (c.bandwidth ? " " + String(c.bandwidth).replace(" MHz", "MHz") : "")).join(" + ") : "—";
    const totalBw = ca.reduce((a, c) => a + (parseFloat(c.bandwidth) || 0), 0);
    const temps = Object.values(d.temps || {}).filter(x => typeof x === "number");
    return {
      d, s, dev, wan, ca,
      model: dev.model || "Suncomm O8 Ultra",
      modem: (dev.modem || "RM551E-GL").replace(/^Quectel\s+/, "").replace(/\s*\(.*\)$/, ""),
      wanIp: wan.ipv4 || "No IP",
      carrier: s.carrier || "—",
      rat: s.rat || "—",
      simSlot: simSlot == null ? "—" : String(simSlot),
      simLocked, simLabel: sim.label || (simLocked ? "locked" : "—"),
      pt, ptText: pt === true ? "On" : (pt === false ? "Off" : "Unknown"),
      uptime: ui().fmtUptime(dev.uptime_sec),
      wanUptime: ui().fmtUptime(wan.uptime_sec),
      vpnOn, vpnText: vpnOn ? (v.connected ? "Connected" : "On") : "Off",
      cellLocked: nrLocked || lteLocked,
      cellLockText: nrLocked ? ("NR PCI " + dash(lock.nr5g.pci)) : (lteLocked ? ("LTE PCI " + dash(lock.lte.pci)) : "Off"),
      caText, totalBw,
      maxTemp: temps.length ? Math.max.apply(null, temps) : null,
      rq: ui().rsrpQuality(s.rsrp), sq: ui().sinrQuality(s.sinr),
    };
  }

  // ---------------------------------------------------------------- strips
  function renderStrip(view) {
    const strip = $("#layoutStrip");
    if (!strip) return;
    if (current !== "merlin" || !ui().state.overview) { strip.hidden = true; strip.innerHTML = ""; return; }
    const f = facts();
    const item = (k, v, kind) => '<div class="ls-item"><span class="ls-k">' + esc(k) + '</span><span class="ls-v">' + (kind ? led(kind) : "") + v + '</span></div>';
    strip.hidden = false;
    strip.className = "layout-strip merlin-strip";
    strip.innerHTML =
      item("Model", esc(f.model)) +
      item("WAN IP", '<span class="mono">' + esc(f.wanIp) + "</span>") +
      item("Carrier / Mode", esc(f.carrier) + " · " + esc(f.rat), String(f.rat).includes("5G") ? "ok" : "warn") +
      item("SIM Slot", esc(f.simSlot) + (f.simLocked ? " · locked" : ""), f.simLocked ? "ok" : "warn") +
      item("Passthrough", esc(f.ptText), f.pt === true ? "ok" : "") +
      item("Uptime", esc(f.uptime));
  }

  // ---------------------------------------------------------------- merlin
  function merlinOverview(main) {
    const f = facts();
    const s = f.s, d = f.d;
    const ants = d.antennas || [];
    const sig = kvTable("Cellular Signal", "i-signal", [
      ["Network", esc(f.rat) + " · " + esc(s.duplex || ""), String(f.rat).includes("5G") ? "ok" : "warn"],
      ["RSRP", dash(s.rsrp, " dBm") + ' <span class="ml-note">' + esc(f.rq.label) + "</span>", sigKind(f.rq)],
      ["RSRQ", dash(s.rsrq, " dB")],
      ["SINR", dash(s.sinr, " dB") + ' <span class="ml-note">' + esc(f.sq.label) + "</span>", sigKind(f.sq)],
      ["RSSI", dash(s.rssi, " dBm")],
      ["MIMO", esc(s.mimo || "—")],
    ].concat(ants.map(a => [a.name, dash(a.rsrp, " dBm"), sigKind(ui().rsrpQuality(a.rsrp))])));

    const caRows = f.ca.length ? f.ca.map(c =>
      '<tr><td>' + led(c.state === "ACTIVE" ? "ok" : "warn") + '<span class="badge ' + (c.role === "PCC" ? "accent" : "") + '">' + esc(c.role) + '</span></td>' +
      '<td class="mono"><strong>' + esc(c.band) + '</strong></td><td class="mono">' + esc(c.rat) + '</td><td class="mono">' + dash(c.bandwidth) + '</td>' +
      '<td class="mono">' + dash(c.arfcn) + '</td><td class="mono">' + dash(c.pci) + '</td><td class="mono">' + dash(c.rsrp, " dBm") + '</td><td class="mono">' + dash(c.sinr, " dB") + '</td></tr>').join("")
      : '<tr><td colspan="8" class="muted">No carrier aggregation rows reported.</td></tr>';
    const ca = '<section class="ml-panel"><h3 class="ml-head"><svg><use href="#i-tower"/></svg>Carrier Aggregation (' + f.ca.length + ' CC)</h3>' +
      '<div class="table-wrap"><table class="ml-ca"><thead><tr><th>Role</th><th>Band</th><th>RAT</th><th>BW</th><th>ARFCN</th><th>PCI</th><th>RSRP</th><th>SINR</th></tr></thead><tbody>' + caRows + '</tbody></table></div></section>';

    const net = kvTable("Network & Interfaces", "i-net", [
      ["WAN protocol", esc(f.wan.proto || "—")],
      ["WAN IPv4", '<span class="mono">' + esc(f.wanIp) + "</span>", f.wan.ipv4 ? "ok" : "bad"],
      ["WAN IPv6", '<span class="mono">' + dash(f.wan.ipv6) + "</span>"],
      ["DNS", '<span class="mono">' + esc([f.wan.dns1, f.wan.dns2].filter(Boolean).join(", ") || "—") + "</span>"],
      ["WAN uptime", esc(f.wanUptime)],
      ["Downloaded", esc(ui().fmtBytes(f.wan.rx_bytes))],
      ["Uploaded", esc(ui().fmtBytes(f.wan.tx_bytes))],
      ["IP passthrough", esc(f.ptText), f.pt === true ? "ok" : ""],
      ["VPN", esc(f.vpnText), f.vpnOn ? "ok" : ""],
    ]);
    const temps = Object.entries(d.temps || {});
    const sys = kvTable("System & Modem", "i-hud", [
      ["Modem", esc(f.dev.modem || "—")],
      ["Firmware", '<span class="mono">' + dash(f.dev.firmware) + "</span>"],
      ["Cell ID / PCI", '<span class="mono">' + dash(s.cell_id) + " / " + dash(s.pci) + "</span>"],
      ["SIM", "Slot " + esc(f.simSlot) + " · " + esc(f.simLabel), f.simLocked ? "ok" : "warn"],
      ["CPU / RAM", dash(f.dev.cpu_pct, "%") + " / " + dash(f.dev.mem_pct, "%")],
      ["Router uptime", esc(f.uptime)],
    ].concat(temps.map(([k, v]) => [k, dash(v, " °C"), v >= 75 ? "bad" : (v >= 60 ? "warn" : "ok")])));

    const box = document.createElement("div");
    box.className = "lay lay-merlin";
    box.innerHTML = '<div class="ml-grid">' + sig + ca + net + sys + "</div>";
    const gap = main.querySelector(".section-gap");
    gap.classList.add("ov-classic");
    gap.appendChild(box);
  }

  // ---------------------------------------------------------------- glinet
  function glinetOverview(main) {
    const f = facts();
    const s = f.s;
    const up = !!f.wan.ipv4 && String(f.rat).includes("5G");
    const node = (icon, title, sub, pill, kind) =>
      '<div class="gl-node"><div class="gl-node-ico"><svg><use href="#' + icon + '"/></svg><span class="gl-dot ' + kind + '"></span></div>' +
      '<div class="gl-node-title">' + title + '</div><div class="gl-node-sub">' + sub + '</div>' + (pill ? '<div class="gl-node-pill">' + pill + "</div>" : "") + "</div>";
    const link = (kind) => '<div class="gl-link ' + kind + '" aria-hidden="true"><span></span><span></span><span></span></div>';
    const k = up ? "ok" : "warn";
    const flow = '<section class="gl-flow" aria-label="Connection flow">' +
      '<div class="gl-flow-head"><span class="gl-flow-title">Connection Flow</span><span class="badge ' + (up ? "ok" : "warn") + '">' + (up ? "Online" : "Check connection") + "</span></div>" +
      '<div class="gl-flow-row">' +
        node("i-tower", "5G Tower", esc(f.carrier), (f.ca.length ? '<span class="gl-bands">' + f.ca.map(c => '<span class="noc-band ' + (c.role === "PCC" ? "pcc" : "") + '"><b>' + esc(c.band) + "</b>" + esc(String(c.bandwidth || "").replace(" MHz", "M")) + "</span>").join("") + "</span>" : "—"), k) + link(k) +
        node("i-signal", esc(f.modem) + " Modem", "Signal " + dash(s.rsrp, " dBm"), "SINR " + dash(s.sinr, " dB") + " · " + esc(f.sq.label), sigKind(f.rq)) + link(k) +
        node("i-router", esc(f.model), "Passthrough " + esc(f.ptText), "SIM " + esc(f.simSlot) + (f.simLocked ? " locked" : ""), "ok") + link(f.pt === true ? "ok" : k) +
        node("i-globe", "LAN / Router", f.pt === true ? "Gets the cellular IP" : "Suncomm routes (NAT)", '<span class="mono">' + esc(f.wanIp) + "</span>", k) +
      "</div></section>";

    const pct = Math.max(0, Math.min(100, f.rq.pct || 0));
    const ring = '<div class="gl-ring" style="--p:' + pct + ';--c:' + f.rq.color + '"><span>' + pct + '%</span></div>';
    const hero = (icon, label, value, sub, extraHtml) =>
      '<div class="gl-hero">' + (extraHtml || '<div class="gl-hero-ico"><svg><use href="#' + icon + '"/></svg></div>') +
      '<div class="gl-hero-body"><div class="gl-hero-label">' + label + '</div><div class="gl-hero-val">' + value + '</div><div class="gl-hero-sub">' + sub + "</div></div></div>";
    const heroes = '<div class="gl-heroes">' +
      hero("", "Signal Quality", dash(s.rsrp, " dBm"), esc(f.rq.label) + " · SINR " + dash(s.sinr, " dB"), ring) +
      hero("i-tower", "Bands / Width", esc(s.band || "—") + (f.totalBw ? ' <small>' + f.totalBw + " MHz total</small>" : ""), f.ca.length + " carriers · " + esc(f.caText)) +
      hero("i-temp", "Temperature", f.maxTemp != null ? f.maxTemp + " °C" : "—", "Hottest modem sensor · fan target " + dash(f.dev.fan_target_c, " °C")) +
      hero("i-clock", "Uptime", esc(f.uptime), "WAN up " + esc(f.wanUptime) + " · ↓ " + esc(ui().fmtBytes(f.wan.rx_bytes))) +
      "</div>";

    const qt = (icon, label, value, kind, view, hint) =>
      '<button type="button" class="gl-quick" data-goto="' + view + '" title="' + esc(hint) + '"><span class="gl-quick-ico"><svg><use href="#' + icon + '"/></svg></span>' +
      '<span class="gl-quick-text"><span class="gl-quick-label">' + label + '</span><span class="gl-quick-val">' + led(kind) + value + "</span></span>" +
      '<span class="gl-quick-go">Manage <svg><use href="#i-arrow"/></svg></span></button>';
    const quick = '<section class="gl-quicks" aria-label="Quick controls">' +
      qt("i-bolt", "Passthrough", esc(f.ptText), f.pt === true ? "ok" : "", "passthrough", "Opens the Passthrough tab, where passthrough changes are previewed and confirmed") +
      qt("i-sim", "SIM Slot Lock", "Slot " + esc(f.simSlot) + " · " + (f.simLocked ? "Locked" : esc(f.simLabel)), f.simLocked ? "ok" : "warn", "bands", "Opens the SIM slot lock controls on Bands & Tower Lock") +
      qt("i-vpn", "VPN", esc(f.vpnText), f.vpnOn ? "ok" : "", "vpn", "Opens the VPN page") +
      "</section>";

    const box = document.createElement("div");
    box.className = "lay lay-glinet";
    box.innerHTML = flow + heroes + quick;
    const gap = main.querySelector(".section-gap");
    const verdict = main.querySelector(":scope > .verdict");
    if (verdict) verdict.insertAdjacentElement("afterend", box);
    else gap.insertAdjacentElement("beforebegin", box);
    main.classList.add("has-lay");
  }

  // ---------------------------------------------------------------- noc
  function nocOverview(main) {
    const f = facts();
    const s = f.s;
    const metric = (label, value, sub, color) =>
      '<div class="noc-metric"><div class="noc-k">' + label + '</div><div class="noc-v"' + (color ? ' style="color:' + color + '"' : "") + ">" + value + '</div><div class="noc-s">' + sub + "</div></div>";
    const metrics = '<div class="noc-metrics">' +
      metric("RSRP", dash(s.rsrp, '<small> dBm</small>'), esc(f.rq.label), f.rq.color) +
      metric("RSRQ", dash(s.rsrq, "<small> dB</small>"), "Reference quality") +
      metric("SINR", dash(s.sinr, "<small> dB</small>"), esc(f.sq.label), f.sq.color) +
      metric("RSSI", dash(s.rssi, "<small> dBm</small>"), "Received power") +
      metric("PCI", dash(s.pci), esc(s.band || "") + " · " + esc(s.duplex || "")) +
      metric("NR-ARFCN", dash(s.arfcn), dash(s.bandwidth)) +
      "</div>";
    const ants = (f.d.antennas || []).map(a => {
      const q = ui().rsrpQuality(a.rsrp);
      return '<div class="noc-ant"><span>' + esc(String(a.name).replace(/\s*\(.*\)/, "")) + '</span><b style="color:' + q.color + '">' + dash(a.rsrp) + '</b><i><em style="width:' + q.pct + "%;background:" + q.color + '"></em></i></div>';
    }).join("");
    const badges = f.ca.length ? f.ca.map(c => '<span class="noc-band ' + (c.role === "PCC" ? "pcc" : "") + '"><b>' + esc(c.band) + "</b> " + esc(String(c.bandwidth || "").replace(" MHz", "MHz")) + "<small>" + esc(c.role) + "</small></span>").join('<span class="noc-plus">+</span>') : '<span class="muted">No CA rows</span>';
    const cell = '<section class="noc-card noc-cell"><h3>Serving Cell</h3><dl>' +
      "<dt>Cell ID</dt><dd>" + dash(s.cell_id) + "</dd><dt>PLMN</dt><dd>" + dash(s.plmn) + "</dd>" +
      "<dt>Carrier</dt><dd>" + esc(f.carrier) + "</dd><dt>Mode</dt><dd>" + esc(f.rat) + " · " + esc(s.mimo || "") + "</dd>" +
      "<dt>Cell lock</dt><dd>" + led(f.cellLocked ? "warn" : "ok") + esc(f.cellLockText) + "</dd></dl>" +
      '<div class="noc-ants">' + ants + "</div></section>";
    const caCard = '<section class="noc-card noc-ca"><h3>Carrier Aggregation · ' + f.ca.length + " CC" + (f.totalBw ? " · " + f.totalBw + " MHz" : "") + '</h3><div class="noc-bands">' + badges + "</div>" +
      '<table class="noc-table"><thead><tr><th>CC</th><th>Band</th><th>BW</th><th>ARFCN</th><th>PCI</th><th>RSRP</th><th>SINR</th></tr></thead><tbody>' +
      f.ca.map(c => "<tr><td>" + esc(c.role) + "</td><td><b>" + esc(c.band) + "</b></td><td>" + dash(c.bandwidth) + "</td><td>" + dash(c.arfcn) + "</td><td>" + dash(c.pci) + "</td><td>" + dash(c.rsrp) + "</td><td>" + dash(c.sinr) + "</td></tr>").join("") +
      "</tbody></table></section>";
    const temps = Object.entries(f.d.temps || {}).map(([k, v]) => '<span class="noc-temp ' + (v >= 75 ? "bad" : v >= 60 ? "warn" : "") + '">' + esc(k.replace("-usr", "")) + " <b>" + v + "°</b></span>").join("");
    const ident = '<section class="noc-card noc-ident"><h3>SIM · Modem · WAN</h3><dl>' +
      "<dt>SIM slot</dt><dd>" + esc(f.simSlot) + " · " + esc(f.simLabel) + "</dd>" +
      "<dt>IMEI</dt><dd>" + dash(f.dev.imei) + "</dd><dt>ICCID</dt><dd>" + dash(f.dev.iccid) + "</dd>" +
      "<dt>WAN IPv4</dt><dd>" + esc(f.wanIp) + "</dd><dt>Passthrough</dt><dd>" + led(f.pt === true ? "ok" : "") + esc(f.ptText) + "</dd>" +
      "<dt>VPN</dt><dd>" + esc(f.vpnText) + "</dd><dt>Uptime</dt><dd>" + esc(f.uptime) + "</dd>" +
      "<dt>Traffic</dt><dd>↓ " + esc(ui().fmtBytes(f.wan.rx_bytes)) + " · ↑ " + esc(ui().fmtBytes(f.wan.tx_bytes)) + "</dd></dl>" +
      '<div class="noc-temps">' + temps + "</div></section>";
    const act = (label, view, icon, id) => '<button type="button" class="btn sm noc-act" ' + (id ? 'id="' + id + '"' : 'data-goto="' + view + '"') + '><svg><use href="#' + icon + '"/></svg>' + label + "</button>";
    const actions = '<div class="noc-actions"><span class="noc-actions-k">Quick actions</span>' +
      act("Band Lock", "bands", "i-lock") + act("Tower / Cell Lock", "bands", "i-tower") + act("Passthrough", "passthrough", "i-passthrough") +
      act("SIM Slot Lock", "bands", "i-sim") +
      '<button type="button" class="btn sm danger noc-act" id="nocReboot"><svg><use href="#i-power"/></svg>Reboot</button>' +
      '<span class="noc-actions-r mono">' + esc(f.model) + " · " + esc(f.modem) + "</span></div>";

    const box = document.createElement("div");
    box.className = "lay lay-noc";
    box.innerHTML = actions + metrics + '<div class="noc-cols">' + cell + caCard + ident + "</div>";
    const gap = main.querySelector(".section-gap");
    gap.insertAdjacentElement("beforebegin", box);
    const rb = $("#nocReboot", box);
    rb.onclick = () => {
      const orig = $("#btnReboot", gap);
      if (orig) orig.click();
    };
  }

  // ---------------------------------------------------------------- luci
  function pbar(pct, text, color) {
    const w = Math.max(0, Math.min(100, Math.round(pct || 0)));
    return '<div class="lc-pbar"><div class="lc-pbar-fill" style="width:' + w + '%;background:' + color + '"></div><span class="lc-pbar-txt">' + esc(text) + '</span></div>';
  }

  function luciOverview(main) {
    const f = facts();
    const s = f.s, dev = f.dev, wan = f.wan;
    const rq = ui().rsrpQuality(s.rsrp);
    const sq = ui().sinrQuality(s.sinr);
    const rsrqPct = s.rsrq != null ? Math.max(0, Math.min(100, ((s.rsrq + 20) / 17) * 100)) : 0;
    const cpuPct = dev.cpu_pct != null ? dev.cpu_pct : 0;
    const memPct = dev.mem_pct != null ? dev.mem_pct : 0;

    const caRows = f.ca.length ? f.ca.map(c =>
      '<tr><td>' + esc(c.role || "—") + '</td><td>' + esc(c.rat || "—") + '</td><td><strong>' + esc(c.band || "—") + '</strong></td>' +
      '<td>' + esc(c.bandwidth || "—") + '</td><td>' + dash(c.pci) + '</td><td>' + dash(c.arfcn) + '</td>' +
      '<td>' + (c.rsrp != null ? c.rsrp + " dBm" : "—") + '</td><td>' + (c.sinr != null ? c.sinr + " dB" : "—") + '</td></tr>'
    ).join("") : '<tr><td colspan="8" class="muted">No carrier aggregation data</td></tr>';

    const antRows = (f.d.antennas || []).map(a => {
      const q = ui().rsrpQuality(a.rsrp);
      return '<tr><th>' + esc(a.name) + '</th><td>' + pbar(q.pct, a.rsrp != null ? a.rsrp + " dBm (" + q.label + ")" : "N/A", q.color) + '</td></tr>';
    }).join("");

    const box = document.createElement("div");
    box.className = "lay lay-luci";
    box.innerHTML =
      '<div class="lc-grid-2">' +
        '<section class="lc-section">' +
          '<h3 class="lc-head"><span class="lc-head-title"><svg><use href="#i-router"/></svg>System</span>' +
          '<div class="row"><button class="btn sm" data-goto="aiming">Antenna Aim</button><button class="btn sm" data-goto="console">Diagnostics</button></div></h3>' +
          '<table class="lc-table"><tbody>' +
            '<tr><th>Model</th><td>' + esc(f.model) + '</td></tr>' +
            '<tr><th>Modem</th><td>' + esc(dev.modem || "Quectel RM551E-GL") + '</td></tr>' +
            '<tr><th>Firmware</th><td>' + dash(dev.firmware) + '</td></tr>' +
            '<tr><th>Router Uptime</th><td>' + ui().fmtUptime(dev.uptime_sec) + '</td></tr>' +
            '<tr><th>CPU Load</th><td>' + pbar(cpuPct, dev.cpu_pct != null ? dev.cpu_pct + "%" : "—", "var(--accent)") + '</td></tr>' +
            '<tr><th>Memory Usage</th><td>' + pbar(memPct, dev.mem_pct != null ? dev.mem_pct + "%" : "—", "var(--cyan)") + '</td></tr>' +
          '</tbody></table>' +
        '</section>' +
        '<section class="lc-section">' +
          '<h3 class="lc-head"><span class="lc-head-title"><svg><use href="#i-signal"/></svg>Cellular / 5G NR Status</span>' +
          '<span class="badge ok">' + esc(s.rat || "—") + ' · ' + esc(s.band || "—") + '</span></h3>' +
          '<table class="lc-table"><tbody>' +
            '<tr><th>Carrier / PLMN</th><td>' + dash(s.carrier) + (s.plmn ? " (" + esc(s.plmn) + ")" : "") + '</td></tr>' +
            '<tr><th>Serving PCI / ARFCN</th><td>PCI ' + dash(s.pci) + ' · ARFCN ' + dash(s.arfcn) + '</td></tr>' +
            '<tr><th>RSRP (Power)</th><td>' + pbar(rq.pct, s.rsrp != null ? s.rsrp + " dBm · " + rq.label : "—", rq.color) + '</td></tr>' +
            '<tr><th>SINR (Quality)</th><td>' + pbar(sq.pct, s.sinr != null ? s.sinr + " dB · " + sq.label : "—", sq.color) + '</td></tr>' +
            '<tr><th>RSRQ</th><td>' + pbar(rsrqPct, s.rsrq != null ? s.rsrq + " dB" : "—", "var(--accent)") + '</td></tr>' +
            '<tr><th>IP Passthrough / SIM</th><td>' + (f.pt ? "ON" : "OFF") + ' · SIM ' + dash(f.simSlot) + (f.simLocked ? " (Locked)" : " (Auto)") + '</td></tr>' +
          '</tbody></table>' +
        '</section>' +
      '</div>' +
      '<div class="lc-grid-2">' +
        '<section class="lc-section">' +
          '<h3 class="lc-head"><span class="lc-head-title"><svg><use href="#i-aim"/></svg>4×4 MIMO Antenna Signal</span></h3>' +
          '<table class="lc-table"><tbody>' + antRows + '</tbody></table>' +
        '</section>' +
        '<section class="lc-section">' +
          '<h3 class="lc-head"><span class="lc-head-title"><svg><use href="#i-globe"/></svg>WAN Interface</span></h3>' +
          '<table class="lc-table"><tbody>' +
            '<tr><th>IPv4 Address</th><td>' + dash(wan.ipv4) + '</td></tr>' +
            '<tr><th>IPv6 Address</th><td>' + dash(wan.ipv6) + '</td></tr>' +
            '<tr><th>DNS Servers</th><td>' + esc([wan.dns1, wan.dns2].filter(Boolean).join(", ") || "—") + '</td></tr>' +
            '<tr><th>WAN Uptime</th><td>' + ui().fmtUptime(wan.uptime_sec) + '</td></tr>' +
            '<tr><th>Data RX / TX</th><td>↓ ' + ui().fmtBytes(wan.rx_bytes) + ' / ↑ ' + ui().fmtBytes(wan.tx_bytes) + '</td></tr>' +
          '</tbody></table>' +
        '</section>' +
      '</div>' +
      '<section class="lc-section">' +
        '<h3 class="lc-head"><span class="lc-head-title"><svg><use href="#i-tower"/></svg>Active Carrier Aggregation (' + f.ca.length + ' CC)</span>' +
        '<span class="small muted">' + esc(f.caText) + '</span></h3>' +
        '<div class="table-wrap"><table class="lc-table"><thead><tr><th>Role</th><th>RAT</th><th>Band</th><th>Width</th><th>PCI</th><th>ARFCN</th><th>RSRP</th><th>SINR</th></tr></thead><tbody>' + caRows + '</tbody></table></div>' +
      '</section>';

    main.appendChild(box);
    main.classList.add("has-lay");
    if (ui().mountSignalHistory) {
      const histHost = document.createElement("div");
      histHost.className = "lay";
      histHost.style.marginTop = "14px";
      main.appendChild(histHost);
      ui().mountSignalHistory(histHost);
    }
  }

  // ---------------------------------------------------------------- settings card
  function settingsCard() {
    if (ui().state.view !== "connection") return;
    const gap = $("#content .section-gap");
    if (!gap || $("#layoutSettings")) return;
    const card = document.createElement("div");
    card.className = "card layout-settings";
    card.id = "layoutSettings";
    card.innerHTML = '<div class="card-head"><div><div class="card-title"><svg><use href="#i-layout"/></svg>Interface Layout</div>' +
      '<div class="card-sub">Changes the whole app right away. Saved in this browser and in the app settings.</div></div><span class="small muted" id="layoutSaved"></span></div>' +
      '<div class="layout-options">' + LAYOUTS.map(l =>
        '<button type="button" class="layout-option" data-layout="' + l + '"><span class="lo-preview lo-' + l + '" aria-hidden="true"><i></i><i></i><i></i><i></i></span>' +
        '<span class="lo-name">' + esc(LAYOUT_INFO[l].name) + '</span><span class="lo-desc">' + esc(LAYOUT_INFO[l].desc) + "</span></button>").join("") + "</div>";
    gap.appendChild(card);
    $$("[data-layout]", card).forEach(b => b.onclick = () => chooseLayout(b.dataset.layout));

    const themeBox = document.createElement("div");
    themeBox.id = "themeSettings";
    themeBox.style.cssText = "margin-top:14px;padding-top:14px;border-top:1px solid var(--border);display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;";
    themeBox.innerHTML =
      '<div><div style="font-weight:700;font-size:14px">Color Mode (Dark / Light)</div>' +
      '<div class="muted small">Switches all 5 layouts immediately without reloading. Saved in settings.</div></div>' +
      '<div class="win-pills" role="group" aria-label="Color theme">' +
        '<button type="button" data-ui-theme="dark">Dark Mode</button>' +
        '<button type="button" data-ui-theme="light">Light Mode</button>' +
      '</div>';
    card.appendChild(themeBox);
    $$("[data-ui-theme]", themeBox).forEach(b => b.onclick = () => chooseTheme(b.dataset.uiTheme));
    markControls();
    markThemeControls();
  }

  // ---------------------------------------------------------------- decorate
  async function decorate(view) {
    const seq = ++decorateSeq;
    const main = $("#content");
    $$(".lay", main).forEach(e => e.remove());
    main.classList.remove("has-lay");
    settingsCard();
    if (current === "classic") { renderStrip(view); return; }
    if (current === "merlin" && !ui().state.overview) {
      try { ui().state.overview = await ui().api("/api/overview"); } catch (e) { /* strip stays hidden */ }
    }
    if (view === "overview" || current === "merlin") {
      await loadExtra(view === "overview");
      if (seq !== decorateSeq || ui().state.view !== view) return;
    }
    renderStrip(view);
    if (view !== "overview" || !main.querySelector(".section-gap") || !ui().state.overview) return;
    if (current === "merlin") merlinOverview(main);
    else if (current === "glinet") glinetOverview(main);
    else if (current === "noc") nocOverview(main);
    else if (current === "luci") luciOverview(main);
    $$("[data-goto]", main).forEach(b => b.onclick = () => ui().navigate(b.dataset.goto));
  }

  document.addEventListener("scc:rendered", (e) => { decorate(e.detail.view); });
  $$("#layoutSwitch button").forEach(b => b.onclick = () => chooseLayout(b.dataset.layout));
  const tBtn = $("#themeToggle");
  if (tBtn) tBtn.onclick = () => chooseTheme(currentTheme === "dark" ? "light" : "dark");

  window.SCC_LAYOUT = { get: () => current, set: chooseLayout, layouts: LAYOUTS.slice() };
  window.SCC_THEME = { get: () => currentTheme, set: chooseTheme, toggle: () => chooseTheme(currentTheme === "dark" ? "light" : "dark"), themes: THEMES.slice() };

  (async () => {
    // app.js starts its first render on load; wait until its bridge exists.
    for (let i = 0; i < 100 && !window.SCC_UI; i++) await new Promise(r => setTimeout(r, 20));
    if (!window.SCC_UI) return;
    const local = readLocal();
    if (local) applyLayout(local);
    const localTheme = readLocalTheme();
    if (localTheme) applyTheme(localTheme);
    await initLayout();
    markControls();
    markThemeControls();
    decorate(ui().state.view);
  })();
})();
