# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""The README must describe the program that is actually here: the menu items, buttons and settings it names have to exist in the
code, and its file table has to list exactly the source files there are."""
import glob
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return f.read()


class Readme(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.readme = read("README.md")
        cls.code = "\n".join(read(os.path.basename(f)) for f in glob.glob(os.path.join(ROOT, "*.py")))

    def test_every_menu_item_and_button_it_names_exists(self):
        labels = set()
        for m in re.finditer(r"☰\s*→\s*\*?([^*\n`.;,)(]{3,60}?)(?:…|\.\.\.)?\*?(?=[\s.,;)]|$)", self.readme):
            labels.add(m.group(1).strip().strip("*"))
        for m in re.finditer(r"(?<!\*)\*([A-Z][^*\n]{2,50}?)\*(?!\*)", self.readme):
            labels.add(m.group(1).strip().rstrip("…").rstrip("."))
        low = self.code.lower()
        missing = [lab for lab in sorted(labels) if len(lab) >= 4 and lab.lower().replace("…", "").replace("...", "").strip() not in low]
        self.assertEqual(missing, [], "the README names things the code does not contain")

    def test_every_setting_in_the_table_is_used(self):
        keys = {k for row in re.findall(r"^\| ((?:`[a-z_]+`(?:, )?)+) \|", self.readme, re.M) for k in re.findall(r"`([a-z_]+)`", row)}
        self.assertTrue(keys, "found no settings table")
        unused = sorted(k for k in keys if k not in self.code)
        self.assertEqual(unused, [])

    def test_the_file_table_matches_the_source_files(self):
        table = self.readme.split("## Files", 1)[1].split("\n## ", 1)[0]
        named = set(re.findall(r"`(?:tools/)?([\w]+\.py)`", table))
        have = {os.path.basename(f) for f in glob.glob(os.path.join(ROOT, "*.py")) + glob.glob(os.path.join(ROOT, "tools", "*.py"))}
        self.assertEqual(sorted(named - have), [], "the README lists files that do not exist")
        self.assertEqual(sorted(have - named), [], "files missing from the README table")

    def test_the_example_config_is_valid_json_with_known_settings(self):
        import json
        data = json.loads(read("launcher.example.json"))
        unknown = sorted(k for k in data if k not in self.code and k not in self.readme)
        self.assertEqual(unknown, [])


if __name__ == "__main__":
    unittest.main()
