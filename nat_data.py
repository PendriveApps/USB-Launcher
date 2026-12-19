# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""The native window's view of the drive: items by category, tags, favourites, playlists, search and sorting.
It reads straight from usb_core / usb_lib in the same process."""
from __future__ import annotations

import datetime
import os
import re

import usb_core
import usb_lib

BLANK = {"fav": 0, "rating": 0, "plays": 0, "last": 0.0, "notes": "", "tags": "", "pos": 0.0}
nat_key = usb_lib.natural_key


def kind(it) -> str:
    return usb_lib.kind_of(it.ext)


class Data:
    def __init__(self, core: usb_core.Core, svc):
        self.core = core
        self.svc = svc                          # usb_service.Service used as a plain in-process helper (never started)
        self.lib = core.lib
        self.items: list = []
        self.byrel: dict = {}
        self.bycat: dict = {}
        self.hid: list = []
        self.hidset: set = set()
        self.pins: list = []
        self.dup_hidden: set = set()
        self.dup_cats: dict = {}
        self.dup_on = True
        self._rev = {"scan": -1, "meta": -1, "dup": -1}
        self.listeners: list = []
        self.refresh()

    # -- keeping in step ---------------------------------------------------- #
    def on(self, fn):
        self.listeners.append(fn)

    def fire(self, what: str):
        for fn in list(self.listeners):
            try:
                fn(what)
            except Exception:
                import traceback
                traceback.print_exc()

    def refresh(self):
        c = self.core
        self.items = list(c.items)
        self.byrel = {i.rel: i for i in self.items}
        self.hid = list(c.hidden_items)
        self.hidset = {i.rel for i in self.hid}
        for i in self.hid:
            self.byrel.setdefault(i.rel, i)
        self.pins = list(c.pins)
        for i in self.pins:
            self.byrel.setdefault(i.rel, i)
        self.refresh_dupes(False)
        self.rebuild()
        self._rev["scan"] = c.scan_rev

    def refresh_dupes(self, rebuild=True):
        d = self.svc.dupes
        self.dup_on = bool(self.core.cfg.data.get("hide_duplicates", True))
        hid = d.hidden() if self.dup_on else []
        self.dup_hidden = set(hid)
        cats = {}
        for r in hid:
            it = self.byrel.get(r)
            cats[it.category if it else ""] = cats.get(it.category if it else "", 0) + 1
        self.dup_cats = cats
        self._rev["dup"] = d.rev
        if rebuild:
            self.rebuild()

    def rebuild(self):
        self.bycat = {}
        hide = self.dup_hidden if self.dup_on else ()
        for i in self.items:
            if i.rel not in hide:
                self.bycat.setdefault(i.category, []).append(i)

    def poll(self) -> list[str]:
        """Compare revision numbers with the background workers; returns what changed."""
        ch = []
        c, s = self.core, self.svc
        if c.scan_rev != self._rev["scan"]:
            self.refresh()
            ch.append("items")
        if s.dupes.rev != self._rev["dup"]:
            self.refresh_dupes()
            ch.append("items")
        if s.loader.rev != self._rev["meta"]:
            self._rev["meta"] = s.loader.rev
            ch.append("meta")
        return ch

    def dup_note(self, cat: str) -> str:
        n = self.dup_cats.get(cat, 0) if self.dup_on else 0
        return f"{n} {'copy' if n == 1 else 'copies'} hidden" if n else ""

    # -- lookups -------------------------------------------------------------- #
    def items_of(self, cat: str) -> list:
        return self.bycat.get(cat, [])

    def meta(self, it) -> dict:
        m = self.lib.meta.get(it.rel)
        return m["d"] if m else {}

    def st(self, it) -> dict:
        return self.lib.rows.get(it.rel) or BLANK

    def tdate(self, it) -> float:
        return self.meta(it).get("t") or it.mtime

    def title(self, it) -> str:
        if kind(it) == "audio":
            return self.meta(it).get("title") or os.path.splitext(it.name)[0]
        return it.name

    def sub(self, it) -> str:
        m = self.meta(it)
        return " · ".join(x for x in (m.get("artist"), m.get("album")) if x)

    def is_pinned(self, it) -> bool:
        return any(p.rel == it.rel for p in self.pins)

    def doc_kind(self, it):
        n = it.name.lower()
        if re.search(r"\.(tar\.gz|tar\.bz2|tar\.xz)$", n):
            return "archive"
        return self.svc.docext().get(it.ext)

    # -- state changes ---------------------------------------------------------- #
    def set_state(self, it, **kw):
        self.lib.update(it.rel, **kw)
        self.fire("state")
        if "fav" in kw:
            self.svc.dupes.request()

    def toggle_fav(self, it):
        self.set_state(it, fav=0 if self.st(it)["fav"] else 1)

    def played(self, it):
        self.lib.bump(it.rel)

    def cols_of(self, typ: str) -> list:
        return sorted((c for c in self.lib.cols.values() if c["type"] == typ), key=lambda c: nat_key(c["name"]))

    # -- music groups ------------------------------------------------------------ #
    def music_groups(self, how: str) -> list:
        groups: dict = {}
        for it in self.items_of("Music"):
            m = self.meta(it)
            if how == "albums":
                artist = m.get("albumartist") or m.get("artist") or "Unknown artist"
                album = m.get("album") or "Unknown album"
                key, title, sub = artist + "\x01" + album, album, artist
            elif how == "artists":
                key = title = m.get("albumartist") or m.get("artist") or "Unknown artist"
                sub = ""
            else:
                key = title = m.get("genre") or "Unknown genre"
                sub = ""
            g = groups.setdefault(key, {"key": key, "title": title, "sub": sub, "items": []})
            g["items"].append(it)
        out = sorted(groups.values(), key=lambda g: nat_key(g["title"]))
        for g in out:
            g["items"].sort(key=lambda i: (self.meta(i).get("track") or 999, nat_key(self.title(i))))
        return out

    def cover_of(self, items):
        for i in items:
            if self.meta(i).get("art"):
                return i
        return items[0] if items else None

    # -- search ---------------------------------------------------------------------- #
    def search(self, q: str) -> list:
        tokens = [t for t in q.lower().split() if t]
        if not tokens:
            return []
        out = []
        for it in self.items:
            m, s = self.meta(it), self.st(it)
            name_hay = (it.name + " " + it.rel).lower()
            meta_hay = " ".join(str(m.get(k, "") or "") for k in ("title", "artist", "album", "albumartist", "genre")).lower()
            note_hay = (s["tags"] + " " + s["notes"]).lower()
            why, ok = "", True
            for t in tokens:
                if t in name_hay:
                    continue
                if t in meta_hay:
                    why = why or "tag"
                elif t in note_hay:
                    why = why or "note"
                elif re.fullmatch(r"\d{4}", t) and it.category in ("Pictures", "Movies") \
                        and datetime.datetime.fromtimestamp(self.tdate(it)).year == int(t):
                    why = why or "date"
                else:
                    ok = False
                    break
            if ok:
                out.append((it, why))
        first = tokens[0]
        out.sort(key=lambda p: (not p[0].name.lower().startswith(first), nat_key(p[0].name)))
        return out[:400]

    def text_search(self, q: str) -> list:
        t = self.svc.tindex
        if not t:
            return []
        hits = []
        for rel, snip in t.search(q):
            it = self.core.find(rel)
            if it is not None:
                hits.append((it, snip))
        return hits

    # -- sorting ----------------------------------------------------------------------- #
    def sort(self, items: list, key: str, rev: bool) -> list:
        f = {
            "name": lambda i: nat_key(i.name), "size": lambda i: i.size, "mtime": lambda i: i.mtime,
            "title": lambda i: nat_key(self.title(i)), "artist": lambda i: nat_key(self.meta(i).get("artist") or ""),
            "album": lambda i: nat_key(self.meta(i).get("album") or ""), "time": lambda i: self.meta(i).get("length") or 0,
            "date": lambda i: self.tdate(i),
        }.get(key, lambda i: nat_key(i.name))
        out = sorted(items, key=f)
        return out[::-1] if rev else out


def human_size(n: float) -> str:
    n = float(n)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024
    return ""


def fmt_date(t: float) -> str:
    try:
        return datetime.datetime.fromtimestamp(t).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return ""
