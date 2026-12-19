# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""What happens when you open something: pictures, videos, documents, the details window, and the item menus."""
from __future__ import annotations

import os
import re
import time
import tkinter as tk
from tkinter import filedialog

from PIL import Image, ImageOps, ImageTk

import usb_lib
import nat_dialogs as D
import nat_player
import nat_widgets as W
from nat_data import fmt_date, human_size, kind as kind_of


# --------------------------------------------------------------------------- #
# opening things
# --------------------------------------------------------------------------- #
def launch_item(app, it, admin=False):
    def work():
        app.core.launch(it, bool(admin))

    def done(r):
        if isinstance(r, Exception):
            app.toast(f"Could not open {it.name}: {r}", err=True)
        else:
            app.toast(f"Opening {it.name}…")
            if app.seg[0] == "tools":
                app.render(keep_scroll=True)
    app.after_bg(work, done)


def open_item(app, it, lst=None):
    lst = lst or [it]
    k = kind_of(it)
    if it.category == "Tools":
        return launch_item(app, it)
    if k == "audio":
        a = [i for i in lst if kind_of(i) == "audio"]
        return app.player.play_list(a, max(0, a.index(it)) if it in a else 0)
    if k == "image":
        a = [i for i in lst if kind_of(i) == "image"]
        return PhotoViewer(app, a, a.index(it) if it in a else 0)
    if k == "video":
        a = [i for i in lst if kind_of(i) == "video"]
        return VideoViewer(app, a, a.index(it) if it in a else 0)
    if app.data.doc_kind(it) or it.ext == ".pdf":
        return DocViewer(app, it)
    return launch_item(app, it)


def toggle_pin(app, it):
    want = not app.data.is_pinned(it)
    (app.core.pin if want else app.core.unpin)(it)
    app.data.pins = list(app.core.pins)
    app.toast("Pinned to the launcher and the tray menu" if want else "Unpinned")
    app.render(keep_scroll=True)


def hide_rel(app, rel, label, is_dir=False):
    if is_dir and not D.confirm(app, "Hide folder", f"Hide the folder “{label}” and everything in it? Nothing is deleted; you can bring it back from ☰ → Hidden items.", "Hide"):
        return
    try:
        app.core.hide_rel(rel)
    except Exception as e:
        app.toast(str(e), err=True)
        return
    app.core.rescan(force=True)
    app.toast("Hidden: " + label, undo=lambda: (app.core.unhide(rel), app.core.rescan(force=True)))


def unhide_rel(app, rel, label):
    hidden = app.core.hidden_list()
    hit = rel if rel in hidden else next((e for e in sorted(hidden, key=len, reverse=True) if not re.search(r"[*?\[]", e) and rel.startswith(e.rstrip("/") + "/")), None)
    if not hit:
        app.toast("This one is hidden by a name pattern. Change it in ☰ → Hidden items.", err=True)
        D.open_hidden(app)
        return
    if hit != rel and not D.confirm(app, "Unhide folder", f"“{label}” is hidden because its folder “{hit}” is hidden. Unhide that whole folder?", "Unhide"):
        return
    app.core.unhide(hit)
    app.core.rescan(force=True)
    app.toast("Unhidden. Updating…")


def rename_item(app, it):
    name = D.prompt_text(app, "Rename", it.name, "Rename")
    if name is None or not name.strip() or name == it.name:
        return
    try:
        app.svc.do_rename(it.rel, name, False)
    except Exception as e:
        app.toast(str(e), err=True)
        return
    app.toast(f"Renamed to “{name.strip()}”")


def trash_items(app, items):
    try:
        r = app.svc.do_trash([i.rel for i in items])
    except Exception as e:
        app.toast(str(e), err=True)
        return
    if r["ids"]:
        n = r["ids"]
        app.toast(f"Moved {'“' + items[0].name + '”' if len(n) == 1 else str(len(n)) + ' files'} to the trash" + (f" ({r['failed']} failed)" if r["failed"] else ""),
                  undo=lambda: app.svc.do_restore(n))
    else:
        app.toast("Could not move to the trash (is the file in use?)", err=True)


def copy_to_pc(app, items, move):
    files = [i for i in items if i]
    if not files:
        return
    if move and not D.confirm(app, "Move to this PC", f"Copy {'“' + files[0].name + '”' if len(files) == 1 else str(len(files)) + ' files'} to this PC, then move the originals on the drive to the trash?", "Move"):
        return
    try:
        app.svc.do_copy([i.rel for i in files], move)
    except Exception as e:
        app.toast(str(e), err=True)
        return
    D.open_transfers(app)


# -- collections (playlists, albums) ---------------------------------------------- #
def new_collection(app, typ, rels=()):
    label = "playlist" if typ == "playlist" else "album"
    name = D.prompt_text(app, "New " + label, "")
    if name and name.strip():
        cid = app.data.lib.col_create(typ, name, list(rels))
        app.data.fire("state")
        app.toast(f"Created “{name.strip()}”" + (f" with {len(rels)} item{'s' if len(rels) != 1 else ''}" if rels else ""))
        app.render(keep_scroll=True)
        return cid


def col_remove(app, cid, rels):
    app.data.lib.col_remove(cid, rels)
    app.render(keep_scroll=True)


def add_to_collection(app, typ, items):
    label = "playlist" if typ == "playlist" else "album"
    cols = app.data.cols_of(typ)
    d = D.Dialog(app, "Add to " + label, 420, 420)
    if not cols:
        d.label(f"No {label}s yet.", muted=True)
    for c in cols:
        def add(c=c):
            d.close()
            app.data.lib.col_add(c["id"], [i.rel for i in items])
            app.toast(f"Added {len(items)} to “{c['name']}”")
        d.line(c["name"], f"{len(c['items'])} items", [("Add", add)])
    d.buttons(("＋ New " + label + "…", lambda: (d.close(), new_collection(app, typ, [i.rel for i in items])), ""), ("Close", d.close, "primary"))
    d.finish()


def collection_menu(app, c):
    def rename():
        n = D.prompt_text(app, "Rename", c["name"])
        if n and n.strip():
            app.data.lib.col_rename(c["id"], n)
            app.render(keep_scroll=True)

    def delete():
        if D.confirm(app, "Delete " + ("playlist" if c["type"] == "playlist" else "album"), f"Delete “{c['name']}”? The files themselves are not touched.", "Delete", True):
            app.data.lib.col_delete(c["id"])
            app.go(*app.seg[:2]) if len(app.seg) > 2 else app.render(keep_scroll=True)
    return [("Rename…", rename), ("Delete", delete)]


# -- launch groups ----------------------------------------------------------------- #
def add_to_group(app, items):
    name = D.prompt_text(app, "Save as launch group", "", "Save")
    if not name or not name.strip():
        return
    g = dict(app.pref("groups", {}) or {})
    g[name.strip()] = [i.rel for i in items if i.category == "Tools"]
    app.setpref(groups=g)
    app.toast(f"Saved launch group “{name.strip()}”")
    app.render(keep_scroll=True)


def launch_group(app, name):
    g = (app.pref("groups", {}) or {}).get(name, [])

    def work():
        for rel in g:
            it = app.core.find(rel)
            if it is not None:
                try:
                    app.core.launch(it)
                except Exception:
                    pass
                time.sleep(0.5)
    app.after_bg(work)
    app.toast(f"Starting “{name}”…")


def delete_group(app, name):
    g = dict(app.pref("groups", {}) or {})
    g.pop(name, None)
    app.setpref(groups=g)
    app.render(keep_scroll=True)


