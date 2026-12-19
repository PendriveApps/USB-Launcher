# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""USB Launcher: background jobs (copy / move to the PC, speed test), the drop-in inbox and the document text index.

Everything here is standard library. The text index uses SQLite FTS5 when the Python build has it, and quietly
turns itself off when it does not. PDF text is read only if pypdfium2 or pypdf happens to be installed.
"""
from __future__ import annotations

import os
import re
import shutil
import sqlite3
import threading
import time
import zipfile

CHUNK = 1024 * 1024


# --------------------------------------------------------------------------- #
# Jobs: copy / move to the PC, speed test
# --------------------------------------------------------------------------- #
def unique_path(folder: str, name: str) -> str:
    base, ext = os.path.splitext(name)
    p = os.path.join(folder, name)
    n = 2
    while os.path.exists(p):
        p = os.path.join(folder, f"{base} ({n}){ext}")
        n += 1
    return p


class Jobs:
    def __init__(self):
        self._lock = threading.Lock()
        self._jobs: list[dict] = []
        self._n = 0

    def _new(self, kind: str, label: str, total: int) -> dict:
        with self._lock:
            self._n += 1
            j = {"id": self._n, "kind": kind, "label": label, "state": "running", "total": int(total), "done": 0,
                 "files": 0, "cur": "", "error": "", "dest": "", "result": None, "t0": time.time(), "cancel": False}
            self._jobs.append(j)
            del self._jobs[:-25]
            return j

    def active(self) -> int:
        with self._lock:
            return sum(1 for j in self._jobs if j["state"] == "running")

    def listing(self) -> list:
        with self._lock:
            return [{k: v for k, v in j.items() if k != "cancel"} for j in self._jobs]

    def cancel(self, jid: int) -> None:
        with self._lock:
            for j in self._jobs:
                if j["id"] == jid:
                    j["cancel"] = True

    def clear_finished(self) -> None:
        with self._lock:
            self._jobs[:] = [j for j in self._jobs if j["state"] == "running"]

    # -- copy / move ----------------------------------------------------------- #
    def start_copy(self, files: list[tuple[str, str]], dest: str, move: bool, trash_fn, after) -> dict:
        """files: [(path, display name)]. move=True trashes each source once its copy has been verified."""
        total = 0
        for p, _ in files:
            try:
                total += os.path.getsize(p)
            except OSError:
                pass
        label = ("Moving " if move else "Copying ") + (files[0][1] if len(files) == 1 else f"{len(files)} files") + " to this PC"
        j = self._new("move" if move else "copy", label, total)
        j["dest"] = dest

        def work():
            try:
                os.makedirs(dest, exist_ok=True)
                free = shutil.disk_usage(dest).free
                if free < total + 50 * CHUNK:
                    raise OSError("There is not enough free space on the PC for these files.")
                for src, name in files:
                    if j["cancel"]:
                        break
                    j["cur"] = name
                    target = unique_path(dest, os.path.basename(src))
                    part = target + ".part"
                    try:
                        with open(src, "rb") as fi, open(part, "wb") as fo:
                            while True:
                                buf = fi.read(CHUNK)
                                if not buf:
                                    break
                                fo.write(buf)
                                j["done"] += len(buf)
                                if j["cancel"]:
                                    break
                        if j["cancel"]:
                            os.remove(part)
                            break
                        if os.path.getsize(part) != os.path.getsize(src):
                            raise OSError(f"{name}: the copy came out a different size")
                        shutil.copystat(src, part, follow_symlinks=True)
                        os.replace(part, target)
                    except Exception:
                        try:
                            os.remove(part)
                        except OSError:
                            pass
                        raise
                    j["files"] += 1
                    if move:
                        trash_fn(src)
                j["state"] = "cancelled" if j["cancel"] else "done"
            except Exception as e:
                j["state"] = "error"
                j["error"] = str(e)[:300]
            finally:
                j["cur"] = ""
                try:
                    after()
                except Exception:
                    pass
        threading.Thread(target=work, daemon=True).start()
        return {"id": j["id"]}

    # -- speed test -------------------------------------------------------------- #
    def start_speedtest(self, folder: str, mb: int = 32) -> dict:
        j = self._new("speed", "Testing drive speed", mb * 2 * CHUNK)

        def work():
            path = os.path.join(folder, "speedtest.tmp")
            try:
                os.makedirs(folder, exist_ok=True)
                if shutil.disk_usage(folder).free < (mb + 16) * CHUNK:
                    raise OSError("Not enough free space on the drive for the test.")
                block = os.urandom(CHUNK)
                t = time.perf_counter()
                with open(path, "wb") as f:
                    for _ in range(mb):
                        f.write(block)
                        j["done"] += CHUNK
                    f.flush()
                    os.fsync(f.fileno())
                w = time.perf_counter() - t
                t = time.perf_counter()
                with open(path, "rb") as f:
                    while f.read(CHUNK):
                        j["done"] += CHUNK
                r = time.perf_counter() - t
                j["result"] = {"write_mbs": round(mb / max(w, 1e-6), 1), "read_mbs": round(mb / max(r, 1e-6), 1), "mb": mb}
                j["state"] = "done"
            except Exception as e:
                j["state"] = "error"
                j["error"] = str(e)[:300]
            finally:
                try:
                    os.remove(path)
                except OSError:
                    pass
        threading.Thread(target=work, daemon=True).start()
        return {"id": j["id"]}


# --------------------------------------------------------------------------- #
# Drop-in inbox: where an uploaded file goes
# --------------------------------------------------------------------------- #
def inbox_folder(cfg, files_root: str, name: str, sort: bool, category_of) -> str:
    """Folder (absolute) a dropped file belongs in: the Inbox, or the folder of its category when sorting."""
    inbox = os.path.join(files_root, str(cfg.data.get("inbox", "Inbox")).strip().strip("/\\") or "Inbox")
    if not sort:
        return inbox
    cat = category_of(name)
    if not cat or cat == "Other":
        return inbox
    for prefix, c in cfg.folder_rules:               # a folder the user already assigned to this category
        if c == cat and os.path.isdir(prefix):
            return prefix
    return os.path.join(files_root, cat)


# --------------------------------------------------------------------------- #
# Text index (SQLite FTS5)
# --------------------------------------------------------------------------- #
TEXT_LIKE = {".txt", ".md", ".markdown", ".csv", ".log", ".json", ".xml", ".html", ".htm", ".ini", ".cfg", ".conf",
             ".yml", ".yaml", ".toml", ".py", ".js", ".ts", ".c", ".h", ".cpp", ".cs", ".java", ".sh", ".bat", ".ps1",
             ".sql", ".srt", ".vtt", ".tex", ".nfo", ".rtf"}
ZIP_XML = {".docx": ("word/document.xml",), ".odt": ("content.xml",), ".ods": ("content.xml",), ".odp": ("content.xml",),
           ".pptx": None, ".xlsx": ("xl/sharedStrings.xml",)}
MAX_TEXT_FILE = 4 * 1024 * 1024
MAX_PDF = 40 * 1024 * 1024
MAX_CHARS = 400_000
TAG = re.compile(r"<[^>]+>")
WS = re.compile(r"\s+")


def _xml_text(raw: bytes) -> str:
    s = raw.decode("utf-8", "ignore")
    s = re.sub(r"</(w:p|a:p|text:p|si|row)>", " ", s)
    s = TAG.sub(" ", s)
    s = s.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&apos;", "'")
    return WS.sub(" ", s).strip()


def _pdf_text(path: str) -> str:
    try:
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(path)
        out = []
        for i in range(min(len(pdf), 300)):
            out.append(pdf[i].get_textpage().get_text_range())
            if sum(map(len, out)) > MAX_CHARS:
                break
        return " ".join(out)
    except Exception:
        pass
    try:
        from pypdf import PdfReader
        r = PdfReader(path)
        out = []
        for pg in r.pages[:300]:
            out.append(pg.extract_text() or "")
            if sum(map(len, out)) > MAX_CHARS:
                break
        return " ".join(out)
    except Exception:
        return ""


def extract_text(path: str, ext: str, size: int) -> str:
    try:
        if ext in TEXT_LIKE:
            if size > MAX_TEXT_FILE:
                return ""
            with open(path, "rb") as f:
                raw = f.read(MAX_TEXT_FILE)
            if b"\x00" in raw[:4096]:
                return ""
            for enc in ("utf-8-sig", "utf-16", "cp1252"):
                try:
                    txt = raw.decode(enc)
                    break
                except UnicodeError:
                    continue
            else:
                txt = raw.decode("latin-1")
            if ext in (".html", ".htm", ".xml", ".rtf"):
                txt = TAG.sub(" ", txt)
            return WS.sub(" ", txt)[:MAX_CHARS]
        if ext in ZIP_XML:
            if size > 60 * 1024 * 1024:
                return ""
            with zipfile.ZipFile(path) as z:
                names = ZIP_XML[ext]
                if names is None:                                   # pptx: every slide
                    names = sorted(n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n))
                parts = []
                for n in names:
                    if n in z.namelist():
                        with z.open(n) as f:
                            parts.append(_xml_text(f.read(8 * 1024 * 1024)))
                return " ".join(parts)[:MAX_CHARS]
        if ext == ".pdf":
            if size > MAX_PDF:
                return ""
            return WS.sub(" ", _pdf_text(path))[:MAX_CHARS]
    except Exception:
        return ""
    return ""


INDEXED_EXT = TEXT_LIKE | set(ZIP_XML) | {".pdf"}


class TextIndex:
    def __init__(self, db_path: str):
        self.path = db_path
        self.ok = True
        self.total = 0
        self.pending = 0
        self.busy = False
        self._lock = threading.Lock()
        self._again = False
        try:
            c = self._conn()
            c.execute("CREATE TABLE IF NOT EXISTS docs(rel TEXT PRIMARY KEY, size INTEGER, mtime REAL)")
            c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(body, rel UNINDEXED, tokenize='unicode61 remove_diacritics 2')")
            c.commit()
            self.total = c.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
            c.close()
        except Exception:
            self.ok = False

    def _conn(self):
        c = sqlite3.connect(self.path, timeout=10)
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=OFF")
        return c

    def update(self, items) -> None:
        """Index new or changed files in the background, forget vanished ones. Safe to call after every scan."""
        if not self.ok:
            return
        snap = [(i.rel, i.path, i.ext, i.size, i.mtime) for i in items if i.ext in INDEXED_EXT]
        with self._lock:
            if self.busy:
                self._again = snap
                return
            self.busy = True
        threading.Thread(target=self._work, args=(snap,), daemon=True).start()

    def _work(self, snap) -> None:
        try:
            while True:
                c = self._conn()
                have = {r[0]: (r[1], r[2]) for r in c.execute("SELECT rel,size,mtime FROM docs")}
                now = {s[0] for s in snap}
                for rel in set(have) - now:
                    c.execute("DELETE FROM docs WHERE rel=?", (rel,))
                    c.execute("DELETE FROM fts WHERE rel=?", (rel,))
                todo = [s for s in snap if have.get(s[0]) != (s[3], s[4])]
                self.pending = len(todo)
                c.commit()
                for rel, path, ext, size, mtime in todo:
                    text = extract_text(path, ext, size)
                    c.execute("DELETE FROM fts WHERE rel=?", (rel,))
                    if text:
                        c.execute("INSERT INTO fts(body, rel) VALUES(?,?)", (text, rel))
                    c.execute("INSERT OR REPLACE INTO docs(rel,size,mtime) VALUES(?,?,?)", (rel, size, mtime))
                    self.pending -= 1
                    if self.pending % 25 == 0:
                        c.commit()
                    time.sleep(0.01)
                c.commit()
                self.total = c.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
                c.close()
                with self._lock:
                    nxt, self._again = self._again, False
                    if not nxt:
                        self.busy = False
                        self.pending = 0
                        return
                snap = nxt
        except Exception:
            self.ok = False
            self.busy = False

    def search(self, q: str, limit: int = 40) -> list:
        words = re.findall(r"\w+", q, flags=re.UNICODE)[:8]
        if not self.ok or not words:
            return []
        expr = " ".join('"%s"*' % w.replace('"', "") for w in words)
        try:
            c = self._conn()
            rows = c.execute(
                "SELECT rel, snippet(fts, 0, char(1), char(2), ' … ', 14) FROM fts WHERE fts MATCH ? ORDER BY rank LIMIT ?",
                (expr, limit)).fetchall()
            c.close()
            return [[r[0], r[1]] for r in rows]
        except Exception:
            return []

    def state(self) -> dict:
        return {"ok": self.ok, "indexed": self.total, "pending": self.pending, "busy": self.busy}


# --------------------------------------------------------------------------- #
# quiet duplicate detection: Photos / Videos / Music / Documents list identical files once
# --------------------------------------------------------------------------- #
DUP_CATS = ("Pictures", "Movies", "Music", "Documents", "Tools")


class DupHider:
    """Finds exact duplicates in the background and remembers hashes in .launcher/dupcache.json.

    Only files that share a size with another file are read: the first 64 KB first, the whole file only if that
    matches. Reads are in small pieces with short pauses so a slow USB drive stays usable while it works.
    hidden() keeps the oldest copy of each set; a copy that is a favourite or in an album/playlist is never hidden."""

    PART = 65536
    CHUNK = 262144
    PAUSE = 0.008

    def __init__(self, core, cache_path: str):
        self.core, self.cache_path = core, cache_path
        self.cache: dict = {}
        self.groups: list = []          # lists of rels with identical content
        self.rev = 0
        self.busy = False
        self._lock = threading.Lock()
        self._again = False
        try:
            import json
            with open(cache_path, "r", encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict):
                self.cache = {k: v for k, v in d.items() if isinstance(v, dict)}
        except Exception:
            self.cache = {}

    @staticmethod
    def _key(it) -> str:
        return f"{it.rel}|{it.size}|{int(it.mtime)}"

    def _hash(self, path: str, limit: int | None) -> str | None:
        import hashlib
        h = hashlib.sha1()
        left = limit
        try:
            with open(path, "rb") as f:
                while True:
                    n = self.CHUNK if left is None else min(self.CHUNK, left)
                    if n <= 0:
                        break
                    b = f.read(n)
                    if not b:
                        break
                    h.update(b)
                    if left is not None:
                        left -= len(b)
                    time.sleep(self.PAUSE)
        except OSError:
            return None
        return h.hexdigest()

    def request(self):
        """Start (or queue) a pass over the current item list."""
        with self._lock:
            if self.busy:
                self._again = True
                return
            self.busy = True
        threading.Thread(target=self._run, name="usbl-dups", daemon=True).start()

    def _run(self):
        try:
            while True:
                self._again = False
                try:
                    self._pass()
                except Exception:
                    pass
                with self._lock:
                    if not self._again:
                        self.busy = False
                        return
        except Exception:
            self.busy = False

    def _pass(self):
        items = [i for i in self.core.items if i.category in DUP_CATS and i.size >= 1024]
        by_size: dict = {}
        for it in items:
            by_size.setdefault(it.size, []).append(it)
        live = set()
        dirty = False
        groups: list = []

        def got(it, tag, limit):
            nonlocal dirty
            k = self._key(it)
            live.add(k)
            e = self.cache.setdefault(k, {})
            if tag not in e:
                h = self._hash(it.path, limit)
                if h is None:
                    return None
                e[tag] = h
                dirty = True
            return e[tag]

        for g in by_size.values():
            if len(g) < 2:
                continue
            parts: dict = {}
            for it in g:
                h = got(it, "p", self.PART)
                if h:
                    parts.setdefault(h, []).append(it)
            for pg in parts.values():
                if len(pg) < 2:
                    continue
                full: dict = {}
                for it in pg:
                    h = got(it, "f", None)
                    if h:
                        full.setdefault(h, []).append(it.rel)
                groups += [x for x in full.values() if len(x) > 1]
            if self._again:
                break
        if not self._again:
            for k in [k for k in self.cache if k not in live]:
                del self.cache[k]
                dirty = True
        groups.sort()
        if groups != self.groups:
            self.groups = groups
            self.rev += 1
        if dirty:
            self._save()

    def _save(self):
        try:
            from usb_core import write_json
            write_json(self.cache_path, self.cache)
        except Exception:
            pass

    def hidden(self) -> list:
        """Rels to leave out of the media lists: every copy after the first in each set."""
        if not self.groups:
            return []
        lib = self.core.lib
        refs = {r for r, v in lib.rows.items() if v.get("fav")}
        for c in lib.cols.values():
            refs.update(c.get("items") or [])
        refs.update(i.rel for i in getattr(self.core, "pins", []))
        by_rel = {i.rel: i for i in self.core.items}
        out = []
        for g in self.groups:
            its = [by_rel[r] for r in g if r in by_rel]
            if len(its) < 2:
                continue
            its.sort(key=lambda i: (i.rel not in refs, i.mtime, len(i.rel), i.rel))
            out += [i.rel for i in its[1:] if i.rel not in refs]
        return out
