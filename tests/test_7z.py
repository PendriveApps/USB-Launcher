# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""usb_7z.py, the launcher's own 7-Zip reader: real archives made by 7-Zip (tests/data), and hand-built ones for edge cases and attacks."""
import lzma
import os
import random
import struct
import sys
import tempfile
import unittest
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
sys.path.insert(0, ROOT)
sys.path.insert(0, DATA)

import make_fixtures  # noqa: E402
import usb_7z  # noqa: E402
import usb_docs  # noqa: E402


def num(n: int) -> bytes:
    return bytes([n]) if n < 0x80 else b"\xff" + struct.pack("<Q", n)


def bits(flags) -> bytes:
    out, b, m = bytearray(), 0, 0x80
    for f in flags:
        if f:
            b |= m
        m >>= 1
        if not m:
            out.append(b)
            b, m = 0, 0x80
    if m != 0x80:
        out.append(b)
    return bytes(out)


def sign(header: bytes, pack: bytes = b"") -> bytes:
    start = struct.pack("<QQI", len(pack), len(header), zlib.crc32(header))
    return usb_7z.SIGNATURE + b"\x00\x04" + struct.pack("<I", zlib.crc32(start)) + start + pack + header


def build_7z(files, coder=(usb_7z.M_COPY, b""), packed=None, attrs=None) -> bytes:
    """A solid 7z with one folder. files: (name, data) where data None means a folder and b"" an empty file.
    packed: what to store as the packed stream (default: the data itself, for the Copy method)."""
    data = [d for _n, d in files if d]
    stream = b"".join(data)
    pack = stream if packed is None else packed
    h = bytearray(b"\x01")
    if data:
        cid, props = coder
        h += b"\x04\x06" + num(0) + num(1) + b"\x09" + num(len(pack)) + b"\x00"
        h += b"\x07\x0b" + num(1) + b"\x00" + num(1) + bytes([len(cid) | (0x20 if props else 0)]) + cid
        h += (num(len(props)) + props) if props else b""
        h += b"\x0c" + num(len(stream)) + b"\x00"
        h += b"\x08\x0d" + num(len(data))
        if len(data) > 1:
            h += b"\x09" + b"".join(num(len(d)) for d in data[:-1])
        h += b"\x0a\x01" + b"".join(struct.pack("<I", zlib.crc32(d)) for d in data) + b"\x00\x00"
    h += b"\x05" + num(len(files))
    if any(not d for _n, d in files):
        blob = bits([not d for _n, d in files])
        h += b"\x0e" + num(len(blob)) + blob
        blob = bits([d == b"" for _n, d in files if not d])
        h += b"\x0f" + num(len(blob)) + blob
    names = b"".join(n.encode("utf-16-le") + b"\x00\x00" for n, _d in files)
    h += b"\x11" + num(len(names) + 1) + b"\x00" + names
    if attrs:
        blob = b"\x01\x00" + b"".join(struct.pack("<I", attrs.get(n, 0)) for n, _d in files)
        h += b"\x15" + num(len(blob)) + blob
    h += b"\x00\x00"
    return sign(bytes(h), pack)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def path(self, name="a.7z", data=None):
        p = os.path.join(self.tmp.name, name)
        if data is not None:
            with open(p, "wb") as f:
                f.write(data)
        return p

    def dest(self, name="out"):
        return os.path.join(self.tmp.name, name)


