# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""Data-layer and scanner tests (standard library only).   Run from the program folder:   python -m unittest discover -s tests

`usb_service.Service` is called directly, exactly as the window calls it: there is no HTTP layer any more."""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import usb_core  # noqa: E402
import usb_extra  # noqa: E402
import usb_service  # noqa: E402


def write(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


class ServiceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="usbl_test_")
        cls.drive = os.path.join(cls.tmp, "drive")
        cls.pc = os.path.join(cls.tmp, "pc")
        write(os.path.join(cls.drive, "launcher.json"), json.dumps({"pc_folder": cls.pc}).encode())
        write(os.path.join(cls.drive, "Docs", "notes.txt"), b"the quick marmalade fox")
        write(os.path.join(cls.drive, "Docs", "big.bin"), b"0123456789" * 100)
        write(os.path.join(cls.drive, "Music", "a.mp3"), b"ID3" + b"\0" * 200)
        write(os.path.join(cls.drive, "Pictures", "thumbs", "t.jpg"), b"\xff\xd8" + b"0" * 50)
        write(os.path.join(cls.drive, "Pictures", "p.heic"), b"heic")
        write(os.path.join(cls.drive, "proj", "node_modules", "m.js"), b"x")
        cls.core = usb_core.Core(cls.drive)
        cls.core.load_config()
        cls.core.rescan(force=True, wait=True)
        cls.svc = usb_service.Service(cls.core)
        cls.svc._after_scan()                      # what the program does once the first scan is done (starts the text index)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def listed(self, rel, want, seconds=5):
        """Wait (the scan after a change runs in the background) until `rel` is listed / not listed."""
        end = time.time() + seconds
        while time.time() < end:
            if (rel in {i.rel for i in self.core.items}) == want:
                return True
            time.sleep(0.1)
        return False

    # -- paths cannot escape the drive ------------------------------------------------ #
    def test_item_rejects_paths_that_escape(self):
        for rel in ("../../etc/passwd", "Docs/../../x", "/etc/passwd", "C:/Windows/win.ini", "", "Docs/does-not-exist.txt"):
            with self.assertRaises(usb_service.ServiceError, msg=rel):
                self.svc.item(rel)
        self.assertEqual(self.svc.item("Docs/notes.txt").name, "notes.txt")

    def test_rename_cannot_leave_the_folder(self):
        for bad in ("../evil.txt", "..\\evil.txt", "a/b.txt", "con.txt"):
            with self.assertRaises(usb_service.ServiceError, msg=bad):
                self.svc.do_rename("Docs/notes.txt", bad, False)
        self.assertTrue(os.path.isfile(os.path.join(self.drive, "Docs", "notes.txt")))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "evil.txt")))

    # -- what is listed ------------------------------------------------------------------ #
    def test_skipped_by_default(self):
        rels = {i.rel for i in self.core.items}
        self.assertIn("Docs/notes.txt", rels)
        for bad in ("Pictures/thumbs/t.jpg", "Pictures/p.heic", "proj/node_modules/m.js"):
            self.assertNotIn(bad, rels)
        self.assertGreaterEqual(sum(self.core.scan_info["skipped"].values()), 3)

    def test_hide_and_unhide(self):
        write(os.path.join(self.drive, "Docs", "secret.txt"), b"s")
        self.core.rescan(force=True, wait=True)
        self.assertTrue(self.listed("Docs/secret.txt", True))
        self.core.hide_rel("Docs/secret.txt")
        self.assertTrue(self.listed("Docs/secret.txt", False))
        self.core.unhide("Docs/secret.txt")
        self.assertTrue(self.listed("Docs/secret.txt", True))

    # -- adding, copying, searching -------------------------------------------------------- #
    def test_dropped_files_never_overwrite_and_stay_in_the_inbox(self):
        inbox = usb_extra.inbox_folder(self.core.cfg, self.svc.files_root(), "Inbox", False, lambda n: "Other")
        self.assertEqual(os.path.normpath(inbox), os.path.normpath(os.path.join(self.svc.files_root(), "Inbox")))
        os.makedirs(inbox, exist_ok=True)
        write(os.path.join(inbox, "hello.txt"), b"first")
        second = usb_extra.unique_path(inbox, "hello.txt")
        self.assertNotEqual(os.path.basename(second), "hello.txt")
        self.assertEqual(os.path.dirname(second), inbox)

    def test_copy_to_pc_and_search(self):
        self.svc.do_copy(["Docs/notes.txt"], False)
        for _ in range(50):
            jobs = self.svc.jobs.listing()
            if jobs and jobs[-1]["state"] != "running":
                break
            time.sleep(0.1)
        self.assertEqual(jobs[-1]["state"], "done")
        self.assertTrue(os.path.isfile(os.path.join(self.pc, "notes.txt")))
        if self.svc.tindex is None or not self.svc.tindex.ok:
            self.skipTest("this Python's SQLite has no full-text search")
        for _ in range(50):                                   # the text index fills in the background
            hits = self.svc.tindex.search("marmalade")
            if hits:
                break
            time.sleep(0.1)
        self.assertEqual(hits[0][0], "Docs/notes.txt")

    def test_trash_and_restore(self):
        write(os.path.join(self.drive, "Docs", "temp.txt"), b"bye")
        self.core.rescan(force=True, wait=True)
        r = self.svc.do_trash(["Docs/temp.txt"])
        self.assertEqual(len(r["ids"]), 1)
        self.assertFalse(os.path.exists(os.path.join(self.drive, "Docs", "temp.txt")))
        self.svc.do_restore(r["ids"])
        self.assertTrue(os.path.exists(os.path.join(self.drive, "Docs", "temp.txt")))


class DupHiderTest(unittest.TestCase):
    def test_identical_files_listed_once(self):
        tmp = tempfile.mkdtemp(prefix="usbl_dup_")
        try:
            same, other = b"a" * 5000, b"a" * 4990 + b"different"      # same size and same start, different content
            write(os.path.join(tmp, "Docs", "a.txt"), same)
            write(os.path.join(tmp, "Docs2", "a copy.txt"), same)
            write(os.path.join(tmp, "Docs", "b.txt"), other)
            old = time.time() - 9999
            os.utime(os.path.join(tmp, "Docs", "a.txt"), (old, old))
            c = usb_core.Core(tmp)
            c.load_config()
            c.rescan(force=True, wait=True)
            d = usb_extra.DupHider(c, os.path.join(c.data_dir, "dupcache.json"))
            d.request()
            for _ in range(100):
                if not d.busy:
                    break
                time.sleep(0.05)
            self.assertEqual(d.hidden(), ["Docs2/a copy.txt"])           # the oldest copy stays, b.txt is not a duplicate
            c.lib.update("Docs2/a copy.txt", fav=1)
            self.assertEqual(d.hidden(), ["Docs/a.txt"])                  # a favourite is never hidden
            self.assertTrue(os.path.exists(os.path.join(c.data_dir, "dupcache.json")))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
