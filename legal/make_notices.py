#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""Generate THIRD_PARTY_NOTICES.txt for the USB Launcher build.

Stdlib only.  Usage:
    python make_notices.py OUT.txt SITE_DIR [SITE_DIR ...]
SITE_DIR is a site-packages style folder (it contains *.dist-info and *.libs folders).
The generator FAILS (exit 1) if a bundled native library has no entry in NATIVE below,
so a new dependency can never slip into a release without a licence statement.
"""
import hashlib
import os
import re
import sys
from email.parser import Parser

HERE = os.path.dirname(os.path.abspath(__file__))
TEXTS = os.path.join(HERE, "texts")

# native library file-name prefix -> (component, licence, upstream, text file in texts/ or None)
NATIVE = [
    (("avcodec", "avdevice", "avfilter", "avformat", "avutil", "swresample", "swscale"),
     ("FFmpeg libraries", "GPL-3.0-or-later as built (LGPL-3.0-or-later core + GPL-2.0-or-later libx264/libx265)",
      "https://ffmpeg.org/ , build recipe https://github.com/PyAV-Org/pyav-ffmpeg", "copyright-ffmpeg.txt")),
    (("libx264",), ("x264", "GPL-2.0-or-later", "https://www.videolan.org/developers/x264.html", "copyright-x264.txt")),
    (("libx265",), ("x265", "GPL-2.0-or-later", "https://www.x265.org/", "copyright-x265.txt")),
    (("libdav1d",), ("dav1d", "BSD-2-Clause", "https://code.videolan.org/videolan/dav1d", "copyright-dav1d.txt")),
    (("libSvtAv1Enc",), ("SVT-AV1", "BSD-3-Clause-Clear + AOM patent licence", "https://gitlab.com/AOMediaCodec/SVT-AV1", "copyright-svt-av1.txt")),
    (("libopus",), ("Opus", "BSD-3-Clause", "https://opus-codec.org/", "copyright-opus.txt")),
    (("libvpx",), ("libvpx", "BSD-3-Clause + WebM patent grant", "https://www.webmproject.org/", "copyright-libvpx.txt")),
    (("libwebp", "libwebpmux", "libsharpyuv"), ("libwebp / libsharpyuv", "BSD-3-Clause", "https://chromium.googlesource.com/webm/libwebp", "copyright-libwebp.txt")),
    (("libvpl",), ("oneVPL dispatcher (libvpl)", "MIT", "https://github.com/intel/libvpl", "copyright-libvpl.txt")),
    (("libvmaf",), ("libvmaf", "BSD-2-Clause-Patent", "https://github.com/Netflix/vmaf", "copyright-libvmaf.txt")),
    (("zlib1", "libz"), ("zlib", "Zlib", "https://zlib.net/", "copyright-zlib.txt")),
    (("libiconv",), ("GNU libiconv", "LGPL-2.1-or-later", "https://www.gnu.org/software/libiconv/", "LGPL-2.1")),
    (("libgcc_s", "libstdc++"), ("GCC runtime libraries (libgcc, libstdc++)", "GPL-3.0-or-later WITH GCC-exception-3.1", "https://gcc.gnu.org/", "gcc-runtime-exception.txt")),
    (("libwinpthread",), ("mingw-w64 winpthreads", "MIT / ZPL-2.1 (mingw-w64 runtime)", "https://www.mingw-w64.org/", "copyright-winpthreads.txt")),
    # Linux wheels (auditwheel-repaired) -- listed so a Linux build also passes the check
    (("libgnutls", "libnettle", "libhogweed", "libgmp", "libunistring", "libidn2", "libtasn1", "libp11-kit", "libffi"),
     ("GnuTLS & dependencies", "LGPL-2.1-or-later / LGPL-3.0-or-later (GMP, nettle dual)", "https://www.gnu.org/software/gnutls/", "LGPL-2.1")),
    (("libasound",), ("ALSA library", "LGPL-2.1-or-later", "https://www.alsa-project.org/", "LGPL-2.1")),
    (("libdrm", "libxcb", "libXau", "libXdmcp", "libX11", "libXext", "libXv"), ("X.Org / libdrm libraries", "MIT", "https://www.x.org/", None)),
    # libraries that Linux wheels (Pillow, PyAV) carry; Pillow's own LICENSE file, reproduced above, covers its bundled ones
    (("libavcodec", "libavdevice", "libavfilter", "libavformat", "libavutil", "libswresample", "libswscale"),
     ("FFmpeg libraries (Linux wheel)", "GPL-3.0-or-later as built (see the Windows entry)", "https://ffmpeg.org/", "copyright-ffmpeg.txt")),
    (("libx264-", "libx265-", "libdav1d-", "libvpx-", "libopus-", "libvmaf-", "libvpl-", "libwebpdemux-", "libwebp-", "libwebpmux-", "libsharpyuv-", "libSvtAv1Enc-"),
     ("Codec libraries (Linux wheel): x264/x265 (GPL-2.0-or-later), dav1d, libvpx, Opus, libvmaf, libvpl, libwebp, SVT-AV1", "see the individual entries for the Windows build", "see above", "copyright-x264.txt")),
    (("libavif",), ("libavif", "BSD-2-Clause", "https://github.com/AOMediaCodec/libavif", None)),
    (("libbrotlicommon", "libbrotlidec"), ("Brotli", "MIT", "https://github.com/google/brotli", None)),
    (("libfreetype",), ("FreeType", "FTL or GPL-2.0-only", "https://freetype.org/", None)),
    (("libharfbuzz",), ("HarfBuzz", "MIT (Old MIT)", "https://harfbuzz.github.io/", None)),
    (("libjpeg",), ("libjpeg-turbo", "BSD-3-Clause / IJG / Zlib", "https://libjpeg-turbo.org/", None)),
    (("liblcms2",), ("Little CMS 2", "MIT", "https://www.littlecms.com/", None)),
    (("liblzma",), ("XZ Utils liblzma", "0BSD / public domain", "https://tukaani.org/xz/", None)),
    (("libopenjp2",), ("OpenJPEG", "BSD-2-Clause", "https://www.openjpeg.org/", None)),
    (("libpng16",), ("libpng", "libpng-2.0", "http://www.libpng.org/", None)),
    (("libtiff",), ("LibTIFF", "libtiff (BSD-style)", "https://libtiff.gitlab.io/libtiff/", None)),
    (("libzstd",), ("Zstandard", "BSD-3-Clause or GPL-2.0-only", "https://facebook.github.io/zstd/", None)),
    (("libvpx", "libmp3lame"), ("LAME / libvpx", "LGPL-2.0-or-later / BSD-3-Clause", "https://lame.sourceforge.io/", "copyright-lame.txt")),
]
# statically linked into the FFmpeg DLL (no file of their own)
STATIC = [("LAME MP3 encoder (statically linked into FFmpeg)", "LGPL-2.0-or-later", "https://lame.sourceforge.io/", "copyright-lame.txt")]

LIB_EXT = (".dll", ".so", ".dylib", ".pyd")


def read(path):
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        return fh.read().replace("\r\n", "\n").strip("\n")


def lookup(fname):
    base = os.path.basename(fname)
    for prefixes, info in NATIVE:
        if any(base.startswith(p) for p in prefixes):
            return info
    return None


# what the program itself imports; the notices cover these and whatever they depend on at run time
ROOTS = ["pillow", "miniaudio", "pypdfium2"]


def norm(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def all_dists(site_dirs):
    out = {}
    for sd in site_dirs:
        for root, dirs, _f in os.walk(sd):
            for d in list(dirs):
                if d.endswith(".dist-info"):
                    md = Parser().parsestr(read(os.path.join(root, d, "METADATA")))
                    out[norm(md.get("Name", d))] = os.path.join(root, d)
                    dirs.remove(d)
    return out


def dists(site_dirs, roots=None):
    """dist-info folders of the packages in `roots` and everything they require (extras excluded)."""
    avail = all_dists(site_dirs)
    todo, seen = [norm(r) for r in (roots or ROOTS)], {}
    while todo:
        n = todo.pop()
        if n in seen or n not in avail:
            continue
        seen[n] = avail[n]
        md = Parser().parsestr(read(os.path.join(avail[n], "METADATA")))
        for req in md.get_all("Requires-Dist") or []:
            if "extra ==" in req:
                continue
            todo.append(norm(re.split(r"[ ;<>=!~\[(]", req.strip(), 1)[0]))
    return sorted(seen.values(), key=lambda p: os.path.basename(p).lower())


def native_libs(site_dirs, names):
    """Bundled shared libraries: the <package>.libs folders that wheels repaired with auditwheel/delvewheel add."""
    libs = []
    wanted = {n.replace("-", "_") + ".libs" for n in names} | {n + ".libs" for n in names}
    for sd in site_dirs:
        for root, _d, files in os.walk(sd):
            if os.path.basename(root) in wanted:
                libs += [os.path.join(root, f) for f in files
                         if any(f.endswith(e) or (e == ".so" and ".so." in f) for e in LIB_EXT)]
    return sorted(libs)


def md_name(dist_info):
    return Parser().parsestr(read(os.path.join(dist_info, "METADATA"))).get("Name", "")


def licence_files(dist):
    found = []
    for root, _d, files in os.walk(dist):
        for f in files:
            if f == "METADATA" or f == "RECORD" or f == "WHEEL" or f.endswith((".json",)):
                continue
            if re.search(r"licen[cs]e|copying|notice|authors", f, re.I) or "LICENSES" in root or "licenses" in root:
                found.append(os.path.join(root, f))
    return sorted(found)


def generate(site_dirs, out_path, app_name="USB Launcher", roots=None, extras=None):
    """extras: components that are bundled but are not Python packages, e.g. a separately supplied library: [(name, licence, source, note)]."""
    problems = []
    parts = []
    for d in dists(site_dirs, roots):
        m = Parser().parsestr(read(os.path.join(d, "METADATA")))
        blob = " ".join([m.get("License-Expression") or "", m.get("License") or ""] + (m.get_all("Classifier") or [])).upper()
        if "GPL-2.0-ONLY" in blob and "LGPL" not in blob:
            sys.stderr.write(f"NOTICES WARNING: {m.get('Name', '?')} is GPL-2.0-only, which cannot be combined with GPL-3.0-or-later code.\n")
    hdr = f"""THIRD-PARTY NOTICES for {app_name}
{'=' * 72}
{app_name} is free software, licensed under the GNU General Public License, version 3 or (at your
option) any later version.  Its own licence is in LICENSE.