# -- menus --------------------------------------------------------------------------- #
def item_menu_items(app, it, ctx):
    d = app.data
    lst = ctx.get("list") or [it]
    k = kind_of(it)
    s = d.st(it)
    m = []
    verb = "Run" if it.category == "Tools" else "Play" if k in ("audio", "video") else "Open"
    m.append((verb, lambda: open_item(app, it, lst)))
    if k == "audio":
        m += [("Play next", lambda: app.player.enqueue([it], True)), ("Add to queue", lambda: app.player.enqueue([it], False)),
              ("Add to playlist…", lambda: add_to_collection(app, "playlist", [it]))]
    if k == "image":
        m.append(("Add to album…", lambda: add_to_collection(app, "palbum", [it])))
    if os.name == "nt" and it.category == "Tools":
        m.append(("Run as administrator", lambda: launch_item(app, it, True)))
    m.append(None)
    if it.category != "Tools":
        m.append(("Remove from favorites" if s["fav"] else "Add to favorites", lambda: d.toggle_fav(it)))
    m.append(("Show info…", lambda: show_details(app, it)))
    rf = ctx.get("removeFrom")
    if rf:
        m.append(rf)
    m.append(None)
    m.append(("Show in folder", lambda: app.core.reveal(it)))
    if it.category != "Tools" and k == "other" and d.doc_kind(it) and it.category != "Documents":
        m.append(("View as text", lambda: DocViewer(app, it, True)))
    if it.category != "Tools":
        m.append(("Open with default app", lambda: launch_item(app, it)))
    m.append(("Save a copy…", lambda: save_copy(app, it)))
    m.append(("Copy to this PC", lambda: copy_to_pc(app, [it], False)))
    if app.core.cfg.data.get("allow_delete", True):
        m.append(("Move to this PC", lambda: copy_to_pc(app, [it], True)))
    if it.category == "Tools":
        m.append(("Add to launch group…", lambda: add_to_group(app, [it])))
    if app.core.cfg.allow_rename:
        m.append(("Rename…", lambda: rename_item(app, it)))
    if it.category == "Tools":
        m.append(("Unpin from launcher" if d.is_pinned(it) else "Pin to launcher", lambda: toggle_pin(app, it)))
    m.append(("Unhide", lambda: unhide_rel(app, it.rel, it.name)) if it.rel in d.hidset else ("Hide this file", lambda: hide_rel(app, it.rel, it.name)))
    if it.category != "Tools" and "/" in it.rel:
        dr = it.rel.rsplit("/", 1)[0]
        m.append((f"Hide this folder ({dr.rsplit('/', 1)[-1]})", lambda: hide_rel(app, dr, dr, True)))
    if app.core.cfg.data.get("allow_delete", True):
        m.append(("Move to trash", lambda: trash_items(app, [it])))
    return m


def bulk_menu_items(app, items):
    d = app.data
    done = lambda fn: (lambda: (fn(), app.clear_sel()))
    audio = [i for i in items if kind_of(i) == "audio"]
    imgs = [i for i in items if kind_of(i) == "image"]
    m = []
    if audio:
        m += [("Play", done(lambda: app.player.play_list(audio, 0))), ("Play next", done(lambda: app.player.enqueue(audio, True))),
              ("Add to queue", done(lambda: app.player.enqueue(audio))), ("Add to playlist…", done(lambda: add_to_collection(app, "playlist", audio)))]
    if imgs:
        m.append(("Add to album…", done(lambda: add_to_collection(app, "palbum", imgs))))
    if any(i.category == "Tools" for i in items):
        m.append(("Save as launch group…", done(lambda: add_to_group(app, items))))
    m.append(("Copy to this PC", done(lambda: copy_to_pc(app, items, False))))
    if app.core.cfg.data.get("allow_delete", True):
        m.append(("Move to this PC", done(lambda: copy_to_pc(app, items, True))))

    def fav(v):
        for i in items:
            d.lib.update(i.rel, fav=1 if v else 0)
        d.fire("state")
        d.svc.dupes.request()
    m.append(("Add to favorites", done(lambda: fav(1))))
    m.append(("Remove from favorites", done(lambda: fav(0))))

    def hide_all():
        for i in items:
            app.core.hide_rel(i.rel)
        app.core.rescan(force=True)
        app.toast(f"Hidden {len(items)} file{'s' if len(items) != 1 else ''} (☰ → Hidden items to undo)")
    m.append(("Hide from launcher", done(hide_all)))
    if app.core.cfg.data.get("allow_delete", True):
        m.append(("Move to trash", done(lambda: trash_items(app, items))))
    return m


def save_copy(app, it):
    dest = filedialog.asksaveasfilename(parent=app.root, initialfile=it.name, title="Save a copy")
    if dest:
        import shutil
        app.after_bg(lambda: shutil.copy2(it.path, dest), lambda r: app.toast("Saved" if not isinstance(r, Exception) else str(r), err=isinstance(r, Exception)))


# --------------------------------------------------------------------------- #
# details
# --------------------------------------------------------------------------- #
def show_details(app, it):
    d = app.data
    dlg = D.SlidePanel(app, it.name if len(it.name) < 40 else it.name[:37] + "…")
    T, c = app.T, app.T.c
    m = d.meta(it)

    def draw():
        dlg.clear()
        s = d.st(it)
        top = tk.Frame(dlg.body, bg=c["panel"])
        top.pack(fill="x", pady=4)
        fav = W.Btn(top, T, text="Favorited" if s["fav"] else "Favorite", icon="heart" if s["fav"] else "heart0", kind="small", size=15,
                    command=lambda: (d.toggle_fav(it), draw()))
        fav.pack(side="left")
        for n in range(1, 6):
            b = W.Btn(top, T, icon="star", kind="icon", size=18)
            col = "#f59e0b" if n <= s["rating"] else c["muted"]
            b.configure(bg=c["panel"], image=T.icon("star", 18, col))
            b.cmd = lambda n=n: (d.set_state(it, rating=0 if s["rating"] == n else n), draw())
            b.pack(side="left", padx=1)
        rows = []
        k = kind_of(it)
        if k == "audio":
            rows += [("Title", m.get("title")), ("Artist", m.get("artist")), ("Album artist", m.get("albumartist")), ("Album", m.get("album")), ("Genre", m.get("genre")),
                     ("Year", m.get("year")), ("Track", m.get("track") or ""), ("Length", usb_lib.fmt_time(m["length"]) if m.get("length") else "")]
        rows += [("Kind", it.category), ("Size", human_size(it.size)), ("Modified", fmt_date(it.mtime))]
        if k in ("image", "video"):
            rows.append(("Date", fmt_date(d.tdate(it))))
        rows += [("Where", it.rel), ("Plays", s["plays"] or ""), ("Last played", fmt_date(s["last"]) if s["last"] else ""),
                 ("Resume at", usb_lib.fmt_time(s["pos"]) if s["pos"] else "")]
        for a, b in rows:
            if b not in ("", None):
                f = tk.Frame(dlg.body, bg=c["panel"])
                f.pack(fill="x")
                tk.Label(f, text=a, bg=c["panel"], fg=c["fg"], font=T.font(10), width=12, anchor="w").pack(side="left")
                tk.Label(f, text=str(b), bg=c["panel"], fg=c["muted"], font=T.font(10), anchor="w", justify="left", wraplength=max(T.px(160), dlg.avail - T.px(120))).pack(side="left")
        extra = tk.Frame(dlg.body, bg=c["panel"])
        extra.pack(fill="x")

        def props():
            try:
                return app.svc.props(it.rel)["sections"]
            except Exception:
                return []

        def got(secs):
            if not dlg.alive or isinstance(secs, Exception):
                return
            for title, rr in secs:
                tk.Label(extra, text=title.upper(), bg=c["panel"], fg=c["muted"], font=T.font(9, "bold"), anchor="w").pack(fill="x", pady=(T.px(12), 2))
                for a, b in rr:
                    f = tk.Frame(extra, bg=c["panel"])
                    f.pack(fill="x")
                    tk.Label(f, text=a, bg=c["panel"], fg=c["fg"], font=T.font(10), width=12, anchor="w").pack(side="left")
                    tk.Label(f, text=str(b), bg=c["panel"], fg=c["muted"], font=T.font(10), anchor="w", justify="left", wraplength=max(T.px(160), dlg.avail - T.px(120))).pack(side="left")
            dlg.finish()
        app.after_bg(props, got)
        dlg.section("Your tags and notes")
        tags = tk.Entry(dlg.body, bg=c["bg"], fg=c["fg"], insertbackground=c["fg"], bd=0, font=T.font(10), highlightthickness=1, highlightbackground=c["line"], highlightcolor=c["accent"])
        tags.insert(0, s["tags"])
        tags.pack(fill="x", ipady=T.px(5))
        notes = tk.Text(dlg.body, height=4, bg=c["bg"], fg=c["fg"], insertbackground=c["fg"], bd=0, font=T.font(10), highlightthickness=1, highlightbackground=c["line"], highlightcolor=c["accent"], wrap="word")
        notes.insert("1.0", s["notes"])
        notes.pack(fill="x", pady=(8, 0))
        tags.bind("<FocusOut>", lambda e: d.set_state(it, tags=tags.get()))
        notes.bind("<FocusOut>", lambda e: d.set_state(it, notes=notes.get("1.0", "end").rstrip("\n")))
        dlg.on_close = lambda: (d.set_state(it, tags=tags.get(), notes=notes.get("1.0", "end").rstrip("\n")) if (tags.winfo_exists() and notes.winfo_exists()) else None)
        dlg.section("Actions")
        acts = tk.Frame(dlg.body, bg=c["panel"])
        acts.pack(fill="x")
        for text, fn in [("Run" if it.category == "Tools" else "Open", lambda: open_item(app, it, [it])), ("Show in folder", lambda: app.core.reveal(it)),
                         ("Save a copy…", lambda: save_copy(app, it))]:
            W.Btn(acts, T, text=text, kind="small", command=fn).pack(side="left", padx=(0, 6), pady=2)
        acts2 = tk.Frame(dlg.body, bg=c["panel"])
        acts2.pack(fill="x")
        if app.core.cfg.allow_rename:
            W.Btn(acts2, T, text="Rename…", kind="small", command=lambda: (dlg.close(), rename_item(app, it))).pack(side="left", padx=(0, 6), pady=2)
        W.Btn(acts2, T, text="Hide this file", kind="small", command=lambda: (dlg.close(), hide_rel(app, it.rel, it.name))).pack(side="left", padx=(0, 6), pady=2)
        if app.core.cfg.data.get("allow_delete", True):
            W.Btn(acts2, T, text="Move to trash", icon="trash", kind="small", size=15, command=lambda: (dlg.close(), trash_items(app, [it]))).pack(side="left", pady=2)
        dlg.finish()
    dlg.buttons(("Close", dlg.close, "primary"))
    draw()


