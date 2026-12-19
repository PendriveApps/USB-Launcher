# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""GUI regression checks (need a display; skipped without one, e.g. run under xvfb-run on Linux).

* typing in the search box must keep the keyboard focus there while the results are redrawn
* the video viewer has previous / next arrows on the picture, hidden at the ends of the list
"""
import os
import sys
import tempfile
import time
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def pump(app, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.root.update()
        time.sleep(0.01)


class GuiRegressions(unittest.TestCase):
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
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        os.makedirs(os.path.join(d, "Movies"))
        for n in ("a.mp4", "b.mp4", "c.mp4", "abc notes.txt"):
            open(os.path.join(d, "Movies" if n.endswith("mp4") else "", n), "wb").write(b"x")
        core = usb_core.Core(d, main_file=os.path.join(d, "usb_native.py"))
        core.rescan()
        self.app = nat_app.App(core, usb_service.Service(core), shell=None)
        self.app.show()
        pump(self.app, 0.3)

    def tearDown(self):
        try:
            self.app.quit()
        finally:
            self.tmp.cleanup()

    def test_search_keeps_focus_while_typing(self):
        app, e = self.app, self.app.search_entry
        e.focus_force()
        pump(app, 0.2)
        self.assertIs(app.root.focus_get(), e, "could not focus the search box in this environment")
        for ch in "abc":
            e.insert("end", ch)                     # same path as a keystroke: StringVar trace -> delayed search -> render
            pump(app, 0.6)                          # longer than the 240 ms search delay
            self.assertIs(app.root.focus_get(), e, f"search box lost focus after typing {ch!r}")
        self.assertEqual(app.search_var.get(), "abc")
        self.assertEqual(app.seg, ("search", "abc"))

    def test_clearing_search_keeps_focus_and_leaves_results(self):
        app, e = self.app, self.app.search_entry
        e.focus_force()
        pump(app, 0.2)
        e.insert("end", "a")
        pump(app, 0.6)
        e.delete(0, "end")
        pump(app, 0.6)
        self.assertIs(app.root.focus_get(), e)
        self.assertNotEqual(app.seg[0], "search")

    def test_normal_navigation_still_focuses_the_page(self):
        app = self.app
        app.go("files")
        pump(app, 0.2)
        self.assertIs(app.root.focus_get(), app.surface.cv)

    def _viewer(self, index):
        import nat_viewers
        lst = self.app.data.items_of("Movies")
        self.assertEqual(len(lst), 3)
        v = nat_viewers.VideoViewer(self.app, lst, index)
        pump(self.app, 0.3)
        return v

    def test_video_arrows_hide_at_the_ends(self):
        for index, want in ((0, 1), (1, 2), (2, 1)):
            v = self._viewer(index)
            self.assertEqual(len(v.cv.find_withtag("nav")), want, f"video {index}")
            v.close()

    def test_video_arrow_click_steps_and_centre_click_does_not(self):
        v = self._viewer(1)
        w = v.cv.winfo_width()
        toggled = []
        v.toggle = lambda: toggled.append(1)
        v._click(types.SimpleNamespace(x=10, y=50))
        self.assertEqual(v.i, 0)
        v._click(types.SimpleNamespace(x=10, y=50))          # already first: nothing happens
        self.assertEqual(v.i, 0)
        v._click(types.SimpleNamespace(x=w - 10, y=50))
        self.assertEqual(v.i, 1)
        self.assertEqual(toggled, [])
        v._click(types.SimpleNamespace(x=w // 2, y=50))
        self.assertEqual(toggled, [1])
        v.close()


if __name__ == "__main__":
    unittest.main()