The executable bundles the components below.  Each keeps its own licence, and those
licences (not LICENSE) govern those components.  The licence texts that apply to them
are reproduced further down in this file.  This list was generated from the package
metadata of the build.

The third-party binaries come from public wheels and installers; their upstream source
locations are given below.
"""
    names = {norm(md_name(d)) for d in dists(site_dirs, roots)}
    parts.append(hdr)

    # -- Python packages
    parts.append("\nPYTHON PACKAGES\n" + "-" * 72)
    seen_text = {}
    texts_out = []
    for d in dists(site_dirs, roots):
        md = Parser().parsestr(read(os.path.join(d, "METADATA")))
        name, ver = md.get("Name", "?"), md.get("Version", "?")
        lic = md.get("License-Expression") or md.get("License") or "(see licence files)"
        urls = {u.split(",", 1)[0].strip().lower(): u.split(",", 1)[-1].strip() for u in md.get_all("Project-URL") or []}
        home = (md.get("Home-page") or next((urls[k] for k in ("source", "source code", "repository", "homepage", "home")
                                              if k in urls), "") or next(iter(urls.values()), ""))
        parts.append(f"\n* {name} {ver}\n    licence: {lic.splitlines()[0][:150]}\n    source:  {home}")
        files = licence_files(d)
        if not files:
            problems.append(f"{name}: no licence file in dist-info")
        for lf in files:
            txt = read(lf)
            h = hashlib.sha256(txt.encode()).hexdigest()
            rel = f"{name} {ver}: {os.path.relpath(lf, d)}"
            if h in seen_text:
                texts_out.append((rel, f"(identical to: {seen_text[h]})"))
            else:
                seen_text[h] = rel
                texts_out.append((rel, txt))

    # -- native libraries
    parts.append("\n\nNATIVE LIBRARIES (found in the bundled *.libs folders)\n" + "-" * 72)
    native_seen = {}
    lib_texts = set()
    for lib in native_libs(site_dirs, [norm(md_name(d)) for d in dists(site_dirs, roots)]):
        info = lookup(lib)
        if not info:
            problems.append(f"native library without a licence entry: {os.path.basename(lib)}")
            continue
        native_seen.setdefault(info[0], (info, []))[1].append(os.path.basename(lib).split("-")[0])
    for name, (info, files) in sorted(native_seen.items()):
        parts.append(f"\n* {info[0]}\n    files:   {', '.join(sorted(set(files)))}\n    licence: {info[1]}\n    source:  {info[2]}")
        if info[3]:
            lib_texts.add(info[3])
    for info in (STATIC if "av" in names else []):
        parts.append(f"\n* {info[0]}\n    licence: {info[1]}\n    source:  {info[2]}")
        lib_texts.add(info[3])
    for ex in extras or []:
        name, lic, src, note = ex[:4]
        parts.append(f"\n* {name}\n    licence: {lic}\n    source:  {src}" + (f"\n    note:    {note}" if note else ""))
        if len(ex) > 4 and ex[4]:
            lib_texts.add(ex[4])

    # -- interpreter
    parts.append("\n\nINTERPRETER AND TOOLKIT\n" + "-" * 72)
    parts.append("\n* Python (CPython 3.x), PSF-2.0, https://www.python.org/  -- text below")
    parts.append("* Tcl/Tk 8.6 (draws the window; ships inside Python's tkinter), Tcl/Tk licence (BSD-style), https://www.tcl.tk/  -- text below")
    parts.append("* Components that ship inside the Python runtime for Windows: OpenSSL 3 (Apache-2.0, text below), "
                 "SQLite (public domain), libffi (MIT), expat (MIT), zlib, bzip2, liblzma/xz (public domain / 0BSD-style). "
                 "See the 'Licenses and Acknowledgements for Incorporated Software' page of the Python documentation.")
    parts.append("\nThe program's own icons were drawn for it (tools/make_icons.py) and are part of the program, under its licence.")
    parts.append("\nBuild tools (NOT part of the distributed program): Nuitka (AGPL-3.0 with the Nuitka Runtime Library Exception 1.0, "
                 "which allows the programs it compiles to be distributed under other licences) or PyInstaller (GPL-2.0-or-later "
                 "with an exception that allows the program it builds to be distributed under other licences).")

    parts.append("\n\n" + "=" * 72 + "\nLICENCE AND COPYRIGHT TEXTS\n" + "=" * 72)
    for rel, txt in texts_out:
        parts.append(f"\n\n----- {rel} -----\n{txt}")
    wanted = sorted(lib_texts) + ["Python-PSF-2.0.txt", "Tcl-Tk.txt", "Apache-2.0"]
    if extras:                                  # a bundled ffmpeg (or similar): its GPL/LGPL texts go with it
        wanted += ["GPL-3", "GPL-2", "LGPL-3", "LGPL-2.1"]
    done = set()
    for t in wanted:
        if t in done:
            continue
        done.add(t)
        p = os.path.join(TEXTS, t)
        if not os.path.exists(p):
            problems.append(f"missing text file {t}")
            continue
        parts.append(f"\n\n----- {t} -----\n{read(p)}")
    out = "\n".join(parts) + "\n"
    if problems:
        sys.stderr.write("NOTICES PROBLEMS:\n  " + "\n  ".join(problems) + "\n")
        return 1, out
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(out)
    return 0, out


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    rc, _ = generate(sys.argv[2:], sys.argv[1])
    sys.exit(rc)
