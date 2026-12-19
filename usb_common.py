# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""
usb_common.py - constants and tiny helpers shared by the launcher's modules.

Deliberately has no Tk and no third-party imports, so every module (and build_exe.py) can import it safely.
"""
from __future__ import annotations

import os
import sys

APP_NAME = "USB Launcher"
VERSION = "1.0.0"
IS_WIN = sys.platform == "win32"


def read_bundled(name: str, limit: int = 2_000_000) -> str | None:
    """Text of a bundled file (see bundled_file), or None if it isn't there."""
    p = bundled_file(name)
    if not p:
        return None
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            return f.read(limit)
    except OSError:
        return None


TRAY_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAYAAACqaXHeAAABNElEQVR42u2bQQ7CIBBF4ceNXkmvpgu9ml5Jl7oyqY"
    "nSUodhZvizL/AeH1qaNiUWa+jKay/cn+9PazC30y43FWAR+l8ZiAhfM94cDbw2DYgOP8eB6PBzPEiDF0aY/RIXRoH/"
    "xccl0HsA1+PWjgDt+L/htSVMOWFl5nslAZZi30MCrK15bQm8C1jc8TVTAGvw2hJgEV5TAqzCa0mAZXgNCbAO31oCPM"
    "C3bJfPAd5Od9LtwxN8i37gDV66P3iEl+x3IzGQw+XRZLBL2uVdgAIogAIogAIogAIogAIogAIogAI6HYetHG2ZAAqg"
    "gL57gOa7Qak95SMBa76391hTTu4BFFCIR/T4p1T4YSLiN8PfJpdLoMZWtNmfTUAUCSWOxYAe94QlEwjJxrzBVyXAQy"
    "JGeZJlSdYLhzd3Pelt/6wAAAAASUVORK5CYII=")


def bundled_file(name: str) -> str | None:
    """Path of a file that ships inside the program (LICENSE, THIRD_PARTY_NOTICES.txt, README.md), or None.

    Searched in order: next to the modules (source runs and Nuitka builds), PyInstaller's unpack folder,
    and next to the executable (where a release folder keeps its copies)."""
    here = os.path.dirname(os.path.abspath(__file__))
    spots = [here, getattr(sys, "_MEIPASS", ""), os.path.dirname(os.path.abspath(sys.argv[0] or "."))]
    for d in spots:
        p = os.path.join(d, name) if d else ""
        if p and os.path.isfile(p):
            return p
    return None


ABOUT_TEXT = (f"{APP_NAME} {VERSION}\n"
              "Copyright (C) 2026 PDA (Pendriveapps.com)\n\n"
              "Free software, licensed under the GNU General Public License, version 3 or (at your option) any later version. "
              "See the Licence tab for the terms. It comes with ABSOLUTELY NO WARRANTY, so keep backups of your files.\n\n"
              "It bundles other free software (Python, Pillow, miniaudio and more). "
              "Their licences, and where to get their source code, are listed under 'Third-party notices'.")
