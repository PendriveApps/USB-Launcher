# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""Checks usb_tray.py against the real Windows shell. Run it on a Windows PC:   python tests\\check_tray_windows.py
It adds a tray icon for a few seconds, builds a real Windows menu and reads it back, sends the icon the messages the taskbar
sends for a click, opens and closes the real right-click menu, simulates Explorer restarting, then removes the icon. Prints
PASS/FAIL lines and "ALL PASSED". (The unit tests cannot do this: they need Windows. It was also run under Wine on Linux.)"""
import ctypes
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import usb_tray  # noqa: E402
from PIL import Image  # noqa: E402

if sys.platform != "win32":
    raise SystemExit("this check needs Windows")

ok = True
def check(name, cond, extra=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name, extra)
    ok = ok and bool(cond)

U = ctypes.WinDLL("user32")
U.SendMessageW.restype = ctypes.c_ssize_t
U.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
U.GetMenuState.restype = ctypes.c_uint
U.GetMenuState.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint]
U.GetMenuDefaultItem.restype = ctypes.c_uint
U.GetMenuDefaultItem.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint]
U.GetSubMenu.restype = ctypes.c_void_p
U.GetSubMenu.argtypes = [ctypes.c_void_p, ctypes.c_int]
U.IsMenu.argtypes = [ctypes.c_void_p]

check("available()", usb_tray.available())
calls, errors = [], []
def act(n): return lambda icon, item: calls.append((n, item.text))
sub = usb_tray.Menu(usb_tray.MenuItem("Rock && Roll", act("rock")), usb_tray.MenuItem("Jazz", act("jazz")))
asked = []
def items():
    asked.append(1)
    return [usb_tray.MenuItem("Open launcher", act("open"), default=True),
            usb_tray.MenuItem("Search\u2026", act("search")),
            usb_tray.Menu.SEPARATOR,
            usb_tray.MenuItem("Music (2)", sub),
            usb_tray.MenuItem("(nothing found yet)", None, enabled=False),
            usb_tray.MenuItem("Quit", act("quit"))]
menu = usb_tray.Menu(items)
icon = usb_tray.Icon("usb_launcher", Image.new("RGBA", (64, 64), (30, 130, 230, 255)), "USB Launcher", menu=menu)
icon.on_error = errors.append
t0 = time.time()
try:
    icon.run_detached()
    check("run_detached() returns and the icon was accepted by the shell", icon.visible and icon.hwnd, f"({time.time()-t0:.1f}s)")
except Exception as e:
    check("run_detached()", False, repr(e)); print("ERRORS", errors); sys.exit(1)

check("the icon image was loaded by Windows (not the stock fallback icon)", icon._own_icon and icon._hicon, f"(handle {icon._hicon})")
icon.title = "USB Launcher - a very long song name " * 10
check("title setter with an over-long text does not break", icon.visible and len(icon.title) <= 127)
icon.notify("Hello balloon", "Launcher")
check("notify() does not break the icon", icon.visible)

# --- the native menu, built by the real Win32 API, read back
api = usb_tray._Api()
cmds = {}
h = usb_tray.build_native_menu(api, menu.items(), cmds)
check("native menu handle is a real menu", bool(U.IsMenu(h)))
check("six top-level entries", api.GetMenuItemCount(h) == 6, f"(got {api.GetMenuItemCount(h)})")
buf = ctypes.create_unicode_buffer(256)
labels = []
for pos in range(6):
    n = api.GetMenuStringW(h, pos, buf, 255, 0x400)
    labels.append(buf.value if n > 0 else "")
check("labels (incl. && and ellipsis)", labels == ["Open launcher", "Search\u2026", "", "Music (2)", "(nothing found yet)", "Quit"], labels)
check("bold default item is the first one", U.GetMenuDefaultItem(h, 1, 0) == 0)
check("disabled entry is greyed", U.GetMenuState(h, 4, 0x400) & 0x3 != 0)
check("separator is a separator", U.GetMenuState(h, 2, 0x400) & 0x800 != 0)
sm = U.GetSubMenu(h, 3)
check("submenu exists with two items", bool(sm) and api.GetMenuItemCount(sm) == 2)
n = api.GetMenuStringW(sm, 0, buf, 255, 0x400)
check("submenu text keeps && for the menu to render as &", buf.value == "Rock && Roll", buf.value)
check("command ids map back to the right items", sorted(i.text for i in cmds.values()) == sorted(["Open launcher", "Search\u2026", "(nothing found yet)", "Rock && Roll", "Jazz", "Quit"]))
api.destroy(h)

# --- simulate what the shell sends for the icon (legacy callback: lParam = mouse message)
CB = usb_tray.CALLBACK_MESSAGE
U.SendMessageW(icon.hwnd, CB, 1, usb_tray.WM_LBUTTONUP)
check("left click runs the default item", calls == [("open", "Open launcher")], calls)

# --- right click opens the real popup (modal): dismiss it from another thread, nothing must hang or run
def dismiss():
    time.sleep(1.5)
    U.PostMessageW(icon.hwnd, 0x001F, 0, 0)      # WM_CANCELMODE closes a menu that is being tracked
    time.sleep(0.3)
    U.PostMessageW(icon.hwnd, 0x0100, 0x1B, 0)   # Esc, in case
threading.Thread(target=dismiss, daemon=True).start()
asked.clear()
t0 = time.time()
U.SendMessageW(icon.hwnd, CB, 1, usb_tray.WM_RBUTTONUP)
check("right click asked the menu callable for fresh items and came back", len(asked) >= 1 and time.time() - t0 < 10, f"({time.time()-t0:.1f}s)")
check("dismissed menu ran nothing", len(calls) == 1, calls)

# --- Explorer restart: the shell broadcasts TaskbarCreated; the icon must be added again
msg = U.RegisterWindowMessageW("TaskbarCreated")
lost = icon._nid(0)
icon._api.Shell_NotifyIconW(usb_tray.NIM_DELETE, ctypes.byref(lost))       # what Explorer dying does to the icon
icon.visible = False
modify = icon._nid(usb_tray.NIF_TIP)
check("(the icon really is gone before the broadcast)", not icon._api.Shell_NotifyIconW(usb_tray.NIM_MODIFY, ctypes.byref(modify)))
U.SendMessageW(icon.hwnd, msg, 0, 0)
check("TaskbarCreated puts the icon back", icon.visible and icon._api.Shell_NotifyIconW(usb_tray.NIM_MODIFY, ctypes.byref(icon._nid(usb_tray.NIF_TIP))))
U.SendMessageW(icon.hwnd, msg, 0, 0)
check("a TaskbarCreated while the icon is already there keeps it", icon.visible)

# --- an action that raises is reported, not fatal
bad = usb_tray.MenuItem("Boom", lambda i, m: 1 / 0, default=True)
icon.menu = usb_tray.Menu(bad)
U.SendMessageW(icon.hwnd, CB, 1, usb_tray.WM_LBUTTONUP)
check("a failing action is reported through on_error", errors and "Boom" in errors[0], errors)
check("... and the icon still works", icon.visible and icon.hwnd)

# --- stop removes the icon and ends the thread
icon.stop()
check("stop() ends the tray thread and removes the icon", not icon._thread.is_alive() and not icon.visible and icon.hwnd == 0)
check("no unexpected errors", len(errors) == 1, errors)

# --- a second icon in the same process works (separate window class)
icon2 = usb_tray.Icon("second", Image.new("RGBA", (32, 32), (200, 50, 50, 255)), "second", menu=usb_tray.Menu(usb_tray.MenuItem("x", None)))
icon2.run_detached()
check("a second Icon can be created and stopped", icon2.visible)
icon2.stop()
print("ALL PASSED" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
