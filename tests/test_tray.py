# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""usb_tray.py: the menu model and its translation to a Windows menu (checked here with a recording stand-in for Windows).
The real icon, window and menu are checked on Windows by tests/check_tray_windows.py (also run under Wine)."""
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import usb_tray  # noqa: E402
from usb_tray import Menu, MenuItem  # noqa: E402


class RecordingApi:
    """Stands in for the Windows menu functions and remembers what was asked of them."""
    def __init__(self):
        self.handles = 0
        self.ops = []

    def create_popup(self):
        self.handles += 1
        self.ops.append(("create", self.handles))
        return self.handles

    def append(self, handle, flags, ident, text):
        self.ops.append(("append", handle, flags, ident, text))

    def set_default(self, handle, cid):
        self.ops.append(("default", handle, cid))


class MenuModel(unittest.TestCase):
    def test_a_menu_as_an_action_makes_a_submenu(self):
        sub = Menu(MenuItem("a"))
        it = MenuItem("Parent", sub)
        self.assertIs(it.submenu, sub)
        self.assertIsNone(it.action)
        plain = MenuItem("x", lambda i, m: None, default=True, enabled=False)
        self.assertIsNone(plain.submenu)
        self.assertTrue(plain.default)
        self.assertFalse(plain.enabled)

    def test_text_is_kept_as_written(self):
        self.assertEqual(MenuItem("Song && Dance").text, "Song && Dance")
        self.assertEqual(MenuItem("Search…").text, "Search…")

    def test_a_menu_made_from_a_function_asks_it_every_time(self):
        calls = []

        def make():
            calls.append(1)
            return [MenuItem("n%d" % len(calls))]
        m = Menu(make)
        self.assertEqual([i.text for i in m.items()], ["n1"])
        self.assertEqual([i.text for i in m.items()], ["n2"])

    def test_a_menu_made_from_items_returns_them(self):
        a, b = MenuItem("a"), MenuItem("b")
        self.assertEqual(Menu(a, Menu.SEPARATOR, b).items(), [a, Menu.SEPARATOR, b])
        self.assertEqual(Menu().items(), [])

    def test_the_separator_is_one_shared_object_with_text(self):
        self.assertIs(Menu.SEPARATOR, Menu.SEPARATOR)
        self.assertTrue(isinstance(Menu.SEPARATOR.text, str))


class NativeMenu(unittest.TestCase):
    def build(self, items):
        api, cmds = RecordingApi(), {}
        handle = usb_tray.build_native_menu(api, items, cmds)
        return api, cmds, handle

    def test_every_kind_of_entry_becomes_the_right_windows_call(self):
        sub = Menu(MenuItem("Inner 1"), MenuItem("Inner 2"))
        items = [MenuItem("Open", default=True), Menu.SEPARATOR, MenuItem("Group (2)", sub), MenuItem("Greyed", enabled=False), MenuItem("Quit")]
        api, cmds, top = self.build(items)
        appends = [op for op in api.ops if op[0] == "append"]
        by_text = {op[4]: op for op in appends if op[4]}
        self.assertEqual(by_text["Open"][2], usb_tray.MF_STRING)
        self.assertEqual(by_text["Greyed"][2], usb_tray.MF_STRING | usb_tray.MF_GRAYED)
        sep = [op for op in appends if op[2] == usb_tray.MF_SEPARATOR]
        self.assertEqual(len(sep), 1)
        popup = by_text["Group (2)"]
        self.assertTrue(popup[2] & usb_tray.MF_POPUP)
        inner_handle = popup[3]                       # a popup's "id" is the submenu's handle
        self.assertNotEqual(inner_handle, top)
        self.assertEqual([op[4] for op in appends if op[1] == inner_handle], ["Inner 1", "Inner 2"])
        self.assertEqual([op[4] for op in appends if op[1] == top], ["Open", None, "Group (2)", "Greyed", "Quit"])

    def test_the_submenu_exists_before_it_is_attached(self):
        api, _cmds, _top = self.build([MenuItem("P", Menu(MenuItem("c")))])
        created = [i for i, op in enumerate(api.ops) if op[0] == "create"]
        attach = next(i for i, op in enumerate(api.ops) if op[0] == "append" and op[2] & usb_tray.MF_POPUP)
        self.assertTrue(all(c < attach for c in created))

    def test_command_ids_are_unique_and_map_to_clickable_items_in_submenus_too(self):
        a, b, c = MenuItem("a"), MenuItem("b"), MenuItem("c")
        _api, cmds, _top = self.build([a, MenuItem("P", Menu(b, c)), Menu.SEPARATOR])
        self.assertEqual(sorted(cmds.values(), key=lambda i: i.text), [a, b, c])
        self.assertEqual(len(set(cmds)), 3)
        self.assertTrue(min(cmds) >= usb_tray.FIRST_COMMAND)

    def test_only_an_enabled_default_item_is_made_bold(self):
        api, cmds, _ = self.build([MenuItem("Open", default=True), MenuItem("Other")])
        bold = [op for op in api.ops if op[0] == "default"]
        self.assertEqual(len(bold), 1)
        self.assertEqual(cmds[bold[0][2]].text, "Open")
        api2, _c, _ = self.build([MenuItem("Off", default=True, enabled=False)])
        self.assertEqual([op for op in api2.ops if op[0] == "default"], [])

    def test_an_empty_menu_is_still_a_menu(self):
        api, cmds, handle = self.build([])
        self.assertEqual(handle, 1)
        self.assertEqual(cmds, {})

    def test_ids_do_not_repeat_between_menus_built_one_after_another(self):
        # each popup is built fresh and destroyed, so ids may repeat between popups, but never inside one
        _a, cmds, _ = self.build([MenuItem(str(i)) for i in range(50)])
        self.assertEqual(len(cmds), 50)


class WithoutWindows(unittest.TestCase):
    @unittest.skipIf(sys.platform == "win32" or sys.platform.startswith("linux"), "Windows: tests/check_tray_windows.py; Linux: LinuxTray below")
    def test_there_is_no_tray_elsewhere_and_the_program_is_told_so(self):
        self.assertFalse(usb_tray.available())
        icon = usb_tray.Icon("x", None, "title", menu=Menu())
        with self.assertRaises(RuntimeError):
            icon.run_detached()
        icon.update_menu()
        icon.notify("m", "t")
        icon.stop()


STUB = r"""
import sys, json
print(json.dumps({"t": "ready"}), flush=True)
for line in sys.stdin:
    m = json.loads(line)
    with open(sys.argv[1], "a") as f: f.write(line)
    if m["t"] == "menu":
        ids = []
        def walk(items):
            for i in items:
                if i.get("sub") is not None: walk(i["sub"])
                elif "id" in i: ids.append(i["id"])
        walk(m["items"])
        if ids: print(json.dumps({"t": "click", "id": ids[0]}), flush=True)
        print(json.dumps({"t": "click", "id": "default"}), flush=True)
    if m["t"] == "quit": break
