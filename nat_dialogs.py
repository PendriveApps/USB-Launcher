# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""Dialogs and panels: prompt/confirm, the ☰ menu, storage, duplicates, trash, hidden items, skipped, transfers, about."""
from __future__ import annotations

import os
import shutil
import time
import tkinter as tk
from tkinter import filedialog

import usb_common
import usb_core
import usb_lib
import nat_widgets as W
from nat_data import fmt_date, human_size
from nat_theme import CAT_COLOR


class ScrollFrame(tk.Frame):
    """A frame whose content scrolls vertically."""

    def __init__(self, parent, T):
        super().__init__(parent, bg=T.c["panel"])
        self.cv = tk.Canvas(self, bg=T.c["panel"], highlightthickness=0, bd=0)
        sb = W.ttk.Scrollbar(self, orient="vertical", command=self.cv.yview)
        self.cv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.cv.pack(side="left", fill="both", expand=True)
        self.inner = tk.Frame(self.cv, bg=T.c["panel"])
        self.win = self.cv.create_window(0, 0, window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda e: self.cv.configure(scrollregion=self.cv.bbox("all")))
        self.cv.bind("<Configure>", lambda e: self.cv.itemconfigure(self.win, width=e.width))
        for w in (self.cv, self.inner):
            W.bind_wheel(w, lambda n: self.cv.yview_scroll(n * 3, "units"))

    def bind_children(self):
        def rec(w):
            W.bind_wheel(w, lambda n: self.cv.yview_scroll(n * 3, "units"))
            for ch in w.winfo_children():
                rec(ch)
        rec(self.inner)