class RealArchives(Base):
    """Archives made by the real 7-Zip with different methods: what we read must equal what went in."""
    SUPPORTED = ("lzma2", "lzma1", "nonsolid", "bcj_lzma2", "delta_lzma2", "bzip2", "deflate", "copy", "plainheader")

    def test_listing_and_extraction_match_the_original_files(self):
        want = make_fixtures.tree()
        for name in self.SUPPORTED:
            with self.subTest(name):
                rd = usb_docs.open_archive(os.path.join(DATA, name + ".7z"))
                self.assertEqual({e.path for e in rd.entries if e.is_dir}, make_fixtures.DIRS)
                self.assertEqual({e.path: e.size for e in rd.entries if not e.is_dir}, {k: len(v) for k, v in want.items()})
                out = self.dest(name)
                self.assertEqual(rd.extract(None, out), len(want))
                for rel, data in want.items():
                    with open(os.path.join(out, *rel.split("/")), "rb") as f:
                        self.assertEqual(f.read(), data, rel)

    def test_dates_are_read(self):
        rd = usb_docs.open_archive(os.path.join(DATA, "lzma2.7z"))
        times = [e.mtime for e in rd.entries]
        self.assertTrue(all(t and t > 1.6e9 for t in times))

    def test_one_file_out_of_a_solid_archive(self):
        rd = usb_docs.open_archive(os.path.join(DATA, "lzma2.7z"))
        out = self.dest()
        self.assertEqual(rd.extract(["sub/data.bin"], out), 1)
        self.assertEqual(os.listdir(out), ["sub"])
        self.assertEqual(os.listdir(os.path.join(out, "sub")), ["data.bin"])

    def test_a_folder_selects_everything_under_it(self):
        rd = usb_docs.open_archive(os.path.join(DATA, "nonsolid.7z"))
        out = self.dest()
        self.assertEqual(rd.extract(["sub"], out), 4)

    def test_progress_counts_the_bytes_written(self):
        rd = usb_docs.open_archive(os.path.join(DATA, "bcj_lzma2.7z"))
        seen = []
        rd.extract(None, self.dest(), progress=seen.append)
        self.assertEqual(sum(seen), sum(len(v) for v in make_fixtures.tree().values()))

    def test_unsupported_methods_list_fine_and_refuse_to_extract_with_the_name(self):
        for name, word in (("ppmd", "PPMd"), ("bcj2", "BCJ2")):
            with self.subTest(name):
                rd = usb_docs.open_archive(os.path.join(DATA, name + ".7z"))
                self.assertEqual(len([e for e in rd.entries if not e.is_dir]), len(make_fixtures.tree()))
                with self.assertRaises(usb_docs.ArchiveError) as cm:
                    rd.extract(None, self.dest(name))
                self.assertIn(word, str(cm.exception))

    def test_encrypted_archives_ask_for_a_password_we_never_use(self):
        for name in ("enc_data", "enc_header"):
            with self.subTest(name), self.assertRaises(usb_docs.NeedPassword):
                usb_docs.open_archive(os.path.join(DATA, name + ".7z"))

    def test_the_viewer_treats_7z_as_an_archive(self):
        self.assertEqual(usb_docs.kind_of("x.7z"), "archive")

    def test_cancelling_leaves_no_half_written_file(self):
        rd = usb_docs.open_archive(os.path.join(DATA, "lzma2.7z"))
        out = self.dest()
        with self.assertRaises(usb_docs.ArchiveError) as cm:
            rd.extract(["big.txt"], out, cancelled=lambda: True)
        self.assertEqual(str(cm.exception), "cancelled")
        self.assertFalse(os.path.exists(os.path.join(out, "big.txt")))