# --------------------------------------------------------------------------- #
# overlays (viewers that cover the window)
# --------------------------------------------------------------------------- #
class Overlay:
    def __init__(self, app, bg=None):
        self.app, self.T = app, app.T
        c = self.T.c
        if app._viewer is not None:
            app._viewer.close()
        app._viewer = self
        self.f = tk.Frame(app.root, bg=bg or c["bg"])
        self.f.place(x=0, y=0, relwidth=1, relheight=1)
        self.f.lift()
        self.bar = tk.Frame(self.f, bg=c["panel"], height=self.T.px(46))
        self.bar.pack(fill="x")
        self.bar.pack_propagate(False)
        self.alive = True
        self._kb = app.root.bind("<Key>", self._key, "+")

    def _key(self, e):
        if not self.alive or self.app.dialogs:
            return
        if isinstance(e.widget, (tk.Entry, tk.Text)) and e.keysym != "Escape":
            return
        if e.keysym == "Escape":
            self.close()
            return "break"
        return self.on_key(e)

    def on_key(self, e):
        return None

    def title(self, text):
        T, c = self.T, self.T.c
        self.title_l = tk.Label(self.bar, text=text, bg=c["panel"], fg=c["fg"], font=T.font(11, "bold"), anchor="w")
        self.title_l.pack(side="left", padx=T.px(14), fill="x", expand=True)

    def tool(self, icon, tip, fn, text=""):
        b = W.Btn(self.bar, self.T, text=text, icon=icon, kind="icon", tip=tip, command=fn)
        b.pack(side="right", padx=2)
        return b

    def close(self):
        if not self.alive:
            return
        self.alive = False
        try:
            self.app.root.unbind("<Key>", self._kb)
        except Exception:
            pass
        self.on_close()
        try:
            self.f.destroy()
        except tk.TclError:
            pass
        if self.app._viewer is self:
            self.app._viewer = None
        if self.app.surface:
            self.app.surface.invalidate()
            self.app.surface.cv.focus_set()

    def on_close(self):
        pass


class FilmStrip:
    """A slim strip of thumbnails along the bottom of a viewer: the current item is centred and highlighted, neighbours
    show either side; click one (or wheel over the strip) to jump to it."""

    def __init__(self, app, parent, lst, current, pick, bg="#111214"):
        self.app, self.T, self.lst, self.current, self.pick = app, app.T, lst, current, pick
        self.size = self.T.px(46)
        self.alive = True
        self.job = None
        self.cells: list = []
        self.cv = tk.Canvas(parent, bg=bg, height=self.size + self.T.px(12), highlightthickness=0, bd=0)
        self.cv.pack(side="bottom", fill="x")
        self.cv.bind("<Configure>", lambda e: self.draw())
        self.cv.bind("<Button-1>", self._click)
        W.bind_wheel(self.cv, lambda n: self.pick(max(0, min(len(self.lst) - 1, self.current() + (1 if n > 0 else -1)))))

    def stop(self):
        self.alive = False
        if self.job:
            try:
                self.app.root.after_cancel(self.job)
            except Exception:
                pass
            self.job = None

    def draw(self):
        if not self.alive:
            return
        T, a, cv = self.T, self.app, self.cv
        cv.delete("all")
        cur, n, size, gap = self.current(), len(self.lst), self.size, self.T.px(5)
        width = max(1, cv.winfo_width())
        step = size + gap
        half = width // (2 * step) + 1
        lo, hi = max(0, cur - half), min(n - 1, cur + half)
        missing = False
        self.cells = []
        cx, y = width // 2 - size // 2, T.px(6)
        for j in range(lo, hi + 1):
            x = cx + (j - cur) * step
            img = a.loader.get(self.lst[j], size, T.px(4))
            if img is not None and img.width() == size:
                cv.create_image(x, y, image=img, anchor="nw")
            else:
                missing = True
                cv.create_rectangle(x, y, x + size, y + size, fill="#1f2125", outline="")
            if j == cur:
                cv.create_rectangle(x - 1, y - 1, x + size, y + size, outline=T.c["accent"], width=2)
            else:
                cv.create_rectangle(x, y, x + size, y + size, fill="#000000", stipple="gray50", outline="")
            self.cells.append((x, x + size + gap, j))
        if missing and not self.job:                       # thumbnails arrive in the background: look again shortly
            self.job = a.root.after(250, self._again)

    def _again(self):
        self.job = None
        self.draw()

    def _click(self, e):
        for x0, x1, j in self.cells:
            if x0 <= e.x <= x1 and j != self.current():
                self.pick(j)
                return


