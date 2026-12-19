#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""
Build a self-contained USB Launcher (native) executable.

    python build_exe.py                        # Nuitka one-file exe (default on Windows)
    python build_exe.py --mode standalone      # Nuitka folder build (faster start, nothing unpacked)
    python build_exe.py --tool pyinstaller     # PyInstaller (what you'd use on Linux / manylinux)
    python build_exe.py --console              # keep a console window (handy for debugging)
    python build_exe.py -- --include-package-data=PIL   # anything after "--" goes straight to the tool

The executable bundles Python, Tk, Pillow and miniaudio (plus pypdfium2 if installed), so the target PC
needs nothing installed and no browser. The window is drawn natively with Tk; music plays through miniaudio; video
and M4A/AAC/WMA/Opus use ffmpeg.exe placed next to the exe (or bundled with --ffmpeg). After building, run:   USBLauncher --selftest

Every build also produces a release folder  <out>/release/  holding the exe, LICENSE, THIRD_PARTY_NOTICES.txt
(generated from the packages actually installed; the build stops if a bundled library has no licence entry) and README.md.
The exe carries LICENSE, the notices and the README inside it (Menu > About, or  USBLauncher --licenses). The program is
licensed under the GPL: when you hand out the exe, also give the recipient the matching source code (or a written offer for it).
The other files are copies for a download page.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
IS_WIN = sys.platform == "win32"
sys.path.insert(0, HERE)
from usb_common import VERSION  # noqa: E402  (one place for the version number)

MODULES = ["usb_common", "usb_core", "usb_lib", "usb_tags", "usb_docs", "usb_trash", "usb_extra", "usb_service", "usb_7z", "usb_tray",
           "nat_icons", "nat_theme", "nat_data", "nat_widgets", "nat_player", "nat_playerbar", "nat_views", "nat_viewers", "nat_dialogs", "nat_app"]  # imported lazily, so name them explicitly
# parts of Python and Pillow the program never uses; leaving them out makes the exe smaller and the start faster
EXCLUDE = ["unittest", "pydoc", "doctest", "xmlrpc", "distutils", "setuptools", "pip", "lib2to3", "turtle", "idlelib",
           "PIL.ImageQt",
           "PIL._avif", "PIL.ImageCms", "PIL._imagingcms",                        # AVIF and colour-profile code (about 6 MB)
           "numpy", "scipy", "pandas", "matplotlib", "yaml", "cryptography", "IPython",            # never used; build tools sometimes drag them in
           # optional imports the program tries but must not ship: they are bundled only if they happen to be installed on the build PC,
           # and then they would carry licences that THIRD_PARTY_NOTICES.txt does not list (pypdfium2's command-line helper imports cv2)
           "cv2", "pypdf", "defusedxml", "pypdfium2._cli", "pypdfium2_cfg", "pypdfium2_cli"]
# miniaudio is a compiled cffi module; the packagers cannot see that it needs cffi's own extension, so they are told (without it no sound plays)
AUDIO = ["miniaudio", "_miniaudio", "_cffi_backend"]
# Pillow's Tk bridge is loaded by name at run time, so the packagers do not see it (without it the window cannot draw any picture)
PIL_TK = ["PIL.ImageTk", "PIL._imagingtk", "PIL._tkinter_finder"]
LEGAL_FILES = ["LICENSE", "THIRD_PARTY_NOTICES.txt", "README.md"]  # travel inside the exe and beside it


# The only third-party code allowed inside the exe. Everything the build bundles is checked against this after the build (see
# check_bundle): a package that is not listed here, and has no entry in THIRD_PARTY_NOTICES.txt, must not ship.
ALLOWED_THIRD_PARTY = {"PIL", "miniaudio", "_miniaudio", "_cffi_backend", "cffi", "pycparser", "pypdfium2", "pypdfium2_raw"}
ALLOWED_DISTS = {"pillow", "miniaudio", "pypdfium2", "pypdfium2-raw", "cffi", "pycparser"}      # for the .libs and .dist-info folders
RUNTIME_TOPS = {"_tcl_data", "_tk_data", "tcl", "tk", "tcl8", "tcl8.6", "tk8.6", "lib-dynload", "base_library.zip"}   # Python's own runtime files
OWN_PREFIXES = ("usb_", "nat_", "pyi", "__", "_sysconfigdata")          # the program itself, the packager's start-up code, Python internals


