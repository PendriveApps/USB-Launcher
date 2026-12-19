# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""The native window: header, tabs, search, status line, dialogs. Views live in nat_views, viewers in nat_viewers."""
from __future__ import annotations

import queue
import sys
import threading
import tkinter as tk

import usb_common
import usb_core
import nat_data
import nat_player
import nat_theme
import nat_widgets as W
from usb_common import APP_NAME

TABS = [("tools", "Tools", "tool"), ("files", "Files", "folder"), ("photos", "Photos", "image"), ("videos", "Videos", "video"),
        ("music", "Music", "music"), ("docs", "Documents", "doc")]


class App:
    def __init__(self, core: usb_core.Core, svc, shell=None):
        self.core, self.svc, self.shell = core, svc, shell
        self.root = root = tk.Tk()
        root.withdraw()
        root.title(APP_NAME)
        pref = svc.prefs()
        theme = pref.get("theme", "auto")
        self.T = nat_theme.Theme(root, "dark" if theme in ("auto", "dark") else "light")
        if theme == "auto":
            self.T.set(self._os_theme())
        self.data = nat_data.Data(core, svc)
        W.style_ttk(root, self.T)
        self.img = W.ImageCache(root, self.T)
        self.loader = W.ThumbLoader(root, self.data, svc.thumbs, nat_player.video_frame if nat_player.ffmpeg() else None,
                                    icon_fn=svc.icon if sys.platform == "win32" else None)
        self.loader.on_ready = self._thumbs_ready
        self.seg: tuple = ("tools",)
        self.sel: set = set()
        self.anchor = None
        self.view_list: list = []
        self.surface = None
        self.prev_seg = ("tools",)
        self.toast_job = None
        self.dialogs: list = []
        self.closing = False
        self._calls = queue.Queue()
        self._viewer = None
        self.docked = bool(pref.get("docked", bool(core.cfg.data.get("dock", True))))   # needed by the top bar when it is built
        self._was_narrow = None
        self._cfg_job = None
        self._build()
        import nat_viewers
        import nat_views
        self.views = nat_views
        self.viewers = nat_viewers
        import nat_playerbar
        self.player = nat_playerbar.Player(self)
        self.player.build(self.bottom)
        self.set_icon()
        self._place_window()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.bind("<Unmap>", self._unmap, add="+")
        self._was_narrow = None
        self._cfg_job = None
        root.bind("<Configure>", self._on_configure, add="+")
        root.bind("<Escape>", self._esc)
        root.bind("<KeyPress-slash>", self._slash)
        root.bind("<space>", self._space)
        root.bind("<Control-a>", lambda e: self.select_all() if not self._typing(e) else None)
        self.data.on(self._data_event)
        want = pref.get("last")
        self.go(*(tuple(want) if isinstance(want, list) and want and want[0] in dict((t[0], 1) for t in TABS) else ("tools",)))
        root.after(1500, self._tick)
        root.after(100, self._pump)

    # -- helpers ------------------------------------------------------------ #
    @staticmethod
    def _os_theme() -> str:
        try:
            if sys.platform == "win32":
                import winreg
                k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
                return "light" if winreg.QueryValueEx(k, "AppsUseLightTheme")[0] else "dark"
        except Exception:
            pass
        return "dark"

    @property
    def prefs(self) -> dict:
        return self.svc.prefs()

    def pref(self, k, d=None):
        return self.svc.prefs().get(k, d)

    def setpref(self, **kw):
        return self.svc.set_prefs(kw)

    def _typing(self, e) -> bool:
        return isinstance(e.widget, (tk.Entry, tk.Text))

    def set_icon(self):
        try:
            import io
            from PIL import ImageTk
            import base64
            im = nat_theme.Image.open(io.BytesIO(base64.b64decode(usb_common.TRAY_PNG_B64))).convert("RGBA")
            self._icon = ImageTk.PhotoImage(im, master=self.root)
            self.root.iconphoto(True, self._icon)
        except Exception:
            pass

    def _place_window(self):
        r = self.root
        r.update_idletasks()
        docked = self.pref("docked", bool(self.core.cfg.data.get("dock", True)))
        self.docked = bool(docked)
        self._apply_geometry()
        r.minsize(self.T.px(360), self.T.px(420))

    SEARCH_HINT = "Search"

    @property
    def narrow(self) -> bool:
        """True while docked / small: the top bar and headers drop their optional parts so nothing overlaps."""
        try:
            w = self.root.winfo_width()
        except Exception:
            w = 1
        return self.docked if w <= 1 else (self.docked or w < self.T.px(700))

    def _on_configure(self, e):
        # re-fit the top bar and headers when a manual resize crosses between the roomy and the docked layout
        if e.widget is not self.root:
            return
        n = self.narrow
        if self._was_narrow is None:
            self._was_narrow = n
        elif n != self._was_narrow:
            self._was_narrow = n
            if self._cfg_job:
                self.root.after_cancel(self._cfg_job)
            self._cfg_job = self.root.after(150, self._relayout)

    def _relayout(self):
        """Called after the window changes size (dock / expand): refit the top bar, tabs and header."""
        try:
            self.search_entry.configure(width=9 if self.narrow else 24)
            self._draw_tabs()
            self.render(keep_scroll=True)
        except Exception:
            pass

    def _work_area(self):
        """(left, top, right, bottom) of the screen not covered by the taskbar (Windows); the whole screen elsewhere."""
        r = self.root
        if sys.platform == "win32":
            try:
                import ctypes
                from ctypes import wintypes
                rc = wintypes.RECT()
                if ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(rc), 0):      # SPI_GETWORKAREA
                    return rc.left, rc.top, rc.right, rc.bottom
            except Exception:
                pass
        sw, sh = r.winfo_screenwidth(), r.winfo_screenheight()
        return 0, 0, sw, sh - (self.T.px(48) if sys.platform == "win32" else 0)

    def _apply_geometry(self):
        r, T = self.root, self.T
        l, t, rt, bt = self._work_area()
        aw, ah = rt - l, bt - t
        frame = T.px(46)                                    # title bar and borders around the window's client area
        if self.docked:
            # wide enough for 4 small / 3 medium / 2 large tiles per row (3*144+2*10 = 452 is the widest need) plus margins and scrollbar
            w, h = min(T.px(516), aw - 20), min(T.px(700), ah - frame - T.px(16))
            x, y = rt - w - T.px(14), bt - h - frame - T.px(10)       # lower-right corner of the free area, above the taskbar
            r.geometry(f"{w}x{h}+{max(l, x)}+{max(t, y)}")
        else:
            w, h = min(T.px(1240), int(aw * 0.92)), min(T.px(820), int(ah * 0.9) - frame)
            r.geometry(f"{w}x{h}+{l + max(0, (aw - w) // 2)}+{t + max(0, (ah - h - frame) // 3)}")
        if hasattr(self, "dock_btn"):
            self.dock_btn.set(icon="full" if self.docked else "dock")
        self.root.after(120, self._relayout)

    def apply_theme(self, name):
        self.T.set(name)
        W.style_ttk(self.root, self.T)
        self.img.clear()
        for w in list(self.root.winfo_children()):
            if not isinstance(w, tk.Toplevel):
                w.destroy()
        self.surface = self.head_f = self.sub_f = None
        self._build()
        self.player.build(self.bottom)
        if self.player.cur is not None:
            self.player._show_bar(True)
            self.player._draw_now()
        self.root.configure(bg=self.T.c["bg"])
        self.render()

    def toggle_dock(self):
        self.docked = not self.docked
        self.setpref(docked=self.docked)
        self._apply_geometry()

    def _unmap(self, e):
        # minimising tucks the window into the tray (when there is a tray icon and minimize_to_tray is on)
        if e.widget is self.root and self.root.state() == "iconic" and self.shell is not None and getattr(self.shell, "icon", None) \
                and self.core.cfg.data.get("minimize_to_tray", True):
            self.root.after(50, self.hide)

    def show(self, search=False):
        r = self.root
        r.deiconify()
        r.lift()
        try:
            r.attributes("-topmost", True)
            r.after(150, lambda: r.attributes("-topmost", False))
        except tk.TclError:
            pass
        r.focus_force()
        if search:
            self.search_entry.focus_set()
            self.search_entry.select_range(0, "end")

    def hide(self):
        v = self._viewer
        if v is not None and hasattr(v, "pause_if_playing"):      # a video has no controls once the window is hidden: pause it
            try:
                v.pause_if_playing()
            except Exception:
                pass
        self.root.withdraw()

    # -- layout ------------------------------------------------------------- #
    def _build(self):
        T, c, root = self.T, self.T.c, self.root
        root.configure(bg=c["bg"])
        self.top = tk.Frame(root, bg=c["panel"], height=T.px(52))
        self.top.pack(fill="x")
        self.top.pack_propagate(False)
        self.top_line = tk.Frame(root, bg=c["line"], height=1)
        self.top_line.pack(fill="x")
        brand = tk.Label(self.top, bg=c["panel"], image=self._logo(), cursor="hand2", bd=0)
        brand.pack(side="left", padx=(T.px(10), T.px(6)) if self.docked else (T.px(14), T.px(10)))
        brand.bind("<Button-1>", lambda e: self.go("tools"))
        self.tabs_f = tk.Frame(self.top, bg=c["panel"])
        self.tabs_f.pack(side="left")
        self.menu_btn = W.Btn(self.top, T, icon="menu", kind="icon", tip="Menu", command=self.app_menu)
        self.menu_btn.pack(side="right", padx=(0, T.px(6)))
        self.dock_btn = W.Btn(self.top, T, icon="full", kind="icon", tip="Expand or dock the window", command=self.toggle_dock)
        self.dock_btn.pack(side="right")
        sf = tk.Frame(self.top, bg=c["line"], bd=0)
        sf.pack(side="right", padx=T.px(6), pady=T.px(9))
        inner = tk.Frame(sf, bg=c["bg"])
        inner.pack(padx=1, pady=1)
        tk.Label(inner, image=T.icon("search", 16, c["muted"]), bg=c["bg"]).pack(side="left", padx=(T.px(8), 0))
        self.search_var = tk.StringVar()
        self.search_entry = tk.Entry(inner, textvariable=self.search_var, bd=0, bg=c["bg"], fg=c["fg"], insertbackground=c["fg"],
                                     font=T.font(10), width=9 if self.docked else 24, highlightthickness=0, relief="flat")
        self.search_entry.pack(side="left", padx=T.px(6), pady=T.px(5), ipady=1)
        self._search_job = None
        self.search_var.trace_add("write", lambda *a: self._search_changed())
        self.search_entry.bind("<Escape>", lambda e: (self.search_var.set(""), self.surface and self.surface.cv.focus_set()))
        self._placeholder()
        self.selbar = tk.Frame(root, bg=c["panel2"])
        self.body = tk.Frame(root, bg=c["bg"])
        self.body.pack(fill="both", expand=True)
        self.bottom = tk.Frame(root, bg=c["panel"])
        self.bottom.pack(fill="x", side="bottom")
        self.status = tk.Label(root, text="", bg=c["bg"], fg=c["muted"], anchor="w", font=T.font(9), padx=T.px(14))
        self.status.pack(fill="x", side="bottom")
        self.head_f = None
        self.sub_f = None
        self._draw_tabs()
        self.toast_l = tk.Label(root, text="", bg="#111827", fg="#f3f4f6", padx=T.px(14), pady=T.px(8), font=T.font(10), wraplength=T.px(420), justify="left")

    def _placeholder(self):
        e, c = self.search_entry, self.T.c
        hint = self.SEARCH_HINT
        e._ph = True

        def show(ev=None):
            if not e.get():
                e.configure(fg=c["muted"])
                self._suppress = True
                e.insert(0, hint)
                self._suppress = False
                e._ph = True

        def hide(ev=None):
            if e._ph:
                self._suppress = True
                e.delete(0, "end")
                self._suppress = False
                e.configure(fg=c["fg"])
                e._ph = False
        e.bind("<FocusIn>", hide, add="+")
        e.bind("<FocusOut>", show, add="+")
        e._show_ph = show
        show()

    def _logo(self):
        from PIL import ImageTk
        T = self.T
        s = T.px(26)
        im = nat_theme.tile_image((s, s), T.px(7), T.c["accent"])
        im.alpha_composite(nat_theme.Image.new("RGBA", im.size, (0, 0, 0, 0)))
        # the logo is an upward arrow on a blue tile: reuse the 'eject' shape for the arrow
        ar = nat_theme.icon_image("eject", int(s * 0.62), "#ffffff")
        im.alpha_composite(ar, ((s - ar.width) // 2, (s - ar.height) // 2 - 1))
        self._logo_img = ImageTk.PhotoImage(im, master=self.root)
        return self._logo_img

    def _draw_tabs(self):
        for w in self.tabs_f.winfo_children():
            w.destroy()
        T = self.T
        cur = self.seg[0] if self.seg[0] != "search" else None
        compact = self.narrow
        for key, label, ic in TABS:
            on = key == cur
            text = label if (on or not compact) else ""
            b = W.Btn(self.tabs_f, T, text=text, icon=ic, kind="tab", command=lambda k=key: self.go(k), on=on, size=18, tip=label)
            b.configure(bg=T.c["accent"] if on else T.c["panel"], fg=T.c["accent_fg"] if on else T.c["muted"])
            b._bg = T.c["accent"] if on else T.c["panel"]
            b._fg = T.c["accent_fg"] if on else T.c["muted"]
            b.hbg = T.c["accent"] if on else T.c["panel2"]
            b.configure(image=T.icon(ic, 18, b._fg))
            b.pack(side="left", padx=1)

    # -- navigation ----------------------------------------------------------- #
    def go(self, *seg):
        seg = tuple(str(s) for s in seg) or ("tools",)
        if seg[0] != "search":
            if self.search_var.get() and not getattr(self.search_entry, "_ph", False):
                self._silent_search_clear()
            self.prev_seg = seg
            self.setpref(last=list(seg))
        self.seg = seg
        self.clear_sel()
        self.render()

    def _silent_search_clear(self):
        self._suppress = True
        self.search_var.set("")
        self._suppress = False
        if self.root.focus_get() is not self.search_entry:
            self.search_entry._show_ph()

    def _search_changed(self):
        if getattr(self, "_suppress", False):
            return
        if getattr(self.search_entry, "_ph", False) and self.search_var.get() != self.SEARCH_HINT:
            self.search_entry._ph = False
            self.search_entry.configure(fg=self.T.c["fg"])
        if self._search_job:
            self.root.after_cancel(self._search_job)
        self._search_job = self.root.after(240, self._run_search)

    def _run_search(self):
        self._search_job = None
        q = "" if getattr(self.search_entry, "_ph", False) else self.search_var.get().strip()
        # redrawing the results must not take the keyboard away from the search box, or only one letter can be typed at a time
        self._keep_focus = self.root.focus_get() is self.search_entry
        try:
            if q:
                self.seg = ("search", q)
                self.clear_sel()
                self.render()
            elif self.seg[0] == "search":
                self.go(*self.prev_seg)
        finally:
            self._keep_focus = False

    def _slash(self, e):
        if not self._typing(e) and not self.dialogs:
            self.search_entry.focus_set()
            return "break"

    def _esc(self, e):
        if self.dialogs:
            return
        if self.sel:
            self.clear_sel()
        elif self._viewer:
            pass

    def _space(self, e):
        if self._typing(e) or self.dialogs or self._viewer or not self.player.cur:
            return
        self.player.toggle()
        return "break"

    def render(self, keep_scroll=False):
        top = self.surface.top if (self.surface and keep_scroll) else 0
        for f in (self.head_f, self.sub_f):
            if f is not None:
                f.destroy()
        self.head_f = self.sub_f = None
        if self.surface is not None:
            self.surface.destroy()
        self.surface = W.Surface(self.body, self)
        self.surface.on_click = self._surface_click
        self.surface.on_double = None
        self.surface.on_context = self._surface_context
        self.surface.on_sub = self._surface_sub
        self.view_list = []
        self.sub_f = tk.Frame(self.body, bg=self.T.c["bg"])
        self.head_f = tk.Frame(self.body, bg=self.T.c["bg"])
        self.sub_f.pack(fill="x", padx=self.T.px(18))
        self.head_f.pack(fill="x", padx=self.T.px(18))
        self.surface.pack(fill="both", expand=True)
        self._draw_tabs()
        try:
            fn = getattr(self.views, "view_" + self.seg[0], self.views.view_tools)
            fn(self, self.seg[1:])
        except Exception:
            import traceback
            tb = traceback.format_exc()
            sys.stderr.write(tb)
            self.surface.set_blocks([W.Message("Something went wrong drawing this page:\n" + tb.splitlines()[-1])])
        self.surface.scroll_to(top)
        self.update_selbar()
        if not getattr(self, "_keep_focus", False):
            self.surface.cv.focus_set()

    # -- header pieces the views use -------------------------------------------- #
    def set_head(self, title, sub="", *controls):
        T, c = self.T, self.T.c
        f = self.head_f
        for w in f.winfo_children():
            w.destroy()
        narrow = self.narrow
        # the controls claim their space on the right first; the title then takes what is left (never underneath them)
        for mk in reversed([x for x in controls if x]):
            w = mk(f) if callable(mk) else mk
            w.pack(side="right", padx=(T.px(4) if narrow else T.px(6), 0), pady=(T.px(8), T.px(4)))
        tk.Label(f, text=title, bg=c["bg"], fg=c["fg"], font=T.font(13 if narrow else 15, "bold")).pack(side="left", pady=(T.px(10), T.px(6)))
        if sub and not narrow:
            tk.Label(f, text="  " + sub, bg=c["bg"], fg=c["muted"], font=T.font(10)).pack(side="left", pady=(T.px(12), T.px(6)))

    def set_pills(self, pills, cur, tab):
        T = self.T
        f = self.sub_f
        for w in f.winfo_children():
            w.destroy()
        for key, label in pills:
            W.Btn(f, T, text=label, kind="pill", on=(key == cur), command=lambda k=key: self.go(tab, k)).pack(side="left", padx=(0, T.px(6)), pady=(T.px(10), 0))

    def set_back(self, label, *to):
        f = self.sub_f
        for w in f.winfo_children():
            w.destroy()
        W.Btn(f, self.T, text=label, icon="back", kind="small", size=15, command=lambda: self.go(*to)).pack(side="left", pady=(self.T.px(10), 0))

    # -- selection ---------------------------------------------------------------- #
    def clear_sel(self):
        if self.sel:
            self.sel.clear()
            self.anchor = None
            self.update_selbar()
            if self.surface:
                self.surface.invalidate()

    def select_all(self):
        self.sel = {i.rel for i in self.view_list}
        self.update_selbar()
        self.surface.invalidate()

    def toggle_sel(self, it):
        if it.rel in self.sel:
            self.sel.discard(it.rel)
        else:
            self.sel.add(it.rel)
        self.anchor = it.rel
        self.update_selbar()
        self.surface.invalidate()

    def update_selbar(self):
        T, c = self.T, self.T.c
        for w in self.selbar.winfo_children():
            w.destroy()
        if not self.sel:
            self.selbar.pack_forget()
            return
        self.selbar.pack(fill="x", before=self.body)
        tk.Label(self.selbar, text=f"{len(self.sel)} selected", bg=c["panel2"], fg=c["fg"], font=T.font(10, "bold")).pack(side="left", padx=T.px(18), pady=T.px(6))
        W.Btn(self.selbar, T, text="Clear", kind="small", command=self.clear_sel).pack(side="right", padx=(0, T.px(18)))
        W.Btn(self.selbar, T, text="Select all", kind="small", command=self.select_all).pack(side="right", padx=6)
        b = W.Btn(self.selbar, T, text="Actions", icon="dots", kind="small", size=15)
        b.cmd = lambda: W_popup_at(self, b, self.bulk_menu([self.data.byrel[r] for r in self.sel if r in self.data.byrel]))
        b.pack(side="right", padx=6)

    # -- clicks ---------------------------------------------------------------------- #
    def _surface_click(self, block, idx, e, hit=None):
        if block is None:
            if self.sel:
                self.clear_sel()
            return
        self.views.on_click(self, block, idx, e)

    def _surface_context(self, block, idx, e):
        self.views.on_context(self, block, idx, e)

    def _surface_sub(self, tag, payload, e):
        self.views.on_sub(self, tag, payload, e)

    # -- data events / ticking --------------------------------------------------------- #
    def _thumbs_ready(self):
        if self.surface:
            self.surface.invalidate()

    def _pump(self):
        if self.closing:
            return
        try:
            self.loader.pump()
            for _ in range(50):
                try:
                    fn = self._calls.get_nowait()
                except queue.Empty:
                    break
                if not self.closing:
                    try:
                        fn()
                    except Exception:
                        import traceback
                        traceback.print_exc()
        finally:
            self.root.after(30, self._pump)

    def _tick(self):
        if self.closing:
            return
        try:
            ch = self.data.poll()
            sc = self.core
            parts = []
            if sc.scanning:
                parts.append("Scanning the drive…")
            pend = self.svc.loader.pending
            if pend:
                parts.append(f"Reading tags and dates ({pend} left)")
            if self.svc.dupes.busy and self.data.dup_on:
                parts.append("Looking for identical copies…")
            if self.svc.jobs.active():
                parts.append("Copying files…")
            self.status.configure(text="  ·  ".join(parts))
            for n in [n for n in sc.notices if n[0] > getattr(self, "_notice_t", 0)]:
                self._notice_t = max(getattr(self, "_notice_t", 0), n[0])
                self.toast(f"{n[1]}: {n[2]}", err=True)
            if ch:
                self._data_event("meta" if ch == ["meta"] else "items")
        except Exception:
            import traceback
            traceback.print_exc()
        finally:
            self.root.after(1500, self._tick)

    def _data_event(self, what):
        if what == "state":
            if self.surface:
                self.surface.invalidate()
            return
        if self.dialogs or self._viewer and what != "items":
            if self.surface:
                self.surface.invalidate()
            return
        if what == "meta":
            self.surface.invalidate()
            self.player.refresh_meta()
            return
        self.render(keep_scroll=True)

    # -- small UI helpers -------------------------------------------------------------------- #
    def toast(self, msg, err=False, ms=4200, undo=None):
        T = self.T
        self.toast_l.configure(text=msg + ("   (click to undo)" if undo else ""), bg="#7f1d1d" if err else "#111827")
        self.toast_l.place(relx=0.5, rely=1.0, anchor="s", y=-T.px(80))
        self.toast_l.lift()
        self.toast_l.bind("<Button-1>", lambda e: (undo() if undo else None, self.toast_l.place_forget()))
        if self.toast_job:
            self.root.after_cancel(self.toast_job)
        self.toast_job = self.root.after(ms if not err else max(ms, 7000), self.toast_l.place_forget)

    def after_bg(self, fn, done=None):
        """Run fn off the UI thread; done(result_or_exception) on the UI thread."""
        def run():
            try:
                res = fn()
            except Exception as e:
                res = e
            if done:
                self.call_soon(lambda: done(res))
        threading.Thread(target=run, daemon=True).start()

    def call_soon(self, fn):
        """Thread-safe: run fn on the Tk thread (picked up within ~30 ms)."""
        self._calls.put(fn)

    def on_close(self):
        if self.core.cfg.data.get("minimize_to_tray", True) and self.shell is not None and getattr(self.shell, "icon", None):
            self.hide()
        else:
            self.quit()

    def quit(self):
        self.closing = True
        try:
            self.player.shutdown()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass
        if self.shell is not None:
            self.shell.quit()

    # -- menus and actions ------------------------------------------------------------------------ #
    def app_menu(self):
        import nat_dialogs
        nat_dialogs.app_menu(self)

    def item_menu(self, it, ctx=None):
        return self.viewers.item_menu_items(self, it, ctx or {})

    def bulk_menu(self, items):
        return self.viewers.bulk_menu_items(self, items)

    def open_item(self, it, lst=None):
        return self.viewers.open_item(self, it, lst)


def W_popup_at(app, widget, entries):
    W.popup(app, widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height() + 2, entries)
