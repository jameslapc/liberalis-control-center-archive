# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 jameslapc
"""Browser check: wrapped tab rows must not sit under the page header.

Starts demo mode, opens Passthrough at 800 and 1024 px, and asserts the
header bounding box does not intersect any tab row. Missing Playwright is a
failure, not a skip.
"""
from __future__ import annotations

import json
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import suncomm_ui as ui  # noqa: E402

try:
    from playwright import sync_api
except Exception as exc:  # pragma: no cover - import path depends on the environment
    raise RuntimeError("Playwright is required for the overlap browser test: " + str(exc)) from exc

LAYOUTS = ["classic", "merlin", "glinet", "noc", "luci"]
WIDTHS = [800, 1024]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


OVERLAP_JS = """() => {
  const header = document.querySelector('header.topbar');
  if (!header) return { error: 'missing header' };
  const headerBox = header.getBoundingClientRect();
  const links = Array.from(document.querySelectorAll('#nav a'));
  const rows = [];
  for (const a of links) {
    const r = a.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) continue;
    let row = rows.find((rw) => Math.abs(rw.top - r.top) < 4);
    if (!row) {
      row = { top: r.top, bottom: r.bottom, left: r.left, right: r.right };
      rows.push(row);
    } else {
      row.top = Math.min(row.top, r.top);
      row.bottom = Math.max(row.bottom, r.bottom);
      row.left = Math.min(row.left, r.left);
      row.right = Math.max(row.right, r.right);
    }
  }
  const intersects = (a, b) =>
    a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
  const headerRect = {
    left: headerBox.left, right: headerBox.right,
    top: headerBox.top, bottom: headerBox.bottom,
  };
  const overlappingRows = rows.filter((row) => intersects(headerRect, row));
  const toolbar = Array.from(header.querySelectorAll('button, .demo-pill, .live-pill, .layout-switch, h1'));
  const overflowing = [];
  for (const el of toolbar) {
    const r = el.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) continue;
    if (r.top < headerBox.top - 1 || r.bottom > headerBox.bottom + 1) {
      overflowing.push({
        text: (el.innerText || el.id || el.className || '').trim().slice(0, 40),
        top: r.top, bottom: r.bottom,
      });
    }
    for (const row of rows) {
      if (intersects(r, row)) {
        overflowing.push({
          text: (el.innerText || el.id || el.className || '').trim().slice(0, 40),
          overlapTabRow: true,
        });
      }
    }
  }
  return {
    header: headerRect,
    rows,
    overlappingRows,
    overflowing,
    layout: document.documentElement.getAttribute('data-layout'),
  };
}"""


class PassthroughHeaderOverlap(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.home = tempfile.mkdtemp(prefix="scc-overlap-home-")
        cls.port = free_port()
        # Serve in-process. macOS CI child processes have failed to bind the demo port.
        cls._saved = {n: getattr(ui, n) for n in ("CONFIG_DIR", "CONFIG_PATH", "VPN_BACKUP_PATH")}
        ui.CONFIG_DIR = Path(cls.home) / ".config" / "liberalis-control-center"
        ui.CONFIG_PATH = ui.CONFIG_DIR / "config.json"
        ui.VPN_BACKUP_PATH = ui.CONFIG_DIR / "vpn-previous.json"
        cls.app = ui.SuncommApp(force_demo=True)
        cls.server = ui.ThreadingHTTPServer(("127.0.0.1", cls.port), ui.make_handler(cls.app))
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.port}"
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(cls.base + "/api/status", timeout=2) as r:
                    cls.status = json.loads(r.read())
                    break
            except Exception:
                time.sleep(0.2)
        else:
            raise RuntimeError("demo server did not start")
        cls.pw = sync_api.sync_playwright().start()
        try:
            cls.browser = cls.pw.chromium.launch(headless=True)
        except Exception as first:
            try:
                cls.browser = cls.pw.chromium.launch(headless=True, channel="chrome")
            except Exception as second:
                raise RuntimeError(
                    "Playwright Chromium cannot run: " + str(first) + " / " + str(second)
                ) from second

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.browser.close()
        finally:
            cls.pw.stop()
            cls.server.shutdown()
            cls.server.server_close()
            for name, value in cls._saved.items():
                setattr(ui, name, value)

    def _open(self, width: int, layout: str):
        ctx = self.browser.new_context(viewport={"width": width, "height": 768})
        page = ctx.new_page()
        page.goto(self.base + "/#passthrough")
        page.wait_for_selector("#keepRefresh", timeout=15000)
        page.evaluate(
            """(layout) => {
                const b = document.querySelector('#layoutSwitch button[data-layout="' + layout + '"]');
                if (b) b.click();
            }""",
            layout,
        )
        page.wait_for_function(
            "(layout) => document.documentElement.getAttribute('data-layout') === layout",
            arg=layout,
            timeout=10000,
        )
        page.goto(self.base + "/#passthrough")
        page.wait_for_selector("#keepRefresh", timeout=15000)
        page.wait_for_timeout(400)
        return ctx, page

    def test_header_does_not_intersect_tab_rows(self):
        self.assertEqual(self.status.get("mode"), "demo")
        for width in WIDTHS:
            for layout in LAYOUTS:
                ctx, page = self._open(width, layout)
                try:
                    info = page.evaluate(OVERLAP_JS)
                    self.assertNotIn("error", info, f"{layout}@{width}: {info}")
                    self.assertGreater(len(info["rows"]), 0, f"{layout}@{width}: no tab rows")
                    self.assertEqual(
                        info["overlappingRows"],
                        [],
                        f"{layout}@{width}: header intersects tab rows {info}",
                    )
                    self.assertEqual(
                        info["overflowing"],
                        [],
                        f"{layout}@{width}: header/toolbar overflow or overlap {info}",
                    )
                finally:
                    ctx.close()


if __name__ == "__main__":
    unittest.main()