def _top_ok(top: str) -> bool:
    top = re.sub(r"-(pre|post)Load$", "", top)                       # Nuitka's start-up helpers
    if not top or top in sys.stdlib_module_names or top in ALLOWED_THIRD_PARTY or top in RUNTIME_TOPS:
        return True
    if top.startswith(OWN_PREFIXES) or re.fullmatch(r"python3\.\d+", top):
        return True
    m = re.fullmatch(r"(.+?)(?:-[\d.]+\.dist-info|\.libs)", top)       # pillow.libs, pypdfium2-5.6.0.dist-info: named after the package
    return bool(m) and m.group(1).replace("_", "-").lower() in ALLOWED_DISTS


def unexpected_bundled(modules, paths) -> list[str]:
    """Top-level names in what was bundled that are not allowed. modules: dotted module names; paths: files as stored in the exe."""
    bad = {re.split(r"[./\\]", m, 1)[0] for m in modules}
    bad |= {re.split(r"[/\\]", p, 1)[0] for p in paths if re.search(r"[/\\]", p)}    # a bare file name is a runtime library, not a package
    return sorted({re.sub(r"-(pre|post)Load$", "", t) for t in bad if not _top_ok(t)})


def pyinstaller_contents(work: str, name: str) -> tuple[list[str], list[str]] | None:
    """(modules, paths) PyInstaller put in the build, read from its table-of-contents files; None if they are not there."""
    import ast
    d = os.path.join(work, name)
    mods: list[str] = []
    paths: list[str] = []
    found = False
    for fn, idx in (("PKG-00.toc", 2), ("COLLECT-00.toc", 2), ("PYZ-00.toc", 1)):
        p = os.path.join(d, fn)
        if not os.path.isfile(p):
            continue
        found = True
        with open(p, encoding="utf-8") as f:
            for n, _src, typ in ast.literal_eval(f.read())[idx]:
                if typ == "OPTION":
                    continue
                (paths if "/" in n or "\\" in n else mods if typ in ("PYMODULE", "EXTENSION", "PYSOURCE") else []).append(n)
    return (mods, paths) if found else None


def nuitka_contents(report: str) -> tuple[list[str], list[str]] | None:
    """(modules, paths) Nuitka put in the build, read from its compilation report; None if there is none."""
    import xml.etree.ElementTree as ET
    if not os.path.isfile(report):
        return None
    root = ET.parse(report).getroot()
    mods = [m.get("name", "") for m in root.findall("module")]
    paths = [e.get("dest_path", "") for tag in ("included_dll", "included_extension", "data_file") for e in root.findall(tag)]
    return mods, paths


def check_bundle(contents, tool: str) -> None:
    if contents is None:
        print(f"\nNOTE: could not read what {tool} bundled, so the allow-list check was skipped. Check the exe's contents yourself.")
        return
    bad = unexpected_bundled(*contents)
    if bad:
        raise SystemExit(
            "\nStopping: the build contains packages that are not on the allow-list and have no licence entry: " + ", ".join(bad) + "\n"
            "They were found installed on this PC and pulled in by an optional import. Uninstall them from the build environment (a clean\n"
            "virtual environment with only requirements.txt is best), or add them to EXCLUDE in build_exe.py. If one really belongs in the\n"
            "program, add it to ALLOWED_THIRD_PARTY AND give it an entry in legal/make_notices.py first.")
    print("\nBundle check passed: nothing but the allowed packages is inside the build.")


def have(mod: str) -> bool:
    return importlib.util.find_spec(mod) is not None


