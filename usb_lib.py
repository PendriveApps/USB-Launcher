# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""
usb_lib.py - the launcher's library, with no user interface: the SQLite sidecar (favourites, ratings, notes,
playlists, cached tags), thumbnails, the background tag reader, file properties, the duplicate finder and the
storage report. usb_service.py and the window's data model (nat_data.py) are what talk to it.

Nothing here writes next to your files: everything goes into the launcher's own .launcher folder.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import sqlite3
import threading
import time
import uuid

from PIL import Image, ImageOps

import usb_tags

RESAMPLE = getattr(Image, "Resampling", Image).LANCZOS
PIL_EXT = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tif", ".tiff"}
IMAGE_EXT = PIL_EXT | {".heic", ".svg"}
VIDEO_EXT = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".m4v", ".mpg", ".mpeg", ".flv"}
AUDIO_EXT = {".mp3", ".flac", ".wav", ".ogg", ".m4a", ".aac", ".wma", ".opus"}
META_V = 2   # bump to make every cached tag record be read again


def natural_key(s: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s.lower())]


def fmt_time(s: float) -> str:
    s = max(0, int(s))
    h, r = divmod(s, 3600)
    m, sec = divmod(r, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def kind_of(ext: str) -> str:
    ext = ext.lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in VIDEO_EXT:
        return "video"
    if ext in AUDIO_EXT:
        return "audio"
    return "other"


def read_tags(path: str, rel: str | None = None) -> dict:
    """Music tags (title, artist, albumartist, album, genre, year, track, length, art); missing fields are guessed
    from the file and folder names; art is 1 (embedded), 2 (folder picture) or 0."""
    d = usb_tags.describe(path, rel)
    d.pop("tagged", None)
    d["v"] = META_V
    return d


# --------------------------------------------------------------------------- #
# sidecar library
# --------------------------------------------------------------------------- #
def _blank() -> dict:
    return {"fav": 0, "rating": 0, "plays": 0, "last": 0.0, "notes": "", "tags": "", "pos": 0.0}


class Library:
    """SQLite sidecar. Everything is held in memory; the database is opened only for each write and
    closed again, so no file handle stays open on a removable drive."""

    def __init__(self, path: str):
        self.path = path
        self.lock = threading.Lock()
        self.writable, self.error = True, ""
        self.rows: dict = {}
        self.meta: dict = {}
        self.cols: dict = {}
        self._run(self._init_db)

    def _run(self, fn) -> bool:
        if not self.writable:
            return False
        with self.lock:
            try:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                c = sqlite3.connect(self.path, timeout=5)
                try:
                    c.execute("PRAGMA synchronous=FULL")
                    fn(c)
                    c.commit()
                    return True
                finally:
                    c.close()
            except (sqlite3.Error, OSError) as e:
                self.error, self.writable = str(e), False
                return False

    def _init_db(self, c):
        c.execute("CREATE TABLE IF NOT EXISTS items(rel TEXT PRIMARY KEY, fav INTEGER NOT NULL DEFAULT 0, "
                  "rating INTEGER NOT NULL DEFAULT 0, plays INTEGER NOT NULL DEFAULT 0, last REAL NOT NULL DEFAULT 0)")
        have = {r[1] for r in c.execute("PRAGMA table_info(items)")}
        for col, ddl in (("notes", "TEXT NOT NULL DEFAULT ''"), ("tags", "TEXT NOT NULL DEFAULT ''"),
                         ("pos", "REAL NOT NULL DEFAULT 0")):
            if col not in have:
                c.execute(f"ALTER TABLE items ADD COLUMN {col} {ddl}")
        c.execute("CREATE TABLE IF NOT EXISTS meta(rel TEXT PRIMARY KEY, size INTEGER, mtime REAL, data TEXT)")
        c.execute("CREATE TABLE IF NOT EXISTS collections(id TEXT PRIMARY KEY, type TEXT, name TEXT, items TEXT)")
        for rel, fav, rating, plays, last, notes, tags, pos in c.execute(
                "SELECT rel,fav,rating,plays,last,notes,tags,pos FROM items"):
            self.rows[rel] = {"fav": fav, "rating": rating, "plays": plays, "last": last,
                              "notes": notes or "", "tags": tags or "", "pos": pos or 0.0}
        for rel, size, mtime, data in c.execute("SELECT rel,size,mtime,data FROM meta"):
            try:
                self.meta[rel] = {"size": size, "mtime": mtime, "d": json.loads(data or "{}")}
            except ValueError:
                pass
        for cid, typ, name, items in c.execute("SELECT id,type,name,items FROM collections"):
            try:
                self.cols[cid] = {"id": cid, "type": typ, "name": name, "items": json.loads(items or "[]")}
            except ValueError:
                pass

    # -- per-item state ----------------------------------------------------- #
    def get(self, rel: str) -> dict:
        return self.rows.get(rel) or _blank()

    def _save(self, rel: str):
        r = dict(self.rows[rel])
        self._run(lambda c: c.execute(
            "INSERT INTO items(rel,fav,rating,plays,last,notes,tags,pos) VALUES(?,?,?,?,?,?,?,?) "
            "ON CONFLICT(rel) DO UPDATE SET fav=excluded.fav, rating=excluded.rating, plays=excluded.plays, "
            "last=excluded.last, notes=excluded.notes, tags=excluded.tags, pos=excluded.pos",
            (rel, r["fav"], r["rating"], r["plays"], r["last"], r["notes"], r["tags"], r["pos"])))

    def update(self, rel: str, **kw):
        self.rows.setdefault(rel, _blank()).update(kw)
        self._save(rel)

    def bump(self, rel: str):
        r = self.rows.setdefault(rel, _blank())
        r["plays"] += 1
        r["last"] = time.time()
        self._save(rel)

    # -- metadata cache ----------------------------------------------------- #
    def meta_for(self, rel: str, size: int, mtime: float):
        m = self.meta.get(rel)
        return m["d"] if m and m["size"] == size and abs(m["mtime"] - mtime) < 1 and m["d"].get("v") == META_V else None

    def put_meta_many(self, rows):
        for rel, size, mtime, d in rows:
            self.meta[rel] = {"size": size, "mtime": mtime, "d": d}
        self._run(lambda c: c.executemany(
            "INSERT INTO meta(rel,size,mtime,data) VALUES(?,?,?,?) ON CONFLICT(rel) DO UPDATE SET "
            "size=excluded.size, mtime=excluded.mtime, data=excluded.data",
            [(rel, size, mtime, json.dumps(d)) for rel, size, mtime, d in rows]))

    # -- playlists / photo albums ------------------------------------------- #
    def col(self, cid: str):
        return self.cols.get(cid)

    def _save_col(self, cid: str):
        c = self.cols[cid]
        self._run(lambda cn: cn.execute("INSERT OR REPLACE INTO collections(id,type,name,items) VALUES(?,?,?,?)",
                                        (cid, c["type"], c["name"], json.dumps(c["items"]))))

    def col_create(self, typ: str, name: str, rels=()):
        cid = uuid.uuid4().hex[:10]
        self.cols[cid] = {"id": cid, "type": typ, "name": name.strip() or "Untitled", "items": list(rels)}
        self._save_col(cid)
        return cid

    def col_rename(self, cid: str, name: str):
        if cid in self.cols and name.strip():
            self.cols[cid]["name"] = name.strip()
            self._save_col(cid)

    def col_add(self, cid: str, rels):
        c = self.cols.get(cid)
        if c:
            c["items"] += [r for r in rels if r not in c["items"]]
            self._save_col(cid)

    def col_remove(self, cid: str, rels):
        c = self.cols.get(cid)
        if c:
            c["items"] = [r for r in c["items"] if r not in set(rels)]
            self._save_col(cid)

    def col_delete(self, cid: str):
        if self.cols.pop(cid, None) is not None:
            self._run(lambda cn: cn.execute("DELETE FROM collections WHERE id=?", (cid,)))

    def rekey(self, old: str, new: str, tree: bool = False):
        """Follow a rename: favourites, ratings, notes, tags, resume points, cached tags and playlist/album
        entries move to the new path. tree=True for a folder (everything under it moves too)."""
        def remap(r: str) -> str:
            if r == old:
                return new
            return new + r[len(old):] if (tree and r.startswith(old + "/")) else r
        moves = [(k, remap(k)) for d in (self.rows, self.meta) for k in d if remap(k) != k]
        for d in (self.rows, self.meta):
            for k in [k for k in d if remap(k) != k]:
                d[remap(k)] = d.pop(k)
        changed = []
        for cid, c in self.cols.items():
            its = [remap(r) for r in c["items"]]
            if its != c["items"]:
                c["items"] = its
                changed.append(cid)

        def write(cn):
            for t in ("items", "meta"):
                for (a, b) in {m for m in moves}:
                    if cn.execute(f"SELECT 1 FROM {t} WHERE rel=?", (a,)).fetchone():
                        cn.execute(f"DELETE FROM {t} WHERE rel=?", (b,))
                        cn.execute(f"UPDATE {t} SET rel=? WHERE rel=?", (b, a))
            for cid in changed:
                c = self.cols[cid]
                cn.execute("INSERT OR REPLACE INTO collections(id,type,name,items) VALUES(?,?,?,?)",
                           (cid, c["type"], c["name"], json.dumps(c["items"])))
        if moves or changed:
            self._run(write)




# --------------------------------------------------------------------------- #
# thumbnails (cached in .launcher/thumbs; video frames are grabbed with ffmpeg and stored with Thumbs.put)
# --------------------------------------------------------------------------- #


class Thumbs:
    def __init__(self, data_dir: str):
        self.dir = os.path.join(data_dir, "thumbs")
        self.failed: set = set()

    def _base(self, it, size: int, square: bool) -> str:
        h = hashlib.sha1(f"{it.rel}|{size}|{it.size}|{it.mtime}|{int(square)}".encode()).hexdigest()[:24]
        return os.path.join(self.dir, h)

    def cached(self, it, size: int, square: bool = True):
        base = self._base(it, size, square)
        for suffix, mime in ((".jpg", "image/jpeg"), (".png", "image/png")):
            p = base + suffix
            if os.path.exists(p):
                try:
                    with open(p, "rb") as f:
                        return f.read(), mime
                except OSError:
                    return None
        return None

    def put(self, it, size: int, data: bytes, square: bool = True):
        """Store an image made elsewhere (a video frame grabbed by ffmpeg): re-encoded through Pillow so only a real picture lands."""
        im = Image.open(io.BytesIO(data))
        im.load()
        return self._save(it, size, self._fit(im, size, square), square)

    def _save(self, it, size, im, square=True):
        buf = io.BytesIO()
        if im.mode in ("RGBA", "LA", "P"):
            im.convert("RGBA").save(buf, "PNG")
            mime, suffix = "image/png", ".png"
        else:
            im.convert("RGB").save(buf, "JPEG", quality=85)
            mime, suffix = "image/jpeg", ".jpg"
        data = buf.getvalue()
        try:
            os.makedirs(self.dir, exist_ok=True)
            with open(self._base(it, size, square) + suffix, "wb") as f:
                f.write(data)
        except OSError:
            pass  # read-only drive: thumbnails just aren't cached
        return data, mime

    def get(self, it, size: int, square: bool = True, meta=None):
        """(bytes, mime) for an image or a song's cover, or None when there is nothing to draw (the page then
        shows its own tile, and for videos captures a frame itself)."""
        hit = self.cached(it, size, square)
        if hit:
            return hit
        ext = it.ext
        im = None
        if ext in PIL_EXT:
            im = self._pil(it.path, size, square)
        elif ext in AUDIO_EXT:
            if meta is not None and not meta.get("art"):
                return None
            data = usb_tags.cover(it.path)
            if data:
                im = self._fit(Image.open(io.BytesIO(data)), size, square)
        if im is None:
            return None
        return self._save(it, size, im, square)

    @staticmethod
    def _fit(im, size, square=False):
        try:
            im = ImageOps.exif_transpose(im)
        except Exception:
            pass
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGBA" if im.mode in ("P", "LA") or "transparency" in im.info else "RGB")
        if square:  # gallery style: centre-crop to a square
            return ImageOps.fit(im, (size, size), RESAMPLE)
        im.thumbnail((size, size), RESAMPLE)
        return im

    def _pil(self, path, size, square):
        im = Image.open(path)
        if im.format == "JPEG":
            im.draft("RGB", (size * 2, size * 2))
        return self._fit(im, size, square)


# --------------------------------------------------------------------------- #
# background tag / date reader
# --------------------------------------------------------------------------- #
class MetaLoader:
    """Reads music tags and photo/video dates in the background and caches them in the library. Every change
    gets a revision number so the page can ask for 'what changed since N'."""

    def __init__(self, lib: Library):
        self.lib = lib
        self.cv = threading.Condition()
        self.todo: list = []
        self.busy = False
        self.rev = 0
        threading.Thread(target=self._run, daemon=True).start()

    @property
    def pending(self) -> int:
        return len(self.todo) + (20 if self.busy else 0)

    def request(self, items):
        todo = [it for it in items if self.lib.meta_for(it.rel, it.size, it.mtime) is None]
        with self.cv:
            self.todo = todo
            if todo:
                self.cv.notify()

    def _run(self):
        while True:
            with self.cv:
                while not self.todo:
                    self.busy = False
                    self.cv.wait()
                batch, self.todo = self.todo[:20], self.todo[20:]
                self.busy = True
            rows = []
            for it in batch:
                try:
                    if it.ext in AUDIO_EXT:
                        d = read_tags(it.path, it.rel)
                    else:
                        t = date_taken(it.path, it.ext)
                        d = {"t": t} if t else {}
                        d["v"] = META_V
                except Exception:
                    d = {"v": META_V}
                rows.append((it.rel, it.size, it.mtime, d))
            self.lib.put_meta_many(rows)
            with self.cv:
                self.rev += 1


# --------------------------------------------------------------------------- #
# file properties and dates
# --------------------------------------------------------------------------- #
def _safe(fn, default=None):
    try:
        v = fn()
        return default if v is None else v
    except Exception:
        return default


def date_taken(path: str, ext: str) -> float:
    """When a photo was taken (EXIF) as a timestamp, or 0.0 (the caller then uses the file's date)."""
    ext = ext.lower()
    try:
        if ext in IMAGE_EXT:
            with Image.open(path) as im:
                ex = im.getexif()
                if not ex:
                    return 0.0
                sub = _safe(lambda: ex.get_ifd(0x8769), {}) or {}
                s = str(sub.get(36867) or ex.get(306) or "")
            return time.mktime(time.strptime(s[:19], "%Y:%m:%d %H:%M:%S")) if len(s) >= 19 else 0.0
        if ext in VIDEO_EXT:
            import usb_tags
            return float(usb_tags.video_info(path)["created"] or 0)
    except Exception:
        pass
    return 0.0


def _human_bitrate(b):
    return f"{b / 1000:.0f} kb/s" if b else ""


def _probe_av(path, ext):
    """Properties of an audio/video file, read by usb_tags (MP4/MOV headers, tags, and bitrate from the file size)."""
    import usb_tags
    out = []
    size = os.path.getsize(path)
    if ext in VIDEO_EXT:
        v = usb_tags.video_info(path)
        dur = v["duration"]
        if not dur:
            return []
        out.append(("Media", [("Container", ext.lstrip(".").upper()), ("Duration", fmt_time(dur))]))
        rows = []
        if v["vcodec"]:
            rows.append(("Codec", v["vcodec"]))
        if v["width"]:
            rows.append(("Resolution", f"{v['width']}\u00d7{v['height']}"))
        rows.append(("Bitrate (total)", _human_bitrate(size * 8 / dur)))
        out.append(("Video", rows))
        if v["acodec"]:
            out.append(("Audio", [("Codec", v["acodec"])]))
        return out
    t = usb_tags.read(path)
    n = t["length"]
    rows = []
    if n:
        rows.append(("Duration", fmt_time(n)))
        rows.append(("Bitrate", _human_bitrate(size * 8 / n)))
    return [("Audio", rows)] if rows else []


def _dms(v, ref):
    try:
        d, m, s = (float(x) for x in v)
        deg = d + m / 60 + s / 3600
        return -deg if ref in ("S", "W") else deg
    except Exception:
        return None


def _probe_image(path):
    out = []
    with Image.open(path) as im:
        rows = [("Format", str(im.format)), ("Dimensions", f"{im.width}×{im.height}"),
                ("Megapixels", f"{im.width * im.height / 1e6:.1f}"), ("Colour mode", im.mode)]
        dpi = im.info.get("dpi")
        if dpi:
            rows.append(("Resolution", f"{float(dpi[0]):.0f} dpi"))
        if getattr(im, "n_frames", 1) > 1:
            rows.append(("Frames", str(im.n_frames)))
        out.append(("Image", rows))
        ex = _safe(im.getexif)
        if not ex:
            return out
        cam = []
        make, model = ex.get(271), ex.get(272)
        if make or model:
            cam.append(("Camera", " ".join(str(x).strip() for x in (make, model) if x)))
        sub = _safe(lambda: ex.get_ifd(0x8769), {}) or {}
        if sub.get(42036):
            cam.append(("Lens", str(sub[42036])))
        taken = sub.get(36867) or ex.get(306)
        if taken:
            cam.append(("Taken", str(taken)))
        et = _safe(lambda: float(sub.get(33434)))
        if et:
            cam.append(("Exposure", f"1/{round(1 / et)} s" if et < 1 else f"{et:g} s"))
        fn = _safe(lambda: float(sub.get(33437)))
        if fn:
            cam.append(("Aperture", f"f/{fn:g}"))
        iso = sub.get(34855)
        if iso:
            cam.append(("ISO", str(iso)))
        fl = _safe(lambda: float(sub.get(37386)))
        if fl:
            cam.append(("Focal length", f"{fl:g} mm"))
        if ex.get(305):
            cam.append(("Software", str(ex.get(305))))
        if cam:
            out.append(("Camera", cam))
        gps = _safe(lambda: ex.get_ifd(0x8825), {}) or {}
        lat = _dms(gps.get(2), gps.get(1)) if gps.get(2) else None
        lon = _dms(gps.get(4), gps.get(3)) if gps.get(4) else None
        if lat is not None and lon is not None:
            rows = [("Coordinates", f"{lat:.5f}, {lon:.5f}")]
            alt = _safe(lambda: float(gps.get(6)))
            if alt is not None:
                rows.append(("Altitude", f"{alt:.0f} m"))
            out.append(("Location", rows))
    return out


def probe(path: str, ext: str):
    """Format-specific property sections: [(title, [(key, value), ...]), ...]."""
    ext = ext.lower()
    try:
        if ext in IMAGE_EXT:
            return _probe_image(path)
        if ext in AUDIO_EXT or ext in VIDEO_EXT:
            return _probe_av(path, ext)
    except Exception as e:
        return [("Metadata", [("Could not read", str(e)[:160])])]
    return []



# --------------------------------------------------------------------------- #
# duplicates and storage
# --------------------------------------------------------------------------- #
class DupScan:
    """Finds identical files: groups by size, then a quick partial hash, then a full hash."""

    def __init__(self, items):
        self.items, self.state = list(items), "idle"
        self.checked = self.total = 0
        self.groups: list = []

    def start(self):
        self.state = "running"
        threading.Thread(target=self._run, daemon=True).start()

    @staticmethod
    def _hash(path, limit):
        h = hashlib.sha1()
        try:
            with open(path, "rb") as f:
                left = limit
                while True:
                    chunk = f.read(1 << 20 if left is None else min(1 << 20, left))
                    if not chunk:
                        break
                    h.update(chunk)
                    if left is not None:
                        left -= len(chunk)
                        if left <= 0:
                            break
        except OSError:
            return None
        return h.hexdigest()

    def _run(self):
        by_size: dict = {}
        for it in self.items:
            if it.size >= 1024:
                by_size.setdefault(it.size, []).append(it)
        cand = [g for g in by_size.values() if len(g) > 1]
        self.total = sum(len(g) for g in cand)
        out = []
        for g in cand:
            buckets: dict = {}
            for it in g:
                h = self._hash(it.path, 65536)
                self.checked += 1
                if h:
                    buckets.setdefault(h, []).append(it)
            for b in buckets.values():
                if len(b) < 2:
                    continue
                full: dict = {}
                for it in b:
                    h = self._hash(it.path, None)
                    if h:
                        full.setdefault(h, []).append(it)
                out += [x for x in full.values() if len(x) > 1]
        out.sort(key=lambda g: -(g[0].size * (len(g) - 1)))
        self.groups, self.state = out, "done"



def storage_report(core) -> dict:
    """Numbers behind the Storage panel: drive usage, size per category, biggest folders and files."""
    import shutil
    out: dict = {}
    try:
        du = shutil.disk_usage(core.base)
        out["drive"] = {"total": du.total, "used": du.total - du.free, "free": du.free}
    except Exception:
        out["drive"] = None
    items = core.items
    out["count"], out["total"] = len(items), sum(i.size for i in items)
    cats: dict = {}
    for i in items:
        cats[i.category] = cats.get(i.category, 0) + i.size
    out["cats"] = sorted(cats.items(), key=lambda kv: -kv[1])
    folders: dict = {}
    for i in items:
        r = os.path.relpath(i.path, core.base).replace("\\", "/")
        top = r.split("/")[0] if "/" in r and not r.startswith("..") else ""
        folders[top] = folders.get(top, 0) + i.size
    out["folders"] = sorted(folders.items(), key=lambda kv: -kv[1])[:8]
    out["biggest"] = [{"rel": i.rel, "name": i.name, "size": i.size} for i in sorted(items, key=lambda i: -i.size)[:8]]
    return out
