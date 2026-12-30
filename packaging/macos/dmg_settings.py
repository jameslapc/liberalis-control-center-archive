# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
"""dmgbuild settings for a headless, styled Liberalis Control Center disk image.

dmgbuild loads this file with exec(), so module path globals are unavailable.
Paths come from the environment that packaging/build.py sets.
"""
from __future__ import annotations

import os

APP_NAME = "Liberalis Control Center.app"

application = os.environ["SUNCOMM_DMG_APP"]
appname = APP_NAME

format = "UDZO"
filesystem = "HFS+"
compression_level = 9

files = [application]
extra_names = []
for extra in os.environ.get("SUNCOMM_DMG_EXTRAS", "").split(os.pathsep):
    if extra:
        files.append(extra)
        extra_names.append(os.path.basename(extra))
symlinks = {"Applications": "/Applications"}
# Notice files stay on the volume, but Finder lays out every visible item.
# Leaving them visible puts icons below the background and forces a scrollbar.
hide = extra_names

icon = os.environ["SUNCOMM_DMG_VOLUME_ICON"]
background = os.environ["SUNCOMM_DMG_BACKGROUND"]

# window_rect height is the full Finder frame. The CI runner title bar is 32 pt,
# so a 660x400 background needs a 432 pt window or the icon view scrolls.
window_rect = ((200, 120), (660, 432))
default_view = "icon-view"
icon_size = 128
text_size = 13
icon_locations = {
    APP_NAME: (160, 200),
    "Applications": (500, 200),
}
# Do not hide the .app extension: that writes FinderInfo onto the signed bundle
# and breaks codesign --verify --deep --strict.
hide_extensions = []
show_status_bar = False
show_tab_view = False
show_toolbar = False
show_pathbar = False
show_sidebar = False
