# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""Colours, fonts, scaling and icons for the native window. No Windows APIs, no browser."""
from __future__ import annotations

import math
import re
import sys
import tkinter as tk
import tkinter.font as tkfont

from PIL import Image, ImageChops, ImageDraw, ImageTk

import nat_icons

PALETTES = {
    "dark": dict(bg="#17181b", panel="#1f2125", panel2="#272a30", raised="#2e323a", line="#353a43", fg="#e8e9ec",
                 muted="#98a0ad", accent="#3b82f6", accent_fg="#ffffff", danger="#ef4444", ok="#22c55e",
                 tile="#232c3f", tile_fg="#5b8def"),
    "light": dict(bg="#f4f5f7", panel="#ffffff", panel2="#eef0f3", raised="#e4e7ec", line="#d5d9e0", fg="#1b1e24",
                  muted="#646d7c", accent="#3b82f6", accent_fg="#ffffff", danger="#ef4444", ok="#22c55e",
                  tile="#c9d8f4", tile_fg="#3b82f6"),
}
CAT_COLOR = {"Tools": "#3b82f6", "Movies": "#a855f7", "Music": "#ec4899", "Pictures": "#22c55e", "Documents": "#f59e0b",
             "Disk Images": "#14b8a6", "Archives": "#78716c", "Other": "#64748b"}
CAT_ICON = {"Tools": "tool", "Movies": "video", "Music": "music", "Pictures": "image", "Documents": "doc",
            "Disk Images": "box", "Archives": "box", "Other": "file"}


class Theme:
    """Holds the current palette and the pixel scale; every widget reads colours from here."""

    def __init__(self, root: tk.Tk, name: str = "dark"):
        self.root = root
        self.name = name if name in PALETTES else "dark"
        self.c = dict(PALETTES[self.name])
        try:
            self.scale = max(1.0, root.winfo_fpixels("1i") / 96.0)
        except Exception:
            self.scale = 1.0
        fam = "Segoe UI" if sys.platform == "win32" else ("SF Pro Text" if sys.platform == "darwin" else "DejaVu Sans")
        names = set(tkfont.families(root))
        for cand in ("Segoe UI", "Inter", "SF Pro Text", "Helvetica Neue", "Noto Sans", "Cantarell", "DejaVu Sans"):
            if cand in names:
                fam = cand
                break
        self.family = fam
        mono = "Consolas" if sys.platform == "win32" else "Menlo" if sys.platform == "darwin" else "DejaVu Sans Mono"
        for cand in ("Cascadia Mono", "Consolas", "Menlo", "DejaVu Sans Mono", "Liberation Mono"):
            if cand in names:
                mono = cand
                break
        self.mono = mono
        self._fonts: dict = {}
        self._icons: dict = {}

    def px(self, n: float) -> int:
        return int(round(n * self.scale))

    def font(self, size: int = 10, weight: str = "normal", mono: bool = False) -> tkfont.Font:
        key = (size, weight, mono)
        f = self._fonts.get(key)
        if f is None:
            f = tkfont.Font(root=self.root, family=self.mono if mono else self.family, size=size, weight=weight)
            self._fonts[key] = f
        return f

    def set(self, name: str) -> None:
        self.name = name if name in PALETTES else "dark"
        self.c = dict(PALETTES[self.name])
        self._icons.clear()

    # -- icons ----------------------------------------------------------------- #
    def icon(self, name: str, size: int = 20, color: str | None = None) -> ImageTk.PhotoImage:
        color = color or self.c["fg"]
        key = (name, size, color)
        img = self._icons.get(key)
        if img is None:
            img = ImageTk.PhotoImage(icon_image(name, self.px(size), color), master=self.root)
            self._icons[key] = img
        return img


# --------------------------------------------------------------------------- #
# A small SVG path reader (M L H V C S Q A Z, absolute and relative) for the icons
# --------------------------------------------------------------------------- #
_TOK = re.compile(r"[MmLlHhVvCcSsQqTtAaZz]|-?(?:\d+\.?\d*|\.\d+)(?:e-?\d+)?")


def _arc_points(x0, y0, rx, ry, rot, large, sweep, x, y, steps=20):
    if rx == 0 or ry == 0:
        return [(x, y)]
    phi = math.radians(rot)
    cp, sp = math.cos(phi), math.sin(phi)
    dx, dy = (x0 - x) / 2, (y0 - y) / 2
    x1, y1 = cp * dx + sp * dy, -sp * dx + cp * dy
    rx, ry = abs(rx), abs(ry)
    lam = x1 * x1 / (rx * rx) + y1 * y1 / (ry * ry)
    if lam > 1:
        s = math.sqrt(lam)
        rx, ry = rx * s, ry * s
    num = rx * rx * ry * ry - rx * rx * y1 * y1 - ry * ry * x1 * x1
    den = rx * rx * y1 * y1 + ry * ry * x1 * x1
    co = math.sqrt(max(0, num / den)) if den else 0
    if large == sweep:
        co = -co
    cx1, cy1 = co * rx * y1 / ry, -co * ry * x1 / rx
    cx, cy = cp * cx1 - sp * cy1 + (x0 + x) / 2, sp * cx1 + cp * cy1 + (y0 + y) / 2

    def ang(ux, uy, vx, vy):
        a = math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)
        return a
    t1 = ang(1, 0, (x1 - cx1) / rx, (y1 - cy1) / ry)
    dt = ang((x1 - cx1) / rx, (y1 - cy1) / ry, (-x1 - cx1) / rx, (-y1 - cy1) / ry)
    if not sweep and dt > 0:
        dt -= 2 * math.pi
    elif sweep and dt < 0:
        dt += 2 * math.pi
    pts = []
    for i in range(1, steps + 1):
        t = t1 + dt * i / steps
        ex, ey = rx * math.cos(t), ry * math.sin(t)
        pts.append((cp * ex - sp * ey + cx, sp * ex + cp * ey + cy))
    return pts


