# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""Rebuilds the *.7z fixtures in this folder with the real 7-Zip (`7z` on the PATH):  python tests/data/make_fixtures.py
The tests compare what usb_7z.py reads from them against tree() below, so changing tree() means rebuilding them."""
import os
import random
import shutil
import subprocess
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))


def tree() -> dict[str, bytes]:
    """The files in every fixture (a folder `empty_dir` and an empty file are in there too: see DIRS)."""
    rnd = random.Random(7)
    exe = bytearray()
    for i in range(300):
        exe += bytes([0xE8, i & 255, (i >> 8) & 255, 0, 0, 0x90, 0x55, 0x8B])
    return {
        "hello.txt": b"Hello, 7z!\n" * 20,
        "empty.txt": b"",
        "big.txt": "".join(f"line {i} of some text that repeats {i % 7}\n" for i in range(1500)).encode(),
        "sub/data.bin": bytes(rnd.randrange(256) for _ in range(2000)),
        "sub/prog.exe": bytes(exe),
        "sub/table.dat": bytes((i * 3) & 255 for i in range(4000)),
        "sub/deep/ünï-çode 文件.txt": "unicode name\n".encode() * 10,
    }


DIRS = {"empty_dir", "sub", "sub/deep"}

METHODS = {
    "lzma2": ["-m0=LZMA2"],
    "lzma1": ["-m0=LZMA"],
    "nonsolid": ["-m0=LZMA2", "-ms=off"],
    "bcj_lzma2": ["-m0=BCJ", "-m1=LZMA2"],
    "delta_lzma2": ["-m0=Delta:4", "-m1=LZMA2"],
    "bzip2": ["-m0=BZip2"],
    "deflate": ["-m0=Deflate"],
    "copy": ["-m0=Copy"],
    "plainheader": ["-m0=LZMA2", "-mhc=off"],
    "ppmd": ["-m0=PPMd"],
    "bcj2": ["-m0=BCJ2", "-m1=LZMA", "-m2=LZMA", "-m3=LZMA", "-mb0:1", "-mb0s1:2", "-mb0s2:3"],
    "enc_data": ["-m0=LZMA2", "-psecret"],
    "enc_header": ["-m0=LZMA2", "-psecret", "-mhe=on"],
}


def main() -> None:
    seven = shutil.which("7z") or shutil.which("7za") or shutil.which("7zz")
    if not seven:
        raise SystemExit("needs the 7z program (7-Zip) on the PATH")
    with tempfile.TemporaryDirectory() as d:
        for rel, data in tree().items():
            p = os.path.join(d, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(data)
        for rel in DIRS:
            os.makedirs(os.path.join(d, rel), exist_ok=True)
        for name, args in METHODS.items():
            out = os.path.join(HERE, name + ".7z")
            if os.path.exists(out):
                os.unlink(out)
            subprocess.run([seven, "a", "-bd", "-y", *args, out, "."], cwd=d, check=True, stdout=subprocess.DEVNULL)
            print(name, os.path.getsize(out))


if __name__ == "__main__":
    main()
