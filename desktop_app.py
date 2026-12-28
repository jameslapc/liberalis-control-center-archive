#!/usr/bin/env python3
# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
"""
Suncomm Control Center desktop window.

Opens the app in its own window with pywebview. A local backend binds to
127.0.0.1 on an ephemeral port. The window loads only after that backend
answers a health check, using the port the server actually bound.

    python3 desktop_app.py          normal start
    python3 desktop_app.py --demo   start in demo mode (example data only)
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

HERE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import suncomm_ui as ui  # noqa: E402

# Keep the desktop window and the local server looking in the same place,
# including when PyInstaller unpacks the bundle into sys._MEIPASS.
HERE = ui.resource_root()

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


def window_icon_path() -> str | None:
    """Return a platform icon file for the desktop window, if one is bundled."""
    root = resource_dir()
    search = [
        root,
        root / "packaging" / "icons",
        Path(__file__).resolve().parent / "packaging" / "icons",
    ]
    if sys.platform == "win32":
        names = ("suncomm-control-center.ico", "favicon.ico")
    elif sys.platform == "darwin":
        names = ("suncomm-control-center.icns", "suncomm-control-center.png")
    else:
        names = ("suncomm-control-center.png", "favicon-32.png")
    for folder in search:
        for name in names:
            path = folder / name
            if path.is_file():
                return str(path)
            branded = folder / "static" / "brand" / name
            if branded.is_file():
                return str(branded)
    return None


def apply_linux_wm_class() -> None:
    """Make the GTK window class match StartupWMClass in the desktop entry."""
    if not sys.platform.startswith("linux"):
        return
    try:
        from gi.repository import GLib  # type: ignore

        GLib.set_prgname("SuncommControlCenter")
        GLib.set_application_name(APP_NAME)
    except Exception:
        pass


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


WEBVIEW2_CLIENT = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
WINDOWS_GUI_BACKEND = "edgechromium"


def windows_gui_backend() -> str:
    """Windows desktop windows must use EdgeChromium. MSHTML/IE is never used."""
    return WINDOWS_GUI_BACKEND


def webview2_runtime_version() -> str | None:
    """Return the installed WebView2 Runtime version, or None if it is missing."""
    if sys.platform != "win32":
        return None
    import winreg

    locations = (
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT}"),
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT}"),
        (winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT}"),
        (winreg.HKEY_CURRENT_USER, rf"Software\WOW6432Node\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT}"),
    )
    for hive, path in locations:
        try:
            with winreg.OpenKey(hive, path) as key:
                version, _typ = winreg.QueryValueEx(key, "pv")
        except OSError:
            continue
        text = str(version or "").strip()
        if text and text != "0.0.0.0":
            return text
    return None


def edgechromium_available() -> bool:
    if sys.platform != "win32":
        return False
    if not webview2_runtime_version():
        return False
    try:
        import webview.platforms.edgechromium  # noqa: F401
    except Exception:
        return False
    return True


def check_gui() -> str | None:
    """Return a plain message if no desktop window toolkit is available."""
    try:
        import webview  # noqa: F401
    except Exception:
        return ("The desktop window needs pywebview. Install it with: pip install pywebview\n"
                "Or use the browser mode: python3 suncomm_ui.py --demo --port 8799")
    if sys.platform == "win32":
        version = webview2_runtime_version()
        if not version:
            return ("The desktop window needs the Microsoft Edge WebView2 Runtime. "
                    "MSHTML / Internet Explorer is not used.\n"
                    "Install WebView2, or use the browser mode: python suncomm_ui.py --demo --port 8799")
        if not edgechromium_available():
            return ("WebView2 Runtime " + version + " is installed, but the EdgeChromium backend could not load. "
                    "MSHTML / Internet Explorer is not used.\n"
                    "Or use the browser mode: python suncomm_ui.py --demo --port 8799")
        return None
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


def start_backend(app: ui.SuncommApp, host: str = "127.0.0.1", port: int = 0) -> tuple[Any, int]:
    """Bind the local backend and return (server, bound_port)."""
    server = ui.ThreadingHTTPServer((host, port), ui.make_handler(app))
    bound = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, name="suncomm-backend", daemon=True)
    thread.start()
    return server, bound


def wait_for_backend(port: int, timeout: float = 20.0, host: str = "127.0.0.1") -> None:
    """Block until /api/status answers, or raise TimeoutError."""
    deadline = time.time() + timeout
    last = "no attempt"
    while time.time() < deadline:
        conn = None
        try:
            conn = http.client.HTTPConnection(host, port, timeout=1)
            conn.request("GET", "/api/status", headers={"Host": f"{host}:{port}"})
            resp = conn.getresponse()
            body = resp.read()
            if resp.status == 200 and body:
                return
            last = f"HTTP {resp.status}"
        except Exception as exc:
            last = f"{exc.__class__.__name__}: {exc}"
        finally:
            if conn is not None:
                conn.close()
        time.sleep(0.05)
    raise TimeoutError(f"Backend on {host}:{port} did not answer in {timeout:.0f}s ({last})")


def desktop_page_url(port: int, host: str = "127.0.0.1") -> str:
    return f"http://{host}:{port}/"


def fit_window_to_work_area(
    work_w: int,
    work_h: int,
    want_w: int = 1280,
    want_h: int = 860,
    min_w: int = 380,
    min_h: int = 600,
) -> tuple[int, int, int, int, int, int]:
    """Return width, height, min_width, min_height, x, y fitted to the work area."""
    work_w = max(1, int(work_w))
    work_h = max(1, int(work_h))
    width = min(want_w, max(1, int(work_w * 0.92)))
    height = min(want_h, max(1, int(work_h * 0.92)))
    min_w = min(min_w, width)
    min_h = min(min_h, height)
    x = max(0, (work_w - width) // 2)
    y = max(0, (work_h - height) // 2)
    return width, height, min_w, min_h, x, y


def screen_work_area() -> tuple[int, int]:
    """Return the primary monitor work area, excluding taskbars and docks."""
    if sys.platform == "win32":
        try:
            import ctypes

            class RECT(ctypes.Structure):
                _fields_ = (
                    ("left", ctypes.c_long),
                    ("top", ctypes.c_long),
                    ("right", ctypes.c_long),
                    ("bottom", ctypes.c_long),
                )

            rect = RECT()
            if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
                return max(1, rect.right - rect.left), max(1, rect.bottom - rect.top)
        except Exception:
            pass
    elif sys.platform == "darwin":
        try:
            from AppKit import NSScreen  # type: ignore

            frame = NSScreen.mainScreen().visibleFrame()
            return max(1, int(frame.size.width)), max(1, int(frame.size.height))
        except Exception:
            pass
    else:
        try:
            import gi  # type: ignore

            gi.require_version("Gdk", "3.0")
            from gi.repository import Gdk  # type: ignore

            display = Gdk.Display.get_default()
            if display is not None:
                monitor = display.get_primary_monitor() or display.get_monitor(0)
                if monitor is not None:
                    geo = monitor.get_workarea()
                    return max(1, int(geo.width)), max(1, int(geo.height))
        except Exception:
            pass
    return 1280, 860


def desktop_window_geometry() -> tuple[int, int, tuple[int, int], int, int]:
    work_w, work_h = screen_work_area()
    width, height, min_w, min_h, x, y = fit_window_to_work_area(work_w, work_h)
    return width, height, (min_w, min_h), x, y


def open_browser_fallback(demo: bool, reason: str) -> int:
    """Serve the app on 127.0.0.1 and open the default browser."""
    import webbrowser

    print(reason, file=sys.stderr)
    app = ui.SuncommApp(force_demo=demo)
    server, port = start_backend(app)
    try:
        wait_for_backend(port)
        url = desktop_page_url(port)
        print("Opening Suncomm Control Center in your browser at " + url, file=sys.stderr)
        print(url, flush=True)
        webbrowser.open(url)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            return 0
    finally:
        server.shutdown()
        server.server_close()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--demo", action="store_true", help="Start in demo mode (example data)")
    parser.add_argument("--check", action="store_true", help="Check that the desktop window can start, then exit")
    args = parser.parse_args(argv)

    problem = check_gui()
    if args.check:
        if problem:
            print(problem)
            return 1
        if sys.platform == "win32":
            print("Desktop window toolkit found. Windows backend: EdgeChromium / WebView2 "
                  + (webview2_runtime_version() or "") + ".")
        else:
            print("Desktop window toolkit found.")
        return 0
    if problem:
        return open_browser_fallback(args.demo, problem)

    import webview

    apply_linux_wm_class()
    app = ui.SuncommApp(force_demo=args.demo)
    bridge = DesktopBridge(app)
    server, port = start_backend(app)
    try:
        wait_for_backend(port)
        width, height, min_size, pos_x, pos_y = desktop_window_geometry()
        window = webview.create_window(
            APP_NAME,
            url=desktop_page_url(port),
            js_api=bridge,
            width=width,
            height=height,
            x=pos_x,
            y=pos_y,
            min_size=min_size,
            background_color="#151515",
        )
        bridge._window = window
        icon = window_icon_path()
        if sys.platform == "win32":
            if icon:
                webview.start(gui=windows_gui_backend(), icon=icon)
            else:
                webview.start(gui=windows_gui_backend())
        elif icon:
            webview.start(icon=icon)
        else:
            webview.start()
    except Exception as exc:
        server.shutdown()
        server.server_close()
        return open_browser_fallback(
            args.demo,
            "The desktop window could not start with EdgeChromium / WebView2 ("
            + str(exc) + "). MSHTML / Internet Explorer is not used.",
        )
    finally:
        try:
            server.shutdown()
            server.server_close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