class Dialog:
    def __init__(self, app, title, width=540, height=520, scroll=True, on_close=None):
        self.app, self.T = app, app.T
        T, c = self.T, self.T.c
        self.win = tk.Toplevel(app.root)
        self.win.title(title)
        self.win.configure(bg=c["panel"])
        self.win.transient(app.root)
        self.on_close = on_close
        sw, sh = app.root.winfo_screenwidth(), app.root.winfo_screenheight()
        w, h = min(T.px(width), sw - 24), min(T.px(height), sh - 80)
        rx, ry = app.root.winfo_rootx(), app.root.winfo_rooty()
        rw, rh = app.root.winfo_width(), app.root.winfo_height()
        x = min(max(0, rx + (rw - w) // 2), sw - w - 8)          # always fully on the screen
        y = min(max(0, ry + (rh - h) // 3), sh - h - 48)
        self.win.geometry(f"{w}x{h}+{max(0, x)}+{max(0, y)}")
        tk.Label(self.win, text=title, bg=c["panel"], fg=c["fg"], font=T.font(13, "bold"), anchor="w").pack(fill="x", padx=T.px(20), pady=(T.px(16), T.px(8)))
        self.foot = tk.Frame(self.win, bg=c["panel"])
        self.foot.pack(side="bottom", fill="x", padx=T.px(20), pady=T.px(14))
        if scroll:
            self.sf = ScrollFrame(self.win, T)
            self.sf.pack(fill="both", expand=True, padx=(T.px(20), T.px(8)))
            self.body = self.sf.inner
        else:
            self.sf = None
            self.body = tk.Frame(self.win, bg=c["panel"])
            self.body.pack(fill="both", expand=True, padx=T.px(20))
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.win.bind("<Escape>", lambda e: self.close())
        app.dialogs.append(self)
        self.alive = True
        self.win.after(50, self._focus)

    def _focus(self):
        try:
            self.win.focus_set()
        except tk.TclError:
            pass

    def label(self, text, bold=False, muted=False, wrap=True, pad=(0, 6), size=10, **kw):
        c = self.T.c
        l = tk.Label(self.body, text=text, bg=c["panel"], fg=c["muted"] if muted else c["fg"], font=self.T.font(size, "bold" if bold else "normal"),
                     anchor="w", justify="left", wraplength=self.T.px(470) if wrap else 0, **kw)
        l.pack(fill="x", pady=pad)
        return l

    def section(self, text):
        self.label(text.upper(), bold=True, muted=True, size=9, pad=(self.T.px(14), self.T.px(4)))

    def line(self, left, right="", btns=()):
        """A row: text on the left (grows), muted text, then small buttons."""
        T, c = self.T, self.T.c
        f = tk.Frame(self.body, bg=c["panel"])
        f.pack(fill="x", pady=2)
        l = tk.Label(f, text=left, bg=c["panel"], fg=c["fg"], font=T.font(10), anchor="w", justify="left")
        l.pack(side="left", fill="x", expand=True)
        for text, fn in reversed(list(btns)):
            W.Btn(f, T, text=text, kind="small", command=fn).pack(side="right", padx=(6, 0))
        if right:
            tk.Label(f, text=right, bg=c["panel"], fg=c["muted"], font=T.font(9)).pack(side="right", padx=8)
        return f

    def bar(self, frac, color=None):
        T, c = self.T, self.T.c
        f = tk.Frame(self.body, bg=c["raised"], height=T.px(8))
        f.pack(fill="x", pady=(2, 8))
        f.pack_propagate(False)
        tk.Frame(f, bg=color or c["accent"], height=T.px(8), width=max(1, int(T.px(480) * max(0.0, min(1.0, frac))))).pack(side="left")
        return f

    def clear(self):
        for w in self.body.winfo_children():
            w.destroy()

    def buttons(self, *specs):
        T = self.T
        for text, fn, kind in reversed(specs):
            W.Btn(self.foot, T, text=text, kind="primary" if kind == "primary" else "small", command=fn).pack(side="right", padx=(8, 0))

    def finish(self):
        if self.sf:
            self.sf.bind_children()

    def close(self):
        if not self.alive:
            return
        self.alive = False
        if self.on_close:
            try:
                self.on_close()
            except Exception:
                pass
        if self in self.app.dialogs:
            self.app.dialogs.remove(self)
        try:
            self.win.destroy()
        except tk.TclError:
            pass


class SlidePanel(Dialog):
    """A panel that slides in over the main window (same API as Dialog: body, section(), buttons(), clear(), close()),
    instead of opening a separate window that can land partly off screen."""

    def __init__(self, app, title, on_close=None):
        self.app, self.T = app, app.T
        T, c = self.T, self.T.c
        self.on_close = on_close
        self.alive = True
        self.win = tk.Frame(app.root, bg=c["panel"])
        self.avail = max(T.px(220), app.root.winfo_width() - T.px(70))      # text width that fits inside the panel
        head = tk.Frame(self.win, bg=c["panel"])
        head.pack(fill="x", padx=T.px(10), pady=(T.px(10), T.px(4)))
        W.Btn(head, T, text="Back", icon="back", kind="small", size=15, command=self.close).pack(side="left")
        tk.Label(head, text=title, bg=c["panel"], fg=c["fg"], font=T.font(12, "bold"), anchor="w").pack(side="left", fill="x", expand=True, padx=T.px(10))
        tk.Frame(self.win, bg=c["line"], height=1).pack(fill="x")
        self.foot = tk.Frame(self.win, bg=c["panel"])
        self.foot.pack(side="bottom", fill="x", padx=T.px(16), pady=T.px(12))
        self.sf = ScrollFrame(self.win, T)
        self.sf.pack(fill="both", expand=True, padx=(T.px(16), T.px(6)))
        self.body = self.sf.inner
        app.dialogs.append(self)
        self._esc = app.root.bind("<Escape>", lambda e: self.close(), "+")
        # slide in from the right edge
        total = max(1, app.root.winfo_width())
        self.win.place(x=total, y=0, relwidth=1, relheight=1)
        self.win.lift()
        self._anim(total, 0, 7)

    def _anim(self, x0, x1, steps, i=0, done=None):
        if i >= steps:
            try:
                self.win.place_configure(x=x1)
            except tk.TclError:
                return
            if done:
                done()
            return
        t = (i + 1) / steps
        t = 1 - (1 - t) ** 3                                              # ease out
        try:
            self.win.place_configure(x=int(x0 + (x1 - x0) * t))
        except tk.TclError:
            return
        self.win.after(16, lambda: self._anim(x0, x1, steps, i + 1, done))

    def label(self, text, bold=False, muted=False, wrap=True, pad=(0, 6), size=10, **kw):
        c = self.T.c
        l = tk.Label(self.body, text=text, bg=c["panel"], fg=c["muted"] if muted else c["fg"], font=self.T.font(size, "bold" if bold else "normal"),
                     anchor="w", justify="left", wraplength=self.avail if wrap else 0, **kw)
        l.pack(fill="x", pady=pad)
        return l

    def close(self):
        if not self.alive:
            return
        self.alive = False
        if self.on_close:
            try:
                self.on_close()
            except Exception:
                pass
        if self in self.app.dialogs:
            self.app.dialogs.remove(self)
        try:
            self.app.root.unbind("<Escape>", self._esc)
        except Exception:
            pass
        try:
            total = max(1, self.app.root.winfo_width())
            self._anim(0, total, 6, done=self.win.destroy)               # slide back out
        except tk.TclError:
            pass


# --------------------------------------------------------------------------- #
def confirm(app, title, msg, ok="OK") -> bool:
    res = {"v": False}
    d = Dialog(app, title, 440, 220, scroll=False)
    d.label(msg, pad=(8, 8), size=10)
    d.buttons(("Cancel", d.close, ""), (ok, lambda: (res.__setitem__("v", True), d.close()), "primary"))
    d.win.grab_set()
    app.root.wait_window(d.win)
    return res["v"]


def prompt_text(app, title, value="", ok="OK", select_all=True):
    res = {"v": None}
    d = Dialog(app, title, 440, 190, scroll=False)
    T, c = app.T, app.T.c
    e = tk.Entry(d.body, bg=c["bg"], fg=c["fg"], insertbackground=c["fg"], bd=0, relief="flat", font=T.font(11), highlightthickness=1,
                 highlightbackground=c["line"], highlightcolor=c["accent"])
    e.pack(fill="x", pady=T.px(14), ipady=T.px(6))
    e.insert(0, value)
    if select_all:
        e.select_range(0, "end")

    def go():
        res["v"] = e.get()
        d.close()
    e.bind("<Return>", lambda ev: go())
    d.buttons(("Cancel", d.close, ""), (ok, go, "primary"))
    d.win.grab_set()
    e.focus_set()
    app.root.wait_window(d.win)
    return res["v"]


def info(app, title, msg):
    d = Dialog(app, title, 460, 240, scroll=False)
    d.label(msg, pad=(8, 8))
    d.buttons(("OK", d.close, "primary"))
    d.win.grab_set()


# --------------------------------------------------------------------------- #
def app_menu(app):
    d, core = app.data, app.core
    T = app.T
    theme = app.pref("theme", "auto")
    entries = [
        ("Rescan the drive", lambda: (core.rescan(True, True), app.toast("Scanning…"))),
        ("Storage, health and duplicates…", lambda: open_storage(app)),
        ("Transfers…", lambda: open_transfers(app)),
        ("Add files from this PC…", lambda: add_files(app)),
        (f"Scan from: {core.root_label()}…", lambda: open_scan_root(app)),
    ]
    if core.cfg.data.get("allow_delete", True):
        entries.append(("Trash…", lambda: open_trash(app)))
    entries += [None,
                (f"Theme: {theme} (click to change)", lambda: cycle_theme(app)),
                (f"Identical copies: {'shown once' if d.dup_on else 'all shown'} (click to change)", lambda: toggle_dupes(app)),
                ("What is skipped…", lambda: open_skipped(app)),
                ("Hidden items…", lambda: open_hidden(app)),
                ("Open the drive in a file manager", core.open_drive),
                ("Edit launcher.json", core.edit_config_file),
                ("Keyboard shortcuts", lambda: shortcuts(app)),
                ("About and licences…", lambda: open_about(app)),
                None,
                ("Eject drive…", lambda: eject(app)),
                ("Quit launcher", lambda: quit_app(app))]
    b = app.menu_btn
    W.popup(app, b.winfo_rootx() - T.px(240), b.winfo_rooty() + b.winfo_height() + 2, entries)


def cycle_theme(app):
    cur = app.pref("theme", "auto")
    nxt = {"auto": "light", "light": "dark", "dark": "auto"}[cur]
    app.setpref(theme=nxt)
    app.toast(f"Theme: {nxt}")
    name = nxt if nxt != "auto" else app._os_theme()
    app.apply_theme(name)


def toggle_dupes(app):
    on = not app.data.dup_on
    app.core.edit_config(lambda dd: dd.__setitem__("hide_duplicates", on))
    app.data.dup_on = on
    app.data.refresh_dupes()
    if on:
        app.svc.dupes.request()
    app.render(keep_scroll=True)
    app.toast("Identical files are listed once in Photos, Videos, Music and Documents. The Files tab still shows every copy." if on else "Showing every copy of identical files.")


def add_files(app):
    paths = filedialog.askopenfilenames(parent=app.root, title="Add files to the drive")
    if not paths:
        return
    c = app.core
    import usb_extra
    sort = bool(app.pref("dropSort", False))

    def work():
        n = 0
        for p in paths:
            dest = usb_extra.inbox_folder(c.cfg, app.svc.files_root(), str(c.cfg.data.get("inbox", "Inbox")), sort,
                                          lambda _n, p=p: _cat(c, p))
            os.makedirs(dest, exist_ok=True)
            shutil.copy2(p, usb_extra.unique_path(dest, os.path.basename(p)))
            n += 1
        c.rescan(force=True)
        return n
    app.toast("Copying to the drive…")
    app.after_bg(work, lambda r: app.toast(f"Added {r} file{'s' if r != 1 else ''}" if not isinstance(r, Exception) else str(r), err=isinstance(r, Exception)))


def _cat(core, p):
    r = core.cfg.classify(p, os.path.splitext(p)[1].lower())
    return (r[0] if isinstance(r, tuple) else r) or "Other"


def eject(app):
    if not confirm(app, "Eject drive", "Close the launcher and safely eject this drive?", "Eject"):
        return
    if app.svc.jobs.active():
        app.toast("Files are still being copied. Wait for the transfer to finish, or cancel it first.", err=True)
        return
    err = app.core.eject()
    if err:
        app.toast(err, err=True)
    else:
        app.quit()


def quit_app(app):
    if confirm(app, "Quit launcher", "Stop the launcher? Music will stop and the tray icon will go away.", "Quit"):
        app.quit()


def shortcuts(app):
    rows = [("/", "Search"), ("Space", "Play / pause (music, video, slideshow)"), ("← →", "Previous / next picture; skip 10 s in a video"),
            ("N / P", "Next / previous video (or click the ‹ › arrows on the video)"), ("[ ]  /  { }", "Nudge video against sound (10 ms / 50 ms)"), ("F", "Favourite"), ("I", "Details"), ("+ − 0", "Zoom a picture"),
            ("Esc", "Close the viewer or clear selection"), ("Ctrl+A", "Select all in the list")]
    d = Dialog(app, "Keyboard shortcuts", 460, 400)
    for k, v in rows:
        d.line(k, v)
    d.buttons(("Close", d.close, "primary"))
    d.finish()


# --------------------------------------------------------------------------- #
def open_storage(app):
    d = Dialog(app, "Storage", 600, 640)
    d.label("Counting…", muted=True)
    d.buttons(("Test drive speed", lambda: (d.close(), run_speed(app)), ""), ("Find duplicate files…", lambda: (d.close(), open_dups(app)), ""), ("Close", d.close, "primary"))

    def work():
        r = usb_lib.storage_report(app.core)
        try:
            du = shutil.disk_usage(app.core.base)
            r["drive"] = {"total": du.total, "free": du.free, "used": du.total - du.free}
        except Exception:
            r.setdefault("drive", None)
        return r

    def done(r):
        if not d.alive:
            return
        d.clear()
        if isinstance(r, Exception):
            d.label(str(r))
            return
        dr = r.get("drive")
        if dr:
            d.line("This drive", f"{human_size(dr['used'])} used of {human_size(dr['total'])} · {human_size(dr['free'])} free")
            d.bar(dr["used"] / max(1, dr["total"]))
            if dr["free"] / max(1, dr["total"]) < 0.1:
                d.label(f"Only {human_size(dr['free'])} is free. A nearly full USB drive gets slow and is easier to corrupt.", pad=(4, 8))
        d.label(f"{r['count']} files shown by the launcher, {human_size(r['total'])} in total.")
        mx = max([1] + [c[1] for c in r["cats"]])
        d.section("By kind")
        for n, sz in r["cats"]:
            d.line(n, human_size(sz))
            d.bar(sz / mx, CAT_COLOR.get(n, "#64748b"))
        d.section("Biggest folders")
        for n, sz in r["folders"]:
            d.line(n or "(top level)", human_size(sz))
        d.section("Biggest files")
        for f in r["biggest"]:
            it = app.data.byrel.get(f["rel"])
            d.line(f["name"], human_size(f["size"]), [("Info", lambda it=it: app.viewers.show_details(app, it))] if it else [])
        d.finish()
    app.after_bg(work, done)


def run_speed(app):
    app.svc.jobs.start_speedtest(app.core.data_dir)
    open_transfers(app)


_transfers = {"d": None}


def open_transfers(app):
    if _transfers["d"] is not None and _transfers["d"].alive:
        return
    d = _transfers["d"] = Dialog(app, "Transfers", 560, 460)
    job = {"after": None}

    def draw():
        if not d.alive:
            return
        d.clear()
        jobs = app.svc.jobs.listing()
        if not jobs:
            d.label("No transfers yet.\nRight-click a file and choose “Copy to this PC”, or test the drive’s speed from ☰ → Storage.", muted=True)
        for j in reversed(jobs):
            pct = min(100, round(100 * j["done"] / j["total"])) if j["total"] else (100 if j["state"] == "done" else 0)
            rate = human_size(j["done"] / max(0.5, time.time() - j["t0"])) + "/s"
            state = (f"{pct}%  ·  {rate}" + (f"  ·  {j['cur']}" if j.get("cur") else "")) if j["state"] == "running" else (
                "" if j["state"] == "done" and j["kind"] == "speed" else f"Done: {j['files']} file{'s' if j['files'] != 1 else ''}" if j["state"] == "done"
                else "Cancelled" if j["state"] == "cancelled" else "Failed: " + str(j.get("error")))
            d.line(j["label"], "", [("Cancel", lambda jid=j["id"]: app.svc.jobs.cancel(jid))] if j["state"] == "running" else [])
            if j["state"] == "running":
                d.bar(pct / 100)
            if state:
                d.label(state, muted=True, pad=(0, 2), size=9)
            if j["kind"] == "speed" and j["state"] == "done" and j.get("result"):
                d.label(f"Write {j['result']['write_mbs']} MB/s  ·  Read {j['result']['read_mbs']} MB/s\nRead speed can look faster than the drive really is, because the PC may keep the test file in memory. Write speed is the honest number.", size=9)
            if j["kind"] in ("copy", "move") and j["state"] == "done":
                d.line("", "", [("Open the folder", lambda: _open_pc_folder(app))])
        d.finish()
        job["after"] = d.win.after(900, draw)
    d.buttons(("Clear finished", lambda: app.svc.jobs.clear_finished(), ""), ("Close", d.close, "primary"))
    draw()


def _open_pc_folder(app):
    p = app.svc.pc_folder()
    os.makedirs(p, exist_ok=True)
    app.core.open_path(p)


def open_dups(app):
    d = Dialog(app, "Duplicate files", 640, 600)
    app.svc.dup_start()
    d.buttons(("Close", d.close, "primary"))

    def draw():
        if not d.alive:
            return
        dd = app.svc.dup_state()
        d.clear()
        if dd["state"] == "running":
            d.label(f"Comparing files… {dd.get('checked', 0)} of {dd.get('total') or '?'}", muted=True)
            d.win.after(700, draw)
            return
        if dd["state"] != "done":
            d.label("Not started.")
            return
        if not dd["groups"]:
            d.label("No duplicate files found.")
            return
        waste = sum(g[0][3] * (len(g) - 1) for g in dd["groups"])
        d.label(f"{len(dd['groups'])} sets of identical files. Removing the extra copies would free {human_size(waste)}.")
        if app.core.cfg.data.get("allow_delete", True):
            d.line("", "", [("Keep one copy of each (trash the rest)", lambda: clean_dups(app, dd["groups"], lambda: d.win.after(1800, draw)))])
        for g in dd["groups"]:
            d.label("", pad=(2, 2))
            for a in g:
                it = app.data.byrel.get(a[0])
                btns = []
                if it is not None:
                    btns.append(("Show", lambda it=it: app.core.reveal(it)))
                    if app.core.cfg.data.get("allow_delete", True):
                        btns.append(("Trash", lambda it=it: (app.viewers.trash_items(app, [it]), d.win.after(1800, draw))))
                d.line(a[0], human_size(a[3]), btns)
        d.finish()
    draw()


def clean_dups(app, groups, after):
    extra = []
    for g in groups:
        its = sorted([app.data.byrel[a[0]] for a in g if a[0] in app.data.byrel], key=lambda i: (len(i.rel), i.mtime))
        extra += its[1:]
    if not extra:
        return
    sz = sum(i.size for i in extra)
    if confirm(app, "Clean up duplicates", f"Keep one copy of each file and move {len(extra)} extra copies ({human_size(sz)}) to the trash? You can restore them from ☰ → Trash.", "Move to trash", True):
        app.viewers.trash_items(app, extra)
        after()


def open_trash(app):
    d = Dialog(app, "Trash", 600, 520)
    tr = app.core.trash

    def draw():
        if not d.alive:
            return
        d.clear()
        items = tr.items()
        if not items:
            d.label("The trash is empty.", muted=True)
        else:
            d.label(f"{len(items)} files, {human_size(tr.total_size())}. Files are forgotten after {usb_trash_days()} days.")
            for e in items:
                d.line(e["name"], f"{human_size(e['size'])}   {fmt_date(e['when'])}", [("Restore", lambda e=e: restore(e))])
        d.finish()

    def restore(e):
        try:
            tr.restore(e["id"])
            app.core.rescan(force=True)
            app.toast(f"Restored “{e['name']}”")
        except OSError as ex:
            app.toast(str(ex), err=True)
        draw()

    def empty():
        if confirm(app, "Empty trash", "Permanently delete everything in the trash? This cannot be undone.", "Delete forever", True):
            tr.empty()
            draw()
    d.buttons(("Empty trash", empty, ""), ("Close", d.close, "primary"))
    draw()


def usb_trash_days() -> int:
    import usb_trash
    return usb_trash.KEEP_DAYS


def _short(path: str, n: int = 46) -> str:
    """A long path cut from the front, so the end (the part that tells folders apart) stays visible."""
    return path if len(path) <= n else "\u2026" + path[-(n - 1):]


def open_scan_root(app):
    """Choose where the launcher scans from: any drive or folder. The choice is saved in launcher.json and the rescan starts at once."""
    core = app.core
    d = Dialog(app, "Scan from", 640, 600)

    def apply(path):
        err = core.set_scan_root(path)
        if err:
            info(app, "Can't scan there", err)
            return
        d.close()
        app.toast(f"Scanning {core.root_label(40)}\u2026")

    def browse():
        cur = core.cfg.scan_roots[0] if core.cfg.scan_roots else core.base
        path = filedialog.askdirectory(parent=d.win, initialdir=cur if os.path.isdir(cur) else core.base, mustexist=True,
                                       title="Scan from this folder")
        if path:
            apply(os.path.normpath(path))

    d.buttons(("Close", d.close, ""), ("Choose a folder\u2026", browse, "primary"))
    roots = core.cfg.scan_roots
    cur = {os.path.normcase(os.path.abspath(r)) for r in roots}
    gone = {os.path.normcase(os.path.abspath(m)) for m in core.scan_info.get("missing", [])}
    d.label("The launcher lists the programs, pictures, music, videos and documents it finds from this starting point downwards. "
            "Pick any drive or folder: it is saved in launcher.json and the rescan starts straight away.")
    d.section("Scanning now")
    for r in roots:
        missing = os.path.normcase(os.path.abspath(r)) in gone or not os.path.isdir(r)
        d.line(_short(r), "not found" if missing else (f"{len(core.items)} items" if len(roots) == 1 else ""))
    if len(roots) > 1:
        d.label("launcher.json lists more than one folder. Choosing one below replaces that list.", muted=True, size=9, pad=(2, 4))
    if core.scan_info.get("capped"):
        d.label(f"It stopped after {core.scan_info['max_files']} files. Pick a smaller folder to see everything in it.", muted=True, size=9, pad=(2, 4))

    def row(label, path, right=""):
        here = os.path.normcase(os.path.abspath(path)) in cur
        d.line(label, "scanning now" if here else right, [] if here else [("Scan", lambda p=path: apply(p))])

    d.section("Where this launcher is")
    row("This launcher's folder", core.base, _short(core.base, 30))
    drive = core.launcher_drive_root()
    if os.path.normcase(os.path.abspath(drive)) != os.path.normcase(os.path.abspath(core.base)):
        row("The whole drive it is on", drive, _short(drive, 30))
    others = [p for p in core.list_places() if os.path.normcase(os.path.abspath(p["path"])) not in
              {os.path.normcase(os.path.abspath(core.base)), os.path.normcase(os.path.abspath(drive))}]
    if others:
        d.section("Other drives and places")
        for p in others:
            free = f"{human_size(p['free'])} free of {human_size(p['total'])}" if p["free"] is not None else p["kind"]
            row(f"{p['label']}  ({p['kind']})" if p["kind"] != "folder" else p["label"], p["path"], free)
    d.finish()


def open_skipped(app):
    d = Dialog(app, "What the launcher skips", 600, 520)
    d.buttons(("Close", d.close, "primary"))

    def draw():
        if not d.alive:
            return
        c = app.core
        info = c.scan_info
        d.clear()
        d.label("To keep lists short, some things are left out by default. They stay on the drive; switch any group back on here.")
        if info["capped"]:
            d.label(f"Stopped after {info['max_files']} files. This folder holds more than the launcher is meant to list. Run it from the top of the drive, pick a smaller folder (menu: Scan from…), or raise \"max_files\" in launcher.json.", pad=(4, 8))
        for key, label, _p in usb_core.SKIP_GROUPS:
            shown = bool(c.cfg.data.get(key, False))
            cnt = info["skipped"].get(key, 0)
            d.line(label, "shown" if shown else (f"{cnt} skipped" if cnt else "nothing found"),
                   [("Skip again" if shown else "Show them", lambda key=key, shown=shown: toggle(key, not shown))])
        tiny = sum(1 for i in app.data.items_of("Pictures") if i.size < int(c.cfg.data.get("min_photo_kb", 20)) * 1024)
        d.line(f"Tiny pictures (under {int(c.cfg.data.get('min_photo_kb', 20))} KB) are left out of Photos", f"{tiny} found, still listed in Files")
        if info["skipped"].get("system"):
            d.line(f"Operating-system folders ({info['skipped']['system']})", "skipped: they are not your files")
        d.line(f"Hidden by you: {len(c.cfg.data.get('hidden', []))}", "", [("Hidden items…", lambda: (d.close(), open_hidden(app)))])
        d.finish()

    def toggle(key, v):
        app.core.edit_config(lambda dd: dd.__setitem__(key, v))
        app.core.rescan(force=True, reload=True)
        app.toast("Scanning…")
        d.win.after(1800, draw)
    draw()


def open_hidden(app):
    d = Dialog(app, "Hidden items", 600, 520)
    T, c = app.T, app.T.c
    d.label("Hidden files and folders stay on the drive; the launcher just does not list them. A name without a slash (for example Thumbnails or *_thumb.jpg) hides every file or folder with that name anywhere. These are the \"hidden\" entries in launcher.json.", size=9)
    box = tk.Frame(d.body, bg=c["panel"])
    box.pack(fill="x", pady=6)
    e = tk.Entry(box, bg=c["bg"], fg=c["fg"], insertbackground=c["fg"], bd=0, font=T.font(10), highlightthickness=1, highlightbackground=c["line"], highlightcolor=c["accent"])
    e.pack(side="left", fill="x", expand=True, ipady=T.px(5))
    lst = tk.Frame(d.body, bg=c["panel"])
    lst.pack(fill="x")

    def draw():
        for w in lst.winfo_children():
            w.destroy()
        hid = app.core.hidden_list()
        if not hid:
            tk.Label(lst, text="Nothing is hidden.", bg=c["panel"], fg=c["muted"], font=T.font(10)).pack(anchor="w", pady=6)
        for ent in hid:
            f = tk.Frame(lst, bg=c["panel"])
            f.pack(fill="x", pady=2)
            tk.Label(f, text=ent, bg=c["panel"], fg=c["fg"], font=T.font(10), anchor="w").pack(side="left", fill="x", expand=True)
            W.Btn(f, T, text="Unhide", kind="small", command=lambda ent=ent: (app.core.unhide(ent), after(), draw())).pack(side="right")
        d.finish()

    def after():
        app.core.rescan(force=True)
        app.toast("Updating…")

    def add():
        v = e.get().strip()
        if v:
            app.viewers.hide_rel(app, v, v, False)
            e.delete(0, "end")
            draw()
    W.Btn(box, T, text="Hide", kind="primary", command=add).pack(side="right", padx=(8, 0))
    e.bind("<Return>", lambda ev: add())
    d.buttons(("Close", d.close, "primary"))
    draw()


def open_about(app):
    d = Dialog(app, "About USB Launcher", 680, 620, scroll=False)
    T, c = app.T, app.T.c
    bar = tk.Frame(d.body, bg=c["panel"])
    bar.pack(fill="x")
    txt = tk.Text(d.body, bg=c["bg"], fg=c["fg"], bd=0, font=T.font(9, mono=True), wrap="word", padx=10, pady=8, highlightthickness=0, insertbackground=c["fg"])
    sb = W.ttk.Scrollbar(d.body, command=txt.yview)
    txt.configure(yscrollcommand=sb.set)
    tabs = [("About", None), ("Licence", "LICENSE"), ("Third-party notices", "THIRD_PARTY_NOTICES.txt"), ("Readme", "README.md")]
    btns = []

    def show(k):
        for i, b in enumerate(btns):
            b.set(on=(i == k))
        name = tabs[k][1]
        text = f"USB Launcher {usb_common.VERSION}\n\n{usb_common.ABOUT_TEXT}" if name is None else (usb_common.read_bundled(name) or f"({name} was not found next to the program)")
        txt.configure(state="normal")
        txt.delete("1.0", "end")
        txt.insert("1.0", text)
        txt.configure(state="disabled")
    for k, (label, _n) in enumerate(tabs):
        b = W.Btn(bar, T, text=label, kind="pill", command=lambda k=k: show(k))
        b.pack(side="left", padx=(0, 6), pady=(0, 8))
        btns.append(b)
    sb.pack(side="right", fill="y")
    txt.pack(fill="both", expand=True)
    d.buttons(("Close", d.close, "primary"))
    show(0)
