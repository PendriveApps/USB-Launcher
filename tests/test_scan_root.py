# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""Choosing where to scan from (menu: Scan from...): how the choice is written down, checked, saved and rescanned, what happens when the
folder is gone, the system-folder guard for a chosen drive root, the list of places, and the dialog itself."""
import json
import os
import sys
import tempfile
import time
import unittest
import unittest.mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import usb_core  # noqa: E402


def wait_scan(core, since, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if core.scan_rev > since and not core.scanning:
            return True
        time.sleep(0.02)
    return False


def remove_tree(path, seconds=5.0):
    """Delete a temporary folder. Windows refuses while any file in it is still open, and the window may be closing a picture it was
    reading a moment ago, so keep trying briefly."""
    import shutil
    end = time.time() + seconds
    while True:
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            return
        except OSError:
            if time.time() > end:
                shutil.rmtree(path, ignore_errors=True)
                return
            time.sleep(0.1)


def touch(path, text="x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


class Stick(unittest.TestCase):
    """A launcher folder (the "stick") with a file in it, and a separate folder elsewhere that is not under it."""
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(remove_tree, self.root)
        self.base = os.path.join(self.root, "stick", "Launcher")
        self.elsewhere = os.path.join(self.root, "pc", "Photos")
        touch(os.path.join(self.base, "Music", "song.mp3"))
        touch(os.path.join(self.base, "tool.sh"))
        touch(os.path.join(self.elsewhere, "holiday.jpg"))
        touch(os.path.join(self.root, "stick", "Docs", "letter.txt"))
        self.core = usb_core.Core(self.base, main_file=os.path.join(self.base, "usb_native.py"))
        self.notices = []
        self.core.notify_hook = lambda t, m: self.notices.append((t, m))
        self.core.rescan(wait=True)

    def names(self):
        return sorted(os.path.basename(i.path) for i in self.core.items)

    def config(self):
        with open(self.core.cfg_path, encoding="utf-8") as f:
            return json.load(f)

    def choose(self, path):
        before = self.core.scan_rev
        err = self.core.set_scan_root(path)
        if not err:
            self.assertTrue(wait_scan(self.core, before), "the rescan did not finish")
        return err


class HowItIsWrittenDown(unittest.TestCase):
    def test_posix_forms(self):
        v = lambda p, b: usb_core.scan_value(p, b, win=False)      # noqa: E731
        self.assertEqual(v("/media/s/Launcher", "/media/s/Launcher"), ".")
        self.assertEqual(v("/media/s/Launcher/Music", "/media/s/Launcher"), "Music")
        self.assertEqual(v("/media/s", "/media/s/Launcher"), "..")
        self.assertEqual(v("/", "/media/s/Launcher"), "../../..")
        self.assertEqual(v("/home/me/Pics", "/media/s/Launcher"), "/home/me/Pics")
        self.assertEqual(v("/media/s/Launcher/", "/media/s/Launcher"), ".")

    def test_windows_forms_keep_working_when_the_drive_letter_changes(self):
        v = lambda p, b: usb_core.scan_value(p, b, win=True)       # noqa: E731
        base = "D:\\Tools\\L"
        self.assertEqual(v("D:\\Tools\\L", base), ".")
        self.assertEqual(v("d:\\tools\\l\\Sub", base), "Sub")        # case does not matter on Windows
        self.assertEqual(v("D:\\Tools", base), "..")
        self.assertEqual(v("D:\\", base), "../..")                   # the whole drive, relative: moves with the stick
        self.assertEqual(v("D:\\Photos", base), "/Photos")           # "on whichever drive I'm on"
        self.assertEqual(v("E:\\Music", base), "E:/Music")           # another drive: has to be absolute
        self.assertEqual(v("E:\\", "E:\\"), ".")

    def test_what_is_written_resolves_back_to_the_same_folder(self):
        base = "/media/s/Launcher"
        for p in ("/media/s/Launcher", "/media/s/Launcher/Music", "/media/s", "/", "/home/me/Pics"):
            self.assertTrue(usb_core.same_path(usb_core.resolve_path(base, usb_core.scan_value(p, base, win=False)), p), p)


class Choosing(Stick):
    def test_a_folder_elsewhere_becomes_the_root_and_the_rescan_follows_by_itself(self):
        self.assertIn("song.mp3", self.names())
        self.assertEqual(self.choose(self.elsewhere), "")
        self.assertEqual(self.config()["scan"], [usb_core.scan_value(self.elsewhere, self.base)])
        self.assertEqual(self.names(), ["holiday.jpg"])
        self.assertEqual(len(self.core.cfg.scan_roots), 1)
        self.assertTrue(usb_core.same_path(self.core.cfg.scan_roots[0], self.elsewhere))

    def test_a_folder_under_the_launcher_is_saved_relative_so_the_stick_can_move(self):
        self.assertEqual(self.choose(os.path.join(self.base, "Music")), "")
        self.assertEqual(self.config()["scan"], ["Music"])
        self.assertEqual(self.names(), ["song.mp3"])

    def test_a_folder_above_the_launcher_is_saved_as_dotdot(self):
        self.assertEqual(self.choose(os.path.join(self.root, "stick")), "")
        self.assertEqual(self.config()["scan"], [".."])
        self.assertTrue({"song.mp3", "letter.txt"} <= set(self.names()))

    def test_it_replaces_a_list_of_folders_and_keeps_everything_else_in_the_config(self):
        with open(self.core.cfg_path, "w", encoding="utf-8") as f:
            json.dump({"scan": [".", "../Docs"], "max_files": 5000, "hidden": ["x"]}, f)
        self.core.load_config()
        self.assertEqual(len(self.core.cfg.scan_roots), 2)
        self.assertEqual(self.choose(self.elsewhere), "")
        cfg = self.config()
        self.assertEqual(cfg["scan"], [usb_core.scan_value(self.elsewhere, self.base)])
        self.assertEqual((cfg["max_files"], cfg["hidden"]), (5000, ["x"]))

    def test_choosing_the_current_root_again_is_fine(self):
        self.assertEqual(self.choose(self.base), "")
        self.assertEqual(self.config()["scan"], ["."])
        self.assertIn("song.mp3", self.names())

    def test_a_trailing_slash_or_dots_in_the_path_make_no_difference(self):
        self.assertEqual(self.choose(self.elsewhere + os.sep + ".." + os.sep + "Photos" + os.sep), "")
        self.assertEqual(self.config()["scan"], [usb_core.scan_value(self.elsewhere, self.base)])

    def test_what_is_rejected_leaves_the_config_alone(self):
        self.core.rescan(wait=True)
        with open(self.core.cfg_path, "w", encoding="utf-8") as f:
            json.dump({"scan": ["."]}, f)
        gone = os.path.join(self.root, "nothing-here")
        file_ = os.path.join(self.base, "tool.sh")
        for path, word in (("", "Choose"), ("   ", "Choose"), ("relative/dir", "full path"), (gone, "isn't there"), (file_, "file")):
            err = self.core.set_scan_root(path)
            self.assertIn(word, err, repr(path))
        self.assertEqual(self.config(), {"scan": ["."]})

    @unittest.skipIf(not hasattr(os, "geteuid") or os.geteuid() == 0, "root can read anything")
    def test_a_folder_that_may_not_be_read_is_refused(self):
        locked = os.path.join(self.root, "locked")
        os.makedirs(locked)
        os.chmod(locked, 0)
        self.addCleanup(os.chmod, locked, 0o700)
        self.assertIn("isn't allowed", self.core.set_scan_root(locked))

    @unittest.skipIf(sys.platform == "win32", "a $ in a Windows folder name is not an environment variable")
    def test_a_name_that_launcher_json_would_expand_as_a_variable_is_refused(self):
        weird = os.path.join(self.root, "pc", "a$BETAVAR")
        os.makedirs(weird)
        with unittest.mock.patch.dict(os.environ, {"BETAVAR": "zz"}):
            err = self.core.set_scan_root(weird)
        self.assertIn("$ or %", err)
        self.assertFalse(os.path.exists(self.core.cfg_path))               # nothing was written

    def test_a_config_that_cannot_be_written_is_reported_not_swallowed(self):
        if os.path.isfile(self.core.cfg_path):
            os.unlink(self.core.cfg_path)
        os.makedirs(self.core.cfg_path, exist_ok=True)           # a folder where the file should be: writing it fails
        err = self.core.set_scan_root(self.elsewhere)
        self.assertIn("could not be saved", err)
        self.assertTrue(any("Could not update" in t for t, _m in self.notices))


class WhenTheFolderIsGone(Stick):
    def test_a_saved_folder_that_is_missing_is_reported_once_and_not_silently_empty(self):
        gone = os.path.join(self.root, "unplugged")
        with open(self.core.cfg_path, "w", encoding="utf-8") as f:
            json.dump({"scan": [gone]}, f)
        before = self.core.scan_rev
        self.core.rescan(reload=True)
        self.assertTrue(wait_scan(self.core, before))
        self.assertEqual(self.core.scan_info["missing"], [gone])
        self.assertEqual(self.names(), [])
        found = [m for t, m in self.notices if t == "Scan folder not found"]
        self.assertEqual(len(found), 1)
        self.assertIn("Scan from", found[0])
        before = self.core.scan_rev
        self.core.rescan(force=True)
        self.assertTrue(wait_scan(self.core, before))
        self.assertEqual(len([1 for t, _m in self.notices if t == "Scan folder not found"]), 1)      # not repeated on every rescan
        self.assertEqual(self.choose(self.elsewhere), "")                                           # choosing a real one fixes it
        self.assertEqual(self.core.scan_info["missing"], [])
        self.assertEqual(self.names(), ["holiday.jpg"])

    def test_one_missing_folder_among_several_does_not_hide_the_others(self):
        gone = os.path.join(self.root, "unplugged")
        with open(self.core.cfg_path, "w", encoding="utf-8") as f:
            json.dump({"scan": [".", gone]}, f)
        before = self.core.scan_rev
        self.core.rescan(reload=True)
        self.assertTrue(wait_scan(self.core, before))
        self.assertEqual(self.core.scan_info["missing"], [gone])
        self.assertIn("song.mp3", self.names())


class SystemFolderGuard(unittest.TestCase):
    def test_slash_is_a_guarded_root_on_linux_and_an_ordinary_folder_is_not(self):
        if sys.platform == "win32":
            self.skipTest("POSIX rules")
        S = usb_core.Scanner
        self.assertTrue(S._is_drive_root("/"))
        self.assertFalse(S._is_drive_root(tempfile.gettempdir()))
        with tempfile.TemporaryDirectory() as d:
            cfg = usb_core.Core(d, main_file=os.path.join(d, "usb_native.py")).cfg
            cfg.scan_roots = ["/"]
            self.assertEqual(S(cfg, d, []).guarded_roots, {"/"})
            cfg.scan_roots = [d]
            self.assertEqual(S(cfg, d, []).guarded_roots, set())
        for name in ("proc", "sys", "dev", "usr", "etc", "var", "boot"):
            self.assertIn(name, usb_core.LINUX_SYSTEM_TOP)
        for name in ("home", "media", "mnt"):
            self.assertNotIn(name, usb_core.LINUX_SYSTEM_TOP)             # that is where the person's files are

    def test_the_operating_system_folders_at_the_top_of_a_guarded_root_are_skipped_and_counted(self):
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            top = os.path.join(d, "drive")
            one, two = ("Windows", "Program Files") if sys.platform == "win32" else ("etc", "proc")
            for rel in (f"{one}/a.txt", f"{two}/b.txt", "home/me/c.txt", f"home/{one}/d.txt", "Music/e.mp3"):
                touch(os.path.join(top, rel))
            base = os.path.join(d, "launcher")
            os.makedirs(base)
            core = usb_core.Core(base, main_file=os.path.join(base, "usb_native.py"))
            core.cfg.scan_roots = [top]
            with unittest.mock.patch.object(usb_core.Scanner, "_guard_root", lambda self, r: True), \
                    unittest.mock.patch.object(usb_core.Scanner, "_on_system_drive", lambda self, p: False):
                core.rescan(force=True, wait=True)
            found = sorted(os.path.basename(i.path) for i in core.items)
            guard_names = usb_core.SYSTEM_TOP if sys.platform == "win32" else usb_core.LINUX_SYSTEM_TOP
            self.assertTrue({one.lower(), two.lower()} <= guard_names)
            self.assertNotIn("a.txt", found)                    # a system folder at the top: skipped
            self.assertNotIn("b.txt", found)
            self.assertIn("d.txt", found)                       # the same name deeper down is somebody's folder: kept
            self.assertIn("c.txt", found)
            self.assertEqual(core.scan_info["skipped"].get("system"), 2)


class Places(Stick):
    MOUNTS = ("sysfs /sys sysfs rw 0 0\nproc /proc proc rw 0 0\n/dev/sda2 / ext4 rw 0 0\ntmpfs /run tmpfs rw 0 0\n"
              "/dev/sda1 /boot/efi vfat rw 0 0\n/dev/sdb1 /media/me/MY\\040STICK vfat rw 0 0\n/dev/sdc1 /mnt/backup ext4 rw 0 0\n"
              "overlay /var/lib/docker/overlay2/x overlay rw 0 0\n/dev/loop3 /snap/core/1 squashfs ro 0 0\n"
              "/dev/sdd1 /run/media/me/CAMERA exfat rw 0 0\n")

    @unittest.skipIf(sys.platform == "win32", "reads /proc/mounts")
    def test_linux_places_are_drives_and_the_home_folder_not_the_plumbing(self):
        with unittest.mock.patch.object(usb_core.Core, "_mounts_text", staticmethod(lambda: self.MOUNTS)), \
                unittest.mock.patch.object(usb_core.Core, "launcher_drive_root", lambda self: "/media/me/MY STICK"):
            places = self.core.list_places()
        paths = [p["path"] for p in places]
        self.assertEqual(paths[0], "/media/me/MY STICK")                  # the drive the launcher is on comes first
        self.assertIn("/", paths)
        self.assertIn("/mnt/backup", paths)
        self.assertIn("/run/media/me/CAMERA", paths)
        self.assertIn(os.path.expanduser("~"), paths)
        for never in ("/sys", "/proc", "/run", "/boot/efi", "/snap/core/1", "/var/lib/docker/overlay2/x"):
            self.assertNotIn(never, paths)
        by = {p["path"]: p for p in places}
        self.assertEqual(by["/media/me/MY STICK"]["label"], "MY STICK")
        self.assertEqual(by["/media/me/MY STICK"]["kind"], "removable")
        self.assertEqual(by["/"]["label"], "Whole computer")
        self.assertEqual(by[os.path.expanduser("~")]["kind"], "folder")

    def test_the_launchers_own_drive_root_is_a_real_folder_at_or_above_it(self):
        top = self.core.launcher_drive_root()
        self.assertTrue(os.path.isdir(top))
        self.assertEqual(os.path.dirname(top) == top or os.path.ismount(top) or sys.platform == "win32", True)
        self.assertTrue(usb_core.same_path(self.base, top) or os.path.abspath(self.base).startswith(os.path.abspath(top)))

    def test_the_menu_label_is_short_and_says_where_it_scans(self):
        self.assertEqual(self.core.root_label(), "Launcher")
        self.core.cfg.scan_roots = [os.path.join(self.root, "a-very-long-folder-name-that-would-not-fit-in-a-menu")]
        label = self.core.root_label(24)
        self.assertEqual(len(label), 24)
        self.assertTrue(label.endswith("\u2026"))
        self.core.cfg.scan_roots = ["/" if sys.platform != "win32" else "E:\\"]
        self.assertTrue(self.core.root_label())
        self.core.cfg.scan_roots = ["/a", "/b"]
        self.assertEqual(self.core.root_label(), "2 folders")


class TheDialog(unittest.TestCase):
    def setUp(self):
        try:
            import tkinter
            r = tkinter.Tk()
            r.destroy()
        except Exception:
            self.skipTest("no display")
        os.environ["USBL_NULL_AUDIO"] = "1"

    def make_app(self):
        import nat_app
        import usb_service
        root = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(remove_tree, root)
        self.base = os.path.join(root, "stick", "Launcher")
        self.pc = os.path.join(root, "pc", "Photos")
        touch(os.path.join(self.base, "a.txt"))
        touch(os.path.join(self.pc, "p.jpg"))
        core = usb_core.Core(self.base, main_file=os.path.join(self.base, "usb_native.py"))
        core.rescan(wait=True)
        app = nat_app.App(core, usb_service.Service(core), shell=None)
        self.addCleanup(app.quit)
        return app, core

    @staticmethod
    def buttons(widget, out=None):
        import nat_widgets as W
        out = [] if out is None else out
        for ch in widget.winfo_children():
            if isinstance(ch, W.Btn):
                out.append(ch)
            TheDialog.buttons(ch, out)
        return out

    def test_the_menu_has_the_entry_and_it_names_the_current_root(self):
        import nat_dialogs
        import nat_widgets
        app, core = self.make_app()
        captured = []
        with unittest.mock.patch.object(nat_widgets, "popup", lambda app_, x, y, entries: captured.extend(entries)):
            nat_dialogs.app_menu(app)
        labels = [e[0] for e in captured if e]
        self.assertTrue(any(l.startswith("Scan from: Launcher") for l in labels), labels)

    def test_clicking_a_place_sets_the_root_closes_the_dialog_and_rescans(self):
        import nat_dialogs
        app, core = self.make_app()
        dialogs = []
        real = nat_dialogs.Dialog

        def spy(*a, **k):
            d = real(*a, **k)
            dialogs.append(d)
            return d
        fake = [{"path": self.pc, "label": "Photos disk", "kind": "disk", "free": 5 * 2 ** 30, "total": 10 * 2 ** 30}]
        with unittest.mock.patch.object(nat_dialogs, "Dialog", spy), unittest.mock.patch.object(usb_core.Core, "list_places", lambda s: fake):
            nat_dialogs.open_scan_root(app)
            app.root.update()
            d = dialogs[-1]
            scan_buttons = [b for b in self.buttons(d.win) if b._text == "Scan"]
            self.assertGreaterEqual(len(scan_buttons), 2)                         # the whole-drive choice and the extra place
            before = core.scan_rev
            [b for b in scan_buttons if b is not None][-1].cmd()                  # the last one is our fake place
            app.root.update()
            self.assertTrue(wait_scan(core, before))
        self.assertFalse(d.alive)
        self.assertEqual(core.cfg.scan_roots, [self.pc])
        self.assertEqual(sorted(os.path.basename(i.path) for i in core.items), ["p.jpg"])

    def test_the_folder_chooser_button_uses_the_native_chooser_and_a_cancelled_one_changes_nothing(self):
        import nat_dialogs
        app, core = self.make_app()
        dialogs = []
        real = nat_dialogs.Dialog

        def spy(*a, **k):
            d = real(*a, **k)
            dialogs.append(d)
            return d
        with unittest.mock.patch.object(nat_dialogs, "Dialog", spy):
            nat_dialogs.open_scan_root(app)
            app.root.update()
            d = dialogs[-1]
            choose = [b for b in self.buttons(d.win) if b._text.startswith("Choose a folder")][0]
            with unittest.mock.patch.object(nat_dialogs.filedialog, "askdirectory", return_value="") as ask:
                choose.cmd()
                self.assertTrue(ask.called)
                self.assertEqual(ask.call_args.kwargs.get("mustexist"), True)
            self.assertTrue(d.alive)
            self.assertEqual(core.cfg.scan_roots, [self.base])
            before = core.scan_rev
            with unittest.mock.patch.object(nat_dialogs.filedialog, "askdirectory", return_value=self.pc.replace(os.sep, "/")):
                choose.cmd()
            self.assertTrue(wait_scan(core, before))
            self.assertEqual(core.cfg.scan_roots, [self.pc])

    def test_an_error_is_shown_to_the_person_and_the_dialog_stays_open(self):
        import nat_dialogs
        app, core = self.make_app()
        shown = []
        dialogs = []
        real = nat_dialogs.Dialog

        def spy(*a, **k):
            d = real(*a, **k)
            dialogs.append(d)
            return d
        fake = [{"path": os.path.join(self.base, "vanished"), "label": "Gone", "kind": "disk", "free": None, "total": None}]
        with unittest.mock.patch.object(nat_dialogs, "Dialog", spy), unittest.mock.patch.object(usb_core.Core, "list_places", lambda s: fake), \
                unittest.mock.patch.object(nat_dialogs, "info", lambda app_, title, msg: shown.append((title, msg))):
            nat_dialogs.open_scan_root(app)
            app.root.update()
            d = dialogs[-1]
            [b for b in self.buttons(d.win) if b._text == "Scan"][-1].cmd()
        self.assertEqual(len(shown), 1)
        self.assertIn("isn't there", shown[0][1])
        self.assertTrue(d.alive)
        self.assertEqual(core.cfg.scan_roots, [self.base])


if __name__ == "__main__":
    unittest.main()