class PhotoViewer(Overlay):
    def __init__(self, app, lst, index):
        super().__init__(app, "#0b0c0e")
        T, c = self.T, self.T.c
        self.lst, self.i = lst, index
        self.src = None
        self.zoom, self.ox, self.oy = 1.0, 0, 0
        self.photo = None
        self.slide = False
        self.job = None
        self.title("")
        self.tool("close", "Close (Esc)", self.close)
        self.tool("info", "Details (I)", lambda: show_details(app, self.lst[self.i]))
        self.favb = self.tool("heart0", "Favorite (F)", self.fav)
        self.playb = self.tool("slideshow", "Slideshow (Space)", self.toggle_slide)
        self.tool("zoomin", "Zoom in (+)", lambda: self.set_zoom(self.zoom * 1.25))
        self.cnt = tk.Label(self.bar, text="", bg=c["panel"], fg=c["muted"], font=T.font(10))
        self.cnt.pack(side="right", padx=8)
        self.strip = FilmStrip(app, self.f, lst, lambda: self.i, self.show) if len(lst) > 1 else None
        self.cv = tk.Canvas(self.f, bg="#0b0c0e", highlightthickness=0, bd=0)
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Configure>", lambda e: self.render())
        self.cv.bind("<ButtonPress-1>", self._press)
        self.cv.bind("<B1-Motion>", self._drag)
        self._born = time.monotonic()
        self.cv.bind("<Double-Button-1>", self._dbl)
        W.bind_wheel(self.cv, lambda n: self.set_zoom(self.zoom * (0.85 if n > 0 else 1.18)))
        self.show(index)

    def on_key(self, e):
        k = e.keysym
        if k in ("Right", "Next", "n"):
            self.step(1)
        elif k in ("Left", "Prior", "p"):
            self.step(-1)
        elif k in ("plus", "equal", "KP_Add"):
            self.set_zoom(self.zoom * 1.25)
        elif k in ("minus", "KP_Subtract"):
            self.set_zoom(self.zoom / 1.25)
        elif k == "0":
            self.set_zoom(1.0)
        elif k == "space":
            self.toggle_slide()
        elif k in ("f", "F"):
            self.fav()
        elif k in ("i", "I"):
            show_details(self.app, self.lst[self.i])
        else:
            return None
        return "break"

    def on_close(self):
        if self.job:
            self.app.root.after_cancel(self.job)
        if self.strip is not None:
            self.strip.stop()

    def fav(self):
        self.app.data.toggle_fav(self.lst[self.i])
        self.draw_fav()

    def draw_fav(self):
        on = self.app.data.st(self.lst[self.i])["fav"]
        self.favb.set(icon="heart" if on else "heart0")
        self.favb.configure(image=self.T.icon("heart" if on else "heart0", 18, "#ec4899" if on else self.T.c["fg"]))

    def step(self, d):
        self.show((self.i + d) % len(self.lst))

    def show(self, i):
        self.i = i
        it = self.lst[i]
        self.title_l.configure(text=it.name)
        self.cnt.configure(text=f"{i + 1} / {len(self.lst)}")
        self.draw_fav()
        if self.strip is not None:
            self.strip.draw()
        self.src = None
        self.zoom, self.ox, self.oy = 1.0, 0, 0
        self.cv.delete("all")
        self.cv.create_text(self.cv.winfo_width() // 2 or 200, self.cv.winfo_height() // 2 or 200, text="Loading…", fill="#888", font=self.T.font(11))
        gen = self._gen = getattr(self, "_gen", 0) + 1

        def work():
            im = Image.open(it.path)
            if im.format == "JPEG":
                im.draft("RGB", (3000, 3000))
            im = ImageOps.exif_transpose(im)
            if max(im.size) > 4200:
                im.thumbnail((4200, 4200), Image.LANCZOS)
            return im.convert("RGBA" if im.mode in ("RGBA", "LA", "P") else "RGB")

        def done(r):
            if not self.alive or gen != self._gen:
                return
            if isinstance(r, Exception):
                self.cv.delete("all")
                self.cv.create_text(self.cv.winfo_width() // 2, self.cv.winfo_height() // 2, text="This picture cannot be shown here.\nUse ‘Open with default app’ from its menu.", fill="#aaa", font=self.T.font(11), justify="center")
                return
            self.src = r
            self.cv.update_idletasks()                      # let a changed strip / window size settle before measuring
            self.render()
            self.arm()
            self.cv.after_idle(self.remeasure)
            self.cv.after(150, self.remeasure)              # and once more after the strip's thumbnails have finished laying out
        self.app.after_bg(work, done)

    def _view(self):
        """The picture area that is really visible: the canvas, but never past the window or the part of the screen that
        is free (a docked window can run under the taskbar). Measured fresh every time, never remembered."""
        cv, r = self.cv, self.app.root
        vw, vh = cv.winfo_width(), cv.winfo_height()
        try:
            _l, _t, wr, wb = self.app._work_area()
            strip = self.strip.cv.winfo_height() if self.strip is not None else 0
            vh = min(vh, wb - cv.winfo_rooty() - strip - self.T.px(2))
            vw = min(vw, r.winfo_width(), wr - cv.winfo_rootx())
        except Exception:
            pass
        return max(50, vw), max(50, vh)

    def _dbl(self, e):
        # the second click of the double-click that opened this viewer lands on its canvas: it must not zoom the picture
        if time.monotonic() - self._born < 0.8:
            return
        if len(self.lst) > 1 and (e.x < 60 or e.x > self.cv.winfo_width() - 60):
            return                      # two quick clicks on the ‹ › arrows are two "next"s, not a zoom
        self.set_zoom(1.0 if self.zoom > 1.01 else 2.5)

    def remeasure(self, _e=None):
        """Called after navigating or when the layout settles: redraw from fresh measurements."""
        if self.alive and self.src is not None:
            self.render()

    def fit(self):
        vw, vh = self._view()
        vw, vh = max(50, vw), max(50, vh)
        iw, ih = self.src.size
        return min(vw / iw, vh / ih, 1.0 if max(iw, ih) < 200 else 10.0)

    def set_zoom(self, z):
        self.zoom = max(0.2, min(12.0, z))
        if self.zoom <= 1.0:
            self.ox = self.oy = 0
        self.render()

    def render(self):
        if self.src is None:
            return
        vw, vh = self._view()
        s = self.fit() * self.zoom
        iw, ih = self.src.size
        if self.zoom <= 1.0:
            self.ox = self.oy = 0
        x0, y0 = vw / 2 + self.ox - iw * s / 2, vh / 2 + self.oy - ih * s / 2
        vx0, vy0, vx1, vy1 = max(0, x0), max(0, y0), min(vw, x0 + iw * s), min(vh, y0 + ih * s)
        self.cv.delete("all")
        if vx1 - vx0 < 2 or vy1 - vy0 < 2:
            return
        box = ((vx0 - x0) / s, (vy0 - y0) / s, (vx1 - x0) / s, (vy1 - y0) / s)
        crop = self.src.crop(tuple(int(round(v)) for v in box)).resize((max(1, int(vx1 - vx0)), max(1, int(vy1 - vy0))), Image.BILINEAR if s > 1 else Image.LANCZOS)
        self.photo = ImageTk.PhotoImage(crop, master=self.app.root)
        self.cv.create_image(int(vx0), int(vy0), image=self.photo, anchor="nw")
        if len(self.lst) > 1:
            self.cv.create_text(24, vh // 2, text="‹", fill="#ffffff", font=self.T.font(34), tags="nav")
            self.cv.create_text(vw - 24, vh // 2, text="›", fill="#ffffff", font=self.T.font(34), tags="nav")

    def _press(self, e):
        vw = self.cv.winfo_width()
        if len(self.lst) > 1 and self.zoom <= 1.0 and (e.x < 60 or e.x > vw - 60):
            self.step(-1 if e.x < 60 else 1)
            return
        self._p = (e.x, e.y, self.ox, self.oy)

    def _drag(self, e):
        if self.zoom <= 1.0 or not getattr(self, "_p", None):
            return
        self.ox = self._p[2] + e.x - self._p[0]
        self.oy = self._p[3] + e.y - self._p[1]
        self.render()

    def toggle_slide(self):
        self.slide = not self.slide
        self.playb.set(icon="pause" if self.slide else "slideshow")
        self.arm()

    def arm(self):
        if self.job:
            self.app.root.after_cancel(self.job)
            self.job = None
        if self.slide and self.alive:
            self.job = self.app.root.after(int(float(self.app.core.cfg.data.get("slideshow_seconds", 4)) * 1000), lambda: self.step(1))


class VideoViewer(Overlay):
    def __init__(self, app, lst, index):
        super().__init__(app, "#000000")
        T, c = self.T, self.T.c
        self.lst, self.i = lst, index
        self.sync = float(app.pref("av_offset", 0.0) or 0.0)       # picture/sound nudge in seconds ([ and ] keys)
        self.audio = nat_player.Audio(on_end=lambda: app.call_soon(self._audio_end))
        self.audio.set_volume(float(app.core.cfg.data.get("volume", 0.8)))
        self.audio.LATENCY = float(app.core.cfg.data.get("audio_latency_ms", self.audio.LATENCY * 1000)) / 1000.0   # launcher.json can tune it
        self.stream = None
        self.info = {}
        self.pos0 = 0.0
        self.t0 = 0.0
        self.playing = False
        self.paused_at = 0.0
        self.tick_job = None
        self.photo = None
        self.title("")
        self.tool("close", "Close (Esc)", self.close)
        self.tool("info", "Details (I)", lambda: show_details(app, self.lst[self.i]))
        self.favb = self.tool("heart0", "Favorite (F)", lambda: (app.data.toggle_fav(self.lst[self.i]), self.draw_fav()))
        self.cv = tk.Canvas(self.f, bg="#000", highlightthickness=0, bd=0)
        self.cv.pack(fill="both", expand=True)
        self.ctl = tk.Frame(self.f, bg=c["panel"])
        self.ctl.pack(fill="x", side="bottom")
        self.strip = FilmStrip(app, self.f, lst, lambda: self.i, self._pick) if len(lst) > 1 else None
        self.prevb = W.Btn(self.ctl, T, icon="prev", kind="icon", command=lambda: self.step(-1), tip="Previous (P)")
        self.prevb.pack(side="left", padx=(8, 0), pady=6)
        self.playb = W.Btn(self.ctl, T, icon="pause", kind="icon", command=self.toggle, tip="Play / pause (Space)")
        self.playb.pack(side="left")
        self.nextb = W.Btn(self.ctl, T, icon="next", kind="icon", command=lambda: self.step(1), tip="Next (N)")
        self.nextb.pack(side="left")
        self.tlab = tk.Label(self.ctl, text="0:00 / 0:00", bg=c["panel"], fg=c["muted"], font=T.font(10), width=13)
        self.tlab.pack(side="left", padx=8)
        self.synl = tk.Label(self.ctl, text="", bg=c["panel"], fg=c["muted"], font=T.font(9))
        self.synl.pack(side="left")
        self._sync_label()
        self.vol = W.Slider(self.ctl, T, 0, 100, T.px(90), on_change=lambda v: self._vol(int(v)))
        self.vol.set(int(self.audio.volume * 100))
        self.vol.pack(side="right", padx=10)
        tk.Label(self.ctl, image=T.icon("volume", 18, c["muted"]), bg=c["panel"]).pack(side="right")
        self.seek = W.Slider(self.ctl, T, 0, 1000, T.px(200), on_change=lambda v: setattr(self, "_seeking", True), on_release=self._seek_release)
        self.seek.pack(side="left", fill="x", expand=True, padx=6)
        self._seeking = False
        self.cv.bind("<Button-1>", self._click)
        self.cv.bind("<Configure>", lambda e: self._draw_nav())
        self.show(index)

    # -- previous / next arrows on the picture (like the photo viewer) ---------- #
    def _can(self, d):
        return 0 <= self.i + d < len(self.lst)

    def _draw_nav(self):
        self.cv.delete("nav")
        vw, vh = self.cv.winfo_width(), self.cv.winfo_height()
        if len(self.lst) < 2 or vw < 120:
            return
        if self._can(-1):
            self.cv.create_text(24, vh // 2, text="‹", fill="#ffffff", font=self.T.font(34), tags="nav")
        if self._can(1):
            self.cv.create_text(vw - 24, vh // 2, text="›", fill="#ffffff", font=self.T.font(34), tags="nav")
        self.cv.tag_raise("nav")

    def _click(self, e):
        vw = self.cv.winfo_width()
        if len(self.lst) > 1 and (e.x < 60 or e.x > vw - 60):
            d = -1 if e.x < 60 else 1
            if self._can(d):
                self.step(d)
            return
        self.toggle()

    # -- keys --------------------------------------------------------------- #
    def on_key(self, e):
        k = e.keysym
        if k == "space":
            self.toggle()
        elif k == "Right":
            self.seek_to(self.pos() + 10)
        elif k == "Left":
            self.seek_to(self.pos() - 10)
        elif k in ("n", "N"):
            self.step(1)
        elif k in ("p", "P"):
            self.step(-1)
        elif k in ("bracketleft", "bracketright", "braceleft", "braceright"):
            # nudge picture against sound: [ ] move it 10 ms, { } (shift) 50 ms. If the picture runs early press [ or {, if late ] or }
            step = 0.05 if k in ("braceleft", "braceright") else 0.01
            self.sync += step if k in ("bracketright", "braceright") else -step
            self.sync = round(max(-2.0, min(2.0, self.sync)), 3)
            saved = self.app.setpref(av_offset=self.sync)
            self._sync_label()
            self.app.toast(f"Picture/sound offset {int(round(self.sync * 1000)):+d} ms" + ("" if saved is not False else "  (could not be saved to the drive)"))
        elif k in ("f", "F"):
            self.app.data.toggle_fav(self.lst[self.i])
            self.draw_fav()
        elif k in ("i", "I"):
            show_details(self.app, self.lst[self.i])
        else:
            return None
        return "break"

    def _sync_label(self):
        ms = int(round(self.sync * 1000))
        self.synl.configure(text=f"sync {ms:+d} ms" if ms else "")

    def _pick(self, j):
        self._save_pos()
        self.show(j)

    def pause_if_playing(self):
        if self.playing:
            self.toggle()

    def draw_fav(self):
        on = self.app.data.st(self.lst[self.i])["fav"]
        self.favb.configure(image=self.T.icon("heart" if on else "heart0", 18, "#ec4899" if on else self.T.c["fg"]))

    def _vol(self, v):
        self.audio.set_volume(int(v) / 100.0)
        self.app.core.cfg.data["volume"] = int(v) / 100.0

    # -- playback ------------------------------------------------------------- #
    def show(self, i):
        self._stop()
        self.i = i
        it = self.lst[i]
        self.title_l.configure(text=it.name)
        self.draw_fav()
        if self.strip is not None:
            self.strip.draw()
        self.cv.delete("all")
        self._draw_nav()
        if not nat_player.ffmpeg():
            self.cv.create_text(self.cv.winfo_width() // 2 or 300, self.cv.winfo_height() // 2 or 200, fill="#ccc", font=self.T.font(11), justify="center",
                                text="Playing video needs ffmpeg next to the launcher\n(put ffmpeg.exe beside USBLauncher.exe, or in a ‘bin’ folder).\n\nUse the item’s menu → Open with default app.")
            return
        self.cv.create_text(self.cv.winfo_width() // 2 or 300, self.cv.winfo_height() // 2 or 200, fill="#888", font=self.T.font(11), text="Loading…")
        gen = self._gen = getattr(self, "_gen", 0) + 1
        self.app.after_bg(lambda: nat_player.probe(it.path), lambda r: self._start(gen, r))

    def _start(self, gen, info):
        if not self.alive or gen != self._gen or isinstance(info, Exception):
            return
        self.info = info
        it = self.lst[self.i]
        resume = self.app.data.st(it)["pos"]
        start = resume if 5 < resume < max(1, info["duration"] - 10) else 0.0
        self.play_from(start)

    def pos(self) -> float:
        if not self.playing:
            return self.paused_at
        if self.info.get("audio") and self.audio.playing:
            return max(0.0, self.audio.pos + self.sync)
        return self.pos0 + (time.monotonic() - self.t0)

    def play_from(self, start):
        self._stop()
        pl = self.app.player
        if pl.cur is not None and not pl.paused:           # one thing at a time: music stops while a video plays
            pl.toggle()
        it = self.lst[self.i]
        vw, vh = max(160, self.cv.winfo_width()), max(120, self.cv.winfo_height())
        iw, ih = self.info.get("w") or 640, self.info.get("h") or 360
        s = min(vw / iw, vh / ih, 960.0 / iw, 540.0 / ih)       # a window-sized picture is plenty; bigger only slows Tk down
        w, h = max(16, int(iw * s) // 2 * 2), max(16, int(ih * s) // 2 * 2)
        self.size = (w, h)
        fps = min(self.info.get("fps", 25.0), 30.0)
        self.fps = fps
        try:
            self.stream = nat_player.VideoStream(it.path, start, w, h, fps)
        except Exception as e:
            self.app.toast(f"Could not play: {e}", err=True)
            return
        if self.info.get("audio"):
            try:
                self.audio.play(it.path, start, self.info["duration"], via_ffmpeg=True)
            except Exception:
                pass
        self.pos0, self.t0, self.playing = start, time.monotonic(), True
        self.playb.set(icon="pause")
        self.app.data.played(it) if start == 0 else None
        self._tick()

    def _stop(self):
        self.playing = False
        if self.tick_job:
            try:
                self.app.root.after_cancel(self.tick_job)
            except Exception:
                pass
            self.tick_job = None
        if self.stream:
            self.stream.stop()
            self.stream = None
        self.audio.stop()

    def toggle(self):
        if not self.stream and not self.playing and self.info:
            self.play_from(self.paused_at if self.paused_at < self.info.get("duration", 0) - 1 else 0.0)
            return
        if self.playing:
            self.paused_at = self.pos()
            self.playing = False
            self.audio.pause(True)
            self.playb.set(icon="play")
        elif self.stream:
            self.pos0, self.t0, self.playing = self.paused_at, time.monotonic(), True
            self.audio.pause(False)
            self.playb.set(icon="pause")
            self._tick()

    def seek_to(self, t):
        d = self.info.get("duration", 0)
        t = max(0.0, min(t, max(0.0, d - 0.5)))
        was = self.playing
        self.play_from(t)
        if not was:
            self.toggle()

    def _seek_release(self, val):
        self._seeking = False
        d = self.info.get("duration", 0)
        if d:
            self.seek_to(val / 1000.0 * d)

    def _tick(self):
        if not self.alive or not self.playing or not self.stream:
            return
        t = self.pos()
        idx = int((t - self.stream.start) * self.fps)
        got = self.stream.take(max(0, idx))
        if got is not None:
            w, h = self.size
            im = Image.frombuffer("RGB", (w, h), got[1], "raw", "RGB", 0, 1)
            cx, cy = self.cv.winfo_width() // 2, self.cv.winfo_height() // 2
            ph = getattr(self, "photo", None)
            if ph is not None and ph.width() == w and ph.height() == h and self.cv.find_withtag("vframe"):
                ph.paste(im)                                  # same size: update the picture in place (much cheaper)
                self.cv.coords("vframe", cx, cy)
            else:
                self.photo = ImageTk.PhotoImage(im, master=self.app.root)
                self.cv.delete("all")
                self.cv.create_image(cx, cy, image=self.photo, tags="vframe")
                self._draw_nav()
        d = self.info.get("duration", 0)
        self._tn = getattr(self, "_tn", 0) + 1
        if self._tn % 8 == 1:                                  # the clock and slider need no redraw on every frame
            self.tlab.configure(text=f"{usb_lib.fmt_time(t)} / {usb_lib.fmt_time(d)}")
            if d and not self._seeking:
                self.seek.set(int(min(1.0, t / d) * 1000))
        if self.stream.done and not self.stream.q and (not d or t >= d - 0.6 or not self.info.get("audio")):
            self._ended()
            return
        self.tick_job = self.app.root.after(14, self._tick)

    def _audio_end(self):
        pass

    def _ended(self):
        it = self.lst[self.i]
        self.app.data.set_state(it, pos=0.0)
        self.playing = False
        self.playb.set(icon="play")
        self.paused_at = 0.0
        if self.app.core.cfg.data.get("autoplay_video_next", False) and self.i + 1 < len(self.lst):
            self.step(1)

    def step(self, d):
        if 0 <= self.i + d < len(self.lst):
            self._save_pos()
            self.show(self.i + d)

    def _save_pos(self):
        try:
            t = self.pos()
            dur = self.info.get("duration", 0)
            self.app.data.set_state(self.lst[self.i], pos=(t if 10 < t < dur - 15 else 0.0))
        except Exception:
            pass

    def on_close(self):
        self._save_pos()
        self._stop()
        if self.strip is not None:
            self.strip.stop()


# --------------------------------------------------------------------------- #
class DocViewer(Overlay):
    def __init__(self, app, it, force_text=False):
        super().__init__(app)
        T, c = self.T, self.T.c
        self.it, self.force = it, force_text
        self.title(it.name)
        self.tool("close", "Close (Esc)", self.close)
        W.Btn(self.bar, T, text="Open with default app", icon="open", kind="small", size=15, command=lambda: launch_item(app, it)).pack(side="right", padx=4)
        self.host = tk.Frame(self.f, bg=c["bg"])
        self.host.pack(fill="both", expand=True)
        self.msg("Loading…")
        kind = app.data.doc_kind(it)
        if kind == "pdf" and not force_text:
            self.show_pdf()
            return
        self.load(0)

    def msg(self, text):
        for w in self.host.winfo_children():
            w.destroy()
        tk.Label(self.host, text=text, bg=self.T.c["bg"], fg=self.T.c["muted"], font=self.T.font(11), justify="center").pack(expand=True)

    def load(self, sheet):
        it = self.it
        self.app.after_bg(lambda: self.app.svc.doc(it.rel, self.force, sheet), lambda r: self.render(r) if self.alive else None)

    def text_widget(self, mono=False):
        T, c = self.T, self.T.c
        for w in self.host.winfo_children():
            w.destroy()
        wrap = tk.Frame(self.host, bg=c["bg"])
        wrap.pack(fill="both", expand=True, padx=T.px(24), pady=T.px(10))
        t = tk.Text(wrap, bg=c["bg"], fg=c["fg"], insertbackground=c["fg"], bd=0, highlightthickness=0, wrap="word" if not mono else "none",
                    font=T.font(10, mono=True) if mono else T.font(11), padx=8, pady=6, spacing1=2, spacing3=2, cursor="arrow", selectbackground=c["accent"])
        sb = W.ttk.Scrollbar(wrap, command=t.yview)
        t.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        if mono:
            hb = W.ttk.Scrollbar(wrap, orient="horizontal", command=t.xview)
            t.configure(xscrollcommand=hb.set)
            hb.pack(side="bottom", fill="x")
        t.pack(fill="both", expand=True)
        f = self.T.font
        t.tag_configure("h1", font=f(18, "bold"), spacing1=12, spacing3=6)
        t.tag_configure("h2", font=f(15, "bold"), spacing1=10, spacing3=4)
        t.tag_configure("h3", font=f(13, "bold"), spacing1=8, spacing3=3)
        t.tag_configure("b", font=f(11, "bold"))
        t.tag_configure("i", font=tk.font.Font(family=self.T.family, size=11, slant="italic"))
        t.tag_configure("code", font=f(10, mono=True), background=c["panel2"])
        t.tag_configure("dim", foreground=c["muted"], font=f(9))
        t.tag_configure("quote", foreground=c["muted"], lmargin1=24, lmargin2=24)
        t.tag_configure("li", lmargin1=20, lmargin2=34)
        t.tag_configure("mono", font=f(10, mono=True))
        t.tag_configure("link", foreground=c["accent"], underline=True)
        return t

    def render(self, d):
        if isinstance(d, Exception):
            self.msg(str(d))
            return
        kind = d.get("kind")
        if kind is None:
            self.msg("There is no built-in preview for this kind of file.\nUse “Open with default app”.")
            return
        if kind in ("text", "json"):
            t = self.text_widget(mono=True)
            if d.get("truncated"):
                t.insert("end", "Showing the first part of a large file.\n\n", "dim")
            t.insert("end", d["text"])
            t.configure(state="disabled")
            if kind != "text" and not self.force:
                pass
        elif kind == "markdown":
            t = self.text_widget()
            if d.get("truncated"):
                t.insert("end", "Showing the first part of a large file.\n\n", "dim")
            markdown(t, d["text"])
            t.configure(state="disabled")
            self._text_button()
        elif kind == "table":
            self.table(d["rows"], header=True, note=("Showing the first rows only. " if d.get("truncated") else "") + f"{len(d['rows'])} rows · delimiter: {d['delim']}")
            self._text_button()
        elif kind == "docx":
            t = self.text_widget()
            for b in d["blocks"]:
                if b[0] == "table":
                    rows = b[1]
                    widths = [min(32, max(len(str(r[k])) if k < len(r) else 0 for r in rows)) for k in range(max((len(r) for r in rows), default=0))]
                    for r in rows:
                        t.insert("end", " │ ".join(str(x)[:32].ljust(widths[k]) for k, x in enumerate(r)) + "\n", "mono")
                    t.insert("end", "\n")
                    continue
                _, style, spans, lvl = b
                m = re.match(r"^Heading(\d)", style or "", re.I) or (re.match(r"^Title$", style or "", re.I) and re.match(r"(.)", "1"))
                tag = "h%d" % min(3, int(m.group(1))) if m and m.group(1).isdigit() else None
                if lvl is not None:
                    t.insert("end", "• ", "li")
                for text, bold, ital in spans:
                    tags = ([tag] if tag else []) + (["b"] if bold else []) + (["i"] if ital else []) + (["li"] if lvl is not None else [])
                    t.insert("end", text, tuple(tags))
                t.insert("end", "\n")
            t.configure(state="disabled")
            self._text_button()
        elif kind == "xlsx":
            self.table(d["rows"], header=False, note="Showing the first rows only." if d.get("truncated") else "", sheets=d["sheets"], sheet=d["sheet"])
            self._text_button()
        elif kind == "pptx":
            t = self.text_widget()
            for k, paras in enumerate(d["slides"]):
                t.insert("end", f"Slide {k + 1}\n", "h3")
                for lvl, text in paras:
                    t.insert("end", "    " * lvl + text + "\n", "b" if lvl == 0 and text == paras[0][1] else ())
                if not paras:
                    t.insert("end", "(no text)\n", "dim")
                t.insert("end", "\n")
            t.configure(state="disabled")
        elif kind == "archive":
            self.archive(d)
        else:
            self.msg("No preview for this kind of file.")

    def _text_button(self):
        if not self.force:
            W.Btn(self.bar, self.T, text="View as text", kind="small", command=lambda: (self.close(), DocViewer(self.app, self.it, True))).pack(side="right", padx=4)

    def table(self, rows, header, note="", sheets=None, sheet=0):
        T, c = self.T, self.T.c
        for w in self.host.winfo_children():
            w.destroy()
        if sheets:
            bar = tk.Frame(self.host, bg=c["bg"])
            bar.pack(fill="x", padx=T.px(18), pady=(8, 0))
            for k, n in enumerate(sheets):
                W.Btn(bar, T, text=n, kind="pill", on=(k == sheet), command=lambda k=k: (self.msg("Loading…"), self.load(k))).pack(side="left", padx=(0, 6))
        if note:
            tk.Label(self.host, text=note, bg=c["bg"], fg=c["muted"], font=T.font(9)).pack(anchor="w", padx=T.px(18), pady=4)
        maxc = max((len(r) for r in rows), default=0)
        cols = [f"c{k}" for k in range(maxc)]
        frame = tk.Frame(self.host, bg=c["bg"])
        frame.pack(fill="both", expand=True, padx=T.px(18), pady=6)
        tv = W.ttk.Treeview(frame, columns=cols, show="headings", selectmode="browse")
        vsb = W.ttk.Scrollbar(frame, command=tv.yview)
        hsb = W.ttk.Scrollbar(frame, orient="horizontal", command=tv.xview)
        tv.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        vsb.pack(side="right", fill="y")
        hsb.pack(side="bottom", fill="x")
        tv.pack(fill="both", expand=True)

        def letter(k):
            s, k = "", k + 1
            while k > 0:
                k, m = divmod(k - 1, 26)
                s = chr(65 + m) + s
            return s
        body = rows
        for k in range(maxc):
            if header and rows:
                label = str(rows[0][k]) if k < len(rows[0]) else ""
            else:
                label = letter(k)
            width = min(T.px(260), max(T.px(60), max((len(str(r[k])) if k < len(r) else 0 for r in rows[:200]), default=4) * T.px(8)))
            tv.heading(f"c{k}", text=label)
            tv.column(f"c{k}", width=width, anchor="w", stretch=False)
        if header:
            body = rows[1:]
        for r in body[:6000]:
            tv.insert("", "end", values=[str(r[k]) if k < len(r) else "" for k in range(maxc)])

    def archive(self, d):
        T, c = self.T, self.T.c
        for w in self.host.winfo_children():
            w.destroy()
        entries = [dict(path=p, size=s, mtime=m, isdir=i) for p, s, m, i in d["entries"]]
        files = [e for e in entries if not e["isdir"]]
        bar = tk.Frame(self.host, bg=c["bg"])
        bar.pack(fill="x", padx=T.px(18), pady=8)
        W.Btn(bar, T, text="Extract all next to the archive", icon="download", kind="primary", size=15, command=self.extract_all).pack(side="left")
        tk.Label(bar, text=f"{d['label']} · {len(files)} files" + (f" · {d['note']}" if d.get("note") else ""), bg=c["bg"], fg=c["muted"], font=T.font(9)).pack(side="left", padx=10)
        fv = tk.StringVar()
        ent = tk.Entry(self.host, textvariable=fv, bg=c["panel2"], fg=c["fg"], insertbackground=c["fg"], bd=0, font=T.font(10), highlightthickness=0)
        ent.pack(fill="x", padx=T.px(18), pady=(0, 6), ipady=5)
        frame = tk.Frame(self.host, bg=c["bg"])
        frame.pack(fill="both", expand=True, padx=T.px(18))
        tv = W.ttk.Treeview(frame, columns=("size", "date"), show="tree headings")
        tv.heading("#0", text="Name")
        tv.heading("size", text="Size")
        tv.heading("date", text="Modified")
        tv.column("#0", width=T.px(420), stretch=True)
        tv.column("size", width=T.px(90), anchor="e", stretch=False)
        tv.column("date", width=T.px(100), anchor="e", stretch=False)
        sb = W.ttk.Scrollbar(frame, command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        tv.pack(fill="both", expand=True)
        self._arch = {}

        def draw(*a):
            tv.delete(*tv.get_children())
            self._arch.clear()
            q = fv.get().lower()
            for e in [e for e in entries if not q or q in e["path"].lower()][:3000]:
                iid = tv.insert("", "end", text=("📁 " if e["isdir"] else "") + e["path"], values=("" if e["isdir"] else human_size(e["size"]), fmt_date(e["mtime"]) if e["mtime"] else ""))
                self._arch[iid] = e
        fv.trace_add("write", draw)
        draw()

        def save_sel(ev=None):
            sel = tv.selection()
            if not sel:
                return
            e = self._arch.get(sel[0])
            if not e or e["isdir"]:
                return
            dest = filedialog.asksaveasfilename(parent=self.app.root, initialfile=os.path.basename(e["path"]), title="Save this file")
            if not dest:
                return

            def work():
                import shutil
                p, tmp = self.app.svc.archive_file(self.it.rel, e["path"])
                try:
                    shutil.copy2(p, dest)
                finally:
                    shutil.rmtree(tmp, ignore_errors=True)
            self.app.after_bg(work, lambda r: self.app.toast("Saved" if not isinstance(r, Exception) else str(r), err=isinstance(r, Exception)))
        tv.bind("<Double-1>", save_sel)
        W.Btn(bar, T, text="Save selected file…", kind="small", command=save_sel).pack(side="right")

    def extract_all(self):
        it = self.it
        if not D.confirm(self.app, "Extract", f"Extract everything into a new folder next to “{it.name}”?", "Extract"):
            return

        def done(r):
            if isinstance(r, Exception):
                self.app.toast(str(r), err=True)
            else:
                self.app.toast(f"Extracted {r['count']} files to “{r['folder']}”")
        self.app.after_bg(lambda: self.app.svc.archive_extract(it.rel, None), done)

    # -- PDF ----------------------------------------------------------------------- #
    def show_pdf_text(self):
        def work():
            import usb_extra
            return usb_extra._pdf_text(self.it.path)

        def done(txt):
            if not self.alive:
                return
            t = self.text_widget()
            t.insert("end", "Showing this PDF as plain text (the page renderer is unavailable or could not open the file). Use “Open with default app” for the real layout.\n\n", "dim")
            t.insert("end", (txt if isinstance(txt, str) and txt.strip() else "(no text found in this PDF)"))
            t.configure(state="disabled")
        self.app.after_bg(work, done)

    def show_pdf(self):
        try:
            import pypdfium2 as pdfium
        except Exception:
            pdfium = None
        if pdfium is None:
            self.show_pdf_text()
            return
        for w in self.host.winfo_children():
            w.destroy()
        sf = tk.Frame(self.host, bg="#3a3d42")
        sf.pack(fill="both", expand=True)
        cv = tk.Canvas(sf, bg="#3a3d42", highlightthickness=0, bd=0)
        sb = W.ttk.Scrollbar(sf, command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        cv.pack(fill="both", expand=True)
        W.bind_wheel(cv, lambda n: cv.yview_scroll(n * 3, "units"))
        try:
            pdf = pdfium.PdfDocument(self.it.path)
        except Exception:
            pdfium = None
            self.show_pdf_text()
            return
        self._pdf = pdf
        self._pdf_imgs = {}
        n = len(pdf)
        width = {"v": 800}
        pages: list = []

        def layout():
            cv.delete("all")
            pages.clear()
            y = 12
            w = max(300, min(1100, cv.winfo_width() - 40))
            width["v"] = w
            for i in range(n):
                pw, ph = pdf[i].get_size()
                h = int(w * ph / pw)
                pages.append((i, y, h))
                cv.create_rectangle((cv.winfo_width() - w) // 2, y, (cv.winfo_width() + w) // 2, y + h, fill="#fff", outline="")
                y += h + 12
            cv.configure(scrollregion=(0, 0, cv.winfo_width(), y))
            visible()

        def visible(*a):
            top = cv.canvasy(0)
            bot = top + cv.winfo_height()
            for i, y, h in pages:
                if y + h < top - 400 or y > bot + 400 or i in self._pdf_imgs:
                    continue
                self._pdf_imgs[i] = None
                w = width["v"]

                def work(i=i, w=w):
                    page = pdf[i]
                    pw, ph = page.get_size()
                    bm = page.render(scale=w / pw)
                    return bm.to_pil().convert("RGB")

                def done(im, i=i, y=y):
                    if not self.alive or isinstance(im, Exception):
                        return
                    ph = ImageTk.PhotoImage(im, master=self.app.root)
                    self._pdf_imgs[i] = ph
                    cv.create_image(cv.winfo_width() // 2, y, image=ph, anchor="n")
                self.app.after_bg(work, done)
        cv.bind("<Configure>", lambda e: layout())
        for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>", "<B1-Motion>", "<ButtonRelease-1>"):
            cv.bind(ev, lambda e: cv.after(60, visible), add="+")
        sb.bind("<B1-Motion>", lambda e: cv.after(60, visible), add="+")
        self.host.bind("<Key>", lambda e: cv.after(60, visible))
        self._pdf_visible = visible

    def on_key(self, e):
        return None


# --------------------------------------------------------------------------- #
def markdown(t, src: str):
    """A small Markdown renderer for a Tk Text widget: headings, emphasis, code, lists, quotes, rules, links."""
    inline_re = re.compile(r"(`[^`]+`)|(\*\*[^*]+\*\*)|(__[^_]+__)|(\*[^*\s][^*]*\*)|(_[^_\s][^_]*_)|(\[[^\]]+\]\([^)\s]+\))|(https?://[^\s<>)]+)")

    def inline(text, base=()):
        last = 0
        for m in inline_re.finditer(text):
            if m.start() > last:
                t.insert("end", text[last:m.start()], base)
            s = m.group(0)
            if m.group(1):
                t.insert("end", s[1:-1], base + ("code",))
            elif m.group(2) or m.group(3):
                t.insert("end", s[2:-2], base + ("b",))
            elif m.group(4) or m.group(5):
                t.insert("end", s[1:-1], base + ("i",))
            elif m.group(6):
                mm = re.match(r"\[([^\]]+)\]\(([^)\s]+)\)", s)
                t.insert("end", mm.group(1), base + ("link",))
            else:
                t.insert("end", s, base + ("link",))
            last = m.end()
        if last < len(text):
            t.insert("end", text[last:], base)
    lines = src.replace("\r", "").split("\n")
    i = 0
    while i < len(lines):
        ln = lines[i]
        m = re.match(r"^(#{1,6})\s+(.*)$", ln)
        if ln.startswith("```"):
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                t.insert("end", lines[i] + "\n", "code")
                i += 1
            i += 1
            t.insert("end", "\n")
            continue
        if m:
            inline(m.group(2), ("h%d" % min(3, len(m.group(1))),))
            t.insert("end", "\n")
        elif re.match(r"^\s*([-*_])\s*(\1\s*){2,}$", ln):
            t.insert("end", "─" * 40 + "\n", "dim")
        elif re.match(r"^>\s?", ln):
            inline(re.sub(r"^>\s?", "", ln), ("quote",))
            t.insert("end", "\n")
        elif re.match(r"^\s*[-*+]\s+", ln) or re.match(r"^\s*\d+[.)]\s+", ln):
            mm = re.match(r"^\s*(\d+[.)]|[-*+])\s+(.*)$", ln)
            t.insert("end", ("• " if mm.group(1) in "-*+" else mm.group(1) + " "), "li")
            inline(mm.group(2), ("li",))
            t.insert("end", "\n")
        elif "|" in ln and i + 1 < len(lines) and re.match(r"^\s*\|?\s*:?-{2,}", lines[i + 1]):
            rows = [[x.strip() for x in ln.strip().strip("|").split("|")]]
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                rows.append([x.strip() for x in lines[i].strip().strip("|").split("|")])
                i += 1
            widths = [max(len(r[k]) if k < len(r) else 0 for r in rows) for k in range(max(len(r) for r in rows))]
            for ri, r in enumerate(rows):
                t.insert("end", " │ ".join((r[k] if k < len(r) else "").ljust(widths[k]) for k in range(len(widths))) + "\n", "mono")
                if ri == 0:
                    t.insert("end", "─┼─".join("─" * w for w in widths) + "\n", "mono")
            continue
        elif not ln.strip():
            t.insert("end", "\n")
        else:
            inline(ln)
            t.insert("end", "\n")
        i += 1
