# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""A small read-only 7-Zip archive reader written for this program, using only the Python standard library.

It lists and extracts .7z archives (solid or not, with the usual compressed header), checking the stored checksums.
Written from the public 7z format description (7zFormat.txt in the public-domain LZMA SDK).

Understood:  Copy, LZMA, LZMA2, BZip2, Deflate, and the BCJ (x86, PowerPC, IA-64, ARM, ARM Thumb, SPARC) and Delta filters
             that 7-Zip puts in front of LZMA/LZMA2.
Refused with a clear message:  PPMd, BCJ2, Deflate64, Zstandard and other methods the standard library cannot decode,
             and encrypted archives (the launcher never decrypts anything).

A damaged or hostile file cannot make it read, allocate or write more than its limits: header and entry counts are capped,
the LZMA dictionary is never larger than the data it can hold, output is produced in 1 MB pieces, and every extracted file's
checksum is verified (a bad file is deleted, not left behind).
"""
from __future__ import annotations

import bz2
import lzma
import os
import stat
import struct
import zlib
from dataclasses import dataclass, field

SIGNATURE = b"7z\xbc\xaf\x27\x1c"
START = 32                       # size of the signature header; every offset in the file is counted from its end
MAX_HEADER = 256 << 20           # the most a packed or an unpacked header may be
MAX_ENTRIES = 2_000_000          # most files + folders in one archive
MAX_CODERS = 32
CHUNK = 1 << 20

# property ids (7zFormat.txt)
K_END, K_HEADER, K_ARCHIVE_PROPS, K_ADD_STREAMS, K_MAIN_STREAMS, K_FILES_INFO = 0, 1, 2, 3, 4, 5
K_PACK_INFO, K_UNPACK_INFO, K_SUBSTREAMS, K_SIZE, K_CRC, K_FOLDER, K_CODERS_UNPACK_SIZE, K_NUM_UNPACK_STREAM = 6, 7, 8, 9, 10, 11, 12, 13
K_EMPTY_STREAM, K_EMPTY_FILE, K_ANTI, K_NAMES, K_CTIME, K_ATIME, K_MTIME, K_ATTRIBUTES = 14, 15, 16, 17, 18, 19, 20, 21
K_ENCODED_HEADER = 0x17

# method ids
M_COPY, M_DELTA, M_LZMA, M_LZMA2 = b"\x00", b"\x03", b"\x03\x01\x01", b"\x21"
M_BZIP2, M_DEFLATE, M_AES = b"\x04\x02\x02", b"\x04\x01\x08", b"\x06\xf1\x07\x01"
_BCJ = {  # id (old long form and the short form) -> name of the lzma module's filter
    b"\x03\x03\x01\x03": "FILTER_X86", b"\x04": "FILTER_X86",
    b"\x03\x03\x02\x05": "FILTER_POWERPC", b"\x05": "FILTER_POWERPC",
    b"\x03\x03\x04\x01": "FILTER_IA64", b"\x06": "FILTER_IA64",
    b"\x03\x03\x05\x01": "FILTER_ARM", b"\x07": "FILTER_ARM",
    b"\x03\x03\x07\x01": "FILTER_ARMTHUMB", b"\x08": "FILTER_ARMTHUMB",
    b"\x03\x03\x08\x05": "FILTER_SPARC", b"\x09": "FILTER_SPARC",
}
_UNSUPPORTED = {b"\x03\x04\x01": "PPMd", b"\x03\x03\x01\x1b": "BCJ2", b"\x04\x01\x09": "Deflate64", b"\x0a": "ARM64 filter",
                b"\x0b": "RISC-V filter", b"\x04\xf7\x11\x01": "Zstandard", b"\x04\xf7\x11\x04": "Brotli",
                b"\x04\xf7\x11\x02": "LZ4", b"\x04\xf7\x11\x05": "LZ5", b"\x04\xf7\x11\x06": "Lizard"}


class SevenZipError(Exception):
    pass


class PasswordError(SevenZipError):
    pass


class UnsupportedError(SevenZipError):
    pass


class CancelledError(SevenZipError):
    pass


@dataclass
class Item:
    name: str
    size: int = 0
    mtime: float | None = None
    is_dir: bool = False
    is_symlink: bool = False
    crc: int | None = None
    folder: int = -1             # which compressed block holds the data (-1: an empty file or a folder)


# --------------------------------------------------------------------------- #
#  reading the header
# --------------------------------------------------------------------------- #
class _Buf:
    def __init__(self, data: bytes):
        self.d, self.i = bytes(data), 0

    def left(self) -> int:
        return len(self.d) - self.i

    def byte(self) -> int:
        if self.i >= len(self.d):
            raise SevenZipError("the header is truncated")
        self.i += 1
        return self.d[self.i - 1]

    def take(self, n: int) -> bytes:
        if n < 0 or n > self.left():
            raise SevenZipError("the header is truncated")
        self.i += n
        return self.d[self.i - n:self.i]

    def number(self) -> int:
        """7z's variable-length number: the leading 1 bits of the first byte say how many bytes follow."""
        first, mask, value = self.byte(), 0x80, 0
        for i in range(8):
            if not first & mask:
                return value + ((first & (mask - 1)) << (8 * i))
            value |= self.byte() << (8 * i)
            mask >>= 1
        return value

    def count(self, limit: int = MAX_ENTRIES, what: str = "entries") -> int:
        n = self.number()
        if n > limit:
            raise SevenZipError(f"the header claims too many {what}")
        return n

    def bits(self, n: int) -> list[bool]:
        if n > self.left() * 8:
            raise SevenZipError("the header is truncated")
        out, b, mask = [], 0, 0
        for _ in range(n):
            if not mask:
                b, mask = self.byte(), 0x80
            out.append(bool(b & mask))
            mask >>= 1
        return out

    def defined(self, n: int) -> list[bool]:
        """'All defined' flag, else one bit per item."""
        return [True] * n if self.byte() else self.bits(n)

    def digests(self, n: int) -> list[int | None]:
        have = self.defined(n)
        return [struct.unpack("<I", self.take(4))[0] if h else None for h in have]