def make_icon(path: str) -> str:
    """Draw the launcher icon (same design as the tray icon) at 256px and save as a multi-size .ico."""
    from PIL import Image, ImageDraw
    k = 4  # the tray icon is drawn on a 64px grid
    img = Image.new("RGBA", (64 * k, 64 * k), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((3 * k, 3 * k, 61 * k, 61 * k), radius=14 * k, fill=(59, 130, 246, 255))
    d.polygon([(x * k, y * k) for x, y in
               [(32, 13), (47, 30), (38, 30), (38, 45), (26, 45), (26, 30), (17, 30)]], fill="white")
    d.rectangle((19 * k, 50 * k, 45 * k, 54 * k), fill="white")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    img.save(path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return path


# optional packages the program can do without; packaged only if installed and not switched off with --without
#   key -> (import names, pip/dist names, what you lose)
OPTIONAL = {
    "pdf": (["pypdfium2", "pypdfium2_raw"], ["pypdfium2"], "PDF pages are not drawn (the viewer shows the PDF's text instead)"),
}
OFF: set[str] = set()   # filled from --without


def optional_pkgs() -> list[str]:
    """Import names of the optional packages that are installed and wanted."""
    return [m for k, (mods, _d, _w) in OPTIONAL.items() if k not in OFF for m in mods if have(m)]


def notice_roots() -> list[str]:
    import make_notices as mn
    off = {d for k in OFF for d in OPTIONAL[k][1]}
    return [r for r in mn.ROOTS if r not in off]


def ffmpeg_notice(path: str) -> tuple:
    """Notice entry for an ffmpeg program bundled with --ffmpeg. Refuses a build that may not be redistributed."""
    try:
        out = subprocess.run([path, "-version"], capture_output=True, text=True, timeout=30).stdout
    except Exception as e:
        raise SystemExit(f"Stopping: could not run '{path} -version' ({e}), so its licence notice cannot be written.")
    lines = out.splitlines()
    first = lines[0] if lines else "ffmpeg (version unknown)"
    conf = next((ln for ln in lines if ln.startswith("configuration:")), "")
    if "--enable-nonfree" in conf:
        raise SystemExit("Stopping: this ffmpeg was built with --enable-nonfree, which means it may not be redistributed. "
                         "Use a GPL or LGPL build of ffmpeg, or leave --ffmpeg out and let users add their own.")
    if "--enable-gpl" in conf:
        lic = "GPL-3.0-or-later as built" if "--enable-version3" in conf else "GPL-2.0-or-later as built"
    else:
        lic = "LGPL-3.0-or-later as built" if "--enable-version3" in conf else "LGPL-2.1-or-later as built"
    m = re.match(r"ffmpeg version (\d+\.\d+(?:\.\d+)?)\b", first)
    src = (f"https://ffmpeg.org/releases/ffmpeg-{m.group(1)}.tar.xz (the build you bundled may differ: also see where you downloaded it)"
           if m else "https://ffmpeg.org/download.html (this is a development build: you must supply or offer the exact source of the one you bundled)")
    note = first + ". " + (conf.replace("configuration:", "Configuration:", 1)[:700] if conf else "")
    return ("FFmpeg program (bundled with --ffmpeg)", lic, src, note.strip(), "copyright-ffmpeg.txt")


def make_notices(stage: str, ffmpeg: str | None = None) -> None:
    """Write LICENSE / THIRD_PARTY_NOTICES.txt / README.md into `stage` (they get bundled into the exe)."""
    import sysconfig
    sys.path.insert(0, os.path.join(HERE, "legal"))
    import make_notices as mn
    os.makedirs(stage, exist_ok=True)
    sites = sorted({sysconfig.get_paths()[k] for k in ("purelib", "platlib")})
    extras = [ffmpeg_notice(ffmpeg)] if ffmpeg else []
    out = os.path.join(stage, "THIRD_PARTY_NOTICES.txt")
    rc, _ = mn.generate(sites, out, roots=notice_roots(), extras=extras)
    if rc:
        raise SystemExit("Stopping: THIRD_PARTY_NOTICES.txt could not be generated (see above). Add the missing entry to "
                         "legal/make_notices.py rather than shipping a build without its licence statement.")
    for f in ("LICENSE", "README.md"):
        shutil.copyfile(os.path.join(HERE, f), os.path.join(stage, f))


def make_release(out: str, result: str, stage: str, name: str) -> str:
    rel = os.path.join(out, "release")
    shutil.rmtree(rel, ignore_errors=True)
    os.makedirs(rel)
    exe = name + (".exe" if IS_WIN else "")
    one = os.path.join(result, exe)
    if os.path.isfile(one):
        shutil.copy2(one, rel)
    elif os.path.abspath(result) == os.path.abspath(out):
        raise SystemExit(f"Stopping: the build finished but there is no {exe} in {result}. Look at the build output above for the error.")
    else:  # folder build: the whole program folder goes in
        shutil.copytree(result, os.path.join(rel, name))
    for f in LEGAL_FILES:
        shutil.copyfile(os.path.join(stage, f), os.path.join(rel, f))
    return rel


def build_nuitka(a, extra, ico, stage):
    out = os.path.abspath(a.out)
    cmd = [sys.executable, "-m", "nuitka", "--assume-yes-for-downloads", "--lto=no",   # LTO makes MSVC's link step take 10-30+ min for a few % size
           "--enable-plugin=tk-inter", f"--output-filename={a.name}", f"--output-dir={out}",
           "--onefile" if a.mode == "onefile" else "--standalone",
           "--product-name=USB Launcher", "--file-description=USB Launcher",
           f"--file-version={VERSION}", f"--product-version={VERSION}"]
    cmd += [f"--include-module={m}" for m in [x for x in AUDIO + PIL_TK if have(x)] + MODULES]
    if a.ffmpeg:
        cmd.append(f"--include-data-files={a.ffmpeg}=ffmpeg/{os.path.basename(a.ffmpeg)}")
    cmd += [f"--nofollow-import-to={m}" for m in EXCLUDE]
    cmd += [f"--include-data-files={os.path.join(stage, f)}={f}" for f in LEGAL_FILES]
    for m in optional_pkgs():
        cmd += [f"--include-package={m}", f"--include-package-data={m}"]
    if IS_WIN:
        cmd.append(f"--windows-icon-from-ico={ico}")
        cmd.append("--windows-console-mode=" + ("force" if a.console else "disable"))
    report = os.path.join(out, "compilation-report.xml")
    cmd.append(f"--report={report}")
    cmd += extra
    cmd.append(os.path.join(HERE, "usb_native.py"))
    print("\n$", " ".join(cmd), "\n")
    subprocess.check_call(cmd, cwd=HERE)
    check_bundle(nuitka_contents(report), "Nuitka")
    if a.mode == "standalone":
        dist = os.path.join(out, "usb_native.dist")
        cfg = os.path.join(dist, "launcher.json")
        if os.path.isdir(dist) and not os.path.exists(cfg):
            with open(cfg, "w", encoding="utf-8") as f:  # the folder holds program files: scan the drive above it
                f.write('{\n  "scan": [".."]\n}\n')
        return dist
    return out


def build_pyinstaller(a, extra, ico, stage):
    out = os.path.abspath(a.out)
    work = os.path.join(out, "build")
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--name", a.name,
           "--distpath", out, "--workpath", work, "--specpath", work, "--paths", HERE,
           "--onefile" if a.mode == "onefile" else "--onedir",
           "--hidden-import", "tkinter", "--hidden-import", "_tkinter"]
    for m in EXCLUDE:
        cmd += ["--exclude-module", m]
    if not a.console:
        cmd.append("--noconsole")
    for m in [x for x in AUDIO + PIL_TK if have(x)] + MODULES:
        cmd += ["--hidden-import", m]
    if a.ffmpeg:
        cmd += ["--add-binary", f"{a.ffmpeg}{os.pathsep}ffmpeg"]
    for k in OFF:   # keep switched-off packages out even if PyInstaller's analysis would find them
        for m in OPTIONAL[k][0]:
            cmd += ["--exclude-module", m]
    for m in optional_pkgs():
        cmd += ["--collect-all", m]
    for f in LEGAL_FILES:
        cmd += ["--add-data", f"{os.path.join(stage, f)}{os.pathsep}."]
    if IS_WIN:
        cmd += ["--icon", ico]
    cmd += extra
    cmd.append(os.path.join(HERE, "usb_native.py"))
    print("\n$", " ".join(cmd), "\n")
    subprocess.check_call(cmd, cwd=HERE)
    check_bundle(pyinstaller_contents(work, a.name), "PyInstaller")
    if a.mode == "onedir":
        d = os.path.join(out, a.name)
        cfg = os.path.join(d, "launcher.json")
        if os.path.isdir(d) and not os.path.exists(cfg):
            with open(cfg, "w", encoding="utf-8") as f:
                f.write('{\n  "scan": [".."]\n}\n')
        return d
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tool", choices=["nuitka", "pyinstaller"], default="nuitka")
    ap.add_argument("--mode", choices=["onefile", "standalone", "onedir"], default="onefile",
                    help="onefile = single exe; standalone/onedir = a folder (faster start, nothing unpacked)")
    ap.add_argument("--name", default="USBLauncher")
    ap.add_argument("--out", default="dist")
    ap.add_argument("--console", action="store_true", help="keep a console window")
    ap.add_argument("--ffmpeg", metavar="EXE", help="bundle this ffmpeg program inside the exe (video and M4A/AAC/WMA/Opus). Not needed if you "
                    "put ffmpeg.exe next to the launcher instead. You are then redistributing ffmpeg: ship its licence text and source offer.")
    ap.add_argument("--without", default="", metavar="LIST",
                    help="leave optional parts out to shrink the exe: " + ", ".join(f"{k} ({v[2]})" for k, v in OPTIONAL.items())
                    + ". Comma separated, e.g. --without pdf")
    a, extra = ap.parse_known_args()
    extra = [x for x in extra if x != "--"]
    OFF.update(x.strip() for x in a.without.split(",") if x.strip())
    bad = OFF - set(OPTIONAL)
    if bad:
        print("--without: unknown", ", ".join(sorted(bad)), "(choose from " + ", ".join(OPTIONAL) + ")")
        return 1
    if a.tool == "pyinstaller" and a.mode == "standalone":
        a.mode = "onedir"
    if a.tool == "nuitka" and a.mode == "onedir":
        a.mode = "standalone"

    missing = [m for m in ("PIL", "tkinter", "miniaudio") if not have(m)]
    if missing:
        pip = {"PIL": "pillow", "tkinter": "(reinstall Python with tcl/tk)"}
        print("Missing build dependencies:", ", ".join(missing),
              "\n  pip install " + " ".join(pip.get(m, m) for m in missing),
              "\n  (or everything at once: pip install -r requirements-build.txt)")
        return 1
    tool_mod = "nuitka" if a.tool == "nuitka" else "PyInstaller"
    if not have(tool_mod):
        print(f"{a.tool} is not installed:  pip install {a.tool}")
        return 1
    if a.tool == "nuitka":
        try:
            from importlib.metadata import version
            v = tuple(int(x) for x in version("nuitka").split(".")[:2])
            if v < (4, 3):
                print(f"Nuitka {version('nuitka')} is old and crashes on newer Pythons (AssertionError in the optimizer).\n"
                      "  Upgrade:  python -m pip install --upgrade nuitka\n"
                      "  If it still crashes, build with Python 3.13, or use:  python build_exe.py --tool pyinstaller")
                return 1
        except Exception:
            pass
    if a.tool == "nuitka" and IS_WIN and "WindowsApps" in sys.executable:
        print("This is the Microsoft Store Python, which Nuitka does not support.\n"
              "Install Python from python.org instead (and tick 'Add python.exe to PATH').")
        return 1
    for k, (mods, _d, lose) in OPTIONAL.items():
        if k in OFF:
            print(f"leaving out {k}: {lose}")
        elif not have(mods[0]):
            print(f"note: {mods[0]} not installed - {lose}")

    ico = make_icon(os.path.join(os.path.abspath(a.out), "assets", "launcher.ico"))
    out = os.path.abspath(a.out)
    stage = os.path.join(out, "legal-stage")
    make_notices(stage, a.ffmpeg)
    if a.ffmpeg:
        print("\nNOTE: you are redistributing ffmpeg. Its licence text is in THIRD_PARTY_NOTICES.txt, but you must ALSO\n"
              "      give the recipient its source if it is an LGPL/GPL build: put the exact source archive of this build next to the release, or add a written offer.\n")
    result = (build_nuitka if a.tool == "nuitka" else build_pyinstaller)(a, extra, ico, stage)
    rel = make_release(out, result, stage, a.name)
    print(f"\nDone. Program: {result}\nRelease folder (exe + LICENSE + notices + README; the exe alone is enough to hand out): {rel}"
          "\nNext: run the exe with --selftest to confirm everything was packaged.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
