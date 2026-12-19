# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""The icon set: every icon the program asks for exists, is well formed, draws something at the sizes the program uses, and
nat_icons.py is exactly what tools/make_icons.py draws."""
import glob
import importlib.util
import os
import re
import sys
import unittest

from PIL import ImageChops, ImageStat

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import nat_icons  # noqa: E402
import nat_theme  # noqa: E402

NAMES = set("""add back box check close doc dock dots download edit eject file folder full grid heart heart0 image info list menu music
mute next open pause pin play prev queue refresh repeat repeat1 search shuffle slideshow star tool trash video volume zoomin""".split())


class Icons(unittest.TestCase):
    def test_the_set_is_complete(self):
        self.assertEqual(set(nat_icons.PATHS), NAMES)

    def test_every_icon_the_code_asks_for_exists(self):
        used = set()
        for f in glob.glob(os.path.join(ROOT, "nat_*.py")):
            with open(f, encoding="utf-8") as fh:
                used |= set(re.findall(r"\.icon\(\s*\"([a-z0-9]+)\"", fh.read()))
                fh.seek(0)
                used |= set(re.findall(r"icon_image\(\s*\"([a-z0-9]+)\"", fh.read()))
        self.assertTrue(used)
        self.assertEqual(sorted(used - NAMES), [])

    def test_paths_are_well_formed_and_inside_the_grid(self):
        for name, d in nat_icons.PATHS.items():
            subs = nat_theme.parse_path(d)
            self.assertTrue(subs, name)
            for sub in subs:
                self.assertGreaterEqual(len(sub), 3, name)
                for x, y in sub:
                    self.assertTrue(-0.2 <= x <= 24.2 and -0.2 <= y <= 24.2, (name, x, y))

    def test_each_icon_draws_a_sensible_amount_of_ink_at_every_size(self):
        for name in sorted(NAMES):
            for size in (14, 16, 20, 24, 34, 48):
                im = nat_theme.icon_image(name, size, "#000000")
                self.assertEqual(im.size, (size, size))
                ink = ImageStat.Stat(im.split()[3]).mean[0] / 255.0
                self.assertTrue(0.04 <= ink <= 0.75, (name, size, round(ink, 3)))

    def test_prev_is_the_mirror_of_next(self):
        a = nat_theme.icon_image("next", 48, "#000000").split()[3].transpose(0)       # 0 = FLIP_LEFT_RIGHT
        b = nat_theme.icon_image("prev", 48, "#000000").split()[3]
        self.assertLess(ImageStat.Stat(ImageChops.difference(a, b)).mean[0] / 255.0, 0.01)

    def test_the_file_is_what_the_generator_draws(self):
        if importlib.util.find_spec("shapely") is None:
            self.skipTest("shapely is not installed (only tools/make_icons.py needs it)")
        spec = importlib.util.spec_from_file_location("make_icons", os.path.join(ROOT, "tools", "make_icons.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with open(os.path.join(ROOT, "nat_icons.py"), encoding="utf-8") as f:
            self.assertEqual(f.read(), mod.module_text(mod.generate()), "run: python tools/make_icons.py")


if __name__ == "__main__":
    unittest.main()
