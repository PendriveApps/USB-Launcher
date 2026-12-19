# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""Small themed widgets and the virtual 'Surface' that draws grids and lists of thousands of items quickly."""
from __future__ import annotations

import queue
import sys
import threading
import tkinter as tk
from collections import OrderedDict
from tkinter import ttk

from PIL import Image, ImageTk

import nat_theme


# --------------------------------------------------------------------------- #
# buttons and little controls
# --------------------------------------------------------------------------- #
class Btn(tk.Label):
    """A flat button: text and/or icon, hover colour, kinds 'plain', 'primary', 'small', 'pill'."""

    def __init__(self, parent, T, text="", icon=None, command=None, kind="plain", size=18, tip=None, on=False):
        self.T, self.cmd, self.kind, self.iconname, self.size, self.on = T, command, kind, icon, size, on
        super().__init__(parent, bd=0, cursor="hand2", takefocus=0)
        self._text = text
        self.hover = False
        self.enabled = True
        self.restyle()
        self.bind("<Enter>", lambda e: self._h(True))
        self.bind("<Leave>", lambda e: self._h(False))
        self.bind("<Button-1>", self._click)
        if tip:
            Tip(self, tip)

    def restyle(self):
        T, c = self.T, self.T.c
        k = self.kind
        pad_x = T.px(12 if k in ("plain", "primary", "small", "pill") and self._text else 7)
        fg = c["fg"]
        bg = c["panel"] if k == "icon" else c["bg"]
        if k == "primary" or (k == "tab" and self.on):
            bg, fg = c["accent"], c["accent_fg"]
        elif self.on and k == "icon":
            fg = c["accent"]
        if k in ("plain", "small") and self._text:
            bg = c["panel2"]
        self._bg, self._fg = bg, fg
        self.hbg = c["accent"] if k == "primary" else c["raised"] if k in ("plain", "small", "pill") else c["panel2"]
        if k == "pill":
            bg = c["bg"]
            fg = c["fg"] if self.on else c["muted"]
            if self.on:
                bg, fg = c["fg"], c["bg"]
            self._bg, self._fg = bg, fg
        self.configure(bg=self._bg, fg=self._fg, padx=pad_x, pady=T.px(5 if k in ("small", "pill") else 7),
                       font=T.font(10 if k != "small" else 9), compound="left" if self._text else "center")
        if self.iconname:
            self.configure(image=T.icon(self.iconname, self.size, self._fg))
        self.configure(text=(" " + self._text) if self._text and self.iconname else self._text)

    def set(self, text=None, icon=None, on=None):
        if text is not None:
            self._text = text
        if icon is not None:
            self.iconname = icon
        if on is not None:
            self.on = on
        self.restyle()

    def _h(self, v):
        if not self.enabled:
            return
        self.hover = v
        self.configure(bg=self.hbg if v else self._bg)

    def _click(self, e):
        if self.enabled and self.cmd:
            self.cmd()


class Seg(tk.Frame):
    """Segmented control (list/grid, S/M/L ...): items = [(value, label_or_None, icon_or_None, tip)]"""

    def __init__(self, parent, T, items, value, command):
        super().__init__(parent, bg=T.c["line"], bd=0, highlightthickness=0)
        self.T, self.items, self.value, self.command = T, items, value, command
        self.btns = {}
        for i, (v, label, ic, tip) in enumerate(items):
            b = Btn(self, T, label or "", ic, lambda v=v: self.pick(v), kind="small", size=17, tip=tip)
            b.grid(row=0, column=i, padx=(1 if i == 0 else 0, 1), pady=1)
            self.btns[v] = b
        self.draw()

    def draw(self):
        c = self.T.c
        for v, b in self.btns.items():
            on = v == self.value
            b._bg = c["raised"] if on else c["bg"]
            b._fg = c["fg"] if on else c["muted"]
            b.hbg = c["raised"]
            b.configure(bg=b._bg, fg=b._fg)
            if b.iconname:
                b.configure(image=self.T.icon(b.iconname, b.size, b._fg))

    def pick(self, v):
        self.value = v
        self.draw()
        self.command(v)


