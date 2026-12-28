#!/usr/bin/env python3
# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
"""PyInstaller entry point for Suncomm Control Center.

Starts the desktop window by default. --browser (or a missing window toolkit)
opens the local browser mode on 127.0.0.1 instead.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _strip_flag(argv: list[str], flag: str) -> tuple[bool, list[str]]:
    found = flag in argv
    return found, [a for a in argv if a != flag]


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    want_browser, args = _strip_flag(args, "--browser")
    want_port = any(a == "--port" or a.startswith("--port=") for a in args)

    if want_browser or want_port:
        import suncomm_ui as ui

        ui_args = list(args)
        if "--open" not in ui_args:
            ui_args.append("--open")
        return ui.main(ui_args)

    import desktop_app

    if "--check" in args:
        rc = desktop_app.main(args)
        if rc == 0:
            return 0
        page = desktop_app.page_path()
        if page.is_file():
            print("Desktop window toolkit not found; browser mode is available.")
            return 0
        return rc

    rc = desktop_app.main(args)
    if rc == 2 and "--check" not in args:
        print(
            "Desktop window toolkit not found; opening browser mode instead.",
            file=sys.stderr,
        )
        import suncomm_ui as ui

        ui_args = ["--open"]
        if "--demo" in args:
            ui_args.append("--demo")
        return ui.main(ui_args)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
