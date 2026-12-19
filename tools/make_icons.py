#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""
Draws the program's icons and writes them to nat_icons.py:   python tools/make_icons.py        (python tools/make_icons.py --check
tells you whether nat_icons.py matches this drawing).

The family: a 24 x 24 grid with 2-unit lines, round ends and soft corners for the outline icons, and solid rounded shapes for
the transport and state icons (play, pause, heart, star, pin...). Every icon is built here from circles, arcs, rounded
rectangles and straight lines, then turned into one filled outline (nat_theme fills it with even-odd), so the program itself
needs no drawing library. Only this script needs `pip install shapely`.

Edit an icon below, run the script, look at the result in the program. (Shapes drawn here use y pointing down, like the screen.)
"""
from __future__ import annotations

import math
import os
import sys

try:
    from shapely import affinity
    from shapely.geometry import LineString, Point, Polygon
    from shapely.ops import unary_union
except ImportError:
    sys.exit("This script needs shapely:  pip install shapely   (the program itself does not)")



W = 2.0            # the line weight of the whole family
Q = 16             # segments per quarter circle while drawing (the export is simplified afterwards)


def stroke(g, w=W):
    return g.buffer(w / 2, quad_segs=Q, cap_style="round", join_style="round")


def U(*gs):
    return unary_union([g for g in gs if g is not None and not g.is_empty])


def line(*pts):
    return LineString(pts)


def arc(cx, cy, r, a0, a1, n=64):
    """Points on a circle, angles in degrees, increasing angle goes clockwise on screen (y down)."""
    pts = []
    for i in range(n + 1):
        a = math.radians(a0 + (a1 - a0) * i / n)
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return LineString(pts)


def ring(cx, cy, r):
    return arc(cx, cy, r, 0, 360, 96)


def disc(cx, cy, r):
    return Point(cx, cy).buffer(r, quad_segs=Q)


def rrect(x, y, w, h, r):
    r = min(r, min(w, h) / 2 - 0.02)          # a radius of exactly half the width would collapse the shape to nothing
    g = Polygon([(x, y), (x + w, y), (x + w, y + h), (x, y + h)]).buffer(-r, join_style="mitre").buffer(r, quad_segs=Q)
    assert not g.is_empty, ("empty rrect", x, y, w, h, r)
    return g


def rrect_line(x, y, w, h, r):
    return LineString(list(rrect(x, y, w, h, r).exterior.coords))


def soft(points, r):
    """A filled polygon with every corner rounded to radius r."""
    p = Polygon(points)
    g = p.buffer(-r, join_style="mitre").buffer(r, quad_segs=Q)
    assert not g.is_empty, ("empty soft shape", points, r)
    return g


def soft_line(points, r):
    return LineString(list(soft(points, r).exterior.coords))


def fillet(points, r, n=14):
    """An open polyline whose inner corners are rounded with radius r."""
    pts = [tuple(map(float, p)) for p in points]
    out = [pts[0]]
    for i in range(1, len(pts) - 1):
        p0, p1, p2 = pts[i - 1], pts[i], pts[i + 1]
        v1 = (p0[0] - p1[0], p0[1] - p1[1]); v2 = (p2[0] - p1[0], p2[1] - p1[1])
        l1 = math.hypot(*v1); l2 = math.hypot(*v2)
        u1 = (v1[0] / l1, v1[1] / l1); u2 = (v2[0] / l2, v2[1] / l2)
        ang = math.acos(max(-1, min(1, u1[0] * u2[0] + u1[1] * u2[1])))
        t = r / math.tan(ang / 2)
        t = min(t, l1 / 2, l2 / 2)
        rr = t * math.tan(ang / 2)
        a = (p1[0] + u1[0] * t, p1[1] + u1[1] * t); b = (p1[0] + u2[0] * t, p1[1] + u2[1] * t)
        bis = (u1[0] + u2[0], u1[1] + u2[1]); bl = math.hypot(*bis)
        bis = (bis[0] / bl, bis[1] / bl)
        c = (p1[0] + bis[0] * rr / math.sin(ang / 2), p1[1] + bis[1] * rr / math.sin(ang / 2))
        a0 = math.atan2(a[1] - c[1], a[0] - c[0]); a1 = math.atan2(b[1] - c[1], b[0] - c[0])
        d = a1 - a0
        while d > math.pi: d -= 2 * math.pi
        while d < -math.pi: d += 2 * math.pi
        for k in range(n + 1):
            aa = a0 + d * k / n
            out.append((c[0] + rr * math.cos(aa), c[1] + rr * math.sin(aa)))
    out.append(pts[-1])
    return LineString(out)


def head(tip, direction_deg, size=3.0, spread=42):
    """An open arrow head (two strokes meeting at the tip) pointing along direction_deg."""
    pts = []
    for s in (+1, -1):
        a = math.radians(direction_deg + 180 + s * spread)
        pts.append((tip[0] + size * math.cos(a), tip[1] + size * math.sin(a)))
    return LineString([pts[0], tip, pts[1]])


def bez(p0, p1, p2, p3, n=48):
    pts = []
    for i in range(n + 1):
        t = i / n; m = 1 - t
        pts.append((m**3 * p0[0] + 3 * m * m * t * p1[0] + 3 * m * t * t * p2[0] + t**3 * p3[0],
                    m**3 * p0[1] + 3 * m * m * t * p1[1] + 3 * m * t * t * p2[1] + t**3 * p3[1]))
    return pts


def rot(g, deg, origin=(12, 12)):
    return affinity.rotate(g, deg, origin=origin)


def mirror_x(g):
    return affinity.scale(g, xfact=-1, yfact=1, origin=(12, 12))


# ------------------------------------------------------------------ export
def _fmt(v):
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _ring_path(coords, tol):
    pts = list(coords)[:-1]
    out = []
    for x, y in pts:
        q = (round(x, 2), round(y, 2))
        if not out or q != out[-1]:
            out.append(q)
    if len(out) < 3:
        return ""
    s = f"M{_fmt(out[0][0])} {_fmt(out[0][1])}"
    px, py = out[0]
    rel = []
    for x, y in out[1:]:
        rel.append(f"{_fmt(round(x - px, 2))} {_fmt(round(y - py, 2))}")
        px, py = x, y
    return s + "l" + " ".join(rel).replace(" -", "-") + "z"


def to_path(g, tol=0.02):
    g = g.simplify(tol, preserve_topology=True)
    polys = [g] if isinstance(g, Polygon) else [p for p in getattr(g, "geoms", []) if isinstance(p, Polygon)]
    parts = []
    for p in polys:
        if p.area < 0.02:
            continue
        parts.append(_ring_path(p.exterior.coords, tol))
        for hole in p.interiors:
            parts.append(_ring_path(hole.coords, tol))
    return "".join(x for x in parts if x)


I = {}

# ---- plain strokes -----------------------------------------------------------------------------------------
I["add"] = stroke(U(line((12, 5), (12, 19)), line((5, 12), (19, 12))))
I["close"] = stroke(U(line((6.2, 6.2), (17.8, 17.8)), line((17.8, 6.2), (6.2, 17.8))))
I["check"] = stroke(line((5, 12.6), (10, 17.4), (19, 7)))
I["back"] = stroke(U(line((19, 12), (5.2, 12)), line((11.2, 5.8), (5.2, 12), (11.2, 18.2))))
I["menu"] = stroke(U(line((4.5, 6.5), (19.5, 6.5)), line((4.5, 12), (19.5, 12)), line((4.5, 17.5), (19.5, 17.5))))
I["dots"] = U(disc(12, 5.2, 2.0), disc(12, 12, 2.0), disc(12, 18.8, 2.0))
I["list"] = U(disc(5.3, 6.5, 1.5), disc(5.3, 12, 1.5), disc(5.3, 17.5, 1.5),
              stroke(U(line((10, 6.5), (19.5, 6.5)), line((10, 12), (19.5, 12)), line((10, 17.5), (19.5, 17.5)))))
I["search"] = stroke(U(ring(10.6, 10.6, 6.2), line((15.3, 15.3), (19.8, 19.8))))
I["zoomin"] = stroke(U(ring(10.6, 10.6, 6.2), line((15.3, 15.3), (19.8, 19.8)), line((7.9, 10.6), (13.3, 10.6)), line((10.6, 7.9), (10.6, 13.3))))
I["info"] = U(stroke(ring(12, 12, 8.6)), disc(12, 7.9, 1.15), stroke(line((12, 11.2), (12, 16.4))))
I["download"] = stroke(U(line((12, 4.2), (12, 15.2)), line((7.2, 10.6), (12, 15.4), (16.8, 10.6)),
                         fillet([(5, 15.8), (5, 19.8), (19, 19.8), (19, 15.8)], 2.2)))
I["full"] = stroke(U(fillet([(4.5, 9.6), (4.5, 4.5), (9.6, 4.5)], 1.2), fillet([(14.4, 4.5), (19.5, 4.5), (19.5, 9.6)], 1.2),
                     fillet([(19.5, 14.4), (19.5, 19.5), (14.4, 19.5)], 1.2), fillet([(9.6, 19.5), (4.5, 19.5), (4.5, 14.4)], 1.2)))
I["grid"] = U(rrect(3.6, 3.6, 7.2, 7.2, 2.2), rrect(13.2, 3.6, 7.2, 7.2, 2.2), rrect(3.6, 13.2, 7.2, 7.2, 2.2), rrect(13.2, 13.2, 7.2, 7.2, 2.2))
I["dock"] = U(stroke(rrect_line(3.2, 5, 17.6, 14, 2.6)), rrect(11.8, 10.4, 6.4, 5.8, 1.4))

# ---- containers --------------------------------------------------------------------------------------------
_page = [(5.6, 3), (13.6, 3), (18.4, 8), (18.4, 21), (5.6, 21)]
_page_line = soft_line(_page, 2.2)
_fold = fillet([(13.4, 3.4), (13.4, 8.6), (18, 8.6)], 1.2)
I["file"] = stroke(U(_page_line, _fold))
I["doc"] = stroke(U(_page_line, _fold, line((9, 13), (15, 13)), line((9, 16.8), (13.2, 16.8))))
I["folder"] = stroke(soft_line([(3, 5.4), (9.4, 5.4), (11.6, 8), (21, 8), (21, 19.6), (3, 19.6)], 2.2))
I["box"] = stroke(U(rrect_line(3.2, 4.4, 17.6, 4.8, 1.7), soft_line([(4.8, 9.2), (19.2, 9.2), (19.2, 20), (4.8, 20)], 2.2), line((9.6, 13.6), (14.4, 13.6))))
I["image"] = U(stroke(rrect_line(3.4, 4.4, 17.2, 15.2, 2.6)), disc(8.6, 9.6, 1.6),
               stroke(line((4.6, 18.4), (9.6, 13.4), (13, 16.8), (15.6, 14.2), (19.4, 18.4))))
I["video"] = U(stroke(rrect_line(3.2, 6.4, 12.8, 11.2, 2.7)), soft([(17.4, 10.3), (20.8, 8), (20.8, 16), (17.4, 13.7)], 0.9))
I["slideshow"] = U(stroke(rrect_line(3.2, 4.4, 17.6, 15.2, 2.7)), soft([(10, 8.7), (10, 15.3), (15.4, 12)], 0.9))
I["trash"] = stroke(U(line((4.5, 7), (19.5, 7)), fillet([(9.4, 7), (9.4, 4.2), (14.6, 4.2), (14.6, 7)], 1.1),
                      fillet([(6.4, 7.4), (7.4, 18.4), (16.6, 18.4), (17.6, 7.4)], 2.1), line((9.9, 11.2), (9.9, 15.2)), line((14.1, 11.2), (14.1, 15.2))))
I["open"] = stroke(U(fillet([(10.6, 5), (5, 5), (5, 19), (19, 19), (19, 13.4)], 2.4), line((11.4, 12.6), (19.4, 4.6)), line((14.2, 4.6), (19.4, 4.6), (19.4, 9.8))))

# ---- solid glyphs ------------------------------------------------------------------------------------------
I["play"] = soft([(6.2, 4.2), (6.2, 19.8), (20.2, 12)], 2.0)
I["pause"] = U(rrect(5.6, 4.4, 4.4, 15.2, 1.7), rrect(14.0, 4.4, 4.4, 15.2, 1.7))
I["next"] = U(soft([(4.4, 5), (4.4, 19), (16.2, 12)], 1.6), rrect(17.2, 5, 3.2, 14, 1.55))
I["prev"] = mirror_x(I["next"])
I["eject"] = U(soft([(12, 3.8), (20.6, 15), (3.4, 15)], 1.8), rrect(3.4, 17.6, 17.2, 3.2, 1.55))


def heart(scale=1.0, cx=12, cy=12.4):
    pts = []
    for i in range(200):
        t = 2 * math.pi * i / 200
        x = 16 * math.sin(t) ** 3
        y = -(13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t))
        pts.append((cx + x * 0.585 * scale, cy + y * 0.585 * scale))
    return Polygon(pts)


I["heart"] = heart(1.04, 12, 12.5)
I["heart0"] = stroke(LineString(list(heart(0.93, 12, 12.7).exterior.coords)))


def star():
    cx, cy, R, r = 12, 13.1, 10.3, 4.6
    pts = []
    for i in range(10):
        a = math.radians(-90 + i * 36)
        rr = R if i % 2 == 0 else r
        pts.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
    return soft(pts, 1.15)


I["star"] = star()


# ---- sound and playback ------------------------------------------------------------------------------------
def note_head(cx, cy):
    return rot(affinity.scale(disc(cx, cy, 2.75), 1.18, 0.88, origin=(cx, cy)), -22, (cx, cy))


I["music"] = U(note_head(7.1, 17.5), note_head(16.5, 15.4),
               stroke(U(line((9.6, 17.0), (9.6, 6.4)), line((19.0, 14.9), (19.0, 4.3))), 1.9),
               soft([(9.6, 6.4), (19.0, 4.3), (19.0, 8.5), (9.6, 10.6)], 0.5))

_spk = soft([(3.0, 9.0), (7.0, 9.0), (12.8, 4.2), (12.8, 19.8), (7.0, 15.0), (3.0, 15.0)], 1.3)
I["volume"] = U(_spk, stroke(arc(12.6, 12, 4.9, -46, 46)), stroke(arc(11.8, 12, 9.0, -46, 46)))
I["mute"] = U(_spk, stroke(U(line((16.4, 9.2), (21.2, 14.8)), line((21.2, 9.2), (16.4, 14.8)))))

I["queue"] = U(stroke(U(line((4.2, 6.5), (15.6, 6.5)), line((4.2, 11.5), (15.6, 11.5)), line((4.2, 16.5), (9.6, 16.5)))),
               soft([(14.6, 13.4), (14.6, 20.6), (20.8, 17)], 0.9))

# refresh: an almost-complete circle with an arrow head where it ends
_r_end = 330
_tip = (12 + 7.6 * math.cos(math.radians(_r_end)), 12 + 7.6 * math.sin(math.radians(_r_end)))
_dir = _r_end + 90                       # direction of travel at the end of a clockwise arc
I["refresh"] = stroke(U(arc(12, 12, 7.6, 25, _r_end), head(_tip, _dir, 3.4, 45)))

_rep_a = fillet([(4.4, 12.6), (4.4, 6.2), (18.2, 6.2)], 2.6)
_rep_b = fillet([(19.6, 11.4), (19.6, 17.8), (5.8, 17.8)], 2.6)
_rep = U(_rep_a, head((18.8, 6.2), 0, 3.2, 48), _rep_b, head((5.2, 17.8), 180, 3.2, 48))
I["repeat"] = stroke(_rep)
I["repeat1"] = U(stroke(_rep), stroke(line((10.7, 10.7), (12.6, 9.3), (12.6, 14.7)), 1.7))

_sa = bez((7.4, 7.6), (11.8, 7.6), (11.8, 16.4), (16.2, 16.4))
_sb = bez((7.4, 16.4), (11.8, 16.4), (11.8, 7.6), (16.2, 7.6))
_la = stroke(U(line((3.8, 7.6), *_sa), line(*_sa[-1:], (18.6, 16.4)), head((19.4, 16.4), 0, 3.0, 48)))
_lb = stroke(U(line((3.8, 16.4), *_sb), line(*_sb[-1:], (18.6, 7.6)), head((19.4, 7.6), 0, 3.0, 48)))
I["shuffle"] = U(_la, _lb.difference(stroke(U(line((3.8, 7.6), *_sa), line(*_sa[-1:], (18.6, 16.4))), W + 2.0)))

# ---- objects -----------------------------------------------------------------------------------------------
_pin = U(rrect(6.8, 2.6, 10.4, 3.2, 1.6), soft([(8.8, 5.6), (15.2, 5.6), (16.0, 12.2), (8.0, 12.2)], 1.0),
         rrect(5.4, 11.8, 13.2, 3.0, 1.5), stroke(line((12, 14.4), (12, 21.4)), 1.9))
I["pin"] = rot(_pin, 40)

_wr_head = disc(12, 7.2, 5.0).difference(U(rrect(10.0, 0.5, 4.0, 7.8, 2.0)))
_wr = U(_wr_head, rrect(10.0, 9.6, 4.0, 11.6, 2.0), soft([(8.6, 7.4), (15.4, 7.4), (14.2, 11.6), (9.8, 11.6)], 1.2))
I["tool"] = rot(_wr.difference(disc(12, 18.6, 0.95)), 40)

_pc = U(soft([(9.2, 3.2), (14.8, 3.2), (14.8, 16), (12, 21.2), (9.2, 16)], 1.4))
_pc_line = LineString(list(_pc.exterior.coords))
I["edit"] = rot(stroke(U(_pc_line, line((9.2, 7.4), (14.8, 7.4)), line((9.2, 16), (14.8, 16)))), 40)

ORDER = ["play", "pause", "next", "prev", "shuffle", "repeat", "repeat1", "eject", "volume", "mute", "music", "queue", "slideshow",
         "heart", "heart0", "star", "pin", "folder", "file", "doc", "box", "image", "video", "trash", "open", "download", "edit",
         "tool", "info", "search", "zoomin", "refresh", "full", "dock", "grid", "list", "menu", "dots", "add", "close", "check", "back"]


def generate() -> dict[str, str]:
    assert sorted(ORDER) == sorted(I), sorted(set(ORDER) ^ set(I))
    return {name: to_path(I[name]) for name in ORDER}


def module_text(paths: dict[str, str]) -> str:
    lines = [
        "# SPDX-License-Identifier: GPL-3.0-or-later",
        "# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.",
        '"""The icons: 24 x 24 filled outlines drawn for this program (outline icons with 2-unit round-ended lines, solid shapes for the',
        "transport and state icons). GENERATED by tools/make_icons.py from simple geometry: change the drawing there and run",
        '`python tools/make_icons.py`, not this file. nat_theme fills them (even-odd) in any colour and size."""',
        "PATHS = {",
    ]
    lines += [f' "{name}": "{path}",' for name, path in paths.items()]
    lines.append("}")
    return "\n".join(lines) + "\n"


def main() -> int:
    target = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "nat_icons.py")
    text = module_text(generate())
    if "--check" in sys.argv:
        with open(target, encoding="utf-8") as f:
            same = f.read() == text
        print("nat_icons.py matches the drawing" if same else "nat_icons.py is OUT OF DATE: run  python tools/make_icons.py")
        return 0 if same else 1
    with open(target, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    print(f"wrote {target}: {len(text) // 1024} KB, {len(ORDER)} icons")
    return 0


if __name__ == "__main__":
    sys.exit(main())