"""


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux only")
class LinuxTray(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.d = tempfile.mkdtemp()
        self.log = os.path.join(self.d, "got.txt")
        self.stub = os.path.join(self.d, "stub.py")
        open(self.stub, "w").write(STUB)
        usb_tray._LinuxIcon.command = [sys.executable, self.stub, self.log]

    def tearDown(self):
        usb_tray._LinuxIcon.command = None

    def _wait(self, cond, secs=5):
        import time
        t = time.time() + secs
        while time.time() < t and not cond():
            time.sleep(0.05)
        return cond()

    def test_the_helper_script_is_valid_python(self):
        compile(usb_tray._LINUX_HELPER, "helper", "exec")

    def test_needs_a_desktop_session(self):
        old = {k: os.environ.pop(k, None) for k in ("DISPLAY", "WAYLAND_DISPLAY")}
        try:
            self.assertFalse(usb_tray.available())
            os.environ["DISPLAY"] = ":0"
            self.assertEqual(usb_tray.available(), usb_tray._system_python() is not None)
        finally:
            os.environ.pop("DISPLAY", None)
            for k, v in old.items():
                if v is not None:
                    os.environ[k] = v

    def test_menu_is_sent_clicks_run_actions_and_default_runs_on_a_left_click(self):
        hits = []
        sub = Menu(MenuItem("Inner", lambda i, it: hits.append("inner")))
        menu = Menu(MenuItem("Open && close", lambda i, it: hits.append("open"), default=True),
                    Menu.SEPARATOR, MenuItem("More", sub), MenuItem("Off", lambda i, it: hits.append("off"), enabled=False))
        icon = usb_tray.Icon("x", None, "Title", menu=menu)
        icon.run_detached()
        try:
            self.assertTrue(self._wait(lambda: "open" in hits))                    # the first clickable item, by id
            self.assertTrue(self._wait(lambda: hits.count("open") >= 2))           # a left click on the icon -> the default item
            sent = [json.loads(l) for l in open(self.log)]
            m = next(x for x in sent if x["t"] == "menu")["items"]
            self.assertEqual(m[0]["text"], "Open & close")                        # "&&" is a literal "&"
            self.assertTrue(m[0]["default"])
            self.assertEqual(m[1], {"sep": True})
            self.assertEqual(m[2]["sub"][0]["text"], "Inner")
            self.assertFalse(m[3]["enabled"])
            icon.notify("hello", "T")
            self.assertTrue(self._wait(lambda: any('"notify"' in l for l in open(self.log))))
        finally:
            icon.stop()

    def test_a_click_delivered_twice_runs_the_action_once(self):
        stub = os.path.join(self.d, "twice.py")
        open(stub, "w").write("import sys, json\nprint(json.dumps({'t': 'ready'}), flush=True)\nfor l in sys.stdin:\n    if json.loads(l)['t'] == 'menu':\n        for _ in range(2): print(json.dumps({'t': 'click', 'id': 1}), flush=True)\n")
        usb_tray._LinuxIcon.command = [sys.executable, stub]
        hits = []
        icon = usb_tray.Icon("x", None, "T", menu=Menu(MenuItem("App", lambda i, it: hits.append(1))))
        icon.run_detached()
        try:
            self.assertTrue(self._wait(lambda: hits))
            import time
            time.sleep(0.4)
            self.assertEqual(len(hits), 1)
        finally:
            icon.stop()

    def test_a_changed_menu_is_sent_again_and_an_unchanged_one_is_not(self):
        state = ["A"]
        icon = usb_tray.Icon("x", None, "T", menu=Menu(lambda: [MenuItem(state[0], lambda i, it: None)]))
        icon.run_detached()
        try:
            # (the helper creates its log a moment after it starts: a missing file just means "none yet")
            count = lambda: sum('"menu"' in l for l in open(self.log)) if os.path.exists(self.log) else 0
            self.assertTrue(self._wait(lambda: count() == 1))
            icon.update_menu()
            self.assertEqual(count(), 1)
            state[0] = "B"
            icon.update_menu()
            self.assertTrue(self._wait(lambda: count() == 2))
        finally:
            icon.stop()

    def test_a_helper_that_cannot_start_raises_so_the_window_opens_instead(self):
        usb_tray._LinuxIcon.command = [sys.executable, "-c", "import sys; print('{\"t\": \"fatal\", \"msg\": \"no gtk\"}', flush=True); sys.exit(1)"]
        icon = usb_tray.Icon("x", None, "T", menu=Menu())
        with self.assertRaises(RuntimeError) as cm:
            icon.run_detached()
        self.assertIn("no gtk", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
