#!/usr/bin/env python3
# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
"""
Suncomm Control Center desktop window (v1.6.2).

Opens the app in its own window with pywebview. The pages call Python directly
through the bridge below (window.pywebview.api), so no local web server and no
local port are started.

    python3 desktop_app.py          normal start
    python3 desktop_app.py --demo   start in demo mode (example data only)

The pages are loaded from the local static folder as files.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any

HERE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import suncomm_ui as ui  # noqa: E402

APP_NAME = "Suncomm Control Center"

# Downloads the pages may ask for. Nothing else can be saved through the bridge.
DOWNLOAD_PATHS = (
    "/api/snapshot",
    "/api/keep/report",
    "/api/keep/merlin",
    "/api/diagnostics/export.json",
    "/api/diagnostics/export.md",
)


def resource_dir() -> Path:
    return HERE


def page_path() -> Path:
    return resource_dir() / "static" / "index.html"


def desktop_page_html(app: "ui.SuncommApp") -> str:
    """Return index.html with saved theme colors injected so the first paint is not the default palette."""
    html = page_path().read_text(encoding="utf-8")
    static_base = (resource_dir() / "static").resolve().as_uri()
    if not static_base.endswith("/"):
        static_base += "/"
    html = ui.inject_theme_boot(html, app.cfg)
    needle = "<head>"
    insert = needle + '\n<base href="' + static_base + '">'
    if needle in html:
        html = html.replace(needle, insert, 1)
    return html


def _filename_from(disposition: str | None, fallback: str) -> str:
    if disposition and "filename=" in disposition:
        name = disposition.split("filename=", 1)[1].strip().strip('"')
        name = os.path.basename(name)
        if name:
            return name
    return fallback


class DesktopBridge:
    """Exposed to the pages as window.pywebview.api.

    Only two methods are public: call() and download(). Everything else starts
    with an underscore so pywebview does not expose it.
    """

    def __init__(self, app: "ui.SuncommApp") -> None:
        self._app = app
        self._window = None
        self._lock = threading.Lock()
        self.opened_port = False  # stays False: the desktop window opens no port

    def call(self, method: str = "GET", path: str = "", body: Any = None) -> dict[str, Any]:
        """Run one API call and return {"status": int, "data": ...}."""
        try:
            method = str(method or "GET").upper()
            path = str(path or "")
            if not path.startswith("/api/"):
                return {"status": 404, "data": {"ok": False, "error": "Unknown route"}}
            if isinstance(body, str):
                try:
                    body = json.loads(body) if body.strip() else {}
                except ValueError:
                    return {"status": 400, "data": {"ok": False, "error": "Bad request body"}}
            with self._lock:
                rep = ui.dispatch_api(self._app, method, path, body)
            if rep.raw is not None:
                data: Any = {"ok": rep.status < 400, "text": rep.raw.decode("utf-8", errors="replace")}
            else:
                data = rep.payload
            # Make sure the answer can cross the bridge as plain JSON.
            data = json.loads(json.dumps(data, default=str))
            return {"status": int(rep.status), "data": data}
        except Exception:
            return {"status": 500, "data": {"ok": False, "error": "The app could not complete that request."}}

    def file_for(self, path: str) -> tuple[int, str, bytes, str | None]:
        """Return (status, filename, bytes, error) for a download path."""
        path = str(path or "")
        base = path.split("?", 1)[0]
        if base not in DOWNLOAD_PATHS:
            return 404, "", b"", "That file is not available."
        with self._lock:
            rep = ui.dispatch_api(self._app, "GET", path)
        if rep.status >= 400:
            err = (rep.payload or {}).get("error") if isinstance(rep.payload, dict) else None
            return rep.status, "", b"", err or "That file is not available yet."
        if rep.raw is not None:
            raw = rep.raw
        else:
            raw = json.dumps(rep.payload, indent=2).encode("utf-8")
        fallback = "suncomm-snapshot.json" if base == "/api/snapshot" else "download"
        return rep.status, _filename_from(rep.disposition, fallback), raw, None

    def download(self, path: str = "") -> dict[str, Any]:
        """Ask where to save a file, then save it. Uses the window's save dialog."""
        status, name, raw, err = self.file_for(path)
        if err:
            return {"ok": False, "status": status, "error": err}
        if self._window is None:
            return {"ok": False, "status": 500, "error": "No window to save from."}
        try:
            import webview  # local import: only needed in the desktop window

            chosen = self._window.create_file_dialog(webview.SAVE_DIALOG, save_filename=name)
        except Exception:
            return {"ok": False, "status": 500, "error": "Could not open the save dialog."}
        if not chosen:
            return {"ok": False, "cancelled": True}
        target = chosen if isinstance(chosen, str) else chosen[0]
        try:
            Path(target).write_bytes(raw)
        except OSError:
            return {"ok": False, "status": 500, "error": "Could not save the file there."}
        return {"ok": True, "status": 200, "name": os.path.basename(str(target))}


def check_gui() -> str | None:
    """Return a plain message if no desktop window toolkit is available."""
    try:
        import webview  # noqa: F401
    except Exception:
        return ("The desktop window needs pywebview. Install it with: pip install pywebview\n"
                "Or use the browser mode: python3 suncomm_ui.py --demo --port 8799")
    if sys.platform.startswith("linux"):
        try:
            import gi  # type: ignore

            try:
                gi.require_version("WebKit2", "4.1")
            except ValueError:
                gi.require_version("WebKit2", "4.0")
            return None
        except Exception:
            pass
        try:
            import qtpy  # type: ignore  # noqa: F401

            return None
        except Exception:
            return ("No desktop window toolkit was found. On Linux the window needs GTK 3 with "
                    "WebKitGTK (PyGObject), or Qt with Qt WebEngine.\n"
                    "Or use the browser mode: python3 suncomm_ui.py --demo --port 8799")
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--demo", action="store_true", help="Start in demo mode (example data)")
    parser.add_argument("--check", action="store_true", help="Check that the desktop window can start, then exit")
    args = parser.parse_args(argv)

    problem = check_gui()
    if args.check:
        print(problem or "Desktop window toolkit found.")
        return 1 if problem else 0
    if problem:
        print(problem, file=sys.stderr)
        return 2

    import webview

    app = ui.SuncommApp(force_demo=args.demo)
    bridge = DesktopBridge(app)
    window = webview.create_window(
        APP_NAME,
        html=desktop_page_html(app),
        js_api=bridge,
        width=1280,
        height=860,
        min_size=(380, 600),
        background_color="#151515",
    )
    bridge._window = window
    webview.start()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
