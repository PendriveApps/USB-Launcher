# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""The program shell in usb_native.py: tray menu, now-playing entries, window commands, the one-instance control socket and the
listing. (The Windows-only hotkey and drive-icon code cannot run here; tests/test_legal.py runs pyflakes over it instead.)"""
import contextlib
import io
import os
import queue
import shutil
import sys
import tempfile
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import usb_core  # noqa: E402
import usb_native  # noqa: E402


class ShellTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="usbl_shell_")
        os.makedirs(os.path.join(self.tmp, "Tools"))
        open(os.path.join(self.tmp, "Tools", "run.sh" if not usb_core.IS_WIN else "run.bat"), "w").write("echo hi\n")
        open(os.path.join(self.tmp, "notes.txt"), "w").write("hi")
        self.core = usb_core.Core(self.tmp, main_file=os.path.join(self.tmp, "usb_native.py"))
        self.core.load_config()
        self.core.rescan(force=True, wait=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def labels(self, items):
        return [str(getattr(i, "text", "")) for i in items]

    def test_window_commands_go_to_the_tk_thread_queue(self):
        shell = usb_native.Shell(self.core, False)
        shell.open()
        shell.open(True)
        shell.quit()
        self.assertEqual([shell.cmds.get_nowait() for _ in range(3)], ["show", "search", "quit"])

    def test_tray_menu_has_the_expected_entries(self):
        shell = usb_native.Shell(self.core, False)
        names = self.labels(shell._build_menu())
        self.assertEqual(names[0], "Open launcher")
        for want in ("Search…", "Rescan drive", "Open drive folder", "Eject drive", "Edit config", "Quit"):
            self.assertIn(want, names)
        self.assertTrue(any(n.startswith("Tools (") for n in names), names)

    def test_now_playing_entries_appear_only_while_a_song_is_loaded(self):
        shell = usb_native.Shell(self.core, False)
        self.assertEqual(shell._now_playing_menu(), [])
        shell.app = types.SimpleNamespace(player=types.SimpleNamespace(cur=types.SimpleNamespace(name="Song & Dance"), paused=False))
        items = shell._now_playing_menu()
        names = self.labels(items)
        self.assertEqual(names[0], "♪ Song && Dance")
        self.assertEqual(names[1:5], ["Pause", "Next song", "Previous song", "Stop music"])
        shell.app.player.paused = True
        self.assertEqual(self.labels(shell._now_playing_menu())[:2], ["❚❚ Song && Dance", "Play"])
        self.assertEqual(self.labels(shell._build_menu())[:5], self.labels(shell._now_playing_menu())[:5])

    def test_hotkeys_do_nothing_off_windows(self):
        shell = usb_native.Shell(self.core, False)
        self.assertIsNone(shell.start_hotkey())
        self.assertEqual(shell.hotkey_tid, 0)

    def test_second_start_can_talk_to_the_first(self):
        q = queue.Queue()
        control = usb_native.Control(self.core, q)
        control.write_info()
        try:
            self.assertTrue(os.path.isfile(usb_native.instance_file(self.core)))
            self.assertTrue(usb_native.send_command(self.core, "show"))
            self.assertEqual(q.get(timeout=2), "show")
            info = usb_core.read_json(usb_native.instance_file(self.core), {})
            self.assertEqual(info["port"], control.port)
            usb_core.write_json(usb_native.instance_file(self.core), dict(info, token="wrong"))
            self.assertFalse(usb_native.send_command(self.core, "quit"))      # a wrong token is ignored
            self.assertTrue(q.empty())
        finally:
            control.stop()
        self.assertFalse(os.path.exists(usb_native.instance_file(self.core)))
        self.assertFalse(usb_native.send_command(self.core, "show"))          # nobody is listening any more

    def test_listing_prints_what_was_found(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            usb_native.print_listing(self.core, False)
        out = buf.getvalue()
        self.assertIn("run.", out)
        self.assertIn("notes.txt", out)
        self.assertIn("items total", out)

    def test_log_writes_inside_the_drive_data_folder(self):
        os.makedirs(self.core.data_dir, exist_ok=True)
        old = usb_native.LOG_PATH
        usb_native.LOG_PATH = os.path.join(self.core.data_dir, "launcher.log")
        try:
            usb_native.log("hello from the test")
        finally:
            usb_native.LOG_PATH = old
        self.assertIn("hello from the test", open(os.path.join(self.core.data_dir, "launcher.log"), encoding="utf-8").read())


if __name__ == "__main__":
    unittest.main()