class Dropdown(tk.Label):
    """A label that opens a menu of choices: options = [(value, label)]"""

    def __init__(self, parent, T, options, value, command, tip=None):
        super().__init__(parent, bd=0, cursor="hand2", takefocus=0)
        self.T, self.options, self.value, self.command = T, options, value, command
        self.bind("<Button-1>", self.open)
        self.bind("<Enter>", lambda e: self.configure(bg=self.T.c["raised"]))
        self.bind("<Leave>", lambda e: self.configure(bg=self.T.c["panel2"]))
        self.draw()
        if tip:
            Tip(self, tip)

    def draw(self):
        c = self.T.c
        label = next((l for v, l in self.options if v == self.value), "")
        self.configure(text=f"{label}  ▾", bg=c["panel2"], fg=c["fg"], font=self.T.font(10), padx=self.T.px(10), pady=self.T.px(5))

    def open(self, e=None):
        m = themed_menu(self, self.T)
        for v, l in self.options:
            m.add_command(label=("✓ " if v == self.value else "   ") + l, command=lambda v=v: self.pick(v))
        m.tk_popup(self.winfo_rootx(), self.winfo_rooty() + self.winfo_height())

    def pick(self, v):
        self.value = v
        self.draw()
        self.command(v)


class Tip:
    """Tooltip after a short hover."""

    def __init__(self, w, text):
        self.w, self.text, self.tw, self.job = w, text, None, None
        w.bind("<Enter>", self._in, add="+")
        w.bind("<Leave>", self._out, add="+")
        w.bind("<Button>", self._out, add="+")

    def _in(self, e):
        self.job = self.w.after(600, self._show)

    def _out(self, e=None):
        if self.job:
            self.w.after_cancel(self.job)
            self.job = None
        if self.tw:
            self.tw.destroy()
            self.tw = None

    def _show(self):
        try:
            self.tw = tw = tk.Toplevel(self.w)
            tw.wm_overrideredirect(True)
            tw.wm_geometry(f"+{self.w.winfo_rootx() + 8}+{self.w.winfo_rooty() + self.w.winfo_height() + 4}")
            tk.Label(tw, text=self.text, bg="#111", fg="#eee", padx=7, pady=3, bd=0, font=("TkDefaultFont", 9)).pack()
        except tk.TclError:
            pass


def themed_menu(parent, T) -> tk.Menu:
    c = T.c
    return tk.Menu(parent, tearoff=0, bg=c["panel"], fg=c["fg"], activebackground=c["accent"], activeforeground=c["accent_fg"],
                   bd=0, relief="flat", font=T.font(10), disabledforeground=c["muted"])


def popup(app, x, y, entries):
    """entries: (label, fn) | (label, fn, enabled) | None for a separator | ('-', label) for a heading."""
    m = themed_menu(app.root, app.T)
    for e in entries:
        if e is None:
            m.add_separator()
        elif e[0] == "-":
            m.add_command(label=e[1], state="disabled")
        else:
            m.add_command(label=e[0], command=e[1], state="normal" if len(e) < 3 or e[2] else "disabled")
    try:
        m.tk_popup(x, y)
    finally:
        m.grab_release()


