# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""The screens: Tools, Files, Photos, Videos, Music, Documents and Search (the native counterpart of views.js)."""
from __future__ import annotations

import os

import usb_lib
import nat_widgets as W
from nat_data import fmt_date, human_size, kind as kind_of
from nat_theme import CAT_COLOR, CAT_ICON

TILE_PX = {"S": 104, "M": 144, "L": 208}
SORTS = {
    "music": [("", "Order"), ("title", "Title"), ("artist", "Artist"), ("album", "Album"), ("time", "Length"), ("mtime", "Date added")],
    "media": [("date", "Date taken"), ("name", "Name"), ("size", "Size")],
    "files": [("name", "Name"), ("mtime", "Modified"), ("size", "Size")],
}
TOOLS_OPEN: set = set()          # expanded Tools sections (forgotten when the program restarts)


def setp(app, k, v):
    app.svc.set_prefs({k: v})


def kind_icon(it) -> str:
    if it.category == "Tools":
        return "tool"
    return {"audio": "music", "image": "image", "video": "video"}.get(kind_of(it)) or CAT_ICON.get(it.category, "file")


# --------------------------------------------------------------------------- #
# little controls in the header
# --------------------------------------------------------------------------- #
def controls(app, o, vs, rerender):
    T = app.T
    out = []
    if not o.get("noSort"):
        sorts = SORTS.get(o.get("kind"), SORTS["files"])

        def pick(v):
            setp(app, vs["pk"], {"k": v, "r": vs["rev"]})
            rerender()
        out.append(lambda p: W.Dropdown(p, T, sorts, vs["key"], pick, tip="Sort by"))

        def flip():
            setp(app, vs["pk"], {"k": vs["key"], "r": not vs["rev"]})
            rerender()
        out.append(lambda p: W.Btn(p, T, text="↓" if vs["rev"] else "↑", kind="small", command=flip, tip="Ascending / descending"))
    if not o.get("fixedMode"):
        def mode(v):
            setp(app, "mode:" + o["name"], v)
            rerender()
        out.append(lambda p: W.Seg(p, T, [("list", None, "list", "List"), ("grid", None, "grid", "Grid")], vs["mode"], mode))
        if vs["mode"] == "grid":
            def size(v):
                setp(app, "size", v)
                rerender()
            out.append(lambda p: W.Seg(p, T, [(z, z, None, "Size " + z) for z in ("S", "M", "L")], vs["size"], size))
    return out


def view_state(app, o):
    pk = "sort:" + o["name"]
    s = app.pref(pk) or {"k": o.get("defKey"), "r": bool(o.get("defRev"))}
    return {"mode": o.get("fixedMode") or app.pref("mode:" + o["name"], o.get("defMode", "list")), "key": s.get("k"), "rev": bool(s.get("r")),
            "size": app.pref("size", "S"), "pk": pk}


# --------------------------------------------------------------------------- #
# drawing single cells
# --------------------------------------------------------------------------- #
def _heart(S, app, it, x, y, w):
    T = S.T
    sz = T.px(17)
    fav = app.data.st(it)["fav"]
    S.create_image(x + w - T.px(6) - sz, y + T.px(6), image=T.icon("heart" if fav else "heart0", 17, "#ec4899" if fav else "#ffffff"), anchor="nw", tags="cell")


def _check(S, app, it, x, y, w, h):
    T, c = S.T, S.T.c
    if it.rel in app.sel:
        S.cv.create_rectangle(x + 1, y + 1, x + w - 1, y + h - 1, outline=c["accent"], width=3, tags="cell")
        r = T.px(11)
        S.cv.create_oval(x + T.px(6), y + T.px(6), x + T.px(6) + 2 * r, y + T.px(6) + 2 * r, fill=c["accent"], outline="", tags="cell")
        S.create_image(x + T.px(6) + r, y + T.px(6) + r, image=T.icon("check", 14, "#ffffff"), tags="cell")