def parse_path(d: str) -> list[list[tuple[float, float]]]:
    toks = _TOK.findall(d)
    i, cmd = 0, ""
    x = y = sx = sy = 0.0
    lcx = lcy = None
    subs: list[list] = []
    cur: list = []

    def num():
        nonlocal i
        v = float(toks[i])
        i += 1
        return v

    def flag():
        # arc flags may be glued to the next number ("a1 1 0 01.5 2")
        nonlocal i
        t = toks[i]
        if len(t) > 1 and t[0] in "01" and not t.startswith("0."):
            toks[i] = t[1:]
            return int(t[0])
        i += 1
        return int(float(t))

    def cubic(p0, p1, p2, p3, n=14):
        out = []
        for k in range(1, n + 1):
            t = k / n
            u = 1 - t
            out.append((u ** 3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t ** 3 * p3[0],
                        u ** 3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t ** 3 * p3[1]))
        return out
    while i < len(toks):
        if toks[i].isalpha():
            cmd = toks[i]
            i += 1
            if cmd in "Zz":
                if cur:
                    subs.append(cur)
                cur = []
                x, y = sx, sy
                lcx = lcy = None
                continue
        rel = cmd.islower()
        c = cmd.upper()
        if c == "M":
            nx, ny = num(), num()
            if rel:
                nx, ny = x + nx, y + ny
            if cur:
                subs.append(cur)
            cur = [(nx, ny)]
            x, y, sx, sy = nx, ny, nx, ny
            cmd = "l" if rel else "L"
            lcx = lcy = None
        elif c == "L":
            nx, ny = num(), num()
            if rel:
                nx, ny = x + nx, y + ny
            cur.append((nx, ny))
            x, y = nx, ny
            lcx = lcy = None
        elif c == "H":
            nx = num()
            x = x + nx if rel else nx
            cur.append((x, y))
            lcx = lcy = None
        elif c == "V":
            ny = num()
            y = y + ny if rel else ny
            cur.append((x, y))
            lcx = lcy = None
        elif c == "C":
            a = [num() for _ in range(6)]
            if rel:
                a = [a[0] + x, a[1] + y, a[2] + x, a[3] + y, a[4] + x, a[5] + y]
            cur += cubic((x, y), (a[0], a[1]), (a[2], a[3]), (a[4], a[5]))
            lcx, lcy = a[2], a[3]
            x, y = a[4], a[5]
        elif c == "S":
            a = [num() for _ in range(4)]
            if rel:
                a = [a[0] + x, a[1] + y, a[2] + x, a[3] + y]
            c1 = (2 * x - lcx, 2 * y - lcy) if lcx is not None else (x, y)
            cur += cubic((x, y), c1, (a[0], a[1]), (a[2], a[3]))
            lcx, lcy = a[0], a[1]
            x, y = a[2], a[3]
        elif c == "Q":
            a = [num() for _ in range(4)]
            if rel:
                a = [a[0] + x, a[1] + y, a[2] + x, a[3] + y]
            p0, p1, p2 = (x, y), (a[0], a[1]), (a[2], a[3])
            c1 = (p0[0] + 2 / 3 * (p1[0] - p0[0]), p0[1] + 2 / 3 * (p1[1] - p0[1]))
            c2 = (p2[0] + 2 / 3 * (p1[0] - p2[0]), p2[1] + 2 / 3 * (p1[1] - p2[1]))
            cur += cubic(p0, c1, c2, p2)
            x, y = a[2], a[3]
            lcx = lcy = None
        elif c == "A":
            rx, ry, rot = num(), num(), num()
            large, sweep = flag(), flag()
            nx, ny = num(), num()
            if rel:
                nx, ny = x + nx, y + ny
            cur += _arc_points(x, y, rx, ry, rot, large, sweep, nx, ny)
            x, y = nx, ny
            lcx = lcy = None
        else:
            i += 1
    if cur:
        subs.append(cur)
    return subs


def icon_image(name: str, size: int, color: str) -> Image.Image:
    ss = 8
    big = size * ss
    mask = Image.new("L", (big, big), 0)
    k = big / 24.0
    for sub in parse_path(nat_icons.PATHS.get(name, "")):
        if len(sub) < 3:
            continue
        m = Image.new("L", (big, big), 0)
        ImageDraw.Draw(m).polygon([(px * k, py * k) for px, py in sub], fill=255)
        mask = ImageChops.logical_xor(mask.convert("1"), m.convert("1")).convert("L")      # even-odd: holes stay open
    mask = mask.resize((size, size), Image.LANCZOS)
    out = Image.new("RGBA", (size, size), color)
    out.putalpha(mask)
    return out


def rounded(im: Image.Image, radius: int) -> Image.Image:
    im = im.convert("RGBA")
    ss = 3
    m = Image.new("L", (im.width * ss, im.height * ss), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, im.width * ss - 1, im.height * ss - 1), radius=radius * ss, fill=255)
    m = m.resize(im.size, Image.LANCZOS)
    a = ImageChops.multiply(im.getchannel("A"), m)
    im.putalpha(a)
    return im


def tile_image(size: tuple[int, int], radius: int, bg: str) -> Image.Image:
    ss = 3
    w, h = size
    m = Image.new("L", (w * ss, h * ss), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, w * ss - 1, h * ss - 1), radius=radius * ss, fill=255)
    m = m.resize(size, Image.LANCZOS)
    out = Image.new("RGBA", size, bg)
    out.putalpha(m)
    return out
