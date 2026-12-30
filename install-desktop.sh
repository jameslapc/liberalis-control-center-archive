#!/usr/bin/env bash
# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
# Adds Liberalis Control Center to the current user's application menu.
# This helper now calls the full installer. No administrator rights needed.
# Settings stay in ~/.config/liberalis-control-center.
set -euo pipefail
HERE="$(cd -P "$(dirname "$0")" && pwd)"
exec "$HERE/install.sh" "$@"
