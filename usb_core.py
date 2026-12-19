# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""
usb_core.py - everything about the drive that has no user interface: configuration and rules, the scanner,
launching things, renaming, pins / recents / state, and the (Windows) shell helpers.

The data layer (usb_service.py) and the program itself (usb_native.py: tray, hotkey, window with nat_*.py) sit on top of this.
It never moves or modifies your files, and renames one only when you ask it to.
"""
from __future__ import annotations

import ctypes
import fnmatch
import json
import ntpath
import os
import posixpath
import re
import shlex
import subprocess
import sys
import threading
import time
from dataclasses import dataclass

from usb_common import IS_WIN

try:
    from PIL import Image, ImageChops
except Exception:
    Image = ImageChops = None

IS_MAC = sys.platform == "darwin"
CACHE_VERSION = 2

# --------------------------------------------------------------------------- #
# Defaults (the JSON config only needs to contain exceptions to these)
# --------------------------------------------------------------------------- #
EXEC_EXT = {".exe", ".bat", ".cmd", ".com", ".lnk"} if IS_WIN else {".sh", ".appimage", ".run"}

DEFAULT_CATEGORIES = {
    "Tools": sorted(EXEC_EXT),
    "Movies": [".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".m4v", ".mpg", ".mpeg", ".flv"],
    "Music": [".mp3", ".flac", ".wav", ".ogg", ".m4a", ".aac", ".wma", ".opus"],
    "Pictures": [".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tif", ".tiff", ".heic", ".svg"],
    "Documents": [".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".md",
                  ".rtf", ".odt", ".ods", ".csv"],
    "Disk Images": [".iso", ".img", ".vhd", ".vhdx", ".wim"],
    "Archives": [".zip", ".7z", ".rar", ".tar", ".gz"],
}

DEFAULT_EXCLUDE = [
    "System Volume Information", "$RECYCLE.BIN", "RECYCLER", "*.tmp", ".*", "~*",
    "desktop.ini", "Thumbs.db", "autorun.inf", "unins*.exe", "uninstall*.exe", "launcher.json",
]
# Things skipped by default, in groups the person can switch back on (☰ -> What is skipped, or the key in launcher.json).
#   (launcher.json key that SHOWS the group again, label, patterns)
SKIP_GROUPS = [
    ("include_thumbs", "Thumbnail folders", ["thumb", "thumbs", "thumbnail", "thumbnails", "@eaDir", "__MACOSX"]),
    ("show_heic", "HEIC / HEIF pictures (this program can't display them)", ["*.heic", "*.heif"]),
    ("include_clutter", "Developer and system clutter", ["node_modules", "__pycache__", "lost+found", "Recovery", "Config.Msi",
                                                         "$WinREAgent", "MSOCache", "PerfLogs"]),
    ("include_sidecars", "Camera and phone sidecar files", ["*.thm", "*.aae", "*.xmp", "*.crdownload", "*.part", "*.partial"]),
    ("include_helpers", "Helper programs (updaters, uninstallers, redistributables)",
     ["*updater*.exe", "update.exe", "*crashreporter*.exe", "*crashpad*", "vc_redist*", "vcredist*", "dxsetup.exe",
      "*unitycrashhandler*", "setup_helper*", "*installer_helper*"]),
]
# top-level folders of a system drive that a launcher run from a normal PC folder should never wander into
SYSTEM_TOP = {"windows", "program files", "program files (x86)", "programdata", "appdata", "$recycle.bin", "system volume information"}
# top-level folders of "/" that are the operating system, not somebody's files (a launcher told to scan "/" stays out of them)
LINUX_SYSTEM_TOP = {"proc", "sys", "dev", "run", "usr", "bin", "sbin", "lib", "lib32", "lib64", "libx32", "etc", "var", "boot", "snap",
                    "lost+found", "tmp", "srv", "opt"}
# file systems that are never somebody's drive (for the list of places to scan from)
VIRTUAL_FS = {"proc", "sysfs", "devtmpfs", "devpts", "tmpfs", "cgroup", "cgroup2", "overlay", "squashfs", "autofs", "binfmt_misc", "fusectl",
              "securityfs", "pstore", "debugfs", "tracefs", "configfs", "mqueue", "hugetlbfs", "bpf", "efivarfs", "ramfs", "nsfs",
              "rpc_pipefs", "fuse.gvfsd-fuse", "fuse.portal", "fuse.snapfuse"}
DEFAULT_MAX_FILES = 60000

STARTER_CONFIG = {
    "scan": ["."],
    "exclude": [],
    "categories": {},
    "folder_rules": {},
    "pins": [],
    "hidden": [],
    "hotkey": "ctrl+alt+space",
}


@dataclass
class Item:
    name: str
    path: str          # absolute path
    rel: str           # path relative to the launcher folder (posix style)
    category: str
    args: str = ""
    admin: bool = False
    pinned: bool = False
    size: int = 0
    mtime: float = 0.0

    @property
    def ext(self) -> str:
        return os.path.splitext(self.path)[1].lower()


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
FROZEN = bool(getattr(sys, "frozen", False)) or "__compiled__" in globals()


def app_dir() -> str:
    """Folder the launcher lives in (next to the exe when frozen, even for one-file builds)."""
    if "__compiled__" in globals():
        try:  # Nuitka: directory of the original exe, correct for one-file too
            return os.path.abspath(globals()["__compiled__"].containing_dir)
        except Exception:
            pass
    if FROZEN:
        return os.path.dirname(os.path.abspath(sys.argv[0]))
    return os.path.dirname(os.path.abspath(__file__))


def norm_ext(e: str) -> str:
    e = e.strip().lower()
    return e if e.startswith(".") else "." + e


def resolve_path(base: str, p: str) -> str:
    """Resolve a config path. Leading slash = 'root of whichever drive we are on'."""
    p = os.path.expandvars(p)
    if IS_WIN and p[:1] in ("/", "\\") and not p.startswith(("//", "\\\\")):
        return os.path.normpath(os.path.splitdrive(base)[0] + p)
    if os.path.isabs(p):
        return os.path.normpath(p)
    return os.path.normpath(os.path.join(base, p))


def scan_value(path: str, base: str, win: bool | None = None) -> str:
    """How to write the folder `path` (absolute) in launcher.json's "scan" list so it still means the same thing when the stick is plugged
    into another computer: relative when it is inside the launcher's folder or above it (the drive root, ".."), "/Folder" for another
    folder on the same Windows drive (that form means "on whichever drive I'm on"), and a full path only for a different drive."""
    win = IS_WIN if win is None else win
    pm = ntpath if win else posixpath
    p, b = pm.normpath(path), pm.normpath(base)

    def within(child: str, parent: str) -> bool:
        c, q = pm.normcase(child), pm.normcase(parent)
        return c == q or c.startswith(q.rstrip(pm.sep) + pm.sep)
    if pm.normcase(p) == pm.normcase(b):
        return "."
    if within(p, b) or within(b, p):
        return pm.relpath(p, b).replace("\\", "/")
    if win:
        dp, rest = pm.splitdrive(p)
        if dp and pm.normcase(dp) == pm.normcase(pm.splitdrive(b)[0]):
            return (rest or "\\").replace("\\", "/")
        return p.replace("\\", "/")
    return p


def same_path(a: str, b: str) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def matches(name: str, rel: str, patterns: list[str]) -> bool:
    n, r = name.lower(), rel.lower()
    for p in patterns:
        if "/" in p:
            if fnmatch.fnmatchcase(r, p):
                return True
        elif fnmatch.fnmatchcase(n, p):
            return True
    return False


def write_json(path: str, data, indent=None) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        if indent:
            json.dump(data, f, indent=indent, ensure_ascii=False)
        else:
            json.dump(data, f, separators=(",", ":"), ensure_ascii=False)
    os.replace(tmp, path)


def read_json(path: str, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


BAD_NAME_CHARS = set('<>:"/\\|?*')
RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}


def check_new_name(new: str) -> str:
    """'' if `new` is a usable file or folder name on any filesystem the drive might use, else the reason."""
    if not new:
        return "The name can't be empty."
    if new in (".", ".."):
        return "That isn't a valid name."
    bad = sorted({c for c in new if c in BAD_NAME_CHARS or ord(c) < 32})
    if bad:
        return "A name can't contain  " + "  ".join(c if ord(c) >= 32 else "(control character)" for c in bad)
    if new != new.rstrip(" ."):
        return "A name can't end with a space or a period."
    if new.split(".")[0].rstrip().upper() in RESERVED_NAMES:
        return f"'{new.split('.')[0]}' is a reserved name on Windows."
    if len(new) > 255:
        return "That name is too long (255 characters at most)."
    return ""


# --------------------------------------------------------------------------- #
# Config + rules
# --------------------------------------------------------------------------- #
class Config:
    def __init__(self, base: str, data: dict):
        self.base = base
        d = data if isinstance(data, dict) else {}
        self.data = d
        self.scan_roots = [resolve_path(base, p) for p in (d.get("scan") or ["."])]
        self.skip_groups = [(key, label, [x.lower() for x in pats], not d.get(key, False)) for key, label, pats in SKIP_GROUPS]
        self.exclude = [p.lower().replace("\\", "/") for p in DEFAULT_EXCLUDE
                        + [x for _k, _l, pats, on in self.skip_groups if on for x in pats] + list(d.get("exclude", []))]
        self.max_files = int(d.get("max_files", DEFAULT_MAX_FILES))
        self.hidden_paths, self.hidden_globs = [], []
        for h in d.get("hidden", []):
            if any(ch in h for ch in "*?["):
                self.hidden_globs.append(h.lower().replace("\\", "/"))
            else:
                self.hidden_paths.append(os.path.normcase(resolve_path(base, h)))
        self.max_depth = int(d.get("max_depth", 6))
        self.tool_max_depth = int(d.get("tool_max_depth", 3))
        self.include_hidden = bool(d.get("include_hidden", False))
        self.show_other = bool(d.get("show_other", False))
        self.allow_rename = bool(d.get("allow_rename", True))
        self.hotkey = d.get("hotkey", "ctrl+alt+space")
        self.menu_limit = int(d.get("tray_menu_limit", 25))
        self.recent_count = int(d.get("recent_count", 10))
        self.pins = [p for p in d.get("pins", []) if isinstance(p, dict) and p.get("path")]
        self.folder_rules = sorted(
            ((os.path.normcase(resolve_path(base, k)), v) for k, v in d.get("folder_rules", {}).items()),
            key=lambda kv: -len(kv[0]),
        )
        self._build_categories(d)

    def _build_categories(self, d: dict) -> None:
        cats = {n: {"ext": {norm_ext(e) for e in exts}, "open_with": None}
                for n, exts in DEFAULT_CATEGORIES.items()}
        user = d.get("categories", {}) or {}
        for name, spec in user.items():
            c = cats.setdefault(name, {"ext": set(), "open_with": None})
            c["ext"] |= {norm_ext(e) for e in spec.get("ext", [])}
            c["ext"] -= {norm_ext(e) for e in spec.get("remove_ext", [])}
            if "open_with" in spec:
                c["open_with"] = resolve_path(self.base, spec["open_with"]) if spec["open_with"] else None
        for _, cat in self.folder_rules:
            cats.setdefault(cat, {"ext": set(), "open_with": None})
        # extension map: defaults first, then anything the user listed explicitly wins
        self.ext_map: dict[str, str] = {}
        for name, c in cats.items():
            for e in c["ext"]:
                self.ext_map[e] = name
        for name, spec in user.items():
            for e in spec.get("ext", []):
                self.ext_map[norm_ext(e)] = name
        self.categories = cats
        order = list(d.get("category_order", [])) + list(DEFAULT_CATEGORIES) + list(cats)
        seen, self.order = set(), []
        for n in order:
            if n in cats and n not in seen:
                seen.add(n)
                self.order.append(n)
        self.order.append("Other")

    def rel(self, path: str) -> str:
        try:
            r = os.path.relpath(path, self.base)
        except ValueError:  # different drive
            r = path
        return r.replace("\\", "/")

    def classify(self, path: str, ext: str):
        """Returns (category or None, decided_by_folder_rule)."""
        p = os.path.normcase(os.path.abspath(path))
        for prefix, cat in self.folder_rules:
            if p == prefix or p.startswith(prefix + os.sep):
                return cat, True
        return self.ext_map.get(ext), False

    def skip_reason(self, name: str, rel: str) -> str:
        """Which switchable group (key) skips this name, or '' if none."""
        for key, _label, pats, on in self.skip_groups:
            if on and matches(name, rel, pats):
                return key
        return ""

    def is_hidden(self, path: str, name: str, rel: str) -> bool:
        p = os.path.normcase(os.path.abspath(path))
        for h in self.hidden_paths:
            if p == h or p.startswith(h + os.sep):
                return True
        return matches(name, rel, self.hidden_globs)

    def open_with(self, category: str):
        p = self.categories.get(category, {}).get("open_with")
        return p if p and os.path.exists(p) else None


# --------------------------------------------------------------------------- #
# Scanner (background-friendly, per-folder mtime cache, never touches files)
# --------------------------------------------------------------------------- #
class Scanner:
    def __init__(self, cfg: Config, data_dir: str, self_paths: list[str]):
        self.cfg = cfg
        self.cache_file = os.path.join(data_dir, "cache.json")
        self.self_paths = {os.path.normcase(os.path.abspath(p)) for p in self_paths}
        roots = {os.path.normcase(os.path.abspath(r)) for r in cfg.scan_roots}
        base = os.path.normcase(os.path.abspath(cfg.base))
        # a frozen standalone folder is full of program files: never list it unless asked to
        self.skip_dirs = {base} if FROZEN and base not in roots else set()
        self.skipped: dict[str, int] = {}
        self.capped = False
        self.hidden: list[Item] = []
        self.missing: list[str] = []
        self.guard_top = self._on_system_drive(base)
        # a drive root that holds an operating system (C:\\ or /): its system folders stay out, wherever the launcher itself is
        self.guard_names = SYSTEM_TOP if IS_WIN else LINUX_SYSTEM_TOP
        self.guarded_roots = {os.path.normcase(os.path.abspath(r)) for r in cfg.scan_roots if self._guard_root(r)}

    def _load_cache(self) -> dict:
        try:
            c = read_json(self.cache_file, {})
            if c.get("v") == CACHE_VERSION and c.get("hidden") == self.cfg.include_hidden:
                return c.get("dirs", {})
        except Exception:
            pass
        return {}

    def _list(self, path: str, cache: dict, new: dict):
        key = self.cfg.rel(path)
        try:
            m = os.stat(path).st_mtime
        except OSError:
            return [], []
        ent = cache.get(key)
        if ent and ent.get("m") == m:
            new[key] = ent
            return ent["f"], ent["d"]
        files, dirs = [], []
        try:
            with os.scandir(path) as it:
                for e in it:
                    try:
                        if IS_WIN and not self.cfg.include_hidden:
                            if getattr(e.stat(), "st_file_attributes", 0) & 0x6:  # hidden|system
                                continue
                        if e.is_dir(follow_symlinks=False):
                            dirs.append(e.name)
                        else:
                            try:
                                stt = e.stat(follow_symlinks=False)
                                files.append([e.name, stt.st_size, stt.st_mtime])
                            except OSError:
                                files.append([e.name, 0, 0.0])
                    except OSError:
                        continue
        except OSError:
            return [], []
        new[key] = {"m": m, "f": files, "d": dirs}
        return files, dirs

    @staticmethod
    def _on_system_drive(base: str) -> bool:
        """True when the launcher runs from a normal (non-removable) disk, where Windows' own folders must stay out."""
        if not IS_WIN:
            return False
        try:
            root = os.path.splitdrive(base)[0] + "\\"
            return ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root)) != 2
        except Exception:
            return False

    @staticmethod
    def _is_drive_root(path: str) -> bool:
        p = os.path.abspath(path)
        return os.path.dirname(p) == p

    def _guard_root(self, root: str) -> bool:
        """True for the top of a drive that holds an operating system: a fixed disk on Windows, "/" elsewhere."""
        if not self._is_drive_root(root):
            return False
        return self._on_system_drive(root) if IS_WIN else os.path.abspath(root) == "/"

    def _skip(self, name: str, rel: str, path: str) -> bool:
        if matches(name, rel, self.cfg.exclude):
            why = self.cfg.skip_reason(name, rel)
            if why:
                self.skipped[why] = self.skipped.get(why, 0) + 1
            return True
        if self.guard_top and "/" not in rel and name.lower() in SYSTEM_TOP:
            self.skipped["system"] = self.skipped.get("system", 0) + 1
            return True
        if self.guarded_roots and name.lower() in self.guard_names \
                and os.path.normcase(os.path.abspath(os.path.dirname(path))) in self.guarded_roots:
            self.skipped["system"] = self.skipped.get("system", 0) + 1
            return True
        return False        # hidden items are still scanned; scan() sets them apart so the Files and Tools tabs can show them dimmed

    def scan(self, force: bool = False) -> list[Item]:
        cfg = self.cfg
        cache = {} if force else self._load_cache()
        new: dict = {}
        items: list[Item] = []
        seen_dirs, seen_files = set(), set()
        for root in cfg.scan_roots:
            if not os.path.isdir(root):
                self.missing.append(root)              # a saved folder that is not there (a drive that is unplugged, a folder that was moved)
                continue
            stack = [(root, 0)]
            while stack and not self.capped:
                d, depth = stack.pop()
                nd = os.path.normcase(os.path.abspath(d))
                if nd in seen_dirs:
                    continue
                seen_dirs.add(nd)
                files, dirs = self._list(d, cache, new)
                for name in dirs:
                    p = os.path.join(d, name)
                    if depth < cfg.max_depth and not self._skip(name, cfg.rel(p), p) \
                            and os.path.normcase(os.path.abspath(p)) not in self.skip_dirs:
                        stack.append((p, depth + 1))
                for name, fsize, fmtime in files:
                    p = os.path.join(d, name)
                    rel = cfg.rel(p)
                    np_ = os.path.normcase(os.path.abspath(p))
                    if np_ in seen_files or np_ in self.self_paths or self._skip(name, rel, p):
                        continue
                    ext = os.path.splitext(name)[1].lower()
                    cat, via_rule = cfg.classify(p, ext)
                    if cat is None:
                        if not cfg.show_other:
                            continue
                        cat = "Other"
                    if cat == "Tools" and not via_rule and depth > cfg.tool_max_depth:
                        continue
                    if len(items) >= cfg.max_files:
                        self.capped = True
                        break
                    seen_files.add(np_)
                    disp = os.path.splitext(name)[0] if cat == "Tools" else name
                    items.append(Item(disp, p, rel, cat, size=fsize, mtime=fmtime))
        if new != cache:
            try:
                write_json(self.cache_file, {"v": CACHE_VERSION, "hidden": cfg.include_hidden, "dirs": new})
            except OSError:
                pass  # read-only drive: fine, just no cache
        # Tools are shown without their extension, so Foo.exe + Foo.lnk would both read "Foo":
        # keep the full file name when two tools would otherwise look identical.
        counts: dict[str, int] = {}
        for it in items:
            if it.category == "Tools":
                counts[it.name.lower()] = counts.get(it.name.lower(), 0) + 1
        for it in items:
            if it.category == "Tools" and counts[it.name.lower()] > 1:
                it.name = os.path.basename(it.path)
        idx = {n: i for i, n in enumerate(cfg.order)}
        items.sort(key=lambda i: (idx.get(i.category, 999), i.name.lower()))
        shown, self.hidden = [], []
        for it in items:
            (self.hidden if cfg.is_hidden(it.path, os.path.basename(it.path), it.rel) else shown).append(it)
        return shown