def draw_tile(S, app, it, x, y, w, h, i, o):
    """A square thumbnail tile (photos, videos, music covers, tools)."""
    T, c = S.T, S.T.c
    kind = kind_of(it)
    tool = it.category == "Tools" or o.get("tool")
    label = o.get("labels") or tool
    cap_h = T.px(34) if label else 0
    bh = h - cap_h
    hidden = it.rel in app.data.hidset
    if tool:
        S.create_image(x, y, image=app.img.tile(w, bh, T.px(10), c["tile"]), anchor="nw", tags="cell")
        img = app.loader.tool_icon(it, T.px(48))
        if img:
            S.create_image(x + w // 2, y + bh // 2, image=img, tags="cell")
        else:
            S.create_image(x + w // 2, y + bh // 2, image=T.icon("tool", 34, c["tile_fg"]), tags="cell")
    else:
        px = max(64, -(-w // 8) * 8)
        im = app.loader.get(it, px, T.px(10))
        S.create_image(x, y, image=app.img.tile(w, bh, T.px(10), c["panel2"]), anchor="nw", tags="cell")
        if im is not None and (im.width() == px):
            S.create_image(x + (w - im.width()) // 2, y + (bh - im.height()) // 2, image=im, anchor="nw", tags="cell")
        else:
            S.create_image(x + w // 2, y + bh // 2, image=T.icon(kind_icon(it), 30, CAT_COLOR.get(it.category, "#64748b")), tags="cell")
        if kind == "video":
            S.create_image(x + T.px(8), y + bh - T.px(8), image=T.icon("play", 16, "#ffffff"), anchor="sw", tags="cell")
    if it.category != "Tools" and app.data.st(it)["fav"]:
        _heart(S, app, it, x, y, w)
    if hidden:
        S.cv.create_rectangle(x, y, x + w, y + bh, outline=c["line"], dash=(3, 3), tags="cell")
    if tool:
        pinned = app.data.is_pinned(it)
        pz = T.px(24)
        S.create_image(x + w - pz - T.px(3), y + T.px(3), image=T.icon("pin", 16, c["accent"] if pinned else c["muted"]), anchor="nw", tags="cell")
        S.sub(x + w - pz - T.px(6), y, x + w, y + pz + T.px(6), "pin", it)
        alts = getattr(it, "alts", None)
        if alts:
            t = f"+{len(alts)}"
            f = T.font(8, "bold")
            tw = f.measure(t) + T.px(10)
            S.rrect(x + T.px(5), y + T.px(5), x + T.px(5) + tw, y + T.px(21), T.px(8), fill=c["accent"], outline="")
            S.create_text(x + T.px(5) + tw // 2, y + T.px(13), text=t, fill="#fff", font=f, tags="cell")
            S.sub(x + T.px(5), y + T.px(5), x + T.px(5) + tw, y + T.px(21), "alts", it)
    if kind in ("image", "video", "audio") and it.category != "Tools":
        S.sub(x + w - T.px(30), y, x + w, y + T.px(30), "fav", it)
    _check(S, app, it, x, y, w, bh)
    if label:
        f = T.font(9)
        name = app.data.title(it) if kind == "audio" else it.name
        S.create_text(x + T.px(2), y + bh + T.px(3), text=S.ellipsize(name, f, w - 4), fill=c["fg"] if not hidden else c["muted"], font=f, anchor="nw", tags="cell")
        sub = app.data.sub(it) if kind == "audio" else (f"Resume at {usb_lib.fmt_time(app.data.st(it)['pos'])}" if kind == "video" and app.data.st(it)["pos"] else "")
        if sub:
            f2 = T.font(8)
            S.create_text(x + T.px(2), y + bh + T.px(18), text=S.ellipsize(sub, f2, w - 4), fill=c["muted"], font=f2, anchor="nw", tags="cell")


def draw_row(S, app, it, x, y, w, h, i, o):
    T, c = S.T, S.T.c
    kind = kind_of(it)
    cur = app.player.cur is not None and app.player.cur.rel == it.rel
    hidden = it.rel in app.data.hidset
    if it.rel in app.sel:
        S.cv.create_rectangle(x, y, x + w, y + h, fill=c["raised"], outline="", tags="cell")
    elif i % 2:
        S.cv.create_rectangle(x, y, x + w, y + h, fill=c["panel"], outline="", tags="cell")
    ic = min(T.px(32), h - T.px(8))                # the thumbnail slot: always smaller than the row
    ix, iy = x + T.px(8), y + (h - ic) // 2
    img = None
    if kind in ("image", "audio", "video"):
        img = app.loader.get(it, ic, T.px(5))        # made at the slot's own size, so it can never spill over the text
        if img is not None and img.width() != ic:
            img = None
    elif it.category == "Tools":
        img = app.loader.tool_icon(it, ic)
    if img is not None:
        S.create_image(ix + (ic - img.width()) // 2, iy + (ic - img.height()) // 2, image=img, anchor="nw", tags="cell")
    else:
        S.create_image(ix + ic // 2, iy + ic // 2, image=T.icon(kind_icon(it), 20, CAT_COLOR.get(it.category, "#64748b")), tags="cell")
    right = x + w - T.px(10)
    f, f2 = T.font(10), T.font(8)
    fg = c["accent"] if cur else (c["muted"] if hidden else c["fg"])
    kind_o = o.get("kind")
    if it.category != "Tools":
        fav = app.data.st(it)["fav"]
        S.create_image(right - T.px(8), y + h // 2, image=T.icon("heart" if fav else "heart0", 16, "#ec4899" if fav else c["muted"]), tags="cell")
        S.sub(right - T.px(20), y, right + T.px(6), y + h, "fav", it)
        right -= T.px(34)
    if it.category == "Tools":
        pinned = app.data.is_pinned(it)
        S.create_image(right - T.px(8), y + h // 2, image=T.icon("pin", 16, c["accent"] if pinned else c["muted"]), tags="cell")
        S.sub(right - T.px(20), y, right + T.px(6), y + h, "pin", it)
        right -= T.px(34)
        alts = getattr(it, "alts", None)
        if alts:
            t = f"+{len(alts)}"
            tw = f2.measure(t) + T.px(12)
            S.rrect(right - tw, y + h // 2 - T.px(9), right, y + h // 2 + T.px(9), T.px(9), fill=c["accent"], outline="")
            S.create_text(right - tw // 2, y + h // 2, text=t, fill="#fff", font=f2, tags="cell")
            S.sub(right - tw, y, right, y + h, "alts", it)
            right -= tw + T.px(8)
    if kind_o == "music":
        m = app.data.meta(it)
        if m.get("length"):
            S.create_text(right, y + h // 2, text=usb_lib.fmt_time(m["length"]), fill=c["muted"], font=f, anchor="e", tags="cell")
        right -= T.px(60)
        alb = m.get("album") or ""
        aw = int(w * 0.22)
        if alb and w > T.px(520):
            S.create_text(right - aw, y + h // 2, text=S.ellipsize(alb, f, aw - 6), fill=c["muted"], font=f, anchor="w", tags="cell")
            right -= aw + T.px(8)
        title = app.data.title(it)
        sub = m.get("artist") or ""
    elif kind_o == "tools":
        title = it.name
        sub = (os.path.dirname(it.rel) or "") + (f"   ·   also in {len(it.alts)} other place{'s' if len(it.alts) != 1 else ''}" if getattr(it, "alts", None) else "")
    else:
        if w > T.px(560):
            d = fmt_date(app.data.tdate(it) if kind in ("image", "video") else it.mtime)
            S.create_text(right, y + h // 2, text=d, fill=c["muted"], font=f, anchor="e", tags="cell")
            right -= T.px(88)
            S.create_text(right, y + h // 2, text=human_size(it.size), fill=c["muted"], font=f, anchor="e", tags="cell")
            right -= T.px(84)
            S.create_text(right, y + h // 2, text=it.category, fill=c["muted"], font=f, anchor="e", tags="cell")
            right -= T.px(110)
        title = it.name
        why = (o.get("why") or {}).get(it.rel)
        sub = (os.path.dirname(it.rel) or "") + (f"   ·   matched on {why}" if why else "")
    tx = ix + ic + T.px(12)
    avail = right - tx - T.px(10)
    if sub:
        S.create_text(tx, y + h // 2 - T.px(8), text=S.ellipsize(title, f, avail), fill=fg, font=f, anchor="w", tags="cell")
        S.create_text(tx, y + h // 2 + T.px(9), text=S.ellipsize(sub, f2, avail), fill=c["muted"], font=f2, anchor="w", tags="cell")
    else:
        S.create_text(tx, y + h // 2, text=S.ellipsize(title, f, avail), fill=fg, font=f, anchor="w", tags="cell")
    if it.rel in app.sel:
        S.cv.create_rectangle(x, y, x + w, y + h, outline=c["accent"], width=2, tags="cell")


# --------------------------------------------------------------------------- #
# blocks for a list of items
# --------------------------------------------------------------------------- #
def items_blocks(app, items, o, blocks, head=True):
    """Adds the heading controls and the grid/list of `items` to `blocks`."""
    vs = view_state(app, o)
    data = app.data
    rerender = lambda: app.render(keep_scroll=False)
    if vs["key"]:
        lst = data.sort(items, vs["key"], vs["rev"])
    else:
        lst = items[::-1] if vs["rev"] else list(items)
    app.view_list = lst
    dn = data.dup_note(o["dupCat"]) if o.get("dupCat") else ""
    n = f"{len(lst)} item{'' if len(lst) == 1 else 's'}"
    sub = dn if o.get("noCount") else (n + (" · " + dn if dn else ""))
    if head:
        app.set_head(o.get("title", ""), sub, *(list(o.get("extra", [])) + controls(app, o, vs, rerender)))
    if not lst:
        blocks.append(W.Message(o.get("empty", "Nothing here yet.")))
        return vs
    ctx = {"list": lst, "removeFrom": o.get("removeFrom"), "kind": o.get("kind")}
    if vs["mode"] == "grid":
        tp = TILE_PX.get(vs["size"], 144)
        label = bool(o.get("labels"))
        th = tp + (34 if label else 0)
        last = None
        group: list = []

        def flush():
            if group:
                blocks.append(W.Cells(list(group), lambda S, it, x, y, w, h, i: draw_tile(S, app, it, x, y, w, h, i, o), tp, th, 10, ctx=ctx))
        for it in lst:
            if o.get("timeline") and vs["key"] == "date":
                import datetime
                d = datetime.datetime.fromtimestamp(data.tdate(it))
                mk_ = (d.year, d.month)
                if mk_ != last:
                    flush()
                    group.clear()
                    last = mk_
                    blocks.append(W.Heading(d.strftime("%B %Y"), size=11, pad=10))
            group.append(it)
        flush()
    else:
        blocks.append(W.Cells(lst, lambda S, it, x, y, w, h, i: draw_row(S, app, it, x, y, w, h, i, o), row_h=44, ctx=ctx))
    return vs


def play_buttons(app, items):
    T = app.T
    return [lambda p: W.Btn(p, T, text="Play", icon="play", kind="primary", size=15, command=lambda: app.player.play_list(items, 0)),
            lambda p: W.Btn(p, T, text="Shuffle", icon="shuffle", kind="small", size=15, command=lambda: app.player.play_shuffled(items))]


# --------------------------------------------------------------------------- #
# click handling
# --------------------------------------------------------------------------- #
def on_click(app, block, idx, e):
    ctx = block.ctx or {}
    if "custom" in ctx:
        ctx["custom"](idx, e)
        return
    it = block.items[idx]
    lst = ctx.get("list") or [it]
    ctrl, shift = bool(e.state & 0x4), bool(e.state & 0x1)
    if ctrl:
        app.toggle_sel(it)
        return
    if shift and app.anchor:
        rels = [i.rel for i in lst]
        if app.anchor in rels:
            a, b = rels.index(app.anchor), rels.index(it.rel)
            app.sel.update(rels[min(a, b):max(a, b) + 1])
            app.update_selbar()
            app.surface.invalidate()
            return
    if app.sel:
        app.toggle_sel(it)
        return
    app.open_item(it, lst)


def on_context(app, block, idx, e):
    ctx = block.ctx or {}
    if "menu" in ctx:
        W.popup(app, e.x_root, e.y_root, ctx["menu"](idx))
        return
    if "custom" in ctx:
        return
    it = block.items[idx]
    if len(app.sel) > 1 and it.rel in app.sel:
        W.popup(app, e.x_root, e.y_root, app.bulk_menu([app.data.byrel[r] for r in app.sel if r in app.data.byrel]))
        return
    rf = ctx.get("removeFrom")
    W.popup(app, e.x_root, e.y_root, app.item_menu(it, {"list": ctx.get("list"), "removeFrom": rf(it) if rf else None}))


def on_sub(app, tag, it, e):
    if tag == "fav":
        app.data.toggle_fav(it)
    elif tag == "pin":
        app.viewers.toggle_pin(app, it)
    elif tag == "alts":
        dir_of = lambda x: os.path.dirname(x.rel) or "(top folder)"
        W.popup(app, e.x_root, e.y_root, [(f"Run from {dir_of(x)}", lambda x=x: app.viewers.launch_item(app, x)) for x in [it] + list(it.alts)])


# --------------------------------------------------------------------------- #
# the views
# --------------------------------------------------------------------------- #
def collapse_tools(lst):
    by: dict = {}
    for i in lst:
        i.alts = []
        by.setdefault(i.name.lower(), []).append(i)
    out = []
    for g in by.values():
        g.sort(key=lambda i: (-i.mtime, len(i.rel)))
        if len(g) > 1:
            g[0].alts = g[1:]
        out.append(g[0])
    return out


def view_tools(app, seg):
    T, d = app.T, app.data
    tools = collapse_tools(d.items_of("Tools") + [i for i in d.hid if i.category == "Tools"])
    mode = app.pref("mode:tools", "grid")
    app.view_list = tools
    app.set_head("Tools", f"{len(tools)} program{'' if len(tools) == 1 else 's'}",
                 lambda p: W.Btn(p, T, text="Rescan", icon="refresh", kind="small", size=15, command=lambda: (app.core.rescan(True, True), app.toast("Scanning…"))),
                 lambda p: W.Seg(p, T, [("list", None, "list", "List"), ("grid", None, "grid", "Grid")], mode, lambda v: (setp(app, "mode:tools", v), app.render())))
    blocks: list = []
    groups = app.pref("groups", {})
    if isinstance(groups, dict) and groups:
        blocks.append(W.Heading("Launch groups", upper=True, size=9))
        gl = [(n, [r for r in v if isinstance(r, str)]) for n, v in groups.items() if isinstance(v, list) and v]

        def gdraw(S, g, x, y, w, h, i):
            S.create_image(x + T.px(10), y + h // 2, image=T.icon("play", 16, T.c["accent"]), anchor="w", tags="cell")
            S.create_text(x + T.px(34), y + h // 2, text=f"{g[0]}  ({len(g[1])})", fill=T.c["fg"], font=T.font(10), anchor="w", tags="cell")
        blocks.append(W.Cells(gl, gdraw, row_h=34, ctx={"custom": lambda i, e: app.viewers.launch_group(app, gl[i][0]),
                                                      "menu": lambda i: [("Delete group", lambda: app.viewers.delete_group(app, gl[i][0]))]}))
    o = {"kind": "tools", "name": "tools_cells", "tool": True, "labels": True}

    def section(items):
        ctx = {"list": items, "kind": "tools"}
        if mode == "list":
            return W.Cells(items, lambda S, it, x, y, w, h, i: draw_row(S, app, it, x, y, w, h, i, o), row_h=48, ctx=ctx)
        return W.Cells(items, lambda S, it, x, y, w, h, i: draw_tile(S, app, it, x, y, w, h, i, o), 124, 118, 12, ctx=ctx)

    def fold(key, title, items):
        op = key in TOOLS_OPEN

        def toggle():
            (TOOLS_OPEN.discard if key in TOOLS_OPEN else TOOLS_OPEN.add)(key)
            app.render(keep_scroll=True)
        blocks.append(W.Heading(title, count=len(items), fold=toggle, open_=op, size=11, pad=8))
        if op:
            blocks.append(section(items))
    blocks.append(W.Heading("Pinned", upper=True, size=9))
    if d.pins:
        blocks.append(section(d.pins))
    else:
        blocks.append(W.Message("Nothing pinned yet. Open “All tools” below and click the pin on the programs you use most.", pad=12, size=10))
    recent = [d.byrel[r] for r in app.core.recents if r in d.byrel][:12]
    if recent:
        fold("recent", "Recent", recent)
    if tools:
        fold("all", "All tools", sorted(tools, key=lambda i: i.name.lower()))
    else:
        blocks.append(W.Message("No programs found yet.\nPut programs in the Tools folder next to this launcher, or edit launcher.json."))
    app.surface.set_blocks(blocks)


def view_photos(app, seg):
    d, T = app.data, app.T
    sub = seg[0] if seg else "timeline"
    pills = [("timeline", "Timeline"), ("albums", "Albums"), ("favorites", "Favorites")]
    photos = [i for i in d.items_of("Pictures") if kind_of(i) == "image"]
    blocks: list = []
    base = {"kind": "media", "defKey": "date", "defRev": True, "defMode": "grid", "timeline": True}
    if sub == "albums" and len(seg) > 1:
        return collection_detail(app, "photos", "albums", seg[1], "palbum")
    app.set_pills(pills, sub, "photos")
    if sub == "albums":
        cols = d.cols_of("palbum")
        app.set_head("Albums", str(len(cols)), lambda p: W.Btn(p, T, text="New album", icon="add", kind="small", size=15, command=lambda: app.viewers.new_collection(app, "palbum")))
        if not cols:
            blocks.append(W.Message("No albums yet.\nRight-click pictures and choose “Add to album”."))
        else:
            blocks.append(group_cells(app, [(c["name"], f"{len(c['items'])} pictures", next((d.byrel[r] for r in c["items"] if r in d.byrel), None), ("photos", "albums", c["id"]), c) for c in cols], "image"))
        app.surface.set_blocks(blocks)
        return
    if sub == "favorites":
        items_blocks(app, [i for i in photos if d.st(i)["fav"]], dict(base, name="photofav", title="Favorite photos", timeline=False, empty="No favorite photos yet."), blocks)
    else:
        items_blocks(app, photos, dict(base, name="photos", dupCat="Pictures", title="Photos",
                                       empty="No photos found.\nPut pictures in the Pictures folder next to this launcher."), blocks)
    app.surface.set_blocks(blocks)


def view_videos(app, seg):
    d = app.data
    sub = seg[0] if seg else "all"
    app.set_pills([("all", "All videos"), ("continue", "Continue watching"), ("favorites", "Favorites")], sub, "videos")
    vids = [i for i in d.items_of("Movies") if kind_of(i) == "video"]
    base = {"kind": "media", "defKey": "date", "defRev": True, "defMode": "grid", "labels": True}
    blocks: list = []
    if sub == "continue":
        items_blocks(app, [i for i in vids if d.st(i)["pos"] > 0], dict(base, name="vidcont", title="Continue watching", empty="Nothing in progress.\nVideos you stop partway show up here."), blocks)
    elif sub == "favorites":
        items_blocks(app, [i for i in vids if d.st(i)["fav"]], dict(base, name="vidfav", title="Favorite videos", empty="No favorite videos yet."), blocks)
    else:
        items_blocks(app, vids, dict(base, name="videos", dupCat="Movies", title="Videos", empty="No videos found.\nPut videos in the Movies folder next to this launcher."), blocks)
    app.surface.set_blocks(blocks)


def view_music(app, seg):
    d, T = app.data, app.T
    sub = seg[0] if seg else "songs"
    songs = [i for i in d.items_of("Music") if kind_of(i) == "audio"]
    pills = [("songs", "Songs"), ("albums", "Albums"), ("artists", "Artists"), ("playlists", "Playlists"),
             ("favorites", "Favorites"), ("continue", "Continue listening"), ("recent", "Recently played")]
    blocks: list = []
    if sub == "playlists" and len(seg) > 1:
        return collection_detail(app, "music", "playlists", seg[1], "playlist")
    if sub in ("albums", "artists") and len(seg) > 1:
        g = next((x for x in d.music_groups(sub) if x["key"] == seg[1]), None)
        app.set_back({"albums": "Albums", "artists": "Artists"}[sub], "music", sub)
        if not g:
            app.set_head("Not found")
            app.surface.set_blocks([W.Message("Not found.")])
            return
        items_blocks(app, g["items"], {"name": "mg", "kind": "music", "title": g["title"], "defKey": "", "fixedMode": "list", "extra": play_buttons(app, g["items"])}, blocks)
        app.surface.set_blocks(blocks)
        return
    app.set_pills(pills, sub, "music")
    if sub in ("albums", "artists"):
        gs = d.music_groups(sub)
        app.set_head({"albums": "Albums", "artists": "Artists"}[sub], str(len(gs)),
                     lambda p: W.Btn(p, T, text="Shuffle all", icon="shuffle", kind="small", size=15, command=lambda: app.player.play_shuffled(songs)))
        if not gs:
            blocks.append(W.Message("No music found."))
        else:
            blocks.append(group_cells(app, [(g["title"], (g["sub"] + " · " if g["sub"] else "") + f"{len(g['items'])} songs", d.cover_of(g["items"]), ("music", sub, g["key"]), None) for g in gs], "music"))
        app.surface.set_blocks(blocks)
        return
    if sub == "playlists":
        cols = d.cols_of("playlist")
        app.set_head("Playlists", str(len(cols)), lambda p: W.Btn(p, T, text="New playlist", icon="add", kind="small", size=15, command=lambda: app.viewers.new_collection(app, "playlist")))
        if not cols:
            blocks.append(W.Message("No playlists yet.\nRight-click a song and choose “Add to playlist”."))
        else:
            blocks.append(group_cells(app, [(c["name"], f"{len([r for r in c['items'] if r in d.byrel])} songs", next((d.byrel[r] for r in c["items"] if r in d.byrel), None), ("music", "playlists", c["id"]), c) for c in cols], "music"))
        app.surface.set_blocks(blocks)
        return
    mo = {"kind": "music", "defKey": "", "fixedMode": "list"}
    if sub == "continue":
        lst = [i for i in songs if d.st(i)["pos"] > 0]
        items_blocks(app, lst, dict(mo, name="muscont", title="Continue listening", extra=play_buttons(app, lst), empty="Nothing in progress.\nLong recordings you stop partway show up here."), blocks)
    elif sub == "favorites":
        lst = [i for i in songs if d.st(i)["fav"]]
        items_blocks(app, lst, dict(mo, name="musfav", title="Favorite songs", defKey="title", extra=play_buttons(app, lst), empty="No favorite songs yet."), blocks)
    elif sub == "recent":
        lst = sorted([i for i in songs if d.st(i)["last"]], key=lambda i: -d.st(i)["last"])[:100]
        items_blocks(app, lst, dict(mo, name="musrec", title="Recently played", noSort=True, extra=play_buttons(app, lst), empty="Nothing played yet."), blocks)
    else:
        items_blocks(app, songs, {"name": "songs", "dupCat": "Music", "kind": "music", "title": "Songs", "defKey": "title", "defMode": "list", "labels": True,
                                  "extra": play_buttons(app, songs), "empty": "No music found.\nPut music in the Music folder next to this launcher."}, blocks)
    app.surface.set_blocks(blocks)


def group_cells(app, groups, ic):
    """Tiles for albums, artists, genres, playlists: groups = [(title, sub, cover_item, route, collection)]"""
    T, c = app.T, app.T.c
    size = TILE_PX.get(app.pref("size", "S"), 144)

    def draw(S, g, x, y, w, h, i):
        title, sub, cover, route, col = g
        bh = h - T.px(40)
        S.create_image(x, y, image=app.img.tile(w, bh, T.px(10), c["panel2"]), anchor="nw", tags="cell")
        px = max(64, -(-w // 8) * 8)
        im = app.loader.get(cover, px, T.px(10)) if cover is not None else None
        if im is not None and im.width() == px:
            S.create_image(x + (w - im.width()) // 2, y + (bh - im.height()) // 2, image=im, anchor="nw", tags="cell")
        else:
            S.create_image(x + w // 2, y + bh // 2, image=T.icon(ic, 34, CAT_COLOR["Music"] if ic == "music" else CAT_COLOR["Pictures"]), tags="cell")
        S.create_text(x + 2, y + bh + T.px(4), text=S.ellipsize(title, T.font(9, "bold"), w - 4), fill=c["fg"], font=T.font(9, "bold"), anchor="nw", tags="cell")
        S.create_text(x + 2, y + bh + T.px(20), text=S.ellipsize(sub, T.font(8), w - 4), fill=c["muted"], font=T.font(8), anchor="nw", tags="cell")

    def menu(i):
        col = groups[i][4]
        return app.viewers.collection_menu(app, col) if col else []
    return W.Cells(groups, draw, size, size + 40, 10, ctx={"custom": lambda i, e: app.go(*groups[i][3]), "menu": menu})


def collection_detail(app, tab, sub, cid, typ):
    d, T = app.data, app.T
    c = d.lib.cols.get(cid)
    app.set_back("Playlists" if typ == "playlist" else "Albums", tab, sub)
    if not c:
        app.set_head("Not found")
        app.surface.set_blocks([W.Message("This " + ("playlist" if typ == "playlist" else "album") + " no longer exists.")])
        return
    items = [d.byrel[r] for r in c["items"] if r in d.byrel]
    extra = []
    music = typ == "playlist"
    if music:
        extra += play_buttons(app, items)
    extra.append(lambda p: W.Btn(p, T, text="Rename / delete…", icon="dots", kind="small", size=15,
                                 command=lambda: W.popup(app, p.winfo_rootx() + 200, p.winfo_rooty() + 40, app.viewers.collection_menu(app, c))))
    blocks: list = []
    rm = lambda it: ("Remove from this " + ("playlist" if music else "album"), lambda: app.viewers.col_remove(app, cid, [it.rel]))
    o = {"name": ("pl:" if music else "album:") + cid, "kind": "music" if music else "media", "title": c["name"], "defKey": "" if music else "date",
         "defRev": not music, "defMode": "list" if music else "grid", "fixedMode": "list" if music else None, "extra": extra,
         "empty": "This playlist is empty.\nRight-click songs and choose “Add to playlist”." if music else "This album is empty.",
         "removeFrom": lambda it: rm(it)}
    items_blocks(app, items, o, blocks)
    app.surface.set_blocks(blocks)


def view_docs(app, seg):
    d = app.data
    docs = d.items_of("Documents") + d.items_of("Archives")
    blocks: list = []
    items_blocks(app, docs, {"name": "docs", "dupCat": "Documents", "kind": "files", "title": "Documents", "defKey": "name", "fixedMode": "list",
                             "empty": "No documents found."}, blocks)
    app.surface.set_blocks(blocks)


def view_search(app, seg):
    q = "/".join(seg)
    hits = app.data.search(q)
    why = {i.rel: w for i, w in hits if w}
    blocks: list = []
    items_blocks(app, [i for i, w in hits], {"name": "search", "kind": "files", "title": f"Results for “{q}”", "defKey": "", "fixedMode": "list",
                                            "noSort": True, "why": why,
                                            "empty": "Nothing matched.\nSearch looks at file and folder names, music tags, your tags and notes, and years for photos and videos."}, blocks)
    app.surface.set_blocks(blocks)
    if app.svc.tindex:
        def work():
            return app.data.text_search(q)

        def done(res):
            if isinstance(res, Exception) or not res or app.seg != ("search", q) or not app.surface:
                return
            T, c = app.T, app.T.c
            have = {i.rel for i, w in hits}
            extra = [(i, s) for i, s in res if i.rel not in have][:60]
            if not extra:
                return
            b2 = list(blocks) + [W.Heading("Found inside documents", upper=True, size=9)]
            T = app.T

            def draw(S, pair, x, y, w, h, i):
                it, snip = pair
                S.create_image(x + T.px(8), y + h // 2, image=T.icon("doc", 20, CAT_COLOR["Documents"]), anchor="w", tags="cell")
                S.create_text(x + T.px(48), y + h // 2 - T.px(9), text=S.ellipsize(it.name, T.font(10), w - T.px(60)), fill=c["fg"], font=T.font(10), anchor="w", tags="cell")
                s = " ".join(str(snip).replace("<b>", "").replace("</b>", "").replace("\n", " ").split())
                S.create_text(x + T.px(48), y + h // 2 + T.px(9), text=S.ellipsize(s, T.font(8), w - T.px(60)), fill=c["muted"], font=T.font(8), anchor="w", tags="cell")
            b2.append(W.Cells(extra, draw, row_h=48, ctx={"custom": lambda i, e: app.open_item(extra[i][0], [extra[i][0]])}))
            app.surface.set_blocks(b2, keep_scroll=True)
        app.after_bg(work, done)


# --------------------------------------------------------------------------- #
# Files: a folder tree
# --------------------------------------------------------------------------- #
TREE = {"dirs": {}, "open": None}


def _tree_open(app) -> set:
    if TREE["open"] is None:
        TREE["open"] = set(app.pref("tree:open", [""]))
    return TREE["open"]


def _tree_dir(app, path):
    d = TREE["dirs"].get(path)
    if d is None:
        try:
            d = app.svc.dir_listing(path)
        except Exception as e:
            d = {"dirs": [], "files": [], "hid": [], "err": str(e)}
        its = []
        for f in d["files"]:
            it = app.core.find(f[0]) or app.data.byrel.get(f[0])
            if it is None:
                p = os.path.join(app.core.base, *f[0].split("/"))
                try:
                    it = app.core.make_item(p, os.stat(p))
                except OSError:
                    it = None
            if it is not None:
                app.data.byrel.setdefault(it.rel, it)
                its.append(it)
        d["items"] = its
        d["hidn"] = set(d.get("hid", []))
        TREE["dirs"][path] = d
    return d


def view_files(app, seg):
    T, c = app.T, app.T.c
    op = _tree_open(app)
    op.add("")

    def save():
        setp(app, "tree:open", sorted(op)[:200])

    def collapse():
        TREE["open"] = {""}
        save()
        app.render()

    def refresh():
        TREE["dirs"] = {}
        app.render(keep_scroll=True)
    app.set_head("Files", "", lambda p: W.Btn(p, T, text="Collapse all", kind="small", command=collapse),
                 lambda p: W.Btn(p, T, text="Refresh", icon="refresh", kind="small", size=15, command=refresh),
                 lambda p: W.Btn(p, T, text="Open in file manager", icon="open", kind="small", size=15, command=lambda: app.core.open_path(app.svc.files_root())))
    rows: list = []
    flist: list = []

    def walk(path, depth):
        d = _tree_dir(app, path)
        for name in d["dirs"]:
            sub = (path + "/" + name) if path else name
            rows.append(("dir", sub, name, depth, name in d["hidn"]))
            if sub in op:
                walk(sub, depth + 1)
        for it in d["items"]:
            rows.append(("file", it, it.name, depth, it.name in d["hidn"]))
            flist.append(it)
    walk("", 0)
    app.view_list = flist

    def draw(S, r, x, y, w, h, i):
        kind, obj, name, depth, hid = r
        ind = x + T.px(8) + depth * T.px(20)
        if i % 2:
            S.cv.create_rectangle(x, y, x + w, y + h, fill=c["panel"], outline="", tags="cell")
        fg = c["muted"] if hid else c["fg"]
        f = T.font(10)
        if kind == "dir":
            S.create_text(ind, y + h // 2, text="▾" if obj in op else "▸", fill=c["muted"], font=f, anchor="w", tags="cell")
            S.create_image(ind + T.px(20), y + h // 2, image=T.icon("folder", 18, "#f59e0b" if not hid else c["muted"]), anchor="w", tags="cell")
            S.create_text(ind + T.px(46), y + h // 2, text=S.ellipsize(name, f, w - ind - T.px(60)), fill=fg, font=f, anchor="w", tags="cell")
        else:
            it = obj
            S.create_image(ind + T.px(20), y + h // 2, image=T.icon(kind_icon(it), 18, CAT_COLOR.get(it.category, "#64748b")), anchor="w", tags="cell")
            right = x + w - T.px(10)
            if w > T.px(460):
                S.create_text(right, y + h // 2, text=fmt_date(it.mtime), fill=c["muted"], font=f, anchor="e", tags="cell")
                right -= T.px(90)
                S.create_text(right, y + h // 2, text=human_size(it.size), fill=c["muted"], font=f, anchor="e", tags="cell")
                right -= T.px(90)
            S.create_text(ind + T.px(46), y + h // 2, text=S.ellipsize(name, f, right - ind - T.px(60)), fill=fg, font=f, anchor="w", tags="cell")
            if it.rel in app.sel:
                S.cv.create_rectangle(x, y, x + w, y + h, outline=c["accent"], width=2, tags="cell")

    def click(i, e):
        r = rows[i]
        if r[0] == "dir":
            (op.discard if r[1] in op else op.add)(r[1])
            save()
            app.render(keep_scroll=True)
        else:
            if e.state & 0x4 or app.sel:
                app.toggle_sel(r[1])
            else:
                parent = os.path.dirname(r[1].rel)
                app.open_item(r[1], [x for x in flist if os.path.dirname(x.rel) == parent])

    def menu(i):
        r = rows[i]
        if r[0] == "file":
            return app.item_menu(r[1], {"list": flist})
        rel = r[1]
        base = app.svc.files_root()
        path = os.path.join(base, *rel.split("/"))
        full = app.core.cfg.rel(path).replace("\\", "/")
        return [("Open in file manager", lambda: app.core.open_path(path)),
                None,
                ("Hide this folder", lambda: app.viewers.hide_rel(app, full, r[2], True)),
                ] + ([("Unhide this folder", lambda: app.viewers.unhide_rel(app, full, r[2]))] if r[4] else [])
    blocks = [W.Cells(rows, draw, row_h=32, ctx={"custom": click, "menu": menu})]
    if not rows:
        blocks = [W.Message("This folder is empty.")]
    app.surface.set_blocks(blocks, keep_scroll=True)
