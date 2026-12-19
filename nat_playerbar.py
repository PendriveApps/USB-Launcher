# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""The music player: queue, shuffle, repeat, resume, and the bar along the bottom of the window."""
from __future__ import annotations

import random
import tkinter as tk

import usb_lib
import nat_player
import nat_widgets as W


class Player:
    def __init__(self, app):
        self.app = app
        self.T = app.T
        self.audio = nat_player.Audio(on_end=lambda: app.call_soon(self._ended))
        self.audio.set_volume(float(app.core.cfg.data.get("volume", 0.8)))
        self.queue: list = []
        self.i = -1
        self.cur = None
        self.shuffle = False
        self.repeat = 0              # 0 off, 1 all, 2 one
        self.length = 0.0
        self.paused = False
        self._seeking = False
        self._job = None
        self._cover = None
        self.bar = None
        self._last_save = 0.0

    # -- bar ------------------------------------------------------------------ #
    def build(self, parent):
        T, c = self.T, self.T.c
        self.parent = parent
        self.bar = tk.Frame(parent, bg=c["panel"])
        line = tk.Frame(self.bar, bg=c["line"], height=1)
        line.pack(fill="x")
        row = tk.Frame(self.bar, bg=c["panel"])
        row.pack(fill="x", padx=T.px(10), pady=T.px(6))
        self.cover_l = tk.Label(row, bg=c["panel2"], width=T.px(5), height=T.px(2))
        self.cover_l.pack(side="left")
        meta = tk.Frame(row, bg=c["panel"])
        meta.pack(side="left", padx=10)
        self.title_l = tk.Label(meta, text="", bg=c["panel"], fg=c["fg"], font=T.font(10, "bold"), anchor="w", width=22)
        self.title_l.pack(anchor="w")
        self.sub_l = tk.Label(meta, text="", bg=c["panel"], fg=c["muted"], font=T.font(9), anchor="w", width=26)
        self.sub_l.pack(anchor="w")
        for name, tip, fn in (("prev", "Previous", self.prev), ("play", "Play / pause (Space)", self.toggle), ("next", "Next", self.next)):
            b = W.Btn(row, T, icon=name, kind="icon", tip=tip, command=fn)
            b.pack(side="left", padx=1)
            if name == "play":
                self.playb = b
        self.shufb = W.Btn(row, T, icon="shuffle", kind="icon", tip="Shuffle", command=self.toggle_shuffle)
        self.shufb.pack(side="left", padx=(8, 0))
        self.repb = W.Btn(row, T, icon="repeat", kind="icon", tip="Repeat", command=self.cycle_repeat)
        self.repb.pack(side="left")
        self.time_l = tk.Label(row, text="0:00", bg=c["panel"], fg=c["muted"], font=T.font(9), width=5)
        self.time_l.pack(side="left", padx=(8, 0))
        self.seek = W.Slider(row, T, 0, 1000, T.px(120), on_change=lambda v: setattr(self, "_seeking", True), on_release=self._seek_release)
        self.seek.pack(side="left", fill="x", expand=True, padx=4)
        self.len_l = tk.Label(row, text="0:00", bg=c["panel"], fg=c["muted"], font=T.font(9), width=5)
        self.len_l.pack(side="left")
        W.Btn(row, T, icon="queue", kind="icon", tip="Queue", command=self.show_queue).pack(side="left")
        W.Btn(row, T, icon="close", kind="icon", tip="Stop and close the player", command=self.stop).pack(side="left")
        self.vol = W.Slider(row, T, 0, 100, T.px(80), on_change=lambda v: self._vol(int(v)))
        self.vol.set(int(self.audio.volume * 100))
        self.vol.pack(side="right")
        tk.Label(row, image=T.icon("volume", 16, c["muted"]), bg=c["panel"]).pack(side="right")
        self._style_toggles()

    def _style_toggles(self):
        c = self.T.c
        self.shufb.configure(image=self.T.icon("shuffle", 18, c["accent"] if self.shuffle else c["muted"]))
        self.repb.configure(image=self.T.icon("repeat1" if self.repeat == 2 else "repeat", 18, c["accent"] if self.repeat else c["muted"]))

    def _show_bar(self, on):
        if on and not self.bar.winfo_ismapped():
            self.bar.pack(fill="x")
        elif not on:
            self.bar.pack_forget()

    # -- transport ---------------------------------------------------------------- #
    def play_list(self, items, idx=0):
        if not items:
            return
        self.queue = list(items)
        self.play_index(max(0, min(idx, len(self.queue) - 1)))

    def play_shuffled(self, items):
        if not items:
            return
        q = list(items)
        random.shuffle(q)
        self.shuffle = True
        self._style_toggles()
        self.play_list(q, 0)

    def enqueue(self, items, nxt=False):
        if not self.queue:
            return self.play_list(items, 0)
        if nxt:
            self.queue[self.i + 1:self.i + 1] = list(items)
        else:
            self.queue += list(items)
        self.app.toast(f"{'Playing next' if nxt else 'Added to queue'}: {len(items)} song{'s' if len(items) != 1 else ''}")

    def play_index(self, i, start=None):
        self._save_pos()
        if not (0 <= i < len(self.queue)):
            return
        self.i = i
        it = self.cur = self.queue[i]
        d = self.app.data
        m = d.meta(it)
        self.length = float(m.get("length") or 0)
        resume = d.st(it)["pos"] if start is None else start
        if start is None and self.length and not (30 < resume < self.length - 10):
            resume = 0.0
        elif start is None and not self.length:
            resume = 0.0
        self._pause_video()
        try:
            self.audio.play(it.path, resume or 0.0, self.length)
        except Exception as e:
            self.app.toast(f"Cannot play {it.name}: {e}", err=True)
            return
        self.paused = False
        d.played(it)
        self._show_bar(True)
        self._draw_now()
        self.playb.set(icon="pause")
        self._arm()
        self._tray()
        self.app.surface and self.app.surface.invalidate()

    def _draw_now(self):
        d, it = self.app.data, self.cur
        self.title_l.configure(text=d.title(it)[:60])
        self.sub_l.configure(text=(d.sub(it) or it.name)[:60])
        self.len_l.configure(text=usb_lib.fmt_time(self.length) if self.length else "")
        self._cover = None
        self.cover_l.configure(image="", text="")
        ci = self.app.loader.get(it, 64, self.T.px(6))
        if ci is not None:
            self._cover = ci
            self.cover_l.configure(image=ci, width=ci.width(), height=ci.height())
        else:
            self.cover_l.configure(image=self.T.icon("music", 24, self.T.c["muted"]), width=self.T.px(44), height=self.T.px(44))

    def refresh_meta(self):
        if self.cur is not None and self.bar is not None and self.bar.winfo_ismapped():
            self._draw_now()

    def _tray(self):
        """Tell the tray (menu, tooltip) what is playing, so it can be controlled with the window closed."""
        sh = getattr(self.app, "shell", None)
        if sh is not None and hasattr(sh, "now_changed"):
            try:
                sh.now_changed()
            except Exception:
                pass

    def _pause_video(self):
        """One thing at a time: starting or resuming music pauses a video that is playing."""
        v = self.app._viewer
        if v is not None and hasattr(v, "pause_if_playing"):
            v.pause_if_playing()

    def toggle(self):
        if self.cur is None:
            return
        if self.paused:
            self._pause_video()
        self.paused = not self.paused
        self.audio.pause(self.paused)
        self.playb.set(icon="play" if self.paused else "pause")
        self._tray()
        self.app.surface and self.app.surface.invalidate()

    def next(self):
        if not self.queue:
            return
        if self.shuffle and len(self.queue) > 1:
            j = random.choice([k for k in range(len(self.queue)) if k != self.i])
        else:
            j = self.i + 1
            if j >= len(self.queue):
                if self.repeat == 1:
                    j = 0
                else:
                    return self.stop()
        self.play_index(j, 0.0)

    def prev(self):
        if self.audio.pos > 3 or self.i <= 0:
            self.play_index(self.i, 0.0)
        else:
            self.play_index(self.i - 1, 0.0)

    def _ended(self):
        if self.cur is None:
            return
        self.app.data.set_state(self.cur, pos=0.0)
        if self.repeat == 2:
            return self.play_index(self.i, 0.0)
        if not self.app.core.cfg.data.get("autoplay_next", True) and not (self.i + 1 < len(self.queue)):
            return self.stop()
        self.next()

    def toggle_shuffle(self):
        self.shuffle = not self.shuffle
        self._style_toggles()

    def cycle_repeat(self):
        self.repeat = (self.repeat + 1) % 3
        self._style_toggles()

    def stop(self):
        self._save_pos()
        self.audio.stop()
        self.cur = None
        self._tray()
        self.queue, self.i = [], -1
        if self._job:
            self.app.root.after_cancel(self._job)
            self._job = None
        self._show_bar(False)
        if self.app.surface:
            self.app.surface.invalidate()

    def shutdown(self):
        self._save_pos()
        self.audio.stop()

    def _vol(self, v):
        self.audio.set_volume(v / 100.0)
        self.app.core.cfg.data["volume"] = v / 100.0

    def _seek_release(self, v):
        self._seeking = False
        if self.cur is not None and self.length:
            self.play_index(self.i, v / 1000.0 * self.length)

    def _arm(self):
        if self._job:
            self.app.root.after_cancel(self._job)
        self._job = self.app.root.after(400, self._tick)

    def _tick(self):
        self._job = None
        if self.cur is None or self.app.closing:
            return
        p = self.audio.pos
        self.time_l.configure(text=usb_lib.fmt_time(p))
        if self.length and not self._seeking:
            self.seek.set(int(min(1.0, p / self.length) * 1000))
        import time
        if time.time() - self._last_save > 15 and self.length > 600 and not self.paused:
            self._last_save = time.time()
            self._save_pos()
        self._arm()

    def _save_pos(self):
        it = self.cur
        if it is None or not self.length or self.length < 600:        # only long recordings resume (podcasts, audiobooks)
            return
        p = self.audio.pos
        self.app.data.lib.update(it.rel, pos=(p if 30 < p < self.length - 15 else 0.0))

    def show_queue(self):
        if not self.queue:
            return
        d = self.app.data
        lo = max(0, self.i - 3)
        entries = [("-", f"Queue ({len(self.queue)})")]
        for k in range(lo, min(len(self.queue), lo + 25)):
            it = self.queue[k]
            entries.append((("▶ " if k == self.i else "   ") + d.title(it)[:60], lambda k=k: self.play_index(k, 0.0)))
        W.popup(self.app, self.bar.winfo_rootx() + 300, self.bar.winfo_rooty() - 200, entries)