@dataclass
class _Coder:
    id: bytes
    nin: int
    nout: int
    props: bytes
    in_start: int = 0


@dataclass
class _Folder:
    coders: list[_Coder]
    binds: list[tuple[int, int]]      # (in stream, out stream): that in stream is fed by that out stream
    packed: list[int]                 # in streams that come straight from the file
    unpack_sizes: list[int] = field(default_factory=list)
    crc: int | None = None
    first_pack: int = 0               # index of this folder's first packed stream in the archive

    def main_out(self) -> int:
        outs = {o for _i, o in self.binds}
        total = sum(c.nout for c in self.coders)
        free = [o for o in range(total) if o not in outs]
        if len(free) != 1:
            raise SevenZipError("unsupported coder layout")
        return free[0]

    def unpack_size(self) -> int:
        try:
            return self.unpack_sizes[self.main_out()]
        except IndexError:
            raise SevenZipError("the header is inconsistent")

    def chain(self) -> list[_Coder]:
        """The coders in the order the data passes through them when unpacking (the packed data meets the first one)."""
        if len(self.packed) != 1:
            raise UnsupportedError("this archive uses a method with several packed streams (BCJ2) that the launcher cannot unpack")
        out, chain = self.main_out(), []
        for _ in range(len(self.coders) + 1):
            owner = None
            pos = 0
            for c in self.coders:
                if pos <= out < pos + c.nout:
                    owner = c
                    break
                pos += c.nout
            if owner is None or owner.nin != 1 or owner.nout != 1:
                raise UnsupportedError(f"the {_method_name(owner.id) if owner else 'unknown'} method cannot be unpacked by the launcher")
            chain.append(owner)
            if owner.in_start in self.packed:
                chain.reverse()
                return chain
            feeders = [o for i, o in self.binds if i == owner.in_start]
            if len(feeders) != 1:
                raise SevenZipError("the header is inconsistent")
            out = feeders[0]
        raise SevenZipError("the header is inconsistent")


@dataclass
class _Streams:
    pack_pos: int = 0
    pack_sizes: list[int] = field(default_factory=list)
    folders: list[_Folder] = field(default_factory=list)
    sub_sizes: list[list[int]] = field(default_factory=list)
    sub_crcs: list[list[int | None]] = field(default_factory=list)


def _method_name(mid: bytes) -> str:
    return _UNSUPPORTED.get(mid) or ("method " + mid.hex())