def style_ttk(root, T):
    c = T.c
    st = ttk.Style(root)
    try:
        st.theme_use("clam")
    except tk.TclError:
        pass
    st.configure("Vertical.TScrollbar", background=c["raised"], troughcolor=c["bg"], bordercolor=c["bg"], arrowcolor=c["bg"],
                 lightcolor=c["raised"], darkcolor=c["raised"], gripcount=0, relief="flat", arrowsize=1)
    st.map("Vertical.TScrollbar", background=[("active", c["line"]), ("pressed", c["line"])])
    st.layout("Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {"children": [("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})], "sticky": "ns"})])
    st.configure("Horizontal.TScrollbar", background=c["raised"], troughcolor=c["bg"], bordercolor=c["bg"], arrowcolor=c["bg"],
                 lightcolor=c["raised"], darkcolor=c["raised"], gripcount=0, relief="flat", arrowsize=1)
    st.layout("Horizontal.TScrollbar", [("Horizontal.Scrollbar.trough", {"children": [("Horizontal.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})], "sticky": "we"})])
    st.configure("Treeview", background=c["bg"], fieldbackground=c["bg"], foreground=c["fg"], bordercolor=c["bg"], borderwidth=0,
                 rowheight=T.px(26), font=T.font(10))
    st.configure("Treeview.Heading", background=c["panel2"], foreground=c["muted"], relief="flat", font=T.font(9, "bold"))
    st.map("Treeview", background=[("selected", c["accent"])], foreground=[("selected", c["accent_fg"])])
    st.configure("Horizontal.TScale", background=c["bg"], troughcolor=c["raised"], bordercolor=c["bg"], lightcolor=c["accent"], darkcolor=c["accent"])
    st.configure("TProgressbar", background=c["accent"], troughcolor=c["raised"], bordercolor=c["bg"], lightcolor=c["accent"], darkcolor=c["accent"])


def bind_wheel(widget, fn):
    """fn(steps): positive = scroll down. Works for Windows, macOS and X11."""
    def w(e):
        d = e.delta
        if sys.platform == "darwin":
            fn(-int(d))
        else:
            fn(-int(d / 120) or (-1 if d > 0 else 1))
    widget.bind("<MouseWheel>", w, add="+")
    widget.bind("<Button-4>", lambda e: fn(-1), add="+")
    widget.bind("<Button-5>", lambda e: fn(1), add="+")


# --------------------------------------------------------------------------- #
# thumbnails, loaded in the background
# --------------------------------------------------------------------------- #
class ThumbLoader:
    """Hands out PhotoImages for items; missing ones are produced by a worker thread (Pillow does the decoding), and
    `on_ready` is called on the Tk thread when something new arrived."""

    def __init__(self, root, data, thumbs, ffmpeg_frame=None, workers=2, limit=900, icon_fn=None):
        self.root, self.data, self.thumbs, self.ffmpeg_frame = root, data, thumbs, ffmpeg_frame
        self.icon_fn = icon_fn                  # Windows: PNG bytes of a program's own icon (None elsewhere)
        self.cache: OrderedDict = OrderedDict()
        self.limit = limit
        self.q: queue.LifoQueue = queue.LifoQueue()
        self.done: queue.Queue = queue.Queue()
        self.pending: set = set()
        self.failed: set = set()
        self.on_ready = None
        for _ in range(workers):
            threading.Thread(target=self._work, daemon=True).start()

    def get(self, it, size: int, radius: int = 8, square: bool = True):
        key = (it.rel, size, square, it.mtime)
        im = self.cache.get(key)
        if im is not None:
            self.cache.move_to_end(key)
            return im
        if key not in self.pending and key not in self.failed:
            self.pending.add(key)
            self.q.put((key, it, size, radius, square))
        return None

    def tool_icon(self, it, size: int):
        """The program's own icon (Windows shell icon) as a PhotoImage, or None (the caller draws a generic one)."""
        if not self.icon_fn or it.ext not in (".exe", ".lnk", ".ico"):
            return None
        return self.get(it, size, 0, False)

    def _work(self):
        import io
        import usb_lib
        while True:
            key, it, size, radius, square = self.q.get()
            try:
                ext = it.ext
                if self.icon_fn and it.category == "Tools":
                    png = self.icon_fn(it.rel)
                    if png:
                        im = Image.open(io.BytesIO(png)).convert("RGBA")
                        im.thumbnail((size, size), Image.LANCZOS)
                        self.done.put((key, im))
                    else:
                        self.done.put((key, None))
                    continue
                got = self.thumbs.get(it, size, square, self.data.meta(it))
                if got is None and ext in usb_lib.VIDEO_EXT and self.ffmpeg_frame:
                    jpg = self.ffmpeg_frame(it.path, size)
                    if jpg:
                        got = self.thumbs.put(it, size, jpg, square)
                if got is None:
                    self.done.put((key, None))
                    continue
                im = Image.open(io.BytesIO(got[0]))
                im.load()
                im = nat_theme.rounded(im, radius)
                self.done.put((key, im))
            except Exception:
                self.done.put((key, None))

    def pump(self):
        n = 0
        while n < 24:
            try:
                key, im = self.done.get_nowait()
            except queue.Empty:
                break
            self.pending.discard(key)
            if im is None:
                self.failed.add(key)
            else:
                self.cache[key] = ImageTk.PhotoImage(im, master=self.root)
                while len(self.cache) > self.limit:
                    self.cache.popitem(last=False)
            n += 1
        if n and self.on_ready:
            self.on_ready()
        return n

    def clear(self):
        self.cache.clear()
        self.failed.clear()


# --------------------------------------------------------------------------- #
# the Surface: a canvas that draws only what is visible
# --------------------------------------------------------------------------- #
class Block:
    """One vertical chunk of a Surface. Subclasses define height(width) and draw(surface, x, y, width, ytop, ybot)."""
    ctx = None

    def height(self, S, width) -> int:
        return 0

    def draw(self, S, x, y, width, vy0, vy1):
        pass


class Message(Block):
    def __init__(self, text, color=None, size=11, pad=40):
        self.text, self.color, self.size, self.pad = text, color, size, pad

    def height(self, S, width):
        f = S.T.font(self.size)
        lines = max(1, sum(1 + len(l) * f.measure("n") // max(80, width - 40) for l in self.text.split("\n")))
        return S.T.px(self.pad) * 2 + lines * f.metrics("linespace")

    def draw(self, S, x, y, width, vy0, vy1):
        S.create_text(x + width // 2, y + S.T.px(self.pad), text=self.text, fill=self.color or S.T.c["muted"], font=S.T.font(self.size),
                      width=max(80, width - 40), anchor="n", justify="center", tags="cell")


class Heading(Block):
    """A text line; if `fold` is given the whole line is clickable (a disclosure heading)."""

    def __init__(self, text, sub="", size=10, weight="bold", color=None, upper=False, fold=None, open_=True, pad=8, count=None, left=0):
        self.text, self.sub, self.size, self.weight, self.color = text, sub, size, weight, color
        self.upper, self.fold, self.open, self.pad, self.count, self.left = upper, fold, open_, pad, count, left
        self.ctx = {"fold": fold} if fold else None

    def height(self, S, width):
        return S.T.font(self.size, self.weight).metrics("linespace") + S.T.px(self.pad) * 2

    def draw(self, S, x, y, width, vy0, vy1):
        T = S.T
        f = T.font(self.size, self.weight)
        h = self.height(S, width)
        tx = x + T.px(self.left)
        if self.fold:
            S.create_text(tx, y + h // 2, text="▾" if self.open else "▸", fill=T.c["muted"], font=f, anchor="w", tags="cell")
            tx += T.px(18)
        txt = self.text.upper() if self.upper else self.text
        S.create_text(tx, y + h // 2, text=txt, fill=self.color or (T.c["muted"] if self.upper else T.c["fg"]), font=f, anchor="w", tags="cell")
        if self.count is not None or self.sub:
            off = f.measure(txt) + T.px(10)
            S.create_text(tx + off, y + h // 2, text=self.sub or str(self.count), fill=T.c["muted"], font=T.font(9), anchor="w", tags="cell")
        if self.fold:
            S.hit(x, y, x + width, y + h, self, None)


class Cells(Block):
    """Tiles in a grid (mode 'grid') or full-width rows (mode 'rows'); draw(S, item, x, y, w, h, index)."""

    def __init__(self, items, draw, tile_w=0, tile_h=0, gap=12, row_h=0, ctx=None):
        self.items, self.drawcb, self.tw, self.th, self.gap, self.rh, self.ctx = items, draw, tile_w, tile_h, gap, row_h, ctx
        self.cols = 1

    def height(self, S, width):
        if self.rh:
            return len(self.items) * S.T.px(self.rh)
        g = S.T.px(self.gap)
        tw = S.T.px(self.tw)
        self.cols = max(1, (width + g) // (tw + g))
        rows = (len(self.items) + self.cols - 1) // self.cols
        return rows * (S.T.px(self.th) + g)

    def draw(self, S, x, y, width, vy0, vy1):
        T = S.T
        n = len(self.items)
        if self.rh:
            rh = T.px(self.rh)
            a, b = max(0, (vy0 - y) // rh), min(n, (vy1 - y) // rh + 1)
            for i in range(a, b):
                self.drawcb(S, self.items[i], x, y + i * rh, width, rh, i)
                S.hit(x, y + i * rh, x + width, y + (i + 1) * rh, self, i)
            return
        g, tw, th = T.px(self.gap), T.px(self.tw), T.px(self.th)
        step = th + g
        a = max(0, (vy0 - y) // step) * self.cols
        b = min(n, ((vy1 - y) // step + 1) * self.cols)
        for i in range(a, b):
            r, c = divmod(i, self.cols)
            cx, cy = x + c * (tw + g), y + r * step
            self.drawcb(S, self.items[i], cx, cy, tw, th, i)
            S.hit(cx, cy, cx + tw, cy + th, self, i)


class Surface(tk.Frame):
    """Canvas + scrollbar. set_blocks() lays the blocks out top to bottom; only visible cells are drawn."""

    def __init__(self, parent, app):
        super().__init__(parent, bg=app.T.c["bg"])
        self.app, self.T = app, app.T
        self.cv = tk.Canvas(self, bg=self.T.c["bg"], highlightthickness=0, bd=0, takefocus=1)
        self.sb = ttk.Scrollbar(self, orient="vertical", command=self._sb)
        self.sb.pack(side="right", fill="y")
        self.cv.pack(side="left", fill="both", expand=True)
        self.blocks: list = []
        self.tops: list = []
        self.total = 0
        self.top = 0
        self.pad = self.T.px(18)
        self.hits: list = []
        self.subs: list = []
        self.hover = None
        self.sel: set = set()
        self.on_click = self.on_double = self.on_context = self.on_hover = self.on_sub = None
        self._job = None
        self._wd = 0
        # forward drawing calls so blocks can use S.create_text(...)
        for n in ("create_text", "create_image", "create_rectangle", "create_line", "create_polygon", "create_oval"):
            setattr(self, n, getattr(self.cv, n))
        self.cv.bind("<Configure>", self._conf)
        self.cv.bind("<Button-1>", self._click)
        self.cv.bind("<Double-Button-1>", self._dbl)
        self.cv.bind("<Button-3>", self._ctx)
        self.cv.bind("<Button-2>", self._ctx)
        self.cv.bind("<Control-Button-1>", self._ctx if sys.platform == "darwin" else (lambda e: None))
        self.cv.bind("<Motion>", self._motion)
        self.cv.bind("<Leave>", lambda e: self._set_hover(None))
        bind_wheel(self.cv, self.scroll_steps)
        for k, d in (("<Prior>", -0.9), ("<Next>", 0.9)):
            self.cv.bind(k, lambda e, d=d: self.scroll_by(int(d * self.cv.winfo_height())))
        self.cv.bind("<Home>", lambda e: self.scroll_to(0))
        self.cv.bind("<End>", lambda e: self.scroll_to(10 ** 9))
        self.cv.bind("<Down>", lambda e: self.scroll_by(self.T.px(60)))
        self.cv.bind("<Up>", lambda e: self.scroll_by(-self.T.px(60)))

    # -- layout ------------------------------------------------------------ #
    def set_blocks(self, blocks, keep_scroll=False):
        top = self.top if keep_scroll else 0
        self.blocks = blocks
        self.relayout()
        self.scroll_to(top)

    def relayout(self):
        w = max(100, self.cv.winfo_width())
        self._wd = w
        inner = w - 2 * self.pad
        y, self.tops = self.T.px(4), []
        for b in self.blocks:
            self.tops.append(y)
            y += b.height(self, inner)
        self.total = y + self.T.px(24)
        self.redraw()

    def _conf(self, e):
        if abs(e.width - self._wd) > 1 or not self.tops:
            self.relayout()
        else:
            self.redraw()

    # -- scrolling --------------------------------------------------------- #
    def _sb(self, *a):
        vh = self.cv.winfo_height()
        if a[0] == "moveto":
            self.scroll_to(int(float(a[1]) * self.total))
        elif a[0] == "scroll":
            n = int(a[1])
            self.scroll_by(n * (vh * 9 // 10 if a[2] == "pages" else self.T.px(60)))

    def scroll_steps(self, n):
        self.scroll_by(n * self.T.px(70))

    def scroll_by(self, dy):
        self.scroll_to(self.top + dy)

    def scroll_to(self, y):
        vh = self.cv.winfo_height()
        y = max(0, min(int(y), max(0, self.total - vh)))
        if y != self.top or self._job is None and not self.hits:
            self.top = y
            self.redraw()
        self._sbset()

    def _sbset(self):
        vh = max(1, self.cv.winfo_height())
        if self.total <= vh:
            self.sb.set(0, 1)
        else:
            self.sb.set(self.top / self.total, min(1.0, (self.top + vh) / self.total))

    # -- drawing ----------------------------------------------------------- #
    def invalidate(self):
        """Redraw soon (collapses bursts of thumbnail arrivals)."""
        if self._job is None:
            self._job = self.after(25, self.redraw)

    def redraw(self):
        if self._job is not None:
            try:
                self.after_cancel(self._job)
            except ValueError:
                pass
        self._job = None
        cv = self.cv
        cv.delete("cell", "hov")
        self.hits = []
        self.subs = []
        self.hover = None
        vh = cv.winfo_height()
        if vh < 5:
            return
        inner = self._wd - 2 * self.pad
        vy0, vy1 = self.top, self.top + vh
        for b, y in zip(self.blocks, self.tops):
            h = b.height(self, inner)
            if y + h < vy0 - 2:
                continue
            if y > vy1 + 2:
                break
            self._draw_block(b, y, inner, vy0, vy1)
        self._sbset()

    def _draw_block(self, b, y, inner, vy0, vy1):
        # blocks draw in window coordinates: shift the visible range so (y, vy0, vy1) are all relative to the top
        b.draw(self, self.pad, y - self.top, inner, 0, vy1 - self.top)

    def hit(self, x0, y0, x1, y1, block, idx):
        self.hits.append((x0, y0, x1, y1, block, idx))

    def sub(self, x0, y0, x1, y1, tag, payload):
        """A small clickable zone inside a cell (pin button, heart ...); checked before the cell itself."""
        self.subs.append((x0, y0, x1, y1, tag, payload))

    def _find_sub(self, e):
        for x0, y0, x1, y1, tag, p in reversed(self.subs):
            if x0 <= e.x < x1 and y0 <= e.y < y1:
                return tag, p
        return None

    def _find(self, e):
        for x0, y0, x1, y1, b, i in reversed(self.hits):
            if x0 <= e.x < x1 and y0 <= e.y < y1:
                return (x0, y0, x1, y1, b, i)
        return None

    def _set_hover(self, h):
        if h == self.hover:
            return
        self.hover = h
        self.cv.delete("hov")
        if h and h[4].ctx and not h[4].ctx.get("fold"):
            x0, y0, x1, y1 = h[:4]
            self.cv.create_rectangle(x0, y0, x1, y1, outline=self.T.c["line"], width=1, tags=("hov",))
            self.cv.tag_lower("hov")
        self.cv.configure(cursor="hand2" if h else "")
        if self.on_hover:
            self.on_hover(h)

    def _motion(self, e):
        self._set_hover(self._find(e))
        if self._find_sub(e):
            self.cv.configure(cursor="hand2")

    def _click(self, e):
        self.cv.focus_set()
        sb = self._find_sub(e)
        if sb and self.on_sub:
            self.on_sub(sb[0], sb[1], e)
            return
        h = self._find(e)
        if h is None:
            if self.on_click:
                self.on_click(None, None, e)
            return
        b, i = h[4], h[5]
        if b.ctx and b.ctx.get("fold"):
            b.ctx["fold"]()
            return
        if self.on_click:
            self.on_click(b, i, e, h)

    def _dbl(self, e):
        h = self._find(e)
        if h and self.on_double and not (h[4].ctx and h[4].ctx.get("fold")):
            self.on_double(h[4], h[5], e)

    def _ctx(self, e):
        h = self._find(e)
        if h and self.on_context and not (h[4].ctx and h[4].ctx.get("fold")):
            self.on_context(h[4], h[5], e)

    # -- helpers for cell drawers --------------------------------------------- #
    def ellipsize(self, text, font, width):
        if width <= 8:
            return ""
        if font.measure(text) <= width:
            return text
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if font.measure(text[:mid] + "…") <= width:
                lo = mid
            else:
                hi = mid - 1
        return text[:lo].rstrip() + "…"

    def rrect(self, x0, y0, x1, y1, r, **kw):
        r = max(1, min(r, (x1 - x0) // 2, (y1 - y0) // 2))
        pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
        kw.setdefault("tags", "cell")
        return self.cv.create_polygon(pts, smooth=True, **kw)


class ImageCache:
    """Flat tiles (rounded rectangles) and other drawn images, kept so they are made once."""

    def __init__(self, root, T):
        self.root, self.T, self.d = root, T, {}

    def tile(self, w, h, r, color):
        k = ("t", w, h, r, color)
        if k not in self.d:
            self.d[k] = ImageTk.PhotoImage(nat_theme.tile_image((w, h), r, color), master=self.root)
        return self.d[k]

    def clear(self):
        self.d.clear()


class Slider(tk.Canvas):
    """A thin themed slider (seek bars, volume). set(v) moves it; on_change(v) while dragging; on_release(v) at the end."""

    def __init__(self, parent, T, lo=0, hi=1000, length=120, on_change=None, on_release=None, bg=None):
        self.T = T
        super().__init__(parent, width=length, height=T.px(22), bg=bg or T.c["panel"], highlightthickness=0, bd=0, cursor="hand2")
        self.lo, self.hi, self.v = lo, hi, lo
        self.on_change, self.on_release = on_change, on_release
        self.dragging = False
        self.bind("<Configure>", lambda e: self.draw())
        self.bind("<ButtonPress-1>", self._p)
        self.bind("<B1-Motion>", self._m)
        self.bind("<ButtonRelease-1>", self._r)

    def get(self):
        return self.v

    def set(self, v):
        if self.dragging:
            return
        self.v = max(self.lo, min(self.hi, v))
        self.draw()

    def _val(self, x):
        w = max(1, self.winfo_width() - 12)
        return self.lo + (self.hi - self.lo) * max(0.0, min(1.0, (x - 6) / w))

    def _p(self, e):
        self.dragging = True
        self.v = self._val(e.x)
        self.draw()
        if self.on_change:
            self.on_change(self.v)

    def _m(self, e):
        self.v = self._val(e.x)
        self.draw()
        if self.on_change:
            self.on_change(self.v)

    def _r(self, e):
        self.dragging = False
        if self.on_release:
            self.on_release(self.v)

    def draw(self):
        c = self.T.c
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 20:
            return
        y, th = h // 2, max(3, self.T.px(4))
        frac = (self.v - self.lo) / float(max(1e-9, self.hi - self.lo))
        x = 6 + frac * (w - 12)
        self.create_rectangle(6, y - th // 2, w - 6, y + th // 2 + 1, fill=c["raised"], outline="")
        self.create_rectangle(6, y - th // 2, x, y + th // 2 + 1, fill=c["accent"], outline="")
        r = self.T.px(6)
        self.create_oval(x - r, y - r, x + r, y + r, fill=c["fg"], outline="")
