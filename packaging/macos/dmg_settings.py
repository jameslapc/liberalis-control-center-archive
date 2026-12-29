# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
"""dmgbuild settings for a headless, styled Suncomm Control Center disk image.

dmgbuild loads this file with exec(), so module path globals are unavailable.
Paths come from the environment that packaging/build.py sets.
"""
from __future__ import annotations

import os

APP_NAME = "Suncomm Control Center.app"

application = os.environ["SUNCOMM_DMG_APP"]
appname = APP_NAME

format = "UDZO"
filesystem = "HFS+"
compression_level = 9

files = [application]
for extra in os.environ.get("SUNCOMM_DMG_EXTRAS", "").split(os.pathsep):
    if extra:
        files.append(extra)
symlinks = {"Applications": "/Applications"}

icon = os.environ["SUNCOMM_DMG_VOLUME_ICON"]
background = os.environ["SUNCOMM_DMG_BACKGROUND"]

# Window size is in points and matches the 660x400 background plus title bar.
window_rect = ((200, 120), (660, 428))
default_view = "icon-view"
icon_size = 128
text_size = 13
icon_locations = {
    APP_NAME: (160, 210),
    "Applications": (500, 210),
}
# Do not hide the .app extension: that writes FinderInfo onto the signed bundle
# and breaks codesign --verify --deep --strict.
hide_extensions = []
show_status_bar = False
show_tab_view = False
show_toolbar = False
show_pathbar = False
show_sidebar = False