def _parse_folder(b: _Buf) -> _Folder:
    n = b.count(MAX_CODERS, "coders")
    if n < 1:
        raise SevenZipError("a folder without coders")
    coders, total_in, total_out = [], 0, 0
    for _ in range(n):
        flags = b.byte()
        if flags & 0x80:
            raise UnsupportedError("alternative methods are not supported")
        mid = b.take(flags & 0x0F)
        nin, nout = (b.count(MAX_CODERS, "streams"), b.count(MAX_CODERS, "streams")) if flags & 0x10 else (1, 1)
        props = b.take(b.count(1 << 16, "bytes")) if flags & 0x20 else b""
        coders.append(_Coder(mid, nin, nout, props, total_in))
        total_in += nin
        total_out += nout
    binds = [(b.count(MAX_CODERS * MAX_CODERS), b.count(MAX_CODERS * MAX_CODERS)) for _ in range(max(0, total_out - 1))]
    n_packed = total_in - len(binds)
    if n_packed < 1:
        raise SevenZipError("the header is inconsistent")
    if n_packed == 1:
        bound = {i for i, _o in binds}
        free = [i for i in range(total_in) if i not in bound]
        if len(free) != 1:
            raise SevenZipError("the header is inconsistent")
        packed = free
    else:
        packed = [b.count(MAX_CODERS * MAX_CODERS) for _ in range(n_packed)]
    return _Folder(coders, binds, packed)


def _parse_streams(b: _Buf) -> _Streams:
    s = _Streams()
    packs_seen = 0
    while True:
        t = b.byte()
        if t == K_END:
            break
        if t == K_PACK_INFO:
            s.pack_pos = b.number()
            n = b.count(MAX_ENTRIES, "streams")
            while True:
                t2 = b.byte()
                if t2 == K_END:
                    break
                if t2 == K_SIZE:
                    s.pack_sizes = [b.number() for _ in range(n)]
                elif t2 == K_CRC:
                    b.digests(n)
                else:
                    raise SevenZipError("unknown field in the pack info")
            if len(s.pack_sizes) != n:
                raise SevenZipError("the header is inconsistent")
        elif t == K_UNPACK_INFO:
            if b.byte() != K_FOLDER:
                raise SevenZipError("the header is inconsistent")
            nf = b.count(MAX_ENTRIES, "folders")
            if b.byte() != 0:
                raise UnsupportedError("external header data is not supported")
            s.folders = [_parse_folder(b) for _ in range(nf)]
            for f in s.folders:
                f.first_pack = packs_seen
                packs_seen += len(f.packed)
            if b.byte() != K_CODERS_UNPACK_SIZE:
                raise SevenZipError("the header is inconsistent")
            for f in s.folders:
                f.unpack_sizes = [b.number() for _ in range(sum(c.nout for c in f.coders))]
            while True:
                t2 = b.byte()
                if t2 == K_END:
                    break
                if t2 == K_CRC:
                    for f, c in zip(s.folders, b.digests(nf)):
                        f.crc = c
                else:
                    raise SevenZipError("unknown field in the unpack info")
        elif t == K_SUBSTREAMS:
            _parse_substreams(b, s)
        else:
            raise SevenZipError("unknown field in the streams info")
    if packs_seen > len(s.pack_sizes):
        raise SevenZipError("the header is inconsistent")
    if not s.sub_sizes:     # no SubStreamsInfo: one file per folder
        s.sub_sizes = [[f.unpack_size()] for f in s.folders]
        s.sub_crcs = [[f.crc] for f in s.folders]
    return s


def _parse_substreams(b: _Buf, s: _Streams) -> None:
    counts = [1] * len(s.folders)
    t = b.byte()
    if t == K_NUM_UNPACK_STREAM:
        counts = [b.count(MAX_ENTRIES, "files") for _ in s.folders]
        t = b.byte()
    if sum(counts) > MAX_ENTRIES:
        raise SevenZipError("the header claims too many files")
    sizes: list[list[int]] = []
    if t == K_SIZE:
        for f, n in zip(s.folders, counts):
            one = [b.number() for _ in range(max(0, n - 1))]
            if n:
                last = f.unpack_size() - sum(one)
                if last < 0:
                    raise SevenZipError("the header is inconsistent")
                one.append(last)
            sizes.append(one)
        t = b.byte()
    else:
        for f, n in zip(s.folders, counts):
            if n > 1:
                raise SevenZipError("the header is inconsistent")
            sizes.append([f.unpack_size()] if n else [])
    crcs: list[list[int | None]] = [[None] * n for n in counts]
    for k, (f, n) in enumerate(zip(s.folders, counts)):
        if n == 1 and f.crc is not None:
            crcs[k] = [f.crc]
    while t != K_END:
        if t == K_CRC:
            need = [(k, j) for k, n in enumerate(counts) if not (n == 1 and s.folders[k].crc is not None) for j in range(n)]
            for (k, j), c in zip(need, b.digests(len(need))):
                crcs[k][j] = c
        else:
            b.take(b.number())
        t = b.byte()
    s.sub_sizes, s.sub_crcs = sizes, crcs


