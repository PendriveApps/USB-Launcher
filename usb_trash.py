# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""
usb_trash.py - the launcher's own trash, so deleting is never final straight away.

A file that is "deleted" from the launcher is moved to  <launcher folder>/.launcher/trash/<id>/  and written to a
small index (index.json) that remembers where it came from. It can be put back with restore() until it is emptied or
it is older than KEEP_DAYS. No Tk here: the library window supplies the buttons.
"""
from __future__ import annotations

import json
import os
import shutil
import time
import uuid

KEEP_DAYS = 30


class Trash:
    def __init__(self, base: str, data_dir: str):
        self.base = os.path.abspath(base)
        self.dir = os.path.join(data_dir, "trash")
        self.index = os.path.join(self.dir, "index.json")

    # -- index -------------------------------------------------------------- #
    def _load(self) -> list[dict]:
        try:
            with open(self.index, encoding="utf-8") as f:
                data = json.load(f)
            return [e for e in data if isinstance(e, dict) and e.get("id")]
        except (OSError, ValueError):
            return []

    def _save(self, entries: list[dict]) -> None:
        os.makedirs(self.dir, exist_ok=True)
        tmp = self.index + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(entries, f, indent=1)
        os.replace(tmp, self.index)

    def items(self) -> list[dict]:
        """Newest first."""
        return sorted(self._load(), key=lambda e: e.get("when", 0), reverse=True)

    # -- actions ------------------------------------------------------------ #
    def move(self, path: str) -> dict:
        """Put a file in the trash. Returns its entry; raises OSError if it can't be moved."""
        path = os.path.abspath(path)
        size = os.path.getsize(path)
        rel = os.path.relpath(path, self.base) if self._inside(path) else ""
        eid = uuid.uuid4().hex[:12]
        dest_dir = os.path.join(self.dir, eid)
        os.makedirs(dest_dir)
        try:
            shutil.move(path, os.path.join(dest_dir, os.path.basename(path)))
        except OSError:
            shutil.rmtree(dest_dir, ignore_errors=True)
            raise
        entry = {"id": eid, "name": os.path.basename(path), "rel": rel.replace("\\", "/"),
                 "abs": "" if rel else path, "size": size, "when": time.time()}
        entries = self._load()
        entries.append(entry)
        self._save(entries)
        return entry

    def restore(self, eid: str) -> str:
        """Put a trashed file back where it was (next to it, with '(restored)', if that name is taken now)."""
        entries = self._load()
        e = next((x for x in entries if x["id"] == eid), None)
        if e is None:
            raise FileNotFoundError("not in the trash any more")
        src = os.path.join(self.dir, eid, e["name"])
        target = os.path.join(self.base, *e["rel"].split("/")) if e.get("rel") else e.get("abs", "")
        if not target:
            raise FileNotFoundError("original location unknown")
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if os.path.exists(target):
            stem, ext = os.path.splitext(target)
            n, cand = 1, f"{stem} (restored){ext}"
            while os.path.exists(cand):
                n += 1
                cand = f"{stem} (restored {n}){ext}"
            target = cand
        shutil.move(src, target)
        shutil.rmtree(os.path.join(self.dir, eid), ignore_errors=True)
        self._save([x for x in entries if x["id"] != eid])
        return target

    def delete(self, eid: str) -> None:
        shutil.rmtree(os.path.join(self.dir, eid), ignore_errors=True)
        self._save([x for x in self._load() if x["id"] != eid])

    def empty(self) -> int:
        n = len(self._load())
        shutil.rmtree(self.dir, ignore_errors=True)
        return n

    def purge(self, days: int = KEEP_DAYS) -> int:
        """Forget what has sat in the trash longer than `days`."""
        limit = time.time() - days * 86400
        old = [e for e in self._load() if e.get("when", 0) < limit]
        for e in old:
            self.delete(e["id"])
        return len(old)

    def _inside(self, path: str) -> bool:
        try:
            return os.path.commonpath([self.base, path]) == self.base
        except ValueError:
            return False

    def total_size(self) -> int:
        return sum(e.get("size", 0) for e in self._load())
