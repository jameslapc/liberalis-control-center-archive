/*
 * Copyright (C) 2026 jameslapc
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
/* Per-layout color overrides: hex fields, native picker, and a hue/saturation wheel. */
(() => {
  "use strict";

  const KEYS = [
    { id: "accent", label: "Accent", css: "--accent" },
    { id: "bg", label: "Background", css: "--bg" },
    { id: "surface", label: "Cards", css: "--surface" },
    { id: "text", label: "Text", css: "--text" },
    { id: "ok", label: "Good", css: "--ok" },
    { id: "warn", label: "Warning", css: "--warn" },
    { id: "bad", label: "Problem", css: "--bad" },
  ];
  const LAYOUTS = ["classic", "merlin", "glinet", "noc", "luci"];
  const LAYOUT_NAMES = { classic: "Classic", merlin: "Merlin", glinet: "GL.iNet", noc: "Signal Wall", luci: "LuCI" };
  const STORE_KEY = "suncomm_theme_colors";
  const HEX_RE = /^#(?:[0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})$/;
  const root = document.documentElement;
  const $ = (sel, r = document) => r.querySelector(sel);

  let colors = {};
  let selected = "accent";
  let hsv = { h: 210, s: 0.7, v: 1 };
  let dragging = false;
  let panelOpen = false;
  let saveChain = Promise.resolve();
  let saveEpoch = 0;

  function ui() { return window.SCC_UI; }
  function layoutName() {
    const v = (root.getAttribute("data-layout") || "classic").toLowerCase();
    return LAYOUTS.includes(v) ? v : "classic";
  }
  function modeName() {
    const v = (root.getAttribute("data-ui-theme") || "dark").toLowerCase();
    return v === "light" ? "light" : "dark";
  }
  function currentSlot() {
    const lay = layoutName();
    const mode = modeName();
    colors[lay] = colors[lay] || {};
    colors[lay][mode] = colors[lay][mode] || {};
    return colors[lay][mode];
  }
  function normalizeHex(value) {
    if (typeof value !== "string" || !HEX_RE.test(value)) return null;
    let s = value.toLowerCase();
    if (s.length === 4) s = "#" + s[1] + s[1] + s[2] + s[2] + s[3] + s[3];
    return s;
  }
  function hexToRgb(hex) {
    const n = normalizeHex(hex);
    if (!n) return null;
    return { r: parseInt(n.slice(1, 3), 16), g: parseInt(n.slice(3, 5), 16), b: parseInt(n.slice(5, 7), 16) };
  }
  function rgbToHex(r, g, b) {
    const h = (n) => Math.max(0, Math.min(255, Math.round(n))).toString(16).padStart(2, "0");
    return "#" + h(r) + h(g) + h(b);
  }
  function rgbToHsv(r, g, b) {
    r /= 255; g /= 255; b /= 255;
    const max = Math.max(r, g, b), min = Math.min(r, g, b), d = max - min;
    let h = 0;
    if (d) {
      if (max === r) h = ((g - b) / d) % 6;
      else if (max === g) h = (b - r) / d + 2;
      else h = (r - g) / d + 4;
      h *= 60;
      if (h < 0) h += 360;
    }
    return { h, s: max === 0 ? 0 : d / max, v: max };
  }
  function hsvToRgb(h, s, v) {
    const c = v * s, x = c * (1 - Math.abs((h / 60) % 2 - 1)), m = v - c;
    let r = 0, g = 0, b = 0;
    if (h < 60) { r = c; g = x; }
    else if (h < 120) { r = x; g = c; }
    else if (h < 180) { g = c; b = x; }
    else if (h < 240) { g = x; b = c; }
    else if (h < 300) { r = x; b = c; }
    else { r = c; b = x; }
    return { r: (r + m) * 255, g: (g + m) * 255, b: (b + m) * 255 };
  }
  function relLum(hex) {
    const rgb = hexToRgb(hex);
    if (!rgb) return 0;
    const lin = (c) => {
      c /= 255;
      return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
    };
    return 0.2126 * lin(rgb.r) + 0.7152 * lin(rgb.g) + 0.0722 * lin(rgb.b);
  }
  function contrastRatio(a, b) {
    const l1 = relLum(a), l2 = relLum(b);
    const hi = Math.max(l1, l2), lo = Math.min(l1, l2);
    return (hi + 0.05) / (lo + 0.05);
  }
  function mixHex(a, b, t) {
    const A = hexToRgb(a), B = hexToRgb(b);
    if (!A || !B) return a;
    return rgbToHex(A.r + (B.r - A.r) * t, A.g + (B.g - A.g) * t, A.b + (B.b - A.b) * t);
  }
  function withAlpha(hex, a) {
    const rgb = hexToRgb(hex);
    if (!rgb) return hex;
    return "rgba(" + rgb.r + ", " + rgb.g + ", " + rgb.b + ", " + a + ")";
  }
  function inkFor(hex) {
    return contrastRatio(hex, "#0b1220") >= contrastRatio(hex, "#ffffff") ? "#0b1220" : "#ffffff";
  }
  function computedHex(cssName) {
    const raw = getComputedStyle(root).getPropertyValue(cssName).trim();
    const asHex = normalizeHex(raw);
    if (asHex) return asHex;
    const m = /^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/i.exec(raw);
    if (m) return rgbToHex(+m[1], +m[2], +m[3]);
    return "#000000";
  }
  function readLocal() {
    try {
      const raw = localStorage.getItem(STORE_KEY);
      if (!raw) return null;
      const data = JSON.parse(raw);
      return data && typeof data === "object" ? data : null;
    } catch (e) { return null; }
  }
  function writeLocal() {
    try { localStorage.setItem(STORE_KEY, JSON.stringify(colors)); } catch (e) { /* storage blocked */ }
  }
  function cssValue(hex) {
    return normalizeHex(hex) || hex;
  }

  function applyOverrides() {
    const slot = ((colors[layoutName()] || {})[modeName()]) || {};
    KEYS.forEach((k) => root.style.removeProperty(k.css));
    ["--accent-strong", "--accent-soft", "--accent-ink", "--ok-soft", "--warn-soft", "--bad-soft", "--elev"].forEach((n) => {
      root.style.removeProperty(n);
    });
    KEYS.forEach((k) => {
      if (slot[k.id]) root.style.setProperty(k.css, cssValue(slot[k.id]));
    });
    if (slot.accent) {
      const accent = slot.accent;
      root.style.setProperty("--accent-strong", mixHex(accent, modeName() === "light" ? "#000000" : "#ffffff", 0.18));
      root.style.setProperty("--accent-soft", withAlpha(accent, 0.14));
      root.style.setProperty("--accent-ink", inkFor(accent));
    }
    if (slot.ok) root.style.setProperty("--ok-soft", withAlpha(slot.ok, 0.14));
    if (slot.warn) root.style.setProperty("--warn-soft", withAlpha(slot.warn, 0.14));
    if (slot.bad) root.style.setProperty("--bad-soft", withAlpha(slot.bad, 0.15));
    if (slot.surface) root.style.setProperty("--elev", mixHex(slot.surface, slot.text || computedHex("--text"), 0.08));
    updateContrast();
  }

  function liveHex(key) {
    const slot = ((colors[layoutName()] || {})[modeName()]) || {};
    return slot[key] || computedHex("--" + key);
  }

  function updateContrast() {
    const box = $("#themeColorContrast");
    if (!box) return;
    const text = liveHex("text");
    const bg = liveHex("bg");
    const ratio = contrastRatio(text, bg);
    if (ratio < 4.5) {
      box.hidden = false;
      box.textContent = "Text may be hard to read on this background (contrast " + ratio.toFixed(1) + ":1, below 4.5:1). You can still save these colors.";
    } else {
      box.hidden = true;
      box.textContent = "";
    }
  }

  function setError(key, msg) {
    const err = $("#themeColorErr-" + key);
    const input = $("#themeColorHex-" + key);
    if (input) input.setAttribute("aria-invalid", msg ? "true" : "false");
    if (err) {
      err.hidden = !msg;
      err.textContent = msg || "";
    }
  }

  function syncRow(key, hex) {
    const hexInput = $("#themeColorHex-" + key);
    const native = $("#themeColorNative-" + key);
    if (hexInput && document.activeElement !== hexInput) hexInput.value = hex;
    if (native) native.value = hex;
  }

  function fillForm() {
    KEYS.forEach((k) => {
      const hex = liveHex(k.id);
      const hexInput = $("#themeColorHex-" + k.id);
      const native = $("#themeColorNative-" + k.id);
      if (hexInput) hexInput.value = hex;
      if (native) native.value = hex;
      setError(k.id, "");
    });
    const title = $("#colorPickerScope");
    if (title) {
      title.textContent = "These colors are for " + (LAYOUT_NAMES[layoutName()] || layoutName()) +
        " in " + (modeName() === "light" ? "Light" : "Dark") + " mode. Other layouts keep their own colors.";
    }
    const rgb = hexToRgb(liveHex(selected));
    if (rgb) hsv = rgbToHsv(rgb.r, rgb.g, rgb.b);
    drawWheel();
    updateContrast();
    markSelected();
  }

  function markSelected() {
    KEYS.forEach((k) => {
      const row = $("#themeColorRow-" + k.id);
      if (row) row.classList.toggle("active", k.id === selected);
    });
    const lab = $("#colorWheelLabel");
    const info = KEYS.find((k) => k.id === selected);
    if (lab && info) lab.textContent = "Color wheel for " + info.label;
  }

  function drawWheel() {
    const canvas = $("#colorWheel");
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    const w = canvas.width, h = canvas.height, cx = w / 2, cy = h / 2, rad = Math.min(cx, cy) - 2;
    const img = ctx.createImageData(w, h);
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) {
        const dx = x - cx, dy = y - cy, dist = Math.sqrt(dx * dx + dy * dy);
        const i = (y * w + x) * 4;
        if (dist > rad) { img.data[i + 3] = 0; continue; }
        let hue = Math.atan2(dy, dx) * 180 / Math.PI;
        if (hue < 0) hue += 360;
        const sat = Math.min(1, dist / rad);
        const rgb = hsvToRgb(hue, sat, hsv.v);
        img.data[i] = rgb.r; img.data[i + 1] = rgb.g; img.data[i + 2] = rgb.b; img.data[i + 3] = 255;
      }
    }
    ctx.putImageData(img, 0, 0);
    const ang = hsv.h * Math.PI / 180;
    const mx = cx + Math.cos(ang) * hsv.s * rad;
    const my = cy + Math.sin(ang) * hsv.s * rad;
    ctx.beginPath();
    ctx.arc(mx, my, 6, 0, Math.PI * 2);
    ctx.strokeStyle = "#ffffff";
    ctx.lineWidth = 2;
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(mx, my, 7.5, 0, Math.PI * 2);
    ctx.strokeStyle = "#111111";
    ctx.lineWidth = 1;
    ctx.stroke();
    const val = $("#colorWheelValue");
    if (val) val.value = String(Math.round(hsv.v * 100));
  }

  function pickFromCanvas(ev) {
    const canvas = $("#colorWheel");
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    const x = (ev.clientX - rect.left) * (canvas.width / rect.width);
    const y = (ev.clientY - rect.top) * (canvas.height / rect.height);
    const cx = canvas.width / 2, cy = canvas.height / 2, rad = Math.min(cx, cy) - 2;
    const dx = x - cx, dy = y - cy;
    let hue = Math.atan2(dy, dx) * 180 / Math.PI;
    if (hue < 0) hue += 360;
    hsv.h = hue;
    hsv.s = Math.min(1, Math.sqrt(dx * dx + dy * dy) / rad);
    applyHsv();
  }

  function applyHsv() {
    const rgb = hsvToRgb(hsv.h, hsv.s, hsv.v);
    const hex = rgbToHex(rgb.r, rgb.g, rgb.b);
    commitColor(selected, hex, { fromWheel: true });
    drawWheel();
  }

  function commitColor(key, hex, opts = {}) {
    const norm = normalizeHex(hex);
    if (!norm) {
      setError(key, "Use a hex color like #RGB or #RRGGBB.");
      return false;
    }
    setError(key, "");
    currentSlot()[key] = norm;
    applyOverrides();
    writeLocal();
    syncRow(key, norm);
    if (!opts.fromWheel) {
      const rgb = hexToRgb(norm);
      if (rgb && key === selected) hsv = rgbToHsv(rgb.r, rgb.g, rgb.b);
      drawWheel();
    }
    queueSave();
    return true;
  }

  function queueSave() {
    saveChain = saveChain.then(saveNow, saveNow);
    return saveChain;
  }

  async function saveNow() {
    const epoch = saveEpoch;
    const lay = layoutName();
    const mode = modeName();
    const slot = Object.assign({}, ((colors[lay] || {})[mode]) || {});
    if (!Object.keys(slot).length) return;
    if (epoch !== saveEpoch) return;
    try {
      if (!ui() || !ui().api) return;
      const r = await ui().api("/api/settings", {
        method: "POST",
        body: JSON.stringify({ theme_colors: { [lay]: { [mode]: slot } } }),
      });
      if (epoch !== saveEpoch) return;
      if (r && r.theme_colors) {
        colors = r.theme_colors;
        writeLocal();
      }
    } catch (e) {
      if (ui() && ui().toast) ui().toast("Colors changed on screen, but could not be saved: " + e.message, "bad");
    }
  }

  async function resetTheme() {
    saveEpoch += 1;
    const lay = layoutName();
    const mode = modeName();
    if (colors[lay]) {
      delete colors[lay][mode];
      if (!Object.keys(colors[lay]).length) delete colors[lay];
    }
    applyOverrides();
    writeLocal();
    try {
      await saveChain;
      if (ui() && ui().api) {
        const r = await ui().api("/api/settings", {
          method: "POST",
          body: JSON.stringify({ reset_theme_colors: { layout: lay, ui_theme: mode } }),
        });
        if (r && r.theme_colors) colors = r.theme_colors;
      }
    } catch (e) {
      if (ui() && ui().toast) ui().toast("Could not reset these colors: " + e.message, "bad");
    }
    applyOverrides();
    writeLocal();
    fillForm();
  }

  async function resetAll() {
    saveEpoch += 1;
    colors = {};
    applyOverrides();
    writeLocal();
    try {
      await saveChain;
      if (ui() && ui().api) {
        const r = await ui().api("/api/settings", {
          method: "POST",
          body: JSON.stringify({ reset_theme_colors: true }),
        });
        if (r && r.theme_colors) colors = r.theme_colors || {};
      }
    } catch (e) {
      if (ui() && ui().toast) ui().toast("Could not reset colors: " + e.message, "bad");
    }
    applyOverrides();
    writeLocal();
    fillForm();
  }

  function closePanel() {
    const back = $("#colorPickerBackdrop");
    if (back) back.remove();
    panelOpen = false;
    const btn = $("#colorPickerBtn");
    if (btn) {
      btn.setAttribute("aria-expanded", "false");
      btn.focus();
    }
  }

  function openPanel() {
    if ($("#colorPickerPanel")) { closePanel(); return; }
    panelOpen = true;
    const btn = $("#colorPickerBtn");
    if (btn) btn.setAttribute("aria-expanded", "true");
    const back = document.createElement("div");
    back.id = "colorPickerBackdrop";
    back.className = "color-picker-backdrop";
    back.innerHTML =
      '<div class="color-picker-panel" id="colorPickerPanel" role="dialog" aria-modal="true" aria-labelledby="colorPickerTitle">' +
        '<h2 id="colorPickerTitle">Theme colors</h2>' +
        '<p class="cp-sub" id="colorPickerScope"></p>' +
        KEYS.map((k) =>
          '<div class="cp-row" id="themeColorRow-' + k.id + '">' +
            '<label for="themeColorHex-' + k.id + '">' + k.label + "</label>" +
            '<input class="cp-hex" id="themeColorHex-' + k.id + '" type="text" spellcheck="false" autocomplete="off" inputmode="text" aria-describedby="themeColorErr-' + k.id + '">' +
            '<input class="cp-native" id="themeColorNative-' + k.id + '" type="color" aria-label="' + k.label + ' color picker">' +
            '<p class="cp-err" id="themeColorErr-' + k.id + '" hidden></p>' +
          "</div>"
        ).join("") +
        '<div class="cp-wheel-wrap">' +
          '<canvas id="colorWheel" width="168" height="168" tabindex="0" role="slider" aria-label="Hue and saturation wheel" aria-valuetext="Use arrow keys to change hue and saturation"></canvas>' +
          '<div class="cp-wheel-side">' +
            '<div class="small" id="colorWheelLabel">Color wheel</div>' +
            '<label class="small" for="colorWheelValue">Brightness <input id="colorWheelValue" type="range" min="0" max="100" value="100"></label>' +
            '<p class="muted small">Click a color name, then use the wheel, the square picker, or type a hex value. Changes show right away.</p>' +
          "</div>" +
        "</div>" +
        '<p class="cp-contrast" id="themeColorContrast" hidden></p>' +
        '<div class="cp-actions">' +
          '<button type="button" class="btn" id="colorResetTheme">Reset this theme</button>' +
          '<button type="button" class="btn" id="colorResetAll">Reset all</button>' +
          '<button type="button" class="btn primary" id="colorPickerClose">Done</button>' +
        "</div>" +
      "</div>";
    document.body.appendChild(back);
    fillForm();
    KEYS.forEach((k) => {
      const hexInput = $("#themeColorHex-" + k.id);
      const native = $("#themeColorNative-" + k.id);
      const row = $("#themeColorRow-" + k.id);
      row.addEventListener("click", () => { selected = k.id; markSelected(); const rgb = hexToRgb(liveHex(k.id)); if (rgb) hsv = rgbToHsv(rgb.r, rgb.g, rgb.b); drawWheel(); });
      hexInput.addEventListener("focus", () => { selected = k.id; markSelected(); });
      hexInput.addEventListener("input", () => {
        const v = hexInput.value.trim();
        if (!v) { setError(k.id, "Use a hex color like #RGB or #RRGGBB."); return; }
        if (normalizeHex(v)) commitColor(k.id, v);
        else setError(k.id, "Use a hex color like #RGB or #RRGGBB.");
      });
      hexInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          commitColor(k.id, hexInput.value.trim());
        }
      });
      hexInput.addEventListener("blur", () => {
        if (!normalizeHex(hexInput.value.trim())) hexInput.value = liveHex(k.id);
        setError(k.id, "");
      });
      native.addEventListener("input", () => { selected = k.id; commitColor(k.id, native.value); });
    });
    const canvas = $("#colorWheel");
    canvas.addEventListener("pointerdown", (e) => { dragging = true; canvas.setPointerCapture(e.pointerId); pickFromCanvas(e); });
    canvas.addEventListener("pointermove", (e) => { if (dragging) pickFromCanvas(e); });
    canvas.addEventListener("pointerup", () => { dragging = false; });
    canvas.addEventListener("keydown", (e) => {
      const step = e.shiftKey ? 8 : 3;
      if (e.key === "ArrowLeft") { hsv.h = (hsv.h + 360 - step) % 360; e.preventDefault(); applyHsv(); }
      else if (e.key === "ArrowRight") { hsv.h = (hsv.h + step) % 360; e.preventDefault(); applyHsv(); }
      else if (e.key === "ArrowUp") { hsv.s = Math.min(1, hsv.s + 0.04); e.preventDefault(); applyHsv(); }
      else if (e.key === "ArrowDown") { hsv.s = Math.max(0, hsv.s - 0.04); e.preventDefault(); applyHsv(); }
    });
    $("#colorWheelValue").addEventListener("input", (e) => { hsv.v = Number(e.target.value) / 100; applyHsv(); });
    $("#colorResetTheme").onclick = () => resetTheme();
    $("#colorResetAll").onclick = () => resetAll();
    $("#colorPickerClose").onclick = () => closePanel();
    back.addEventListener("click", (e) => { if (e.target === back) closePanel(); });
    back.addEventListener("keydown", (e) => {
      if (e.key !== "Tab") return;
      const nodes = Array.from(back.querySelectorAll('button, input, canvas, [href], select, textarea, [tabindex]:not([tabindex="-1"])'))
        .filter((el) => !el.disabled && el.offsetParent !== null);
      if (!nodes.length) return;
      const first = nodes[0], last = nodes[nodes.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    });
    $("#themeColorHex-accent").focus();
  }

  function onKey(e) {
    if (!panelOpen) return;
    if (e.key === "Escape") { e.preventDefault(); closePanel(); }
  }

  function settingsCard() {
    if (!ui() || ui().state.view !== "connection") return;
    const card = $("#layoutSettings");
    if (!card || $("#themeColorSettings")) return;
    const box = document.createElement("div");
    box.id = "themeColorSettings";
    box.className = "theme-color-settings";
    box.innerHTML =
      '<div><div style="font-weight:700;font-size:14px">Theme colors</div>' +
      '<div class="muted small">If you do not like the colors, pick new ones for this layout. Hex values and a color wheel both work.</div></div>' +
      '<button type="button" class="btn" id="themeColorSettingsBtn">Change colors</button>';
    card.appendChild(box);
    $("#themeColorSettingsBtn").onclick = () => openPanel();
  }

  async function loadFromServer() {
    const local = readLocal();
    if (local) colors = local;
    applyOverrides();
    try {
      for (let i = 0; i < 100 && !(ui() && ui().api); i++) await new Promise((r) => setTimeout(r, 20));
      if (!(ui() && ui().api)) return;
      const s = await ui().api("/api/settings");
      if (s && s.theme_colors && typeof s.theme_colors === "object") {
        colors = s.theme_colors;
        writeLocal();
        applyOverrides();
        if (panelOpen) fillForm();
      }
    } catch (e) { /* keep local colors */ }
  }

  window.SCC_COLORS = {
    apply: applyOverrides,
    open: openPanel,
    refresh: () => { applyOverrides(); if (panelOpen) fillForm(); },
  };

  const bootBtn = $("#colorPickerBtn");
  if (bootBtn) bootBtn.onclick = () => openPanel();
  document.addEventListener("keydown", onKey);
  document.addEventListener("scc:rendered", () => { settingsCard(); applyOverrides(); });

  const obs = new MutationObserver(() => { applyOverrides(); if (panelOpen) fillForm(); });
  obs.observe(root, { attributes: true, attributeFilter: ["data-layout", "data-ui-theme"] });

  loadFromServer();
})();