def _filetime(v: int) -> float | None:
    if v <= 0:
        return None
    ts = (v - 116444736000000000) / 1e7
    return ts if 0 <= ts < 32503680000 else None


# --------------------------------------------------------------------------- #
#  unpacking
# --------------------------------------------------------------------------- #
def _lzma_filter(c: _Coder, cap: int) -> dict:
    p = c.props
    if c.id == M_LZMA:
        if len(p) < 5 or p[0] >= 9 * 5 * 5:
            raise SevenZipError("bad LZMA properties")
        d = p[0]
        lc, d = d % 9, d // 9
        return {"id": lzma.FILTER_LZMA1, "dict_size": _dict(struct.unpack("<I", p[1:5])[0], cap), "lc": lc, "lp": d % 5, "pb": d // 5}
    if c.id == M_LZMA2:
        if not p or p[0] > 40:
            raise SevenZipError("bad LZMA2 properties")
        size = 0xFFFFFFFF if p[0] == 40 else (2 | (p[0] & 1)) << (p[0] // 2 + 11)
        return {"id": lzma.FILTER_LZMA2, "dict_size": _dict(size, cap)}
    if c.id == M_DELTA:
        return {"id": lzma.FILTER_DELTA, "dist": (p[0] if p else 0) + 1}
    name = _BCJ.get(c.id)
    if name and hasattr(lzma, name):
        return {"id": getattr(lzma, name)}
    raise UnsupportedError(f"the {_method_name(c.id)} method cannot be unpacked by the launcher")


def _dict(size: int, cap: int) -> int:
    """A decoder never needs a dictionary bigger than the data it will produce, so a hostile header cannot make us allocate gigabytes."""
    return max(4096, min(size, cap, 1536 << 20))


class _Pass:
    def feed(self, data: bytes):
        if data:
            yield data


class _Stream:
    """lzma and bz2 decompressors: hand back output in pieces of at most CHUNK."""
    def __init__(self, d):
        self.d = d

    def feed(self, data: bytes):
        d = self.d
        if d.eof:
            return
        out = d.decompress(data, CHUNK)
        while True:
            if out:
                yield out
            if d.eof or d.needs_input:
                return
            out = d.decompress(b"", CHUNK)


class _Deflate:
    def __init__(self):
        self.d = zlib.decompressobj(-15)

    def feed(self, data: bytes):
        d = self.d
        if d.eof:
            return
        out = d.decompress(data, CHUNK)
        while True:
            if out:
                yield out
            if d.eof or not d.unconsumed_tail:
                return
            out = d.decompress(d.unconsumed_tail, CHUNK)


def _make_decoder(folder: _Folder):
    chain = folder.chain()
    if any(c.id == M_AES for c in chain):
        raise PasswordError("this 7z archive is password-protected")
    first = chain[0]
    cap = folder.unpack_size()
    if len(chain) == 1 and first.id == M_COPY:
        return _Pass()
    if first.id in (M_LZMA, M_LZMA2):
        filters = [_lzma_filter(c, cap) for c in chain]
        filters.reverse()                      # the lzma module lists filters in the order they were applied when packing
        return _Stream(lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=filters))
    if len(chain) == 1 and first.id == M_BZIP2:
        return _Stream(bz2.BZ2Decompressor())
    if len(chain) == 1 and first.id == M_DEFLATE:
        return _Deflate()
    raise UnsupportedError(f"the {_method_name(first.id)} method cannot be unpacked by the launcher")


class SevenZipArchive:
    def __init__(self, path: str):
        self.path = path
        self.items: list[Item] = []
        self.streams = _Streams()
        self.encrypted = False
        self.folder_items: dict[int, list[Item]] = {}
        try:
            with open(path, "rb") as fh:
                self._open(fh)
        except (lzma.LZMAError, zlib.error, EOFError, struct.error) as e:
            raise SevenZipError(f"the archive is damaged ({e})")
        except OSError as e:
            raise SevenZipError(f"could not read the file ({e})")

    # -- opening ------------------------------------------------------------- #
    def _open(self, fh) -> None:
        head = fh.read(START)
        if len(head) < START or head[:6] != SIGNATURE:
            raise SevenZipError("not a 7z archive")
        if head[6] != 0:
            raise SevenZipError(f"unsupported 7z version {head[6]}.{head[7]}")
        if zlib.crc32(head[12:32]) != struct.unpack("<I", head[8:12])[0]:
            raise SevenZipError("the archive header is damaged")
        off, size, crc = struct.unpack("<QQI", head[12:32])
        if size == 0:
            return                                   # an empty archive
        fh.seek(0, os.SEEK_END)
        total = fh.tell()
        if size > MAX_HEADER or START + off + size > total:
            raise SevenZipError("the archive is truncated or damaged")
        fh.seek(START + off)
        raw = fh.read(size)
        if zlib.crc32(raw) != crc:
            raise SevenZipError("the archive header is damaged")
        for _ in range(4):
            b = _Buf(raw)
            t = b.byte()
            if t == K_HEADER:
                self._parse_header(b)
                self.encrypted = any(c.id == M_AES for f in self.streams.folders for c in f.coders)
                return
            if t != K_ENCODED_HEADER:
                raise SevenZipError("unknown header type")
            st = _parse_streams(b)
            if not st.folders:
                raise SevenZipError("the header is inconsistent")
            f = st.folders[0]
            if f.unpack_size() > MAX_HEADER:
                raise SevenZipError("the header is too large")
            raw = b"".join(self._decoded(fh, st, 0, total))
            if len(raw) != f.unpack_size() or (f.crc is not None and zlib.crc32(raw) != f.crc):
                raise SevenZipError("the archive header is damaged")
        raise SevenZipError("the header is nested too deeply")

    def _parse_header(self, b: _Buf) -> None:
        names: list[str] = []
        flags: dict[int, list] = {}
        n_files = 0
        while True:
            t = b.byte()
            if t == K_END:
                break
            if t == K_ARCHIVE_PROPS:
                while b.byte() != K_END:
                    b.take(b.number())
            elif t == K_ADD_STREAMS:
                _parse_streams(b)
            elif t == K_MAIN_STREAMS:
                self.streams = _parse_streams(b)
            elif t == K_FILES_INFO:
                n_files = b.count()
                while True:
                    pt = b.number()
                    if pt == 0:
                        break
                    blob = _Buf(b.take(b.number()))
                    if pt == K_EMPTY_STREAM:
                        flags[pt] = blob.bits(n_files)
                    elif pt in (K_EMPTY_FILE, K_ANTI):
                        flags[pt] = blob.bits(sum(flags.get(K_EMPTY_STREAM, [])))
                    elif pt == K_NAMES:
                        if blob.byte() != 0:
                            raise UnsupportedError("external names are not supported")
                        rest = blob.take(blob.left())
                        if len(rest) % 2:
                            raise SevenZipError("the file names are damaged")
                        names = rest.decode("utf-16-le", "replace").split("\x00")
                    elif pt in (K_CTIME, K_ATIME, K_MTIME):
                        have = blob.defined(n_files)
                        if blob.byte() != 0:
                            raise UnsupportedError("external times are not supported")
                        flags[pt] = [_filetime(struct.unpack("<Q", blob.take(8))[0]) if h else None for h in have]
                    elif pt == K_ATTRIBUTES:
                        have = blob.defined(n_files)
                        if blob.byte() != 0:
                            raise UnsupportedError("external attributes are not supported")
                        flags[pt] = [struct.unpack("<I", blob.take(4))[0] if h else None for h in have]
            else:
                raise SevenZipError("unknown field in the header")
        self._build(n_files, names, flags)

    def _build(self, n: int, names: list[str], flags: dict[int, list]) -> None:
        if len(names) < n:
            raise SevenZipError("the file names are missing or damaged")
        s = self.streams
        flat = [(k, size, crc) for k in range(len(s.folders)) for size, crc in zip(s.sub_sizes[k], s.sub_crcs[k])]
        empty = flags.get(K_EMPTY_STREAM) or [False] * n
        empty_file, anti = flags.get(K_EMPTY_FILE, []), flags.get(K_ANTI, [])
        mt, ct, attrs = flags.get(K_MTIME), flags.get(K_CTIME), flags.get(K_ATTRIBUTES)
        cursor = e = 0
        for i in range(n):
            if empty[i]:
                is_file = e < len(empty_file) and empty_file[e]
                is_anti = e < len(anti) and anti[e]
                e += 1
                if is_anti:
                    continue                          # a deletion marker from an update archive
                it = Item(names[i], 0, is_dir=not is_file)
            else:
                if cursor >= len(flat):
                    raise SevenZipError("there are more files than data in the archive")
                k, size, crc = flat[cursor]
                cursor += 1
                it = Item(names[i], size, crc=crc, folder=k)
                self.folder_items.setdefault(k, []).append(it)
            it.mtime = (mt[i] if mt else None) or (ct[i] if ct else None)
            a = attrs[i] if attrs else None
            if a is not None and ((a & 0x8000 and stat.S_ISLNK(a >> 16)) or a & 0x400):
                it.is_symlink = True                  # a link: never extracted
            self.items.append(it)

    # -- unpacking ------------------------------------------------------------ #
    def _decoded(self, fh, st: _Streams, k: int, total: int | None = None):
        """Yield the unpacked bytes of folder k in pieces, stopping at its declared size."""
        f = st.folders[k]
        dec = _make_decoder(f)
        if f.first_pack >= len(st.pack_sizes):
            raise SevenZipError("the header is inconsistent")
        pos = START + st.pack_pos + sum(st.pack_sizes[:f.first_pack])
        left_in = st.pack_sizes[f.first_pack]
        if total is None:
            fh.seek(0, os.SEEK_END)
            total = fh.tell()
        if pos + left_in > total:
            raise SevenZipError("the archive is truncated")
        fh.seek(pos)
        want, produced = f.unpack_size(), 0
        try:
            while produced < want:
                chunk = fh.read(min(CHUNK, left_in)) if left_in else b""
                if left_in and not chunk:
                    raise SevenZipError("the archive is truncated")
                left_in -= len(chunk)
                got = False
                for out in dec.feed(chunk):
                    got = True
                    out = out[:want - produced]
                    produced += len(out)
                    yield out
                    if produced >= want:
                        return
                if not chunk and not got:
                    raise SevenZipError("the data is truncated or damaged")
        except (lzma.LZMAError, zlib.error, EOFError) as e:
            raise SevenZipError(f"the data is damaged ({e})")
        except OSError as e:
            raise SevenZipError(f"the data is damaged ({e})")

    def extract(self, items: list[Item], target, progress=None, cancelled=None) -> int:
        """Write `items` to the paths `target(item)` returns (None skips an item). Returns how many files were written."""
        written = 0
        by_folder: dict[int, dict[int, str]] = {}
        for it in items:
            path = target(it)
            if path is None or it.is_dir:
                continue
            if it.folder < 0:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                open(path, "wb").close()
                written += 1
            else:
                by_folder.setdefault(it.folder, {})[id(it)] = path
        if not by_folder:
            return written
        try:
            with open(self.path, "rb") as fh:
                for k in sorted(by_folder):
                    written += self._extract_folder(fh, k, by_folder[k], progress, cancelled)
        except (lzma.LZMAError, zlib.error, EOFError) as e:
            raise SevenZipError(f"the data is damaged ({e})")
        return written

    def _extract_folder(self, fh, k: int, wanted: dict[int, str], progress, cancelled) -> int:
        seq = self.folder_items[k]
        last = max(i for i, it in enumerate(seq) if id(it) in wanted)
        gen = self._decoded(fh, self.streams, k)
        # buf is the current unpacked piece and pos how much of it is used. Plain bytes and an index: slicing a view of
        # the rest for every file is not needed, and Nuitka (the exe builder) crashes on a memoryview built from a constant.
        buf = b""
        pos = 0
        count = 0
        try:
            for it in seq[:last + 1]:
                path = wanted.get(id(it))
                out, crc, left = None, 0, it.size
                if path:
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    out = open(path, "wb")
                try:
                    while left > 0:
                        if pos >= len(buf):
                            nxt = next(gen, None)
                            if nxt is None:
                                raise SevenZipError("the data is truncated or damaged")
                            buf = nxt
                            pos = 0
                        part = buf[pos:pos + left]
                        pos += len(part)
                        left -= len(part)
                        if out:
                            out.write(part)
                            crc = zlib.crc32(part, crc)
                            if progress:
                                progress(len(part))
                        if cancelled and cancelled():
                            raise CancelledError("cancelled")
                    if out and it.crc is not None and crc != it.crc:
                        raise SevenZipError(f"checksum error in {it.name}: the archive is damaged")
                except BaseException:
                    if out:
                        out.close()
                        out = None
                        try:
                            os.unlink(path)
                        except OSError:
                            pass
                    raise
                finally:
                    if out:
                        out.close()
                count += 1 if path else 0
        finally:
            gen.close()
        return count