# --------------------------------------------------------------------------- #
# Windows API bits (shell icons, ShellExecute). Only defined on Windows.
# --------------------------------------------------------------------------- #
if IS_WIN:
    from ctypes import wintypes as wt

    _H = ctypes.c_void_p

    class SHFILEINFOW(ctypes.Structure):
        _fields_ = [("hIcon", _H), ("iIcon", ctypes.c_int), ("dwAttributes", wt.DWORD),
                    ("szDisplayName", wt.WCHAR * 260), ("szTypeName", wt.WCHAR * 80)]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                    ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                    ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG),
                    ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]

    class BITMAPINFO(ctypes.Structure):
        _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]

    _shell32 = ctypes.WinDLL("shell32")
    _user32 = ctypes.WinDLL("user32")
    _gdi32 = ctypes.WinDLL("gdi32")
    _kernel32 = ctypes.WinDLL("kernel32")

    _shell32.SHGetFileInfoW.argtypes = [wt.LPCWSTR, wt.DWORD, ctypes.POINTER(SHFILEINFOW), wt.UINT, wt.UINT]
    _shell32.SHGetFileInfoW.restype = ctypes.c_size_t
    _shell32.ShellExecuteW.argtypes = [_H, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, ctypes.c_int]
    _shell32.ShellExecuteW.restype = _H
    _user32.GetDC.argtypes = [_H]
    _user32.GetDC.restype = _H
    _user32.ReleaseDC.argtypes = [_H, _H]
    _user32.DrawIconEx.argtypes = [_H, ctypes.c_int, ctypes.c_int, _H, ctypes.c_int, ctypes.c_int,
                                   wt.UINT, _H, wt.UINT]
    _user32.DestroyIcon.argtypes = [_H]
    _user32.RegisterHotKey.argtypes = [_H, ctypes.c_int, wt.UINT, wt.UINT]
    _user32.UnregisterHotKey.argtypes = [_H, ctypes.c_int]
    _user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), _H, wt.UINT, wt.UINT]
    _user32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
    _user32.SystemParametersInfoW.argtypes = [wt.UINT, wt.UINT, _H, wt.UINT]
    _gdi32.CreateCompatibleDC.argtypes = [_H]
    _gdi32.CreateCompatibleDC.restype = _H
    _gdi32.CreateDIBSection.argtypes = [_H, ctypes.POINTER(BITMAPINFO), wt.UINT,
                                        ctypes.POINTER(ctypes.c_void_p), _H, wt.DWORD]
    _gdi32.CreateDIBSection.restype = _H
    _gdi32.SelectObject.argtypes = [_H, _H]
    _gdi32.SelectObject.restype = _H
    _gdi32.DeleteObject.argtypes = [_H]
    _gdi32.DeleteDC.argtypes = [_H]
    _kernel32.CreateMutexW.argtypes = [_H, wt.BOOL, wt.LPCWSTR]
    _kernel32.CreateMutexW.restype = _H

    def _render_icon(hicon, size: int, fill: int):
        hdc0 = _user32.GetDC(None)
        hdc = _gdi32.CreateCompatibleDC(hdc0)
        bmi = BITMAPINFO()
        h = bmi.bmiHeader
        h.biSize, h.biWidth, h.biHeight = ctypes.sizeof(BITMAPINFOHEADER), size, -size
        h.biPlanes, h.biBitCount, h.biCompression = 1, 32, 0
        bits = ctypes.c_void_p()
        hbmp = _gdi32.CreateDIBSection(hdc0, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        try:
            old = _gdi32.SelectObject(hdc, hbmp)
            ctypes.memset(bits.value, fill, size * size * 4)
            _user32.DrawIconEx(hdc, 0, 0, hicon, size, size, 0, None, 3)  # DI_NORMAL
            data = ctypes.string_at(bits.value, size * size * 4)
            _gdi32.SelectObject(hdc, old)
        finally:
            if hbmp:
                _gdi32.DeleteObject(hbmp)
            _gdi32.DeleteDC(hdc)
            _user32.ReleaseDC(None, hdc0)
        return Image.frombuffer("RGBA", (size, size), data, "raw", "BGRA", 0, 1)

    def _extract_icon(path: str, size: int):
        """An icon of (about) the requested size straight from an exe/ico/dll's resources, or None."""
        try:
            hicon, ids = ctypes.c_void_p(), ctypes.c_uint()
            n = _user32.PrivateExtractIconsW(path, 0, size, size, ctypes.byref(hicon), ctypes.byref(ids), 1, 0)
            return hicon.value if n and n != 0xFFFFFFFF and hicon.value else None
        except Exception:
            return None

    def win_icon_image(path: str, use_attrs: bool, size: int):
        """Shell icon as a PIL RGBA image (alpha recovered by rendering on black and white).
        Programs give their real big icon (up to `size`); everything else gets the system's 32 px icon, drawn at its
        own size, never stretched (stretching the small icon is what made them grainy)."""
        hicon, px = None, 32
        if not use_attrs and os.path.splitext(path)[1].lower() in (".exe", ".ico", ".dll"):
            hicon = _extract_icon(path, size)
            px = size
        if not hicon:
            info = SHFILEINFOW()
            flags, attrs, px = 0x100, 0, 32      # SHGFI_ICON, large (32 px) icon
            if use_attrs:  # look up by extension only, never touches the drive
                flags |= 0x10
                attrs = 0x80
            if not _shell32.SHGetFileInfoW(path, attrs, ctypes.byref(info), ctypes.sizeof(info), flags) \
                    or not info.hIcon:
                return None
            hicon = info.hIcon
        try:
            black = _render_icon(hicon, px, 0x00).convert("RGB")
            white = _render_icon(hicon, px, 0xFF).convert("RGB")
        finally:
            _user32.DestroyIcon(ctypes.c_void_p(hicon) if isinstance(hicon, int) else hicon)
        alpha = ImageChops.invert(ImageChops.subtract(white, black).convert("L"))
        out = black.copy()
        out.putalpha(alpha)
        return out

    def shell_execute(path: str, args: str, cwd: str, admin: bool) -> None:
        r = _shell32.ShellExecuteW(None, "runas" if admin else "open", path, args or None, cwd, 1)
        if int(r or 0) <= 32:
            raise OSError(f"Windows could not start it (code {int(r or 0)})")
else:
    def win_icon_image(path: str, use_attrs: bool, size: int):
        return None

    def shell_execute(path: str, args: str, cwd: str, admin: bool) -> None:
        raise OSError("not Windows")



def launch_item(it: Item, cfg: Config, admin: bool = False) -> None:
    path = it.path
    if not os.path.exists(path):
        raise FileNotFoundError(f"Not found: {path}")
    ext = it.ext
    cwd = os.path.dirname(path)
    is_exec = ext in EXEC_EXT
    ow = None if is_exec else cfg.open_with(it.category)
    if IS_WIN:
        if ow:
            subprocess.Popen([ow, path], cwd=os.path.dirname(ow))
        else:
            shell_execute(path, it.args, cwd, admin or it.admin)
        return
    if ow:
        subprocess.Popen([ow, path], cwd=os.path.dirname(ow))
    elif is_exec:
        cmd = ["sh", path] if ext == ".sh" else [path]
        subprocess.Popen(cmd + (shlex.split(it.args) if it.args else []), cwd=cwd)
    else:
        subprocess.Popen(["open" if IS_MAC else "xdg-open", path])


def show_in_folder(path: str) -> None:
    if IS_WIN:
        subprocess.Popen(f'explorer /select,"{path}"')
    elif IS_MAC:
        subprocess.Popen(["open", "-R", path])
    else:
        subprocess.Popen(["xdg-open", os.path.dirname(path)])


MODS = {"alt": 1, "ctrl": 2, "control": 2, "shift": 4, "win": 8, "super": 8}


def parse_hotkey(s: str):
    mods, vk = 0, None
    for part in s.lower().replace(" ", "").split("+"):
        if part in MODS:
            mods |= MODS[part]
        elif part == "space":
            vk = 0x20
        elif len(part) == 1 and part.isalnum():
            vk = ord(part.upper())
        elif re.fullmatch(r"f\d{1,2}", part) and 1 <= int(part[1:]) <= 24:
            vk = 0x70 + int(part[1:]) - 1
        else:
            raise ValueError(f"unknown key '{part}'")
    if vk is None or mods == 0:
        raise ValueError("hotkey needs at least one modifier and one key")
    return mods, vk




# --------------------------------------------------------------------------- #
# Core: the state of one launcher folder (no user interface in here)
# --------------------------------------------------------------------------- #
class Core:
    def __init__(self, base: str, main_file: str | None = None):
        self.base = base
        self.data_dir = os.path.join(base, ".launcher")
        self.cfg_path = os.path.join(base, "launcher.json")
        self.state_path = os.path.join(self.data_dir, "state.json")
        self.cfg = Config(base, {})
        self.items: list[Item] = []
        self.hidden_items: list[Item] = []
        self.pins: list[Item] = []
        self.by_cat: dict[str, list[Item]] = {}
        self.recents: list[str] = []
        self.last_scan = 0.0
        self.scanning = False
        self.scan_rev = 0                  # bumps whenever a scan finishes or the config reloads
        self.scan_info: dict = {"skipped": {}, "capped": False, "max_files": DEFAULT_MAX_FILES, "missing": []}
        self._warned_missing: tuple = ()
        self.notices: list[tuple[float, str, str]] = []   # (time, title, message), newest last
        self.listeners: list = []          # callables run (on the scan thread) after each scan
        self.notify_hook = None            # e.g. the tray's balloon
        self._scan_lock = threading.Lock()
        self._pending_scan = None
        self._trash = None
        self._lib = None
        paths = [os.path.abspath(sys.argv[0]), os.path.abspath(sys.executable)]
        if main_file:
            paths.append(os.path.abspath(main_file))
        self.self_paths = paths
        self.load_config()
        try:
            self.state = read_json(self.state_path, {})
        except Exception:
            self.state = {}
        if not isinstance(self.state, dict):
            self.state = {}
        self.recents = self.state.get("recent", [])

    # -- shared pieces -------------------------------------------------------- #
    @property
    def lib(self):
        if self._lib is None:
            import usb_lib
            self._lib = usb_lib.Library(os.path.join(self.data_dir, "library.db"))
        return self._lib

    @property
    def trash(self):
        if self._trash is None:
            import usb_trash
            self._trash = usb_trash.Trash(self.base, self.data_dir)
            try:
                self._trash.purge()
            except OSError:
                pass
        return self._trash

    def notify(self, title: str, msg: str):
        print(f"[{title}] {msg}", file=sys.stderr)
        self.notices.append((time.time(), title, msg))
        del self.notices[:-20]
        if self.notify_hook:
            try:
                self.notify_hook(title, msg)
            except Exception:
                pass

    # -- config / state ----------------------------------------------------- #
    def load_config(self):
        try:
            data = read_json(self.cfg_path, {})
            cfg = Config(self.base, data)
        except Exception as e:
            self.notify("Config error", f"launcher.json: {e}")
            return
        self.cfg = cfg
        pins = []
        for p in cfg.pins:
            path = resolve_path(self.base, p["path"])
            cat, _ = cfg.classify(path, os.path.splitext(path)[1].lower())
            name = p.get("name") or os.path.splitext(os.path.basename(path))[0]
            pins.append(Item(name, path, cfg.rel(path), cat or "Other", p.get("args", ""),
                             bool(p.get("admin")), True))
        self.pins = pins

    def edit_config(self, fn, force: bool = False) -> bool:
        """Change launcher.json with fn(data), then rescan. False (after telling the person) if it could not be saved."""
        try:
            data = read_json(self.cfg_path, {})
            fn(data)
            write_json(self.cfg_path, data, indent=2)
        except Exception as e:
            self.notify("Could not update launcher.json", str(e))
            return False
        self.rescan(force=force, reload=True)
        return True

    # -- where to scan from ---------------------------------------------------- #
    def check_scan_root(self, path: str) -> str:
        """'' when `path` can be scanned from, else the reason in plain words."""
        if not path or not str(path).strip():
            return "Choose a folder or a drive."
        if not os.path.isabs(path):
            return "That is not a full path (like E:\\Music or /media/stick)."
        p = os.path.normpath(path)
        if not os.path.exists(p):
            return "That folder isn't there (any more)."
        if not os.path.isdir(p):
            return "That is a file, not a folder."
        try:
            with os.scandir(p) as it:
                next(it, None)
        except PermissionError:
            return "The launcher isn't allowed to read that folder."
        except OSError as e:
            return f"The launcher can't open that folder ({e.strerror or e})."
        return ""

    def set_scan_root(self, path: str) -> str:
        """Make `path` the one place the launcher scans from (replacing any list in launcher.json) and rescan right away.
        Returns '' on success, else why it was not done."""
        err = self.check_scan_root(path)
        if err:
            return err
        p = os.path.normpath(path)
        value = scan_value(p, self.base)
        if not same_path(resolve_path(self.base, value), p):
            return ("That folder's name has $ or % characters, which launcher.json would read as a variable, so it can't be saved. "
                    "Choose the folder above it, or rename it.")
        if not self.edit_config(lambda d: d.__setitem__("scan", [value])):
            return "launcher.json could not be saved (is the drive read-only?)."
        return ""

    def root_label(self, width: int = 24) -> str:
        """A short name for where the launcher scans from, for the menu."""
        roots = self.cfg.scan_roots
        if len(roots) != 1:
            return f"{len(roots)} folders"
        r = roots[0]
        name = os.path.basename(r.rstrip("\\/")) or r
        return name if len(name) <= width else name[:width - 1] + "\u2026"

    def launcher_drive_root(self) -> str:
        """The top of the drive the launcher is on (X:\\ on Windows, the mount point elsewhere)."""
        if IS_WIN:
            return os.path.splitdrive(self.base)[0] + "\\"
        p = os.path.abspath(self.base)
        while p != os.path.dirname(p) and not os.path.ismount(p):
            p = os.path.dirname(p)
        return p

    @staticmethod
    def _mounts_text() -> str:
        try:
            with open("/proc/mounts", encoding="utf-8", errors="replace") as f:
                return f.read()
        except OSError:
            return ""

    def list_places(self) -> list[dict]:
        """Drives and handy places to scan from: [{path, label, kind, free, total}] (free and total in bytes, None when unknown).
        The drive the launcher is on comes first."""
        import shutil
        places: list[dict] = []

        def add(path: str, label: str, kind: str, usage: bool = True):
            free = total = None
            if usage:
                try:
                    du = shutil.disk_usage(path)
                    free, total = du.free, du.total
                except OSError:
                    pass
            places.append({"path": path, "label": label, "kind": kind, "free": free, "total": total})
        if IS_WIN:
            k = ctypes.windll.kernel32
            mask = k.GetLogicalDrives()
            for i in range(26):
                if not mask & (1 << i):
                    continue
                root = f"{chr(65 + i)}:\\"
                t = k.GetDriveTypeW(ctypes.c_wchar_p(root))
                if t in (0, 1, 5):                     # unknown, no such root, CD/DVD
                    continue
                label = ""
                if t != 4:                             # asking a disconnected network drive can hang for seconds
                    buf = ctypes.create_unicode_buffer(261)
                    try:
                        k.GetVolumeInformationW(ctypes.c_wchar_p(root), buf, 261, None, None, None, None, 0)
                        label = buf.value
                    except Exception:
                        pass
                kind = {2: "removable", 4: "network", 6: "ram disk"}.get(t, "disk")
                add(root, f"{root[:2]}  {label}".rstrip() if label else root[:2], kind, usage=t != 4)
        else:
            seen: set = set()
            for line in self._mounts_text().splitlines():
                parts = line.split()
                if len(parts) < 3:
                    continue
                mp, fs = parts[1].replace("\\040", " ").replace("\\011", "\t"), parts[2]
                if fs in VIRTUAL_FS or mp in seen:
                    continue
                if mp == "/" or mp.startswith(("/media/", "/mnt/", "/run/media/", "/Volumes/")):
                    seen.add(mp)
                    removable = mp.startswith(("/media/", "/run/media/", "/Volumes/"))
                    add(mp, "Whole computer" if mp == "/" else os.path.basename(mp), "removable" if removable else "disk")
            home = os.path.expanduser("~")
            if os.path.isdir(home) and home not in seen:
                add(home, "Home folder", "folder", usage=False)
        mine = os.path.normcase(self.launcher_drive_root())
        places.sort(key=lambda d: (os.path.normcase(d["path"]) != mine,))
        return places

    def pin(self, it: Item):
        def f(d):
            pins = d.setdefault("pins", [])
            if not any(same_path(resolve_path(self.base, p.get("path", "")), it.path) for p in pins):
                pins.append({"name": it.name, "path": self.cfg.rel(it.path)})
        self.edit_config(f)

    def unpin(self, it: Item):
        def f(d):
            d["pins"] = [p for p in d.get("pins", [])
                         if not same_path(resolve_path(self.base, p.get("path", "")), it.path)]
        self.edit_config(f)

    def hide(self, it: Item):
        self.edit_config(lambda d: d.setdefault("hidden", []).append(self.cfg.rel(it.path)))

    def hide_rel(self, rel: str) -> bool:
        """Hide a folder or file by its path relative to the launcher, or a name pattern like *_thumb.jpg."""
        rel = rel.strip().replace("\\", "/")
        if not rel or ".." in rel.split("/"):
            return False
        added = []

        def f(d):
            lst = d.setdefault("hidden", [])
            if rel not in lst:
                lst.append(rel)
                added.append(1)
        self.edit_config(f)
        return bool(added)

    def unhide(self, entry: str) -> None:
        def f(d):
            d["hidden"] = [h for h in d.get("hidden", []) if h != entry]
        self.edit_config(f)

    def hidden_list(self) -> list:
        d = read_json(self.cfg_path, {})
        return [h for h in (d.get("hidden", []) if isinstance(d, dict) else []) if isinstance(h, str)]

    def add_recent(self, it: Item):
        key = self.cfg.rel(it.path)
        self.recents = [key] + [k for k in self.recents if k != key]
        self.recents = self.recents[:30]
        self.save_state()

    def save_state(self):
        self.state["recent"] = self.recents
        try:
            write_json(self.state_path, self.state)
        except OSError:
            pass

    def is_excluded(self, path: str, name: str, st=None) -> bool:
        cfg = self.cfg
        rel = cfg.rel(path)
        if matches(name, rel, cfg.exclude):
            return True
        return bool(IS_WIN and not cfg.include_hidden and st is not None
                    and getattr(st, "st_file_attributes", 0) & 0x6)

    def make_item(self, path: str, st):
        """An Item for any file (used by the Files tab); None for the launcher's own program files."""
        if os.path.normcase(os.path.abspath(path)) in {os.path.normcase(p) for p in self.self_paths}:
            return None
        name = os.path.basename(path)
        cat, _ = self.cfg.classify(path, os.path.splitext(name)[1].lower())
        disp = os.path.splitext(name)[0] if cat == "Tools" else name
        return Item(disp, path, self.cfg.rel(path), cat or "Other", size=st.st_size, mtime=st.st_mtime)

    def find(self, rel: str) -> "Item | None":
        """The item for a path relative to the launcher folder: a scanned one, a pin, or any existing file
        inside the folders the launcher shows. None if it is not something the launcher may touch."""
        rel = rel.replace("\\", "/")
        for it in self._by_rel_cache():
            if it.rel == rel:
                return it
        path = os.path.normpath(os.path.join(self.base, *rel.split("/")))
        if rel.startswith("../") or not self._inside_shown(path):
            return None
        try:
            st = os.stat(path)
        except OSError:
            return None
        import stat as _st
        if not _st.S_ISREG(st.st_mode) or self.is_excluded(path, os.path.basename(path), st):
            return None
        return self.make_item(path, st)

    def _by_rel_cache(self):
        return self.items + self.pins + self.hidden_items

    def _inside_shown(self, path: str) -> bool:
        p = os.path.normcase(os.path.abspath(path))
        for root in self.cfg.scan_roots + [self.base]:
            r = os.path.normcase(os.path.abspath(root))
            if p == r or p.startswith(r + os.sep):
                return True
        return False

    # -- renaming ------------------------------------------------------------ #
    def _protected(self, path: str) -> str:
        """Why `path` must not be renamed ('' if it may be): the launcher itself and the folders it lives in."""
        n = os.path.normcase(os.path.abspath(path))
        base = os.path.normcase(os.path.abspath(self.base))
        if n in {os.path.normcase(os.path.abspath(p)) for p in self.self_paths}:
            return "That is the launcher program itself."
        if n == os.path.normcase(os.path.abspath(self.data_dir)):
            return "That is the launcher's own data folder."
        if base == n or base.startswith(n + os.sep):
            return "That folder contains the launcher, so renaming it would break the launcher's paths."
        return ""

    def rename_path(self, path: str, new_name: str) -> str:
        """Rename a file or folder in place (same parent folder) and return its new path.
        Raises ValueError with a readable reason, or OSError if the system refuses (file in use ...).
        Never overwrites. Updates the launcher's own references (pins, hidden, folder rules, scan, recents)."""
        if not self.cfg.allow_rename:
            raise ValueError('Renaming is turned off ("allow_rename": false in launcher.json).')
        new_name = new_name.strip()
        old_name = os.path.basename(path)
        err = check_new_name(new_name) or self._protected(path)
        if err:
            raise ValueError(err)
        if new_name == old_name:
            return path
        new_path = os.path.join(os.path.dirname(path), new_name)
        case_only = os.path.normcase(new_path) == os.path.normcase(path)  # Foo.txt -> foo.txt is allowed
        if os.path.lexists(new_path) and not case_only:
            raise ValueError(f"There is already a file or folder named '{new_name}' here.")
        os.rename(path, new_path)
        try:
            self._follow_rename(path, new_path)
        except Exception as e:  # the file is renamed; only our bookkeeping failed
            self.notify("Renamed, but could not update launcher.json", str(e))
        return new_path

    def _follow_rename(self, old: str, new: str):
        """Keep launcher.json and the recent list pointing at the renamed file or folder."""
        old_rel, new_rel = self.cfg.rel(old), self.cfg.rel(new)

        def remap_rel(r: str) -> str:
            return new_rel if r == old_rel else (new_rel + r[len(old_rel):] if r.startswith(old_rel + "/") else r)
        self.recents = [remap_rel(r) for r in self.recents]
        self.save_state()

        old_abs = os.path.abspath(old)
        old_n = os.path.normcase(old_abs)

        def remap_path(p: str) -> str:
            full = os.path.abspath(resolve_path(self.base, p))
            n = os.path.normcase(full)
            if n == old_n:
                return new_rel
            if n.startswith(old_n + os.sep):  # something inside a renamed folder (keeps its original letter case)
                return self.cfg.rel(os.path.join(new, full[len(old_abs) + 1:]))
            return p
        data = read_json(self.cfg_path, {})
        if not isinstance(data, dict):
            return
        before = json.dumps(data, sort_keys=True)
        for pin in data.get("pins", []):
            if isinstance(pin, dict) and pin.get("path"):
                pin["path"] = remap_path(pin["path"])
        if "hidden" in data:
            data["hidden"] = [h if any(c in h for c in "*?[") else remap_path(h) for h in data["hidden"]]
        if "scan" in data:
            data["scan"] = [remap_path(x) for x in data["scan"]]
        if isinstance(data.get("folder_rules"), dict):
            data["folder_rules"] = {remap_path(k): v for k, v in data["folder_rules"].items()}
        if json.dumps(data, sort_keys=True) != before:
            write_json(self.cfg_path, data, indent=2)

    # -- opening things ------------------------------------------------------ #
    def launch(self, it: Item, admin: bool = False):
        """Run a tool, or open a file with the default (or your chosen) app. Raises on failure."""
        launch_item(it, self.cfg, admin)
        self.add_recent(it)

    def open_path(self, path: str):
        try:
            if IS_WIN:
                os.startfile(path)
            else:
                subprocess.Popen(["open" if IS_MAC else "xdg-open", path])
        except Exception as e:
            self.notify("Could not open", str(e))

    def reveal(self, it: Item):
        try:
            show_in_folder(it.path)
        except Exception as e:
            self.notify("Could not open folder", str(e))

    def open_drive(self):
        target = (os.path.splitdrive(self.base)[0] + "\\") if IS_WIN and os.path.splitdrive(self.base)[0] else self.base
        self.open_path(target)

    def edit_config_file(self):
        if not os.path.exists(self.cfg_path):
            try:
                write_json(self.cfg_path, STARTER_CONFIG, indent=2)
            except OSError as e:
                self.notify("Could not create launcher.json", str(e))
                return
        try:
            subprocess.Popen(["notepad", self.cfg_path] if IS_WIN else ["open" if IS_MAC else "xdg-open", self.cfg_path])
        except Exception as e:
            self.notify("Could not open launcher.json", str(e))

    def eject(self) -> str:
        """Ask the OS to eject the drive once the launcher has exited. Returns '' when it has been started
        (the caller should then quit), else the reason it can't."""
        if IS_WIN:
            drive = os.path.splitdrive(self.base)[0]
            if not drive or drive.startswith("\\\\"):
                return "The launcher is not running from a drive letter."
            ps = ("Start-Sleep -Seconds 2; (New-Object -ComObject Shell.Application)"
                  f".Namespace(17).ParseName('{drive}').InvokeVerb('Eject')")
            subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                             cwd=os.environ.get("SystemRoot", "C:\\"), creationflags=0x08000008)
            return ""
        if IS_MAC and self.base.startswith("/Volumes/"):
            subprocess.Popen(["diskutil", "eject", "/".join(self.base.split("/")[:3])])
            return ""
        return "Eject is only supported on Windows and macOS volumes."

    # -- views over the scan ------------------------------------------------- #
    def recent_items(self) -> list[Item]:
        lookup = {self.cfg.rel(i.path): i for i in self.items + self.pins}
        return [lookup[k] for k in self.recents if k in lookup]

    def category_names(self) -> list[str]:
        return [c for c in self.cfg.order if self.cat_items(c)]

    def cat_items(self, cat: str) -> list[Item]:
        """Items of a category, minus the ones already shown in the Pinned list (so nothing appears twice)."""
        pinned = {os.path.normcase(os.path.abspath(p.path)) for p in self.pins}
        return [i for i in self.by_cat.get(cat, []) if os.path.normcase(os.path.abspath(i.path)) not in pinned]

    # -- scanning ----------------------------------------------------------- #
    def rescan(self, force: bool = False, reload: bool = False, wait: bool = False):
        """Scan in the background (or right here with wait=True). A request that arrives during a scan is kept."""
        if not self._scan_lock.acquire(blocking=False):
            f, r = self._pending_scan or (False, False)
            self._pending_scan = (f or force, r or reload)
            return

        self.scanning = True

        def work():
            try:
                if reload:
                    self.load_config()
                scn = Scanner(self.cfg, self.data_dir, self.self_paths)
                items = scn.scan(force)
                self.scan_info = {"skipped": scn.skipped, "capped": scn.capped, "max_files": self.cfg.max_files, "missing": list(scn.missing)}
                key = tuple(sorted(scn.missing))
                if key and key != self._warned_missing:
                    self.notify("Scan folder not found", "The launcher can't find " + ", ".join(scn.missing)
                                + ". Pick another place in the menu: Scan from\u2026")
                self._warned_missing = key
                by_cat: dict[str, list[Item]] = {}
                for it in items:
                    by_cat.setdefault(it.category, []).append(it)
                self.items, self.by_cat, self.last_scan = items, by_cat, time.time()
                self.hidden_items = scn.hidden
            except Exception as e:
                self.notify("Scan failed", str(e))
            finally:
                self.scanning = False
                self.scan_rev += 1
                self._scan_lock.release()
                again, self._pending_scan = self._pending_scan, None
                for fn in list(self.listeners):
                    try:
                        fn()
                    except Exception:
                        pass
                if again:
                    self.rescan(*again)
        if wait:
            work()
        else:
            threading.Thread(target=work, daemon=True).start()
