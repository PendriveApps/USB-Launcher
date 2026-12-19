# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""Headless checks for the native interface: pure-logic parts always, Tk parts only when a display exists."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class Logic(unittest.TestCase):
    def test_svg_icons_rasterise(self):
        import nat_icons
        import nat_theme
        for name in nat_icons.PATHS:
            im = nat_theme.icon_image(name, 24, "#ffffff")
            self.assertEqual(im.size, (24, 24))
            self.assertGreater(im.getchannel("A").getbbox() is not None, 0, name)

    def test_human_size(self):
        import nat_data
        self.assertEqual(nat_data.human_size(0), "0 B")
        self.assertIn("MB", nat_data.human_size(5 * 1024 * 1024))

    def test_ffmpeg_probe_parser(self):
        import nat_player
        self.assertTrue(hasattr(nat_player, "probe"))


class Window(unittest.TestCase):
    def setUp(self):
        try:
            import tkinter
            r = tkinter.Tk()
            r.destroy()
        except Exception:
            self.skipTest("no display")

    def test_app_starts_and_renders_every_tab(self):
        import tempfile
        import usb_core
        import nat_app
        import usb_service
        os.environ["USBL_NULL_AUDIO"] = "1"
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "a.txt"), "w").write("hello")
            core = usb_core.Core(d, main_file=os.path.join(d, "usb_native.py"))
            core.rescan()
            app = nat_app.App(core, usb_service.Service(core), shell=None)
            try:
                for seg in ("tools", "files", "photos", "videos", "music", "docs"):
                    app.go(seg)
                    app.root.update()
            finally:
                app.quit()


if __name__ == "__main__":
    unittest.main()
