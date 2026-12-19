# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""
usb_service.py - the data layer the window calls directly, in the same process.

`Service` holds the thumbnails, metadata loader, duplicate finder, background jobs and text index, and offers the actions the
window needs: listings, rename, trash and restore, copy to the PC, documents, archives, properties, icons. Every path it is
given is checked to stay inside the folders the launcher lists. Nothing here listens on a port or speaks HTTP.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile

import usb_core
import usb_docs
import usb_extra
import usb_lib
from usb_common import IS_WIN


class ServiceError(Exception):
    """An error whose message is fit to show to the person."""


class Service:
    def __init__(self, core: usb_core.Core):
        self.core = core
        self.thumbs = usb_lib.Thumbs(core.data_dir)
        self.loader = usb_lib.MetaLoader(core.lib)
        self.dup = None
        self.dupes = usb_extra.DupHider(core, os.path.join(core.data_dir, "dupcache.json"))
        self.jobs = usb_extra.Jobs()
        self.tindex = usb_extra.TextIndex(os.path.join(core.data_dir, "textindex.db")) if core.cfg.data.get("index_text", True) else None
        self.prefs_path = os.path.join(core.data_dir, "ui.json")
        self._prefs = None
        self._icon_mem: dict = {}
        core.listeners.append(self._after_scan)

    def _after_scan(self):
        its = [i for i in self.core.items if i.ext in usb_lib.AUDIO_EXT or i.ext in usb_lib.IMAGE_EXT
               or i.ext in usb_lib.VIDEO_EXT]
        self.loader.request(its)
        if self.tindex:
            self.tindex.update(self.core.items)
        if self.core.cfg.data.get("hide_duplicates", True):
            self.dupes.request()

    # -- prefs ------------------------------------------------------------------ #
    def prefs(self) -> dict:
        if self._prefs is None:
            try:
                self._prefs = usb_core.read_json(self.prefs_path, {})
            except Exception:
                self._prefs = {}
            if not isinstance(self._prefs, dict):
                self._prefs = {}
        return self._prefs

    def set_prefs(self, d: dict):
        p = self.prefs()
        for k, v in d.items():
            if isinstance(k, str) and len(k) < 64 and len(json.dumps(v)) < 20000:
                p[k] = v
        try:
            usb_core.write_json(self.prefs_path, p)
            return True
        except OSError:
            return False

    # -- resolving what the page asks for ---------------------------------------- #
    def item(self, rel: str) -> usb_core.Item:
        rel = (rel or "").replace("\\", "/")
        if not rel or ".." in rel.split("/") or rel.startswith("/") or re.match(r"^[A-Za-z]:", rel):
            raise ServiceError("bad path")
        it = self.core.find(rel)
        if it is None:
            raise ServiceError("not found")
        return it

    def files_root(self) -> str:
        return self.core.cfg.scan_roots[0]

    @staticmethod
    def pack_item(i: usb_core.Item) -> list:
        return [i.rel, i.name, i.category, i.size, i.mtime]


    @staticmethod
    def docext() -> dict:
        d = {}
        for e in usb_docs.TEXT_EXT:
            d[e] = "text"
        for e in usb_docs.MD_EXT:
            d[e] = "markdown"
        for e in usb_docs.JSON_EXT:
            d[e] = "json"
        for e in usb_docs.TABLE_EXT:
            d[e] = "table"
        d.update(usb_docs.OFFICE_EXT)
        for e in usb_docs.ARCHIVE_EXT:
            d[e] = "archive"
        d[".pdf"] = "pdf"
        return d


    # -- actions ---------------------------------------------------------------- #

    def do_rename(self, rel, name, is_dir):
        c = self.core
        if is_dir:
            root = os.path.normpath(os.path.join(c.base, *rel.split("/")))
            if ".." in rel.split("/") or not c._inside_shown(root) or not os.path.isdir(root):
                raise ServiceError("not found")
            old_path = root
        else:
            old_path = self.item(rel).path
        try:
            new_path = c.rename_path(old_path, name)
        except ValueError as e:
            raise ServiceError(str(e))
        except OSError as e:
            raise ServiceError(f"Could not rename: {e}")
        new_rel = c.cfg.rel(new_path)
        old_rel = c.cfg.rel(old_path)
        if new_rel != old_rel:
            c.lib.rekey(old_rel, new_rel, tree=bool(is_dir))
        c.rescan(force=True, reload=True)
        return {"rel": new_rel}

    def pc_folder(self) -> str:
        p = self.core.cfg.data.get("pc_folder")
        if p:
            return os.path.abspath(os.path.expanduser(str(p)))
        return os.path.join(os.path.expanduser("~"), "Downloads", "USB Launcher")

    def do_copy(self, rels, move):
        c = self.core
        if move and not c.cfg.data.get("allow_delete", True):
            raise ServiceError("Moving removes the file from the drive, and deleting is switched off in launcher.json.")
        files = []
        for rel in list(rels)[:2000]:
            it = self.item(rel)
            if os.path.isfile(it.path):
                files.append((it.path, it.name))
        if not files:
            raise ServiceError("Nothing to copy")
        return self.jobs.start_copy(files, self.pc_folder(), bool(move), lambda p: c.trash.move(p),
                                    lambda: c.rescan(force=True) if move else None)

    def do_trash(self, rels):
        c = self.core
        if not c.cfg.data.get("allow_delete", True):
            raise ServiceError('Deleting is off. Set "allow_delete": true in launcher.json to enable it.')
        done, failed = [], 0
        for rel in rels:
            try:
                done.append(c.trash.move(self.item(rel).path)["id"])
            except (OSError, ServiceError):
                failed += 1
        if done:
            c.rescan(force=True)
        return {"ids": done, "failed": failed}

    def do_restore(self, ids):
        n = 0
        for i in ids:
            try:
                self.core.trash.restore(i)
                n += 1
            except OSError:
                pass
        if n:
            self.core.rescan(force=True)
        return {"restored": n}

    # -- documents ---------------------------------------------------------------- #
    def doc(self, rel: str, force_text: bool, sheet: int) -> dict:
        it = self.item(rel)
        path = it.path
        kind = usb_docs.kind_of(it.name, path, force_text)
        out: dict = {"kind": kind, "name": it.name, "size": it.size}
        if kind in ("text", "markdown", "json"):
            text, enc, trunc, size = usb_docs.read_text(path)
            if kind == "json" and not trunc:
                try:
                    if not it.name.lower().endswith("l"):
                        text = json.dumps(json.loads(text), indent=2, ensure_ascii=False)
                except ValueError:
                    pass
            out.update(text=text, enc=enc, truncated=trunc)
        elif kind == "table":
            rows, trunc, delim = usb_docs.read_table(path, it.ext)
            out.update(rows=rows, truncated=trunc, delim=delim)
        elif kind == "docx":
            out["blocks"] = [list(b) for b in usb_docs.read_docx(path)]
        elif kind == "xlsx":
            book = usb_docs.XlsxBook(path)
            sheet = max(0, min(sheet, len(book.sheets) - 1)) if book.sheets else 0
            rows, trunc = book.rows(sheet) if book.sheets else ([], False)
            out.update(sheets=[n for n, _ in book.sheets], sheet=sheet, rows=rows, truncated=trunc)
        elif kind == "pptx":
            out["slides"] = usb_docs.read_pptx(path)
        elif kind == "archive":
            rd = usb_docs.open_archive(path)
            out.update(label=rd.label, note=rd.note,
                       entries=[[e.path, e.size, e.mtime, e.is_dir] for e in rd.entries[:20000]],
                       truncated=len(rd.entries) > 20000)
        return out

    def archive_file(self, rel: str, inner: str):
        """Extract one entry into a temp folder; returns (path to the file, tempdir)."""
        it = self.item(rel)
        rd = usb_docs.open_archive(it.path)
        tmp = tempfile.mkdtemp(prefix="usbl-")
        try:
            rd.extract([inner], tmp)
            dest = usb_docs.safe_dest(tmp, inner)
            if not os.path.isfile(dest):
                raise ServiceError("not found in the archive")
            return dest, tmp
        except usb_docs.NeedPassword:
            shutil.rmtree(tmp, ignore_errors=True)
            raise ServiceError("This archive is password protected.")
        except usb_docs.ArchiveError as e:
            shutil.rmtree(tmp, ignore_errors=True)
            raise ServiceError(str(e))

    def archive_extract(self, rel: str, selected):
        it = self.item(rel)
        rd = usb_docs.open_archive(it.path)
        stem = os.path.splitext(os.path.basename(it.path))[0] + " (extracted)"
        dest, n = os.path.join(os.path.dirname(it.path), stem), 1
        while os.path.exists(dest):
            n += 1
            dest = os.path.join(os.path.dirname(it.path), f"{stem} {n}")
        try:
            count = rd.extract(selected or None, dest)
        except usb_docs.NeedPassword:
            raise ServiceError("This archive is password protected.")
        except (usb_docs.ArchiveError, OSError) as e:
            raise ServiceError(str(e))
        self.core.rescan(force=True)
        return {"count": count, "folder": self.core.cfg.rel(dest)}

    # -- misc payloads ------------------------------------------------------------ #
    def dir_listing(self, rel: str) -> dict:
        c = self.core
        root = self.files_root()
        parts = [p for p in rel.replace("\\", "/").split("/") if p]
        if ".." in parts:
            raise ServiceError("bad path")
        base = os.path.join(root, *parts) if parts else root
        dirs, files, hid = [], [], []
        try:
            entries = list(os.scandir(base))
        except OSError as e:
            raise ServiceError(f"Cannot read this folder: {e}") from e
        for e in entries:
            try:
                st = e.stat()
                isdir = e.is_dir()
            except OSError:
                continue
            if c.is_excluded(e.path, e.name, st):
                continue
            if c.cfg.is_hidden(e.path, e.name, c.cfg.rel(e.path)):
                hid.append(e.name)
            if isdir:
                dirs.append(e.name)
            else:
                it = c.make_item(e.path, st)
                if it:
                    files.append(self.pack_item(it))
        dirs.sort(key=usb_lib.natural_key)
        brel = c.cfg.rel(base).replace("\\", "/")
        return {"rel": "/".join(parts), "dirs": dirs, "files": files, "hid": hid, "base": "" if brel in (".", "") else brel}

    def props(self, rel: str) -> dict:
        it = self.item(rel)
        sections = usb_lib.probe(it.path, it.ext)
        return {"sections": sections, "path": it.path, "size": it.size, "mtime": it.mtime}

    def icon(self, rel: str):
        """PNG bytes of the Windows shell icon for a tool, or None."""
        if not IS_WIN:
            return None
        it = self.item(rel)
        per_file = it.ext in (".exe", ".lnk", ".ico")
        key = ("f2:" + os.path.normcase(it.path)) if per_file else ("e2:" + it.ext)
        if key in self._icon_mem:
            return self._icon_mem[key]
        data = None
        try:
            import hashlib
            import io
            cache = None
            if per_file:
                st = os.stat(it.path)
                h = hashlib.sha1(f"{it.rel}|{st.st_size}|{st.st_mtime_ns}|v2|64".encode()).hexdigest()[:20]
                cache = os.path.join(self.core.data_dir, "icons", h + ".png")
                if os.path.exists(cache):
                    with open(cache, "rb") as f:
                        data = f.read()
            if data is None:
                im = usb_core.win_icon_image(it.path if per_file else "file" + it.ext, not per_file, 64)
                if im is not None:
                    buf = io.BytesIO()
                    im.save(buf, "PNG")
                    data = buf.getvalue()
                    if cache:
                        try:
                            os.makedirs(os.path.dirname(cache), exist_ok=True)
                            with open(cache, "wb") as f:
                                f.write(data)
                        except OSError:
                            pass
        except Exception:
            data = None
        self._icon_mem[key] = data
        return data

    def dup_start(self):
        if self.dup is None or self.dup.state != "running":
            self.dup = usb_lib.DupScan(self.core.items)
            self.dup.start()

    def dup_state(self) -> dict:
        d = self.dup
        if d is None:
            return {"state": "idle"}
        return {"state": d.state, "checked": d.checked, "total": d.total,
                "groups": [[self.pack_item(i) for i in g] for g in d.groups] if d.state == "done" else []}