class Damaged(Base):
    def test_not_a_7z_file(self):
        for data in (b"", b"PK\x03\x04" + b"0" * 100, b"7z\xbc\xaf\x27\x1c" + b"\x00" * 10, os.urandom(500)):
            with self.assertRaises(usb_docs.ArchiveError):
                usb_docs.open_archive(self.path("bad.7z", data))

    def test_truncated_archive(self):
        whole = open(os.path.join(DATA, "lzma2.7z"), "rb").read()
        for cut in (20, 100, len(whole) // 2, len(whole) - 5):
            with self.assertRaises(usb_docs.ArchiveError):
                usb_docs.open_archive(self.path("t.7z", whole[:cut]))

    def test_damaged_header(self):
        whole = bytearray(open(os.path.join(DATA, "lzma2.7z"), "rb").read())
        whole[-10] ^= 0xFF          # inside the packed header: its checksum fails
        with self.assertRaises(usb_docs.ArchiveError):
            usb_docs.open_archive(self.path("h.7z", bytes(whole)))

    def test_a_flipped_byte_in_the_data_is_caught_and_never_left_on_disk(self):
        good = make_fixtures.tree()
        for name in ("copy", "lzma2", "bzip2", "deflate", "bcj_lzma2"):
            with self.subTest(name):
                whole = bytearray(open(os.path.join(DATA, name + ".7z"), "rb").read())
                whole[START_OF_DATA + 700] ^= 0x55
                rd = usb_docs.open_archive(self.path(name + ".7z", bytes(whole)))
                out = self.dest(name)
                with self.assertRaises(usb_docs.ArchiveError):
                    rd.extract(None, out)
                for rel, data in good.items():      # whatever is on disk is a complete, correct file
                    p = os.path.join(out, *rel.split("/"))
                    if os.path.exists(p) and data:
                        with open(p, "rb") as f:
                            self.assertEqual(f.read(), data, rel)

    def test_an_empty_archive(self):
        rd = usb_docs.open_archive(self.path("e.7z", sign(b"")))
        self.assertEqual(rd.entries, [])

    def test_absurd_claims_in_the_header_are_refused(self):
        huge_files = sign(b"\x01\x05" + num(10 ** 12) + b"\x00\x00")
        with self.assertRaises(usb_docs.ArchiveError):
            usb_docs.open_archive(self.path("a.7z", huge_files))
        huge_coders = sign(b"\x01\x04\x07\x0b" + num(1) + b"\x00" + num(10 ** 9) + b"\x00")
        with self.assertRaises(usb_docs.ArchiveError):
            usb_docs.open_archive(self.path("b.7z", huge_coders))

    def test_data_shorter_than_the_header_says(self):
        whole = build_7z([("a.txt", b"x" * 1000)])
        broken = build_7z([("a.txt", b"x" * 1000)], packed=b"x" * 10)
        self.assertNotEqual(whole, broken)
        rd = usb_docs.open_archive(self.path("s.7z", broken))
        with self.assertRaises(usb_docs.ArchiveError):
            rd.extract(None, self.dest())

    def test_a_huge_dictionary_claim_is_capped_to_the_data(self):
        self.assertEqual(usb_7z._dict(0xFFFFFFFF, 1000), 4096)
        self.assertEqual(usb_7z._dict(1 << 30, 1 << 20), 1 << 20)
        data = b"hello world " * 200
        packed = lzma.compress(data, format=lzma.FORMAT_RAW, filters=[{"id": lzma.FILTER_LZMA2, "dict_size": 1 << 16}])
        arc = build_7z([("a.txt", data)], coder=(usb_7z.M_LZMA2, b"\x28"), packed=packed)     # props 0x28: "4 GB dictionary"
        rd = usb_docs.open_archive(self.path("d.7z", arc))
        self.assertEqual(rd.extract(None, self.dest()), 1)
        with open(os.path.join(self.dest(), "a.txt"), "rb") as f:
            self.assertEqual(f.read(), data)


START_OF_DATA = usb_7z.START


class Hostile(Base):
    def test_paths_that_climb_out_of_the_folder_are_skipped(self):
        arc = build_7z([("../evil.txt", b"x"), ("ok.txt", b"fine"), ("a/../../evil2.txt", b"y"), ("..\\evil3.txt", b"z")])
        rd = usb_docs.open_archive(self.path("p.7z", arc))
        out = self.dest("inside")
        n = rd.extract(None, out)
        self.assertEqual(n, 1)
        self.assertEqual(rd.skipped, 3)
        self.assertEqual(sorted(os.listdir(self.tmp.name)), ["inside", "p.7z"])
        self.assertEqual(os.listdir(out), ["ok.txt"])

    def test_links_are_never_extracted(self):
        link = (0o120777 << 16) | 0x8000
        arc = build_7z([("link", b"/etc/passwd"), ("real.txt", b"data")], attrs={"link": link})
        rd = usb_docs.open_archive(self.path("l.7z", arc))
        out = self.dest()
        self.assertEqual(rd.extract(None, out), 1)
        self.assertEqual(rd.skipped, 1)
        self.assertEqual(os.listdir(out), ["real.txt"])

    def test_windows_reparse_points_are_not_extracted(self):
        arc = build_7z([("junction", b"x"), ("real.txt", b"data")], attrs={"junction": 0x400})
        rd = usb_docs.open_archive(self.path("j.7z", arc))
        self.assertEqual(rd.extract(None, self.dest()), 1)


class HandBuilt(Base):
    def test_empty_files_and_folders_without_any_data(self):
        arc = build_7z([("d", None), ("d/e.txt", b"")])
        rd = usb_docs.open_archive(self.path("e.7z", arc))
        self.assertEqual([(e.path, e.is_dir) for e in rd.entries], [("d", True), ("d/e.txt", False)])
        self.assertEqual(rd.extract(None, self.dest()), 1)
        self.assertEqual(os.path.getsize(os.path.join(self.dest(), "d", "e.txt")), 0)

    def test_files_that_cross_the_one_megabyte_unpacking_pieces(self):
        rnd = random.Random(1)
        files = [("one.bin", rnd.randbytes(1_500_000)), ("tiny.txt", b"0123456789"), ("two.bin", rnd.randbytes(1_100_000)),
                 ("three.txt", b"end")]
        stream = b"".join(d for _n, d in files)
        packed = lzma.compress(stream, format=lzma.FORMAT_RAW, filters=[{"id": lzma.FILTER_LZMA2, "preset": 1}])
        arc = build_7z(files, coder=(usb_7z.M_LZMA2, b"\x18"), packed=packed)
        rd = usb_docs.open_archive(self.path("m.7z", arc))
        self.assertEqual(rd.extract(None, self.dest()), 4)
        for n, d in files:
            with open(os.path.join(self.dest(), n), "rb") as f:
                self.assertEqual(f.read(), d, n)
        out2 = self.dest("only")                         # skipping the big files in front still lands on the right bytes
        self.assertEqual(rd.extract(["tiny.txt", "three.txt"], out2), 2)
        with open(os.path.join(out2, "tiny.txt"), "rb") as f:
            self.assertEqual(f.read(), b"0123456789")

    def test_names_with_backslashes_become_folders(self):
        arc = build_7z([("dir\\inner.txt", b"x")])
        rd = usb_docs.open_archive(self.path("b.7z", arc))
        self.assertEqual(rd.entries[0].path, "dir/inner.txt")
        rd.extract(None, self.dest())
        self.assertTrue(os.path.isfile(os.path.join(self.dest(), "dir", "inner.txt")))


class BuildsWithNuitka(unittest.TestCase):
    def test_no_memoryview_is_built_from_a_constant(self):
        """Nuitka 4.3.3 crashes ("Problem cloning node", ExpressionBuiltinsMemoryviewCall) when it optimises memoryview(b"")."""
        import re
        for f in sorted(os.listdir(ROOT)):
            if f.endswith(".py"):
                with open(os.path.join(ROOT, f), encoding="utf-8") as fh:
                    self.assertIsNone(re.search(r"memoryview\(\s*b?[\"']", fh.read()), f)


if __name__ == "__main__":
    unittest.main()
