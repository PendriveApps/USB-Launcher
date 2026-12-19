# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""
usb_docs.py - file readers behind the built-in document viewers (no Tk in here, so it is easy to test).

* kind_of()       which viewer a file gets (or None: hand it to the default app)
* read_text()     text with encoding detection and a size cap
* read_table()    CSV / TSV rows
* read_docx / XlsxBook / read_pptx   read-only Office previews using only the standard library
* open_archive()  zip / tar / 7z (usb_7z.py, our own reader) / ISO9660 listings and single-file extraction
* PDFs are drawn page by page by the window itself (pypdfium2), so nothing here reads them

Everything reads files into memory and closes them straight away, so the USB drive can still be ejected.
Nothing here ever writes to the drive. Extraction only writes into a folder the user picks.
"""
from __future__ import annotations

import codecs
import csv
import datetime as dt
import io
import os
import re
import struct
import tarfile
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass

import usb_7z

HAVE_PDF = True       # PDFs are drawn by the window (pypdfium2), not read here

TEXT_LIMIT = 2 * 1024 * 1024        # bytes of a text file shown
TABLE_ROWS, TABLE_COLS = 5000, 200
MAX_XML = 200 * 1024 * 1024         # refuse to inflate more than this from one Office part (zip bombs)

# --------------------------------------------------------------------------- #
# what opens how
# --------------------------------------------------------------------------- #
CODE_EXT = {".js", ".mjs", ".ts", ".tsx", ".jsx", ".py", ".pyw", ".c", ".h", ".cpp", ".hpp", ".cc", ".cs",
            ".java", ".kt", ".go", ".rs", ".rb", ".php", ".pl", ".lua", ".r", ".swift", ".sh", ".bash", ".ps1",
            ".vbs", ".sql", ".css", ".html", ".htm", ".xml", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf",
            ".reg", ".inf", ".bat", ".cmd", ".properties", ".json5"}
TEXT_EXT = CODE_EXT | {".txt", ".log", ".nfo", ".diz", ".srt", ".vtt", ".ass", ".env", ".gitignore", ".tex"}
MD_EXT = {".md", ".markdown"}
JSON_EXT = {".json", ".jsonl", ".geojson"}
TABLE_EXT = {".csv", ".tsv"}
OFFICE_EXT = {".docx": "docx", ".xlsx": "xlsx", ".pptx": "pptx"}
ARCHIVE_EXT = {".zip", ".jar", ".apk", ".tar", ".tgz", ".tbz2", ".txz", ".7z", ".iso"}
ARCHIVE_SUFFIX = (".tar.gz", ".tar.bz2", ".tar.xz")
# never shown as text and never sniffed: programs, media (handled elsewhere) and opaque binaries
NO_VIEW_EXT = {".exe", ".dll", ".sys", ".msi", ".com", ".lnk", ".scr", ".drv", ".ocx", ".bin", ".dat", ".db",
               ".sqlite", ".img", ".vhd", ".vhdx", ".wim", ".rar", ".gz", ".bz2", ".xz", ".doc", ".xls", ".ppt",
               ".odt", ".ods", ".odp", ".hex", ".iso9660",
               ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tif", ".tiff", ".heic", ".svg",
               ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".m4v", ".mpg", ".mpeg", ".flv",
               ".mp3", ".flac", ".wav", ".ogg", ".m4a", ".aac", ".wma", ".opus"}
# running these is what people expect from Enter in the Files tab; "View as text" in the menu still works
RUN_EXT = {".exe", ".bat", ".cmd", ".com", ".lnk", ".sh", ".appimage", ".run", ".ps1", ".vbs", ".msi"}


def sniff_text(path: str) -> bool:
    """True if the start of the file looks like text (used for files with no recognised extension)."""
    try:
        if os.path.getsize(path) > 50 * 1024 * 1024:
            return False
        with open(path, "rb") as f:
            b = f.read(4096)
    except OSError:
        return False
    if not b or b.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE, codecs.BOM_UTF8)):
        return True
    if b"\0" in b:
        return False
    bad = sum(1 for c in b if c < 9 or (13 < c < 32 and c != 27))
    return bad / len(b) < 0.02


def kind_of(name: str, path: str | None = None, force_text: bool = False) -> str | None:
    """'text' | 'markdown' | 'json' | 'table' | 'pdf' | 'docx' | 'xlsx' | 'pptx' | 'archive' | None."""
    n = name.lower()
    if n.endswith(ARCHIVE_SUFFIX):
        return "archive"
    ext = os.path.splitext(n)[1] or (n if n.startswith(".") else "")
    if force_text:
        return "text" if (path is None or sniff_text(path)) else None
    if ext in RUN_EXT or (ext in NO_VIEW_EXT):
        return None
    if ext in MD_EXT:
        return "markdown"
    if ext in JSON_EXT:
        return "json"
    if ext in TABLE_EXT:
        return "table"
    if ext == ".pdf":
        return "pdf" if HAVE_PDF else None
    if ext in OFFICE_EXT:
        return OFFICE_EXT[ext]
    if ext in ARCHIVE_EXT:
        return "archive"
    if ext in TEXT_EXT:
        return "text"
    if path and sniff_text(path):      # README, LICENSE, Makefile, .something-unknown ...
        return "text"
    return None


# --------------------------------------------------------------------------- #
# text / tables
# --------------------------------------------------------------------------- #
def decode_bytes(raw: bytes, truncated: bool = False) -> tuple[str, str]:
    if raw.startswith(codecs.BOM_UTF8):
        return raw[3:].decode("utf-8", "replace"), "UTF-8 (BOM)"
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return raw.decode("utf-16", "replace"), "UTF-16"
    try:
        return raw.decode("utf-8"), "UTF-8"
    except UnicodeDecodeError as e:
        if truncated and e.start >= len(raw) - 4:   # the cap cut a multi-byte character in half
            return raw[:e.start].decode("utf-8"), "UTF-8"
    return raw.decode("cp1252", "replace"), "Windows-1252"


def read_text(path: str, limit: int = TEXT_LIMIT) -> tuple[str, str, bool, int]:
    """(text, encoding, truncated, file size). Line endings are normalised to \\n."""
    with open(path, "rb") as f:
        raw = f.read(limit + 1)
    size = os.path.getsize(path)
    trunc = len(raw) > limit
    text, enc = decode_bytes(raw[:limit], trunc)
    return text.replace("\r\n", "\n").replace("\r", "\n"), enc, trunc, size


def read_table(path: str, ext: str) -> tuple[list[list[str]], bool, str]:
    """(rows, truncated, delimiter name). The first row is returned like any other (the viewer decides)."""
    text, _, trunc, _ = read_text(path, 16 * 1024 * 1024)
    sample = text[:16384]
    if ext == ".tsv":
        delim = "\t"
    else:
        try:
            delim = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
        except csv.Error:
            delim = ","
    csv.field_size_limit(1 << 24)
    rows, cut = [], False
    for row in csv.reader(io.StringIO(text), delimiter=delim):
        rows.append(row[:TABLE_COLS])
        if len(rows) > TABLE_ROWS:
            cut = True
            rows.pop()
            break
    return rows, (cut or trunc), {",": "comma", ";": "semicolon", "\t": "tab", "|": "pipe"}.get(delim, delim)


# --------------------------------------------------------------------------- #
# Office (zip + xml, standard library only)
# --------------------------------------------------------------------------- #
def _zip_xml(z: zipfile.ZipFile, name: str):
    info = z.getinfo(name)
    if info.file_size > MAX_XML:
        raise ValueError(f"{name} is too large to preview")
    return ET.fromstring(z.read(name))


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _on(el, tag) -> bool:
    e = el.find(W + tag) if el is not None else None
    return e is not None and e.get(W + "val", "true").lower() not in ("0", "false", "off", "none")


def read_docx(path: str) -> list[tuple]:
    """Blocks: ('p', style, [(text, bold, italic)...], list_level|None) and ('table', [[cell, ...], ...])."""
    with zipfile.ZipFile(path) as z:
        root = _zip_xml(z, "word/document.xml")
    body = root.find(W + "body")
    blocks: list[tuple] = []

    def para(p):
        ppr = p.find(W + "pPr")
        style = ""
        if ppr is not None and ppr.find(W + "pStyle") is not None:
            style = ppr.find(W + "pStyle").get(W + "val", "")
        lvl = None
        num = ppr.find(W + "numPr") if ppr is not None else None
        if num is not None:
            il = num.find(W + "ilvl")
            lvl = int(il.get(W + "val", "0")) if il is not None else 0
        spans, seen_img = [], False
        for r in p.iter(W + "r"):
            rpr = r.find(W + "rPr")
            b, i = _on(rpr, "b"), _on(rpr, "i")
            buf = []
            for ch in r:
                t = _local(ch.tag)
                if t == "t":
                    buf.append(ch.text or "")
                elif t == "tab":
                    buf.append("\t")
                elif t in ("br", "cr"):
                    buf.append("\n")
                elif t in ("drawing", "pict") and not seen_img:
                    buf.append("[image]")
                    seen_img = True
            if buf:
                spans.append(("".join(buf), b, i))
        return ("p", style, spans, lvl)

    def walk(parent):
        for ch in parent:
            t = _local(ch.tag)
            if t == "p":
                blocks.append(para(ch))
            elif t == "tbl":
                rows = []
                for tr in ch.findall(W + "tr"):
                    cells = []
                    for tc in tr.findall(W + "tc"):
                        cells.append(" ".join("".join(s[0] for s in para(p)[2]) for p in tc.iter(W + "p")).strip())
                    rows.append(cells)
                blocks.append(("table", rows))
            elif t == "sdt":
                c = ch.find(W + "sdtContent")
                if c is not None:
                    walk(c)
    if body is not None:
        walk(body)
    return blocks


S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_BUILTIN_DATE = set(range(14, 23)) | set(range(27, 37)) | set(range(45, 48)) | set(range(50, 59))


def _col_index(ref: str) -> int:
    n = 0
    for ch in ref:
        if ch.isalpha():
            n = n * 26 + ord(ch.upper()) - 64
        else:
            break
    return n - 1


def _fmt_num(s: str) -> str:
    try:
        f = float(s)
    except ValueError:
        return s
    return str(int(f)) if f.is_integer() and abs(f) < 1e15 else f"{f:.10g}"


class XlsxBook:
    """Lazy xlsx reader: sheet names up front, rows of one sheet on demand."""

    def __init__(self, path: str):
        self.path = path
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            wb = _zip_xml(z, "xl/workbook.xml")
            rels = {}
            if "xl/_rels/workbook.xml.rels" in names:
                for r in _zip_xml(z, "xl/_rels/workbook.xml.rels"):
                    rels[r.get("Id")] = r.get("Target")
            self.sheets: list[tuple[str, str]] = []
            sh = wb.find(S + "sheets")
            for i, s in enumerate(list(sh) if sh is not None else []):
                rid = s.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
                tgt = rels.get(rid, f"worksheets/sheet{i + 1}.xml")
                tgt = tgt.lstrip("/") if tgt.startswith("/") else "xl/" + tgt
                self.sheets.append((s.get("name", f"Sheet{i + 1}"), tgt))
            self.shared: list[str] = []
            if "xl/sharedStrings.xml" in names:
                for si in _zip_xml(z, "xl/sharedStrings.xml"):
                    parts = []
                    for ch in si:
                        if _local(ch.tag) == "t":
                            parts.append(ch.text or "")
                        elif _local(ch.tag) == "r":
                            parts += [t.text or "" for t in ch if _local(t.tag) == "t"]
                    self.shared.append("".join(parts))
            self.date_styles: set[int] = set()
            if "xl/styles.xml" in names:
                st = _zip_xml(z, "xl/styles.xml")
                custom = {}
                nf = st.find(S + "numFmts")
                for f in (list(nf) if nf is not None else []):
                    code = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", f.get("formatCode", ""))
                    if re.search(r"[ymdhs]", code, re.I):
                        custom[int(f.get("numFmtId", "-1"))] = True
                xfs = st.find(S + "cellXfs")
                for i, xf in enumerate(list(xfs) if xfs is not None else []):
                    fid = int(xf.get("numFmtId", "0"))
                    if fid in _BUILTIN_DATE or fid in custom:
                        self.date_styles.add(i)

    def _date(self, s: str) -> str:
        try:
            f = float(s)
            d = dt.datetime(1899, 12, 30) + dt.timedelta(days=f)
            return d.strftime("%Y-%m-%d") if f.is_integer() else d.strftime("%Y-%m-%d %H:%M")
        except Exception:
            return s

    def rows(self, index: int) -> tuple[list[list[str]], bool]:
        name, target = self.sheets[index]
        out: list[list[str]] = []
        cut = False
        with zipfile.ZipFile(self.path) as z:
            if z.getinfo(target).file_size > MAX_XML:
                raise ValueError("sheet too large to preview")
            data = z.read(target)
        for _, el in ET.iterparse(io.BytesIO(data), events=("end",)):
            if el.tag != S + "row":
                continue
            r = int(el.get("r", len(out) + 1)) - 1
            while len(out) < r:
                out.append([])
            row: list[str] = []
            for c in el.findall(S + "c"):
                ci = _col_index(c.get("r", ""))
                if ci < 0 or ci >= TABLE_COLS:
                    continue
                t, v = c.get("t", "n"), c.find(S + "v")
                if t == "s" and v is not None and v.text and v.text.isdigit() and int(v.text) < len(self.shared):
                    val = self.shared[int(v.text)]
                elif t == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter(S + "t"))
                elif t == "b":
                    val = "TRUE" if (v is not None and v.text == "1") else "FALSE"
                elif v is None or v.text is None:
                    val = ""
                elif t in ("str", "e"):
                    val = v.text
                elif int(c.get("s", "0") or 0) in self.date_styles:
                    val = self._date(v.text)
                else:
                    val = _fmt_num(v.text)
                while len(row) < ci:
                    row.append("")
                row.append(val)
            out.append(row)
            el.clear()
            if len(out) >= TABLE_ROWS:
                cut = True
                break
        return out, cut


A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


def read_pptx(path: str) -> list[list[tuple[int, str]]]:
    """One list per slide, in presentation order: [(indent level, text), ...]."""
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        pres = _zip_xml(z, "ppt/presentation.xml")
        rels = {r.get("Id"): r.get("Target") for r in _zip_xml(z, "ppt/_rels/presentation.xml.rels")}
        order = []
        lst = pres.find("{http://schemas.openxmlformats.org/presentationml/2006/main}sldIdLst")
        for s in (list(lst) if lst is not None else []):
            t = rels.get(s.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"))
            if t:
                order.append(t.lstrip("/") if t.startswith("/") else "ppt/" + t)
        if not order:
            order = sorted((n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                           key=lambda n: int(re.findall(r"\d+", n)[-1]))
        slides = []
        for n in order:
            if n not in names:
                continue
            root = _zip_xml(z, n)
            paras = []
            for p in root.iter(A + "p"):
                text = "".join((e.text or "") if _local(e.tag) == "t" else ("\n" if _local(e.tag) == "br" else "")
                               for e in p.iter() if _local(e.tag) in ("t", "br")).strip()
                if text:
                    ppr = p.find(A + "pPr")
                    paras.append((int(ppr.get("lvl", "0")) if ppr is not None else 0, text))
            slides.append(paras)
        return slides


# --------------------------------------------------------------------------- #
# archives
# --------------------------------------------------------------------------- #
@dataclass
class Entry:
    path: str                 # always "/" separated, no leading slash, no trailing slash
    size: int = 0
    mtime: float | None = None
    is_dir: bool = False


class ArchiveError(Exception):
    pass


class NeedPassword(ArchiveError):
    pass


class UnsafePath(ArchiveError):
    pass


def _clean(p: str) -> str:
    return p.replace("\\", "/").strip("/")


def safe_dest(dest: str, rel: str) -> str:
    """dest/rel, refusing '..' and absolute tricks (zip-slip), and replacing characters Windows forbids."""
    parts = [x for x in _clean(rel).split("/") if x not in ("", ".")]
    if any(x == ".." for x in parts):
        raise UnsafePath(f"unsafe path in archive: {rel}")
    parts = [re.sub(r'[<>:"|?*\x00-\x1f]', "_", x) for x in parts]
    out = os.path.abspath(os.path.join(dest, *parts))
    root = os.path.abspath(dest)
    if os.path.commonpath([root, out]) != root:
        raise UnsafePath(f"unsafe path in archive: {rel}")
    return out


def expand_selection(entries: list[Entry], selected: list[str] | None) -> list[Entry]:
    """Files covered by the selection (a folder selects everything under it). None = everything."""
    files = [e for e in entries if not e.is_dir]
    if selected is None:
        return files
    sel = {_clean(s) for s in selected}
    return [e for e in files if e.path in sel or any(e.path.startswith(s + "/") for s in sel)]


def _copy(src, dst_path: str, progress=None, cancelled=None):
    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    with open(dst_path, "wb") as out:
        while True:
            chunk = src.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
            if progress:
                progress(len(chunk))
            if cancelled and cancelled():
                raise ArchiveError("cancelled")


class ArchiveReader:
    label = ""

    def __init__(self, path: str):
        self.path = path
        self.entries: list[Entry] = []
        self.note = ""
        self.skipped = 0          # entries refused by safe_dest() during the last extract

    def extract(self, selected, dest, progress=None, cancelled=None, password=None) -> int:
        raise NotImplementedError


class ZipReader(ArchiveReader):
    label = "ZIP"

    def __init__(self, path):
        super().__init__(path)
        try:
            with zipfile.ZipFile(path) as z:
                self.encrypted = False
                for i in z.infolist():
                    d = i.is_dir()
                    self.encrypted |= bool(i.flag_bits & 1)
                    try:
                        m = dt.datetime(*i.date_time).timestamp()
                    except Exception:
                        m = None
                    self.entries.append(Entry(_clean(i.filename), i.file_size, m, d))
        except zipfile.BadZipFile as e:
            raise ArchiveError(f"not a valid zip file ({e})")
        if self.encrypted:
            self.note = "password-protected: you will be asked when extracting"

    def extract(self, selected, dest, progress=None, cancelled=None, password=None):
        want = {e.path for e in expand_selection(self.entries, selected)}
        n = 0
        with zipfile.ZipFile(self.path) as z:
            if password:
                z.setpassword(password.encode("utf-8"))
            for i in z.infolist():
                p = _clean(i.filename)
                if i.is_dir() or p not in want:
                    continue
                try:
                    dst = safe_dest(dest, p)
                except UnsafePath:
                    self.skipped += 1
                    continue
                try:
                    with z.open(i) as src:
                        _copy(src, dst, progress, cancelled)
                except RuntimeError as e:
                    if "password" in str(e).lower() or "encrypted" in str(e).lower():
                        raise NeedPassword(str(e))
                    raise
                n += 1
        return n


class TarReader(ArchiveReader):
    label = "TAR"

    def __init__(self, path):
        super().__init__(path)
        try:
            with tarfile.open(path, "r:*") as t:
                for m in t:
                    if m.isdir() or m.isfile():
                        self.entries.append(Entry(_clean(m.name), m.size if m.isfile() else 0, m.mtime, m.isdir()))
                    if len(self.entries) > 300000:
                        self.note = "very large archive: only the first 300,000 entries are listed"
                        break
        except (tarfile.TarError, EOFError, OSError) as e:
            raise ArchiveError(f"could not read archive ({e})")

    def extract(self, selected, dest, progress=None, cancelled=None, password=None):
        want = {e.path for e in expand_selection(self.entries, selected)}
        n = 0
        with tarfile.open(self.path, "r:*") as t:
            for m in t:
                p = _clean(m.name)
                if not m.isfile() or p not in want:
                    continue
                try:
                    dst = safe_dest(dest, p)
                except UnsafePath:
                    self.skipped += 1
                    continue
                src = t.extractfile(m)
                if src is not None:
                    _copy(src, dst, progress, cancelled)
                    n += 1
        return n


class SevenZipReader(ArchiveReader):
    """7-Zip archives, read by usb_7z.py (no third-party code). Encrypted archives are refused; links are never extracted."""
    label = "7-Zip"

    def __init__(self, path):
        super().__init__(path)
        try:
            self._z = usb_7z.SevenZipArchive(path)
        except usb_7z.SevenZipError as e:
            if isinstance(e, usb_7z.PasswordError):
                raise NeedPassword("This 7z archive is password-protected.")
            raise ArchiveError(f"could not read 7z archive ({e})")
        if self._z.encrypted:
            raise NeedPassword("This 7z archive is password-protected.")
        self._of: dict[int, usb_7z.Item] = {}
        for it in self._z.items:
            e = Entry(_clean(it.name), it.size, it.mtime, it.is_dir)
            self.entries.append(e)
            self._of[id(e)] = it

    def extract(self, selected, dest, progress=None, cancelled=None, password=None):
        todo, paths = [], {}
        for e in expand_selection(self.entries, selected):
            it = self._of[id(e)]
            if it.is_symlink:
                self.skipped += 1             # a link could point out of the folder: never created
                continue
            try:
                paths[id(it)] = safe_dest(dest, e.path)
            except UnsafePath:
                self.skipped += 1
                continue
            todo.append(it)
        try:
            return self._z.extract(todo, lambda it: paths.get(id(it)), progress, cancelled)
        except usb_7z.PasswordError:
            raise NeedPassword("This 7z archive is password-protected.")
        except usb_7z.CancelledError:
            raise ArchiveError("cancelled")
        except usb_7z.SevenZipError as e:
            raise ArchiveError(str(e))


class IsoReader(ArchiveReader):
    """Plain ISO9660 (+ Joliet long names). UDF-only discs are not supported."""
    label = "ISO"
    SECTOR = 2048

    def __init__(self, path):
        super().__init__(path)
        self.refs: dict[str, tuple[int, int]] = {}
        try:
            with open(path, "rb") as f:
                self._read(f)
        except OSError as e:
            raise ArchiveError(f"could not read image ({e})")

    def _read(self, f):
        pvd = joliet = None
        for sec in range(16, 40):
            f.seek(sec * self.SECTOR)
            b = f.read(self.SECTOR)
            if len(b) < self.SECTOR or b[1:6] != b"CD001":
                if sec == 16:
                    raise ArchiveError("not an ISO9660 image (UDF-only and other formats are not supported here)")
                break
            if b[0] == 1 and pvd is None:
                pvd = b
            elif b[0] == 2 and b[88:91] in (b"%/@", b"%/C", b"%/E"):
                joliet = b
            elif b[0] == 255:
                break
        vd = joliet or pvd
        if vd is None:
            raise ArchiveError("no volume descriptor found")
        self.volume = vd[40:72].decode("utf-16-be" if joliet else "ascii", "replace").strip()
        self.label = "ISO" + (f"  ·  {self.volume}" if self.volume else "")
        root = vd[156:190]
        seen: set[int] = set()
        self._walk(f, struct.unpack("<I", root[2:6])[0], struct.unpack("<I", root[10:14])[0], "", bool(joliet), seen, 0)

    def _walk(self, f, extent, size, base, joliet, seen, depth):
        if extent in seen or depth > 40 or len(self.entries) > 200000:
            return
        seen.add(extent)
        f.seek(extent * self.SECTOR)
        data = f.read(min(size, 64 * 1024 * 1024))
        pos = 0
        while pos < len(data):
            ln = data[pos]
            if ln == 0:
                pos = (pos // self.SECTOR + 1) * self.SECTOR
                continue
            rec = data[pos:pos + ln]
            pos += ln
            if len(rec) < 34:
                continue
            nlen = rec[32]
            raw = rec[33:33 + nlen]
            if nlen == 1 and raw in (b"\x00", b"\x01"):
                continue
            name = raw.decode("utf-16-be" if joliet else "latin-1", "replace")
            is_dir = bool(rec[25] & 2)
            if not is_dir:
                name = name.split(";")[0]
            name = name.rstrip(".") if not joliet else name
            if not name:
                continue
            ext_loc, sz = struct.unpack("<I", rec[2:6])[0], struct.unpack("<I", rec[10:14])[0]
            try:
                y, mo, d, h, mi, s = rec[18], rec[19], rec[20], rec[21], rec[22], rec[23]
                mt = dt.datetime(1900 + y, mo, d, h, mi, s).timestamp()
            except Exception:
                mt = None
            path = f"{base}/{name}" if base else name
            self.entries.append(Entry(path, 0 if is_dir else sz, mt, is_dir))
            if is_dir:
                self._walk(f, ext_loc, sz, path, joliet, seen, depth + 1)
            else:
                self.refs[path] = (ext_loc, sz)

    def extract(self, selected, dest, progress=None, cancelled=None, password=None):
        n = 0
        with open(self.path, "rb") as f:
            for e in expand_selection(self.entries, selected):
                ext_loc, sz = self.refs[e.path]
                try:
                    out = safe_dest(dest, e.path)
                except UnsafePath:
                    self.skipped += 1
                    continue
                f.seek(ext_loc * self.SECTOR)
                os.makedirs(os.path.dirname(out), exist_ok=True)
                left = sz
                with open(out, "wb") as o:
                    while left > 0:
                        chunk = f.read(min(1 << 20, left))
                        if not chunk:
                            break
                        o.write(chunk)
                        left -= len(chunk)
                        if progress:
                            progress(len(chunk))
                        if cancelled and cancelled():
                            raise ArchiveError("cancelled")
                n += 1
        return n


def open_archive(path: str) -> ArchiveReader:
    n = path.lower()
    if n.endswith(".iso"):
        return IsoReader(path)
    if n.endswith(".7z"):
        return SevenZipReader(path)
    if n.endswith((".zip", ".jar", ".apk")):
        return ZipReader(path)
    return TarReader(path)
