# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""
usb_tags.py - reads music tags, cover art, song length and video dates with no third-party library.

Formats: MP3 (ID3v1, ID3v2.2 / 2.3 / 2.4), M4A / MP4 / MOV (iTunes atoms, movie header), FLAC (Vorbis comments,
PICTURE), Ogg Vorbis and Ogg Opus (comments, METADATA_BLOCK_PICTURE), WAV (LIST/INFO).
Every reader is defensive: a damaged or unknown file simply yields less (or nothing), never an exception.
Reading is cheap: embedded pictures are skipped over unless asked for, and the length of an MP3 comes from the
Xing/Info header (or the bitrate), not from decoding the file.

Public:
  read(path, want_art=False) -> dict  title, artist, albumartist, album, genre, year, track, length, has_art
                                      (+ art = (bytes, mime) when want_art and the file has a picture)
  describe(path, rel=None)   -> dict  read() plus guesses from the file / folder names where tags are missing;
                                      art is 1 (embedded), 2 (a picture file in the folder) or 0
  cover(path)                -> bytes | None   embedded picture, else the folder's cover.jpg and friends
  video_info(path)           -> dict  duration, width, height, vcodec, acodec, created (epoch seconds, or 0)
"""
from __future__ import annotations

import base64
import io
import os
import re
import struct

ART_NAMES = ("cover", "folder", "front", "album", "albumart")
ART_EXT = (".jpg", ".jpeg", ".png")

ID3V1_GENRES = (
    "Blues,Classic Rock,Country,Dance,Disco,Funk,Grunge,Hip-Hop,Jazz,Metal,New Age,Oldies,Other,Pop,R&B,Rap,Reggae,"
    "Rock,Techno,Industrial,Alternative,Ska,Death Metal,Pranks,Soundtrack,Euro-Techno,Ambient,Trip-Hop,Vocal,"
    "Jazz+Funk,Fusion,Trance,Classical,Instrumental,Acid,House,Game,Sound Clip,Gospel,Noise,Alternative Rock,Bass,"
    "Soul,Punk,Space,Meditative,Instrumental Pop,Instrumental Rock,Ethnic,Gothic,Darkwave,Techno-Industrial,"
    "Electronic,Pop-Folk,Eurodance,Dream,Southern Rock,Comedy,Cult,Gangsta,Top 40,Christian Rap,Pop/Funk,Jungle,"
    "Native American,Cabaret,New Wave,Psychedelic,Rave,Showtunes,Trailer,Lo-Fi,Tribal,Acid Punk,Acid Jazz,Polka,"
    "Retro,Musical,Rock & Roll,Hard Rock").split(",")


def _empty():
    return {"title": "", "artist": "", "albumartist": "", "album": "", "genre": "", "year": "", "track": 0,
            "length": 0.0, "has_art": False}


def _clean(s) -> str:
    return str(s).replace("\x00", " ").strip() if s else ""


def _genre(s: str) -> str:
    s = _clean(s)
    m = re.fullmatch(r"\(?(\d{1,3})\)?", s)
    if m:
        n = int(m.group(1))
        return ID3V1_GENRES[n] if n < len(ID3V1_GENRES) else ""
    m = re.fullmatch(r"\((\d{1,3})\)(.+)", s)      # "(17)Rock"
    return m.group(2).strip() if m else s


def _track(s) -> int:
    m = re.match(r"\s*(\d{1,4})", str(s or ""))
    return int(m.group(1)) if m else 0


def _year(s) -> str:
    m = re.search(r"(1[5-9]\d\d|2\d\d\d)", str(s or ""))
    return m.group(1) if m else ""


def _dec(b: bytes, enc: int) -> str:
    try:
        if enc == 0:
            return b.decode("latin-1")
        if enc == 1:
            return b.decode("utf-16")
        if enc == 2:
            return b.decode("utf-16-be")
        return b.decode("utf-8")
    except Exception:
        return b.decode("latin-1", "replace")


def _split_term(b: bytes, enc: int):
    """bytes up to the first terminator for this encoding, and the rest after it."""
    if enc in (1, 2):
        i = 0
        while i + 1 < len(b):
            if b[i] == 0 and b[i + 1] == 0 and i % 2 == 0:
                return b[:i], b[i + 2:]
            i += 1
        return b, b""
    i = b.find(b"\x00")
    return (b, b"") if i < 0 else (b[:i], b[i + 1:])


def _sniff_mime(data: bytes, hint: str = "") -> str:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    h = (hint or "").lower()
    return h if h.startswith("image/") else "image/jpeg"


# =========================================================================== #
# MP3 / ID3
# =========================================================================== #
def _unsync(b: bytes) -> bytes:
    return b.replace(b"\xff\x00", b"\xff")


def _syncsafe(b: bytes) -> int:
    return ((b[0] & 0x7F) << 21) | ((b[1] & 0x7F) << 14) | ((b[2] & 0x7F) << 7) | (b[3] & 0x7F)


def _id3v2(f, want_art):
    """-> (fields dict, art (bytes, mime) | None, has_art, tag_end_offset, tlen_seconds)"""
    f.seek(0)
    h = f.read(10)
    if len(h) < 10 or h[:3] != b"ID3" or h[3] not in (2, 3, 4) or any(x & 0x80 for x in h[6:10]):
        return {}, None, False, 0, 0.0
    ver, flags, size = h[3], h[5], _syncsafe(h[6:10])
    end = 10 + size + (10 if (ver == 4 and flags & 0x10) else 0)
    whole_unsync = bool(flags & 0x80) and ver < 4
    if whole_unsync:
        body = _unsync(f.read(size))
        src, pos, stop = io.BytesIO(body), 0, len(body)
    else:
        src, pos, stop = f, 10, 10 + size
        if flags & 0x40:                       # extended header: skip it
            src.seek(10)
            eh = src.read(4)
            if len(eh) == 4:
                pos += (_syncsafe(eh) if ver == 4 else struct.unpack(">I", eh)[0] + 4)
    out, art, has_art, tlen = {}, None, False, 0.0
    hdr = 6 if ver == 2 else 10
    while pos + hdr <= stop:
        src.seek(pos)
        fh = src.read(hdr)
        if len(fh) < hdr or fh[0] == 0:
            break
        if ver == 2:
            fid, fsz, ff = fh[:3].decode("latin-1"), int.from_bytes(fh[3:6], "big"), 0
        else:
            fid = fh[:4].decode("latin-1")
            fsz = _syncsafe(fh[4:8]) if ver == 4 else struct.unpack(">I", fh[4:8])[0]
            ff = struct.unpack(">H", fh[8:10])[0]
        if fsz <= 0 or pos + hdr + fsz > stop + 1 or not fid.isalnum():
            break
        nxt = pos + hdr + fsz
        is_pic = fid in ("APIC", "PIC")
        if is_pic and not want_art:
            has_art = True
        elif is_pic or fid[0] == "T":
            data = src.read(fsz)
            if ver == 4:
                if ff & 0x01 and len(data) > 4:      # data length indicator
                    data = data[4:]
                if ff & 0x02:
                    data = _unsync(data)
            if is_pic:
                try:
                    enc = data[0]
                    if fid == "PIC":
                        fmt, rest = data[1:4].decode("latin-1").lower(), data[4:]
                        mime = "image/png" if fmt == "png" else "image/jpeg"
                    else:
                        m, rest = _split_term(data[1:], 0)
                        mime = m.decode("latin-1")
                    ptype, rest = rest[0], rest[1:]
                    _d, img = _split_term(rest, enc)
                    has_art = True
                    if img and (art is None or ptype == 3):
                        art = (img, _sniff_mime(img, mime))
                except Exception:
                    pass
            elif data:
                txt = _clean(_dec(data[1:], data[0]).split("\x00")[0])
                key = {"TIT2": "title", "TT2": "title", "TPE1": "artist", "TP1": "artist", "TPE2": "albumartist",
                       "TP2": "albumartist", "TALB": "album", "TAL": "album", "TCON": "genre", "TCO": "genre",
                       "TRCK": "track", "TRK": "track", "TYER": "year", "TYE": "year", "TDRC": "year2",
                       "TDRL": "year3", "TORY": "year4", "TLEN": "tlen"}.get(fid)
                if key and txt and key not in out:
                    out[key] = txt
        pos = nxt
    if "tlen" in out and out["tlen"].isdigit():
        tlen = int(out["tlen"]) / 1000.0
    res = {"title": out.get("title", ""), "artist": out.get("artist", ""), "albumartist": out.get("albumartist", ""),
           "album": out.get("album", ""), "genre": _genre(out.get("genre", "")),
           "year": _year(out.get("year") or out.get("year2") or out.get("year3") or out.get("year4")),
           "track": _track(out.get("track"))}
    return res, art, has_art, end, tlen


def _id3v1(f, size):
    if size < 128:
        return {}
    f.seek(size - 128)
    b = f.read(128)
    if b[:3] != b"TAG":
        return {}
    def s(x):
        return _clean(x.split(b"\x00")[0].decode("latin-1"))
    track = b[126] if b[125] == 0 and b[126] else 0
    return {"title": s(b[3:33]), "artist": s(b[33:63]), "album": s(b[63:93]), "year": _year(s(b[93:97])),
            "track": track, "genre": ID3V1_GENRES[b[127]] if b[127] < len(ID3V1_GENRES) else ""}


_BR = {(1, 1): (0, 32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448),
       (1, 2): (0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384),
       (1, 3): (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
       (2, 1): (0, 32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256),
       (2, 2): (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
       (2, 3): (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)}
_SR = {1: (44100, 48000, 32000), 2: (22050, 24000, 16000), 3: (11025, 12000, 8000)}


def _mp3_header(b: bytes, i: int):
    """(version 1|2|3(=2.5), layer, bitrate bps, samplerate, channels, samples/frame) at b[i], or None."""
    if i + 4 > len(b) or b[i] != 0xFF or (b[i + 1] & 0xE0) != 0xE0:
        return None
    vb, lb = (b[i + 1] >> 3) & 3, (b[i + 1] >> 1) & 3
    bi, si = (b[i + 2] >> 4) & 15, (b[i + 2] >> 2) & 3
    if vb == 1 or lb == 0 or bi in (0, 15) or si == 3:
        return None
    ver, layer = {3: 1, 2: 2, 0: 3}[vb], 4 - lb
    br = _BR[(1 if ver == 1 else 2, layer)][bi] * 1000
    spf = 384 if layer == 1 else (1152 if (layer == 2 or ver == 1) else 576)
    return ver, layer, br, _SR[ver][si], 1 if (b[i + 3] >> 6) == 3 else 2, spf


def _mp3_length(f, size, audio_start, v1_len):
    f.seek(audio_start)
    b = f.read(65536)
    for i in range(len(b) - 4):
        h = _mp3_header(b, i)
        if not h:
            continue
        # a real frame is followed by another one (or the file ends)
        pad = b[i + 2] >> 1 & 1
        if h[1] == 1:
            flen = (12 * h[2] // h[3] + pad) * 4
        else:
            flen = (72 if (h[1] == 3 and h[0] != 1) else 144) * h[2] // h[3] + pad
        if i + flen + 4 <= len(b) and _mp3_header(b, i + flen) is None:
            continue                                  # not a real frame: keep looking
        ver, layer, br, sr, ch, spf = h
        side = (32 if ch == 2 else 17) if ver == 1 else (17 if ch == 2 else 9)
        x = i + 4 + side
        for tag in (b[x:x + 4], b[i + 36:i + 40]):
            if tag in (b"Xing", b"Info"):
                fl = struct.unpack(">I", b[x + 4:x + 8])[0]
                if fl & 1:
                    frames = struct.unpack(">I", b[x + 8:x + 12])[0]
                    return frames * spf / sr
            if tag == b"VBRI":
                frames = struct.unpack(">I", b[i + 36 + 14:i + 36 + 18])[0]
                return frames * spf / sr
        audio_bytes = max(0, size - audio_start - i - v1_len)
        return audio_bytes * 8.0 / br if br else 0.0
    return 0.0


def _read_mp3(f, size, want_art):
    d = _empty()
    v2, art, has_art, end, tlen = _id3v2(f, want_art)
    v1 = _id3v1(f, size)
    for k in ("title", "artist", "album", "genre", "year", "track"):
        d[k] = v2.get(k) or v1.get(k) or d[k]
    d["albumartist"] = v2.get("albumartist", "")
    d["has_art"] = has_art
    d["length"] = _mp3_length(f, size, end, 128 if v1 else 0) or tlen
    return d, art


# =========================================================================== #
# Vorbis comments (FLAC, Ogg)
# =========================================================================== #
def _vorbis_comments(b: bytes, d: dict):
    """Fills d from a Vorbis comment block. Returns the first METADATA_BLOCK_PICTURE value (base64) or None."""
    pic = None
    try:
        n = struct.unpack("<I", b[:4])[0]
        p = 4 + n
        cnt = struct.unpack("<I", b[p:p + 4])[0]
        p += 4
        seen = {}
        for _ in range(cnt):
            ln = struct.unpack("<I", b[p:p + 4])[0]
            kv = b[p + 4:p + 4 + ln]
            p += 4 + ln
            k, _, v = kv.partition(b"=")
            k = k.decode("ascii", "ignore").upper()
            if k == "METADATA_BLOCK_PICTURE":
                pic = pic or v
                continue
            if k not in seen:
                seen[k] = v.decode("utf-8", "replace").strip()
        d["title"] = seen.get("TITLE", "")
        d["artist"] = seen.get("ARTIST", "") or seen.get("PERFORMER", "")
        d["albumartist"] = seen.get("ALBUMARTIST", "") or seen.get("ALBUM ARTIST", "")
        d["album"] = seen.get("ALBUM", "")
        d["genre"] = seen.get("GENRE", "")
        d["year"] = _year(seen.get("DATE") or seen.get("YEAR"))
        d["track"] = _track(seen.get("TRACKNUMBER"))
    except Exception:
        pass
    return pic


def _flac_picture(b: bytes):
    try:
        p = 4
        ml = struct.unpack(">I", b[p:p + 4])[0]
        mime = b[p + 4:p + 4 + ml].decode("latin-1")
        p += 4 + ml
        dl = struct.unpack(">I", b[p:p + 4])[0]
        p += 4 + dl + 16
        n = struct.unpack(">I", b[p:p + 4])[0]
        img = b[p + 4:p + 4 + n]
        return (img, _sniff_mime(img, mime)) if img else None
    except Exception:
        return None


def _read_flac(f, size, want_art):
    d = _empty()
    art = None
    f.seek(0)
    head = f.read(10)
    if head[:3] == b"ID3":
        f.seek(_syncsafe(head[6:10]) + 10)
    else:
        f.seek(0)
    if f.read(4) != b"fLaC":
        return d, None
    while True:
        h = f.read(4)
        if len(h) < 4:
            break
        last, typ, ln = h[0] & 0x80, h[0] & 0x7F, int.from_bytes(h[1:4], "big")
        nxt = f.tell() + ln
        if typ == 0 and ln >= 18:
            b = f.read(18)
            sr = (b[10] << 12) | (b[11] << 4) | (b[12] >> 4)
            total = ((b[13] & 0x0F) << 32) | struct.unpack(">I", b[14:18])[0]
            d["length"] = total / sr if sr else 0.0
        elif typ == 4 and ln < 16_000_000:
            pic = _vorbis_comments(f.read(ln), d)
            if pic and not d["has_art"]:
                d["has_art"] = True
                if want_art and art is None:
                    try:
                        art = _flac_picture(base64.b64decode(pic))
                    except Exception:
                        pass
        elif typ == 6:
            d["has_art"] = True
            if want_art and art is None and ln < 30_000_000:
                art = _flac_picture(f.read(ln))
        f.seek(nxt)
        if last:
            break
    return d, art


# =========================================================================== #
# Ogg Vorbis / Opus
# =========================================================================== #
def _ogg_packets(f, want: int, limit: int):
    """First `want` packets of the first logical stream."""
    pkts, cur, got = [], b"", 0
    f.seek(0)
    while len(pkts) < want and got < limit:
        h = f.read(27)
        if len(h) < 27 or h[:4] != b"OggS":
            break
        nseg = h[26]
        segs = f.read(nseg)
        for s in segs:
            chunk = f.read(s)
            got += s
            cur += chunk
            if s < 255:
                pkts.append(cur)
                cur = b""
                if len(pkts) >= want:
                    break
    return pkts


def _ogg_last_granule(f, size):
    n = min(size, 65536)
    f.seek(size - n)
    b = f.read(n)
    i = b.rfind(b"OggS")
    if i < 0 or i + 14 > len(b):
        return -1
    g = struct.unpack("<q", b[i + 6:i + 14])[0]
    return g


def _read_ogg(f, size, want_art):
    d = _empty()
    art = None
    pk = _ogg_packets(f, 2, 12_000_000 if want_art else 400_000)
    if not pk:
        return d, None
    first = pk[0]
    rate, pre = 0, 0
    if first[:7] == b"\x01vorbis" and len(first) >= 16:
        rate = struct.unpack("<I", first[12:16])[0]
        if len(pk) > 1 and pk[1][:7] == b"\x03vorbis":
            pic = _vorbis_comments(pk[1][7:], d)
        else:
            pic = None
    elif first[:8] == b"OpusHead" and len(first) >= 12:
        rate, pre = 48000, struct.unpack("<H", first[10:12])[0]
        pic = _vorbis_comments(pk[1][8:], d) if len(pk) > 1 and pk[1][:8] == b"OpusTags" else None
    else:
        return d, None
    if pic:
        d["has_art"] = True
        if want_art:
            try:
                art = _flac_picture(base64.b64decode(pic))
            except Exception:
                pass
    g = _ogg_last_granule(f, size)
    if g > 0 and rate:
        d["length"] = max(0, g - pre) / rate
    return d, art


# =========================================================================== #
# WAV
# =========================================================================== #
def _read_wav(f, size, want_art):
    d = _empty()
    f.seek(0)
    h = f.read(12)
    if h[:4] != b"RIFF" or h[8:12] != b"WAVE":
        return d, None
    byterate = data = 0
    info = {}
    pos = 12
    while pos + 8 <= size:
        f.seek(pos)
        ch = f.read(8)
        if len(ch) < 8:
            break
        cid, ln = ch[:4], struct.unpack("<I", ch[4:8])[0]
        if cid == b"fmt " and ln >= 16:
            byterate = struct.unpack("<I", f.read(16)[8:12])[0]
        elif cid == b"data":
            data = min(ln, size - pos - 8)
        elif cid == b"LIST" and ln >= 4 and ln < 1_000_000 and f.read(4) == b"INFO":
            b = f.read(ln - 4)
            q = 0
            while q + 8 <= len(b):
                k, n = b[q:q + 4].decode("latin-1"), struct.unpack("<I", b[q + 4:q + 8])[0]
                info[k] = _clean(b[q + 8:q + 8 + n].split(b"\x00")[0].decode("utf-8", "replace"))
                q += 8 + n + (n & 1)
        pos += 8 + ln + (ln & 1)
    d.update(title=info.get("INAM", ""), artist=info.get("IART", ""), album=info.get("IPRD", ""),
             genre=info.get("IGNR", ""), year=_year(info.get("ICRD")), track=_track(info.get("ITRK")))
    d["length"] = data / byterate if byterate else 0.0
    return d, None


# =========================================================================== #
# MP4 / M4A / MOV
# =========================================================================== #
def _boxes(b: bytes, start=0, end=None):
    end = len(b) if end is None else end
    p = start
    while p + 8 <= end:
        sz, typ = struct.unpack(">I4s", b[p:p + 8])
        hdr = 8
        if sz == 1 and p + 16 <= end:
            sz, hdr = struct.unpack(">Q", b[p + 8:p + 16])[0], 16
        elif sz == 0:
            sz = end - p
        if sz < hdr or p + sz > end:
            sz = end - p
            if sz < hdr:
                return
        yield typ, p + hdr, p + sz
        p += sz


def _find(b, path, start=0, end=None):
    """First box at the given path of types, as (payload start, end)."""
    for typ, s, e in _boxes(b, start, end):
        if typ == path[0]:
            if len(path) == 1:
                return s, e
            r = _find(b, path[1:], s + (4 if typ == b"meta" else 0), e)
            if r:
                return r
    return None


def _mp4_moov(f, size):
    pos = 0
    while pos + 8 <= size:
        f.seek(pos)
        h = f.read(16)
        if len(h) < 8:
            return None
        sz, typ = struct.unpack(">I4s", h[:8])
        hdr = 8
        if sz == 1 and len(h) >= 16:
            sz, hdr = struct.unpack(">Q", h[8:16])[0], 16
        elif sz == 0:
            sz = size - pos
        if sz < hdr:
            return None
        if typ == b"moov":
            if sz > 96_000_000:
                return None
            f.seek(pos + hdr)
            return f.read(sz - hdr)
        pos += sz
    return None


def _mp4_data_atom(b, s, e):
    """Payload and type flag of the first 'data' atom inside an ilst item."""
    for typ, ds, de in _boxes(b, s, e):
        if typ == b"data" and de - ds >= 8:
            return b[ds + 8:de], int.from_bytes(b[ds + 1:ds + 4], "big")
    return None, 0


def _mp4_parse(moov):
    d = _empty()
    info = {"duration": 0.0, "width": 0, "height": 0, "vcodec": "", "acodec": "", "created": 0}
    art = None
    mv = _find(moov, [b"mvhd"])
    if mv:
        b = moov[mv[0]:mv[1]]
        if b and b[0] == 1 and len(b) >= 32:
            ctime, ts, dur = (struct.unpack(">Q", b[4:12])[0], struct.unpack(">I", b[20:24])[0],
                              struct.unpack(">Q", b[24:32])[0])
        elif len(b) >= 20:
            ctime, ts, dur = struct.unpack(">I", b[4:8])[0], struct.unpack(">I", b[12:16])[0], struct.unpack(">I", b[16:20])[0]
        else:
            ctime = ts = dur = 0
        info["duration"] = dur / ts if ts else 0.0
        info["created"] = ctime - 2082844800 if ctime > 2082844800 + 86400 * 365 * 10 else 0
    for typ, s, e in _boxes(moov):
        if typ != b"trak":
            continue
        kind = ""
        h = _find(moov, [b"mdia", b"hdlr"], s, e)
        if h and e - s > 8:
            kind = moov[h[0] + 8:h[0] + 12].decode("latin-1")
        sd = _find(moov, [b"mdia", b"minf", b"stbl", b"stsd"], s, e)
        codec = moov[sd[0] + 12:sd[0] + 16].decode("latin-1").strip() if sd and sd[1] - sd[0] >= 16 else ""
        if kind == "vide" and not info["vcodec"]:
            info["vcodec"] = codec
            tk = _find(moov, [b"tkhd"], s, e)
            if tk:
                b = moov[tk[0]:tk[1]]
                off = 88 if b and b[0] == 1 else 76
                if len(b) >= off + 8:
                    info["width"] = struct.unpack(">I", b[off:off + 4])[0] >> 16
                    info["height"] = struct.unpack(">I", b[off + 4:off + 8])[0] >> 16
        elif kind == "soun" and not info["acodec"]:
            info["acodec"] = codec
    il = _find(moov, [b"udta", b"meta", b"ilst"])
    if il:
        g = {}
        for typ, s, e in _boxes(moov, il[0], il[1]):
            payload, flag = _mp4_data_atom(moov, s, e)
            if payload is None:
                continue
            if typ == b"covr":
                d["has_art"] = True
                if art is None and payload:
                    art = (bytes(payload), "image/png" if flag == 14 else _sniff_mime(payload))
            elif typ == b"trkn":
                g["track"] = int.from_bytes(payload[2:4], "big") if len(payload) >= 4 else 0
            elif typ == b"gnre":
                n = int.from_bytes(payload[:2], "big") - 1
                g["genre"] = ID3V1_GENRES[n] if 0 <= n < len(ID3V1_GENRES) else ""
            else:
                g[typ.decode("latin-1")] = _clean(payload.decode("utf-8", "replace"))
        d["title"] = g.get("\xa9nam", "")
        d["artist"] = g.get("\xa9ART", "")
        d["albumartist"] = g.get("aART", "")
        d["album"] = g.get("\xa9alb", "")
        d["genre"] = g.get("\xa9gen", "") or g.get("genre", "")
        d["year"] = _year(g.get("\xa9day"))
        d["track"] = g.get("track", 0)
    d["length"] = info["duration"]
    return d, art, info


def _read_mp4(f, size, want_art):
    moov = _mp4_moov(f, size)
    if not moov:
        return _empty(), None
    d, art, _info = _mp4_parse(moov)
    return d, (art if want_art else None)


def video_info(path: str) -> dict:
    """Facts about an MP4 / MOV / M4V: duration, size, codecs and the date it was shot (0 if unknown)."""
    info = {"duration": 0.0, "width": 0, "height": 0, "vcodec": "", "acodec": "", "created": 0}
    try:
        with open(path, "rb") as f:
            size = os.fstat(f.fileno()).st_size
            moov = _mp4_moov(f, size)
            if moov:
                info = _mp4_parse(moov)[2]
    except Exception:
        pass
    return info


# =========================================================================== #
# public
# =========================================================================== #
def read(path: str, want_art: bool = False):
    """Tags of one audio file as a dict (see module doc), plus art=(bytes, mime) when asked for and present."""
    ext = os.path.splitext(path)[1].lower()
    d, art = _empty(), None
    try:
        with open(path, "rb") as f:
            size = os.fstat(f.fileno()).st_size
            head = f.read(12)
            f.seek(0)
            if ext in (".mp3", ".mp2") or head[:3] == b"ID3" and ext not in (".flac", ".wav"):
                d, art = _read_mp3(f, size, want_art)
            elif ext in (".m4a", ".mp4", ".m4b", ".m4v", ".mov", ".aac") and head[4:8] in (b"ftyp", b"moov", b"mdat", b"wide", b"free"):
                d, art = _read_mp4(f, size, want_art)
            elif ext == ".flac" or head[:4] == b"fLaC":
                d, art = _read_flac(f, size, want_art)
            elif ext in (".ogg", ".oga", ".opus") or head[:4] == b"OggS":
                d, art = _read_ogg(f, size, want_art)
            elif ext == ".wav":
                d, art = _read_wav(f, size, want_art)
            elif ext == ".aac":
                d, art = _read_mp3(f, size, want_art)
    except Exception:
        pass
    if want_art:
        d["art"] = art
    return d


# -- guesses from names ---------------------------------------------------------- #
GENERIC_DIRS = {"music", "songs", "audio", "mp3", "mp3s", "media", "download", "downloads", "itunes", "itunes media",
                "my music", "files", "pictures", "documents", "backup", "videos", "unknown", "new folder", "misc",
                "tracks"}
_SPLIT = re.compile(r"^(.{1,80}?)\s+[-–—]\s+(.{1,160})$")
_TRK = re.compile(r"^\(?(\d{1,3})\)?\s*[-._)]\s*(?=\D)")


def infer_from_path(rel: str) -> dict:
    """'03 - Artist - Title.mp3' and 'Artist/Album/03 Title.mp3' -> best guesses. Tags always win over these."""
    parts = [p for p in re.split(r"[\\/]+", str(rel)) if p]
    file = parts.pop() if parts else ""
    stem = os.path.splitext(file)[0].strip()
    tm = _TRK.match(stem)
    base = (stem[tm.end():] if tm else stem).replace("_", " ").strip() or stem
    sp = _SPLIT.match(base)

    def good(x):
        return bool(x) and x.lower() not in GENERIC_DIRS
    parent = parts[-1] if parts else ""
    grand = parts[-2] if len(parts) > 1 else ""
    pa = _SPLIT.match(parent) if parent else None
    fa = fal = ""
    if good(parent):
        fal = parent
        if good(grand):
            fa = grand
        elif pa and len(parts) == 1:
            fa, fal = pa.group(1), pa.group(2)
    return {"base": base, "artist": sp.group(1).strip() if sp else "", "title": sp.group(2).strip() if sp else "",
            "folder_artist": fa, "folder_album": fal, "track": int(tm.group(1)) if tm else 0}


_art_cache: dict = {}


def folder_art(directory: str):
    """Path of cover.jpg / folder.png / front.jpg / album.jpg / albumart.jpg in a folder, or None."""
    if directory in _art_cache:
        return _art_cache[directory]
    found = None
    try:
        names = {n.lower(): n for n in os.listdir(directory)}
        for base in ART_NAMES:
            for e in ART_EXT:
                if base + e in names:
                    found = os.path.join(directory, names[base + e])
                    raise StopIteration
    except StopIteration:
        pass
    except Exception:
        found = None
    if len(_art_cache) > 2000:
        _art_cache.clear()
    _art_cache[directory] = found
    return found


def describe(path: str, rel: str | None = None):
    """What to show for a song: its own tags first, then guesses from names. None if it isn't readable at all."""
    t = read(path)
    g = infer_from_path(rel or os.path.join(os.path.basename(os.path.dirname(path)), os.path.basename(path)))
    artist = t["artist"] or (g["artist"] if not t["title"] else "") or g["folder_artist"]
    d = {"title": t["title"] or (g["base"] if t["artist"] else (g["title"] or g["base"])), "artist": artist,
         "albumartist": t["albumartist"], "album": t["album"] or g["folder_album"], "genre": t["genre"],
         "year": t["year"], "track": t["track"] or g["track"], "length": t["length"],
         "art": 1 if t["has_art"] else (2 if folder_art(os.path.dirname(path)) else 0),
         "tagged": bool(t["title"] or t["artist"] or t["album"])}
    return d


def cover(path: str):
    """Picture bytes for a song: embedded art, else cover.jpg / folder.jpg ... in the same folder."""
    art = read(path, want_art=True).get("art")
    if art:
        return art[0]
    fa = folder_art(os.path.dirname(path))
    if fa:
        try:
            with open(fa, "rb") as f:
                return f.read(20_000_000)
        except Exception:
            pass
    return None
