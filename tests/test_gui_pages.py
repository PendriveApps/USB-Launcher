# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""Visit every page of the real window on a drive with real pictures, sound, documents and an archive, and call the data layer
behind them. Any exception Tk would otherwise swallow in a callback fails the test. Needs a display (xvfb-run on Linux)."""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
import wave
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def pump(app, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.root.update()
        time.sleep(0.01)


def build_drive(d):
    from PIL import Image
    os.makedirs(os.path.join(d, "Pictures"))
    os.makedirs(os.path.join(d, "Music"))
    os.makedirs(os.path.join(d, "Movies"))
    os.makedirs(os.path.join(d, "Docs"))
    os.makedirs(os.path.join(d, "Tools"))
    with open(os.path.join(d, "launcher.json"), "w") as f:
        json.dump({"min_photo_kb": 0}, f)
    for n, col in (("red.png", "red"), ("blue.png", "blue")):
        Image.new("RGB", (120, 80), col).save(os.path.join(d, "Pictures", n))
    with wave.open(os.path.join(d, "Music", "tone.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\x00\x10" * 8000)
    for n in ("a.mp4", "b.mp4"):
        open(os.path.join(d, "Movies", n), "wb").write(b"x" * 100)
    open(os.path.join(d, "Docs", "readme.md"), "w").write("# Title\n\nSome **bold** text and `code`.\n")
    open(os.path.join(d, "Docs", "data.csv"), "w").write("a,b\n1,2\n3,4\n")
    open(os.path.join(d, "Docs", "x.json"), "w").write('{"k": [1, 2, 3]}')
    open(os.path.join(d, "Docs", "note.txt"), "w").write("a note about marmalade")
    with zipfile.ZipFile(os.path.join(d, "Docs", "bundle.zip"), "w") as z:
        z.writestr("inside/hello.txt", "hello from the archive")
    open(os.path.join(d, "Tools", "run.bat"), "w").write("@echo off\n")
    open(os.path.join(d, "Docs", "same1.txt"), "w").write("identical content " * 400)
    open(os.path.join(d, "Docs", "same2.txt"), "w").write("identical content " * 400)


class GuiPages(unittest.TestCase):
    def setUp(self):
        try:
            import tkinter
            tkinter.Tk().destroy()
        except Exception:
            self.skipTest("no display")
        import nat_app
        import usb_core
        import usb_service
        os.environ["USBL_NULL_AUDIO"] = "1"
        self.tmp = tempfile.mkdtemp(prefix="usbl_pages_")
        build_drive(self.tmp)
        core = usb_core.Core(self.tmp, main_file=os.path.join(self.tmp, "usb_native.py"))
        core.load_config()
        core.rescan(force=True, wait=True)
        self.errors = []
        self.app = nat_app.App(core, usb_service.Service(core), shell=None)
        self.app.root.report_callback_exception = lambda *a: self.errors.append(a)
        self.app.show()
        pump(self.app, 0.4)

    def tearDown(self):
        try:
            self.app.quit()
        finally:
            shutil.rmtree(self.tmp, ignore_errors=True)

    def test_every_page_renders_without_errors(self):
        app = self.app
        for seg in (("tools",), ("files",), ("files", "Docs"), ("photos",), ("videos",), ("music",), ("docs",), ("search", "note")):
            app.go(*seg)
            pump(app, 0.5)
            self.assertEqual(app.seg, tuple(seg))
        self.assertEqual(self.errors, [])

    def test_listings_and_properties(self):
        s = self.app.svc
        root = s.dir_listing("")
        self.assertTrue(root)
        docs = s.dir_listing("Docs")
        self.assertIn("readme.md", json.dumps(docs))
        p = s.props("Docs/note.txt")
        self.assertEqual(p.get("name", "note.txt"), "note.txt")
        self.assertEqual(s.docext()[".md"], "markdown")
        self.assertEqual(s.docext()[".pdf"], "pdf")

    def test_documents_open_as_the_right_kind(self):
        s = self.app.svc
        want = {"Docs/readme.md": "markdown", "Docs/data.csv": "table", "Docs/x.json": "json", "Docs/note.txt": "text",
                "Docs/bundle.zip": "archive"}
        for rel, kind in want.items():
            d = s.doc(rel, False, 0)
            self.assertEqual(d["kind"], kind, rel)
        self.assertIn("hello from the archive", open(s.archive_file("Docs/bundle.zip", "inside/hello.txt")[0]).read())

    def test_archive_extract_goes_to_a_new_sibling_folder(self):
        r = self.app.svc.archive_extract("Docs/bundle.zip", None)
        self.assertEqual(r["count"], 1)
        self.assertEqual(r["folder"], "Docs/bundle (extracted)")
        with open(os.path.join(self.tmp, "Docs", "bundle (extracted)", "inside", "hello.txt")) as f:
            self.assertEqual(f.read(), "hello from the archive")

    def test_archive_entries_cannot_write_outside_the_extraction_folder(self):
        with zipfile.ZipFile(os.path.join(self.tmp, "Docs", "evil.zip"), "w") as z:
            z.writestr("../../escape.txt", "nope")
            z.writestr("..\\..\\escape2.txt", "nope")
            z.writestr("fine.txt", "ok")
        self.app.core.rescan(force=True, wait=True)
        try:
            self.app.svc.archive_extract("Docs/evil.zip", None)
        except Exception:
            pass                                    # refusing the whole archive is also acceptable
        for outside in (os.path.join(self.tmp, "escape.txt"), os.path.join(self.tmp, "Docs", "escape.txt"),
                        os.path.join(self.tmp, "escape2.txt"), os.path.join(self.tmp, "Docs", "escape2.txt"),
                        os.path.join(os.path.dirname(self.tmp), "escape.txt")):
            self.assertFalse(os.path.exists(outside), outside)

    def test_duplicates_are_found_in_the_background(self):
        s = self.app.svc
        s.dup_start()
        for _ in range(100):
            st = s.dup_state()
            if st.get("state") == "done":
                break
            time.sleep(0.1)
        self.assertEqual(st.get("state"), "done")
        names = {os.path.basename(r[0]) for g in st["groups"] for r in g}
        self.assertTrue({"same1.txt", "same2.txt"} <= names, names)


if __name__ == "__main__":
    unittest.main()
