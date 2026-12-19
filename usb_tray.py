# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""The launcher's own tray icon (Windows and Linux desktops), written for this program with ctypes and the Win32 shell API.
On Linux a small helper (system python3 + GTK) shows the icon; elsewhere there is no tray icon and the program simply opens its window.

What it offers:
  Icon(name, pil_image, title, menu=Menu(...))   .run_detached()  .title  .notify(message, title)  .update_menu()  .stop()
  Menu(*items) or Menu(callable)  - the callable is asked for the items each time the menu opens, so it is always current
  MenuItem(text, action=None, default=False, enabled=True)  - action is called as action(icon, item); an action that is a Menu
                                                               makes a submenu; `default` is the bold item a left click runs
  Menu.SEPARATOR
Text goes straight to the Windows menu, so "&&" shows a literal "&" (as the launcher's callers already write it).

How it works: a hidden window on its own thread receives the shell's mouse messages for the icon. Left click runs the default
item, right click opens the menu, and the icon is added again if Explorer restarts (the "TaskbarCreated" message).
Everything that talks to Windows goes through _Api, so the menu logic can be tested with a stand-in on any system.
"""
from __future__ import annotations

import io
import itertools
import json
import os
import sys
import tempfile
import threading
import time

IS_WIN = sys.platform == "win32"


# --------------------------------------------------------------------------- #
#  the menu model (plain Python)
# --------------------------------------------------------------------------- #
class _Separator:
    text = "-"
    default = False
    enabled = False
    submenu = None
    action = None


class MenuItem:
    def __init__(self, text, action=None, default: bool = False, enabled: bool = True):
        self.text = str(text)
        self.submenu = action if isinstance(action, Menu) else None
        self.action = None if self.submenu is not None else action
        self.default = bool(default)
        self.enabled = bool(enabled)

    def __repr__(self):
        return f"MenuItem({self.text!r})"


class Menu:
    SEPARATOR = _Separator()

    def __init__(self, *items):
        if len(items) == 1 and callable(items[0]) and not isinstance(items[0], (MenuItem, _Separator)):
            self._source, self._items = items[0], ()
        else:
            self._source, self._items = None, tuple(items)

    def items(self) -> list:
        return list(self._source()) if self._source else list(self._items)


# --------------------------------------------------------------------------- #
#  turning a Menu into a Windows menu (testable with any object that has the _Api methods)
# --------------------------------------------------------------------------- #
MF_STRING, MF_GRAYED, MF_POPUP, MF_SEPARATOR = 0x0000, 0x0001, 0x0010, 0x0800
FIRST_COMMAND = 1000


def build_native_menu(api, items, commands: dict, counter=None):
    """Create the Windows menu for `items`. commands receives {command id: MenuItem} for every clickable entry."""
    counter = counter if counter is not None else itertools.count(FIRST_COMMAND)
    handle = api.create_popup()
    for it in items:
        if it is Menu.SEPARATOR:
            api.append(handle, MF_SEPARATOR, 0, None)
            continue
        flags = MF_STRING | (0 if it.enabled else MF_GRAYED)
        if it.submenu is not None:
            sub = build_native_menu(api, it.submenu.items(), commands, counter)
            api.append(handle, flags | MF_POPUP, sub, it.text)
            continue
        cid = next(counter)
        commands[cid] = it
        api.append(handle, flags, cid, it.text)
        if it.default and it.enabled:
            api.set_default(handle, cid)
    return handle


# --------------------------------------------------------------------------- #
#  everywhere except Windows
# --------------------------------------------------------------------------- #
IS_LINUX = sys.platform.startswith("linux")


def _system_python():
    """The system's python3: it has the GTK bindings (a virtual environment or a PyInstaller file usually does not)."""
    import shutil
    for p in ("/usr/bin/python3", shutil.which("python3")):
        if p and os.path.exists(p):
            return p
    return None


def _linux_desktop() -> bool:
    return IS_LINUX and bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def available() -> bool:
    """True when this system can show the tray icon: Windows (shell functions present), or a Linux desktop with python3."""
    if IS_LINUX:
        return _linux_desktop() and _system_python() is not None      # whether GTK is installed is found out when the icon starts
    if not IS_WIN:
        return False
    try:
        import ctypes
        ctypes.WinDLL("shell32").Shell_NotifyIconW
        ctypes.WinDLL("user32").TrackPopupMenu
        return True
    except Exception:
        return False


class _NoIcon:
    def __init__(self, name, image, title, menu=None):
        self.name, self.title, self.menu = name, title, menu
        self.on_error = None

    def run_detached(self):
        raise RuntimeError("the tray icon is only available on Windows and on Linux desktops")

    def update_menu(self):
        pass

    def notify(self, message, title=None):
        pass

    def stop(self):
        pass


# Linux: the same messages as one JSON object per line, spoken with a small helper that runs under the system python3 + GTK 3.
# It uses the desktop's app-indicator when there is one (GNOME needs the "AppIndicator" extension; KDE, XFCE, Cinnamon and MATE
# work as they are) and a classic status icon otherwise. Nothing is installed or downloaded by the launcher.
_LINUX_HELPER = r'''
import sys, os, json, subprocess, shutil
try:
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk, GLib
except Exception as e:
    print(json.dumps({"t": "fatal", "msg": "GTK for Python is not installed (" + str(e)[:80] + "). Try: sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1"}), flush=True)
    sys.exit(1)
AI = None
for name in ("AyatanaAppIndicator3", "AppIndicator3"):
    try:
        gi.require_version(name, "0.1")
        AI = getattr(__import__("gi.repository", fromlist=[name]), name)
        break
    except Exception:
        AI = None
icon_path, title = sys.argv[1], sys.argv[2]
def emit(o):
    sys.stdout.write(json.dumps(o) + "\n"); sys.stdout.flush()
menu = Gtk.Menu(); ind = None; st = None; default_item = [None]
def fill(m, items):
    for it in items:
        if it.get("sep"):
            m.append(Gtk.SeparatorMenuItem()); continue
        mi = Gtk.MenuItem.new_with_label(it.get("text", ""))
        mi.set_sensitive(bool(it.get("enabled", True)))
        if it.get("sub") is not None:
            sub = Gtk.Menu(); fill(sub, it["sub"]); mi.set_submenu(sub)
        else:
            mi.connect("activate", lambda w, i=it.get("id"): emit({"t": "click", "id": i}))
            if it.get("default"): default_item[0] = mi
        m.append(mi)
def build(items):
    for c in menu.get_children(): menu.remove(c)
    default_item[0] = None
    fill(menu, items); menu.show_all()
    if ind is not None and default_item[0] is not None:
        try: ind.set_secondary_activate_target(default_item[0])
        except Exception: pass
def notify(t, text):
    n = shutil.which("notify-send")
    if n:
        try: subprocess.Popen([n, "-i", icon_path, "-a", title, t, text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception: pass
def handle(m):
    t = m.get("t")
    if t == "menu": build(m.get("items") or [])
    elif t == "tip":
        if st is not None: st.set_tooltip_text(m.get("text", ""))
        if ind is not None:
            try: ind.set_title(m.get("text", ""))
            except Exception: pass
    elif t == "notify": notify(m.get("title", ""), m.get("text", ""))
    elif t == "quit": Gtk.main_quit()
buf = b""
def on_in(fd, cond):
    global buf
    if not (cond & GLib.IO_IN): Gtk.main_quit(); return False
    d = os.read(fd, 65536)
    if not d: Gtk.main_quit(); return False
    buf += d
    while b"\n" in buf:
        line, buf = buf.split(b"\n", 1)
        try: handle(json.loads(line.decode("utf-8")))
        except Exception as e: emit({"t": "error", "msg": str(e)})
    return True
def sni_host():
    # Which program offers the modern tray protocol (StatusNotifierItem) on this desktop? None when nothing does (tint2, lxpanel, older trays).
    try:
        from gi.repository import Gio
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        for n in ('org.kde.StatusNotifierWatcher', 'org.freedesktop.StatusNotifierWatcher'):
            try:
                owner = bus.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus', 'GetNameOwner', GLib.Variant('(s)', (n,)), None, Gio.DBusCallFlags.NONE, 1500, None).unpack()[0]
                pid = bus.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus', 'GetConnectionUnixProcessID', GLib.Variant('(s)', (owner,)), None, Gio.DBusCallFlags.NONE, 1500, None).unpack()[0]
                try: return open('/proc/%d/comm' % pid).read().strip() or 'unknown'
                except Exception: return 'unknown'
            except Exception:
                continue
    except Exception:
        pass
    return None
HOST = sni_host()
# The classic status icon is what tint2/lxpanel-style trays understand natively (and snixembed only bridges the other way), so it is used there.
USE_AI = AI is not None and HOST is not None and HOST != 'snixembed'
try:
    if USE_AI:
        ind = AI.Indicator.new("usb-launcher", icon_path, AI.IndicatorCategory.APPLICATION_STATUS)
        ind.set_icon_full(icon_path, title); ind.set_title(title); ind.set_status(AI.IndicatorStatus.ACTIVE); ind.set_menu(menu)
    else:
        st = Gtk.StatusIcon.new_from_file(icon_path); st.set_tooltip_text(title); st.set_visible(True)
        st.connect("activate", lambda w: emit({"t": "click", "id": "default"}))
        st.connect("popup-menu", lambda w, b, t: menu.popup(None, None, Gtk.StatusIcon.position_menu, w, b, t))
except Exception as e:
    emit({"t": "fatal", "msg": str(e)}); sys.exit(1)
GLib.io_add_watch(0, GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, on_in)
emit({"t": "info", "msg": "using " + ("the app-indicator, host " + str(HOST) if USE_AI else "a classic status icon")})
emit({"t": "ready"})
Gtk.main()
'''


class _LinuxIcon:
    command = None            # tests put a stand-in helper here: [program, args...]

    def __init__(self, name, image, title, menu=None):
        self.name, self.menu, self._image = name, menu, image
        self._title = str(title)
        self.on_error = None
        self.visible = False
        self._proc = None
        self._png = None
        self._commands: dict = {}
        self._sent = None
        self._ready = threading.Event()
        self._error = None
        self._stopped = False
        self._last_click = (None, 0.0)
        self._lock = threading.Lock()

    @property
    def title(self) -> str:
        return self._title

    @title.setter
    def title(self, text) -> None:
        self._title = str(text)
        self._send({"t": "tip", "text": self._title})

    # -- public -------------------------------------------------------------- #
    def run_detached(self) -> None:
        import subprocess
        cmd = _LinuxIcon.command
        if cmd is None:
            py = _system_python()
            if not py:
                raise RuntimeError("python3 was not found")
            fd, self._png = tempfile.mkstemp(prefix="usb-launcher-tray-", suffix=".png")
            os.close(fd)
            if self._image is not None:
                self._image.save(self._png, "PNG")
            cmd = [py, "-c", _LINUX_HELPER, self._png, self._title]
        self._proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        threading.Thread(target=self._read, name="tray-read", daemon=True).start()
        threading.Thread(target=self._drain_stderr, name="tray-err", daemon=True).start()
        if not self._ready.wait(15):
            self.stop()
            raise RuntimeError("the tray icon did not start in time")
        if self._error:
            self.stop()
            raise RuntimeError(self._error)
        self.visible = True
        self.update_menu()
        self._send({"t": "tip", "text": self._title})
        threading.Thread(target=self._refresher, name="tray-refresh", daemon=True).start()

    def update_menu(self) -> None:
        if self._proc is None or self._stopped:
            return
        try:
            commands: dict = {}
            items = self._encode(self.menu.items() if self.menu is not None else [], commands, itertools.count(1))
        except Exception as e:
            self._report(f"building the tray menu failed: {e}")
            return
        key = repr(items)
        with self._lock:
            if key == self._sent:
                return
            self._sent, self._commands = key, commands
        self._send({"t": "menu", "items": items})

    def notify(self, message, title=None) -> None:
        self._send({"t": "notify", "title": str(title or self.name), "text": str(message)})

    def stop(self) -> None:
        self._stopped = True
        self.visible = False
        p = self._proc
        if p is not None:
            self._send({"t": "quit"}, force=True)
            try:
                p.stdin.close()
            except Exception:
                pass
            try:
                p.wait(2)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        if self._png:
            try:
                os.remove(self._png)
            except OSError:
                pass
            self._png = None

    # -- internals ------------------------------------------------------------ #
    def _report(self, text: str) -> None:
        if self.on_error:
            try:
                self.on_error(text)
            except Exception:
                pass

    def _send(self, obj, force=False) -> None:
        p = self._proc
        if p is None or (self._stopped and not force):
            return
        try:
            p.stdin.write((json.dumps(obj, ensure_ascii=True) + "\n").encode("ascii"))
            p.stdin.flush()
        except Exception:
            pass

    def _encode(self, items, commands, counter) -> list:
        out = []
        for it in items:
            if it is Menu.SEPARATOR:
                out.append({"sep": True})
                continue
            text = it.text.replace("&&", "&")                      # the Windows menu's "&&" is a literal "&"
            if it.submenu is not None:
                out.append({"text": text, "enabled": it.enabled, "sub": self._encode(it.submenu.items(), commands, counter)})
                continue
            cid = next(counter)
            commands[cid] = it
            out.append({"id": cid, "text": text, "enabled": it.enabled, "default": bool(it.default and it.enabled)})
        return out

    def _refresher(self) -> None:
        while not self._stopped and self._proc and self._proc.poll() is None:
            time.sleep(3)
            self.update_menu()                                     # picks up changes the program made without telling the icon

    def _drain_stderr(self) -> None:
        try:
            for line in self._proc.stderr:
                s = line.decode("utf-8", "replace").strip()
                if s:
                    self._report("tray helper: " + s[:300])
        except Exception:
            pass

    def _read(self) -> None:
        try:
            for raw in self._proc.stdout:
                try:
                    m = json.loads(raw.decode("utf-8"))
                except ValueError:
                    continue
                t = m.get("t")
                if t == "ready":
                    self._ready.set()
                elif t == "fatal":
                    self._error = str(m.get("msg") or "the tray helper failed")
                    self._ready.set()
                elif t == "info":
                    self._report("tray: " + str(m.get("msg")))
                elif t == "error":
                    self._report("tray helper error: " + str(m.get("msg")))
                elif t == "click":
                    self._click(m.get("id"))
        finally:
            if not self._ready.is_set():
                self._error = self._error or "the tray helper stopped"
                self._ready.set()

    def _click(self, cid) -> None:
        # Some Linux tray hosts deliver one menu click twice; a real second click on the same entry within a second is never wanted, so it is dropped.
        now = time.monotonic()
        if cid == self._last_click[0] and now - self._last_click[1] < 1.0:
            return
        self._last_click = (cid, now)
        if cid == "default":
            item = next((i for i in self._commands.values() if i.default and i.enabled), None)
        else:
            item = self._commands.get(cid)
        if item is None or item.action is None or not item.enabled:
            return
        try:
            item.action(self, item)
        except Exception as e:
            self._report(f"tray action {item.text!r} failed: {e}")


if IS_LINUX:
    Icon = _LinuxIcon
elif not IS_WIN:
    Icon = _NoIcon

else:
    import ctypes
    from ctypes import wintypes as wt

    WM_NULL, WM_DESTROY, WM_CLOSE, WM_APP = 0x0000, 0x0002, 0x0010, 0x8000
    WM_LBUTTONUP, WM_RBUTTONUP = 0x0202, 0x0205
    CALLBACK_MESSAGE = WM_APP + 1
    NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
    NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 0x1, 0x2, 0x4, 0x10
    NIIF_INFO = 0x1
    TPM_RIGHTBUTTON, TPM_RETURNCMD, TPM_NONOTIFY = 0x0002, 0x0100, 0x0080
    IMAGE_ICON, LR_LOADFROMFILE = 1, 0x10
    SM_CXSMICON, SM_CYSMICON = 49, 50
    IDI_APPLICATION = 32512
    _VP, _UINT, _INT = ctypes.c_void_p, ctypes.c_uint, ctypes.c_int
    _WPARAM, _LPARAM, _LRESULT = ctypes.c_size_t, ctypes.c_ssize_t, ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(_LRESULT, _VP, _UINT, _WPARAM, _LPARAM)

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [("cbSize", _UINT), ("style", _UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", _INT), ("cbWndExtra", _INT),
                    ("hInstance", _VP), ("hIcon", _VP), ("hCursor", _VP), ("hbrBackground", _VP),
                    ("lpszMenuName", ctypes.c_wchar_p), ("lpszClassName", ctypes.c_wchar_p), ("hIconSm", _VP)]

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort), ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("hWnd", _VP), ("uID", _UINT), ("uFlags", _UINT), ("uCallbackMessage", _UINT),
                    ("hIcon", _VP), ("szTip", ctypes.c_wchar * 128), ("dwState", wt.DWORD), ("dwStateMask", wt.DWORD),
                    ("szInfo", ctypes.c_wchar * 256), ("uVersion", _UINT), ("szInfoTitle", ctypes.c_wchar * 64),
                    ("dwInfoFlags", wt.DWORD), ("guidItem", GUID), ("hBalloonIcon", _VP)]

    class MSG(ctypes.Structure):
        _fields_ = [("hwnd", _VP), ("message", _UINT), ("wParam", _WPARAM), ("lParam", _LPARAM), ("time", wt.DWORD), ("pt", wt.POINT)]

    class _Api:
        """The Win32 functions the tray needs, with their argument types spelled out (64-bit safe). Private library objects,
        so nothing here changes how the rest of the program calls user32."""
        def __init__(self):
            u = ctypes.WinDLL("user32", use_last_error=True)
            s = ctypes.WinDLL("shell32", use_last_error=True)
            k = ctypes.WinDLL("kernel32", use_last_error=True)

            def fn(lib, name, res, *args):
                f = getattr(lib, name)
                f.restype, f.argtypes = res, list(args)
                return f
            self.RegisterClassExW = fn(u, "RegisterClassExW", ctypes.c_ushort, ctypes.POINTER(WNDCLASSEXW))
            self.UnregisterClassW = fn(u, "UnregisterClassW", wt.BOOL, ctypes.c_wchar_p, _VP)
            self.CreateWindowExW = fn(u, "CreateWindowExW", _VP, wt.DWORD, ctypes.c_wchar_p, ctypes.c_wchar_p, wt.DWORD,
                                      _INT, _INT, _INT, _INT, _VP, _VP, _VP, _VP)
            self.DestroyWindow = fn(u, "DestroyWindow", wt.BOOL, _VP)
            self.DefWindowProcW = fn(u, "DefWindowProcW", _LRESULT, _VP, _UINT, _WPARAM, _LPARAM)
            self.GetMessageW = fn(u, "GetMessageW", _INT, ctypes.POINTER(MSG), _VP, _UINT, _UINT)
            self.TranslateMessage = fn(u, "TranslateMessage", wt.BOOL, ctypes.POINTER(MSG))
            self.DispatchMessageW = fn(u, "DispatchMessageW", _LRESULT, ctypes.POINTER(MSG))
            self.PostMessageW = fn(u, "PostMessageW", wt.BOOL, _VP, _UINT, _WPARAM, _LPARAM)
            self.PostQuitMessage = fn(u, "PostQuitMessage", None, _INT)
            self.RegisterWindowMessageW = fn(u, "RegisterWindowMessageW", _UINT, ctypes.c_wchar_p)
            self.CreatePopupMenu = fn(u, "CreatePopupMenu", _VP)
            self.AppendMenuW = fn(u, "AppendMenuW", wt.BOOL, _VP, _UINT, _WPARAM, ctypes.c_wchar_p)
            self.SetMenuDefaultItem = fn(u, "SetMenuDefaultItem", wt.BOOL, _VP, _UINT, _UINT)
            self.TrackPopupMenu = fn(u, "TrackPopupMenu", _INT, _VP, _UINT, _INT, _INT, _INT, _VP, _VP)
            self.DestroyMenu = fn(u, "DestroyMenu", wt.BOOL, _VP)
            self.GetMenuItemCount = fn(u, "GetMenuItemCount", _INT, _VP)
            self.GetMenuStringW = fn(u, "GetMenuStringW", _INT, _VP, _UINT, ctypes.c_wchar_p, _INT, _UINT)
            self.GetCursorPos = fn(u, "GetCursorPos", wt.BOOL, ctypes.POINTER(wt.POINT))
            self.SetForegroundWindow = fn(u, "SetForegroundWindow", wt.BOOL, _VP)
            self.LoadImageW = fn(u, "LoadImageW", _VP, _VP, ctypes.c_wchar_p, _UINT, _INT, _INT, _UINT)
            self.LoadIconW = fn(u, "LoadIconW", _VP, _VP, _VP)
            self.DestroyIcon = fn(u, "DestroyIcon", wt.BOOL, _VP)
            self.GetSystemMetrics = fn(u, "GetSystemMetrics", _INT, _INT)
            self.Shell_NotifyIconW = fn(s, "Shell_NotifyIconW", wt.BOOL, wt.DWORD, ctypes.POINTER(NOTIFYICONDATAW))
            self.GetModuleHandleW = fn(k, "GetModuleHandleW", _VP, ctypes.c_wchar_p)
            # the names build_native_menu uses
            self.create_popup = self.CreatePopupMenu
            self.append = self.AppendMenuW
            self.set_default = lambda h, cid: self.SetMenuDefaultItem(h, cid, 0)
            self.destroy = self.DestroyMenu

    _class_counter = itertools.count(1)

    class Icon:
        def __init__(self, name, image, title, menu=None):
            self.name, self.menu = name, menu
            self._image = image
            self._title = str(title)[:127]
            self.on_error = None              # optional callable(text) for problems that have nowhere else to go
            self.hwnd = 0
            self.visible = False              # True once Windows has accepted the icon
            self._api = None
            self._hicon = 0
            self._own_icon = False
            self._thread = None
            self._ready = threading.Event()
            self._error = None
            self._taskbar_msg = 0
            self._wndproc = None
            self._class = f"USBLauncherTray{os.getpid()}_{next(_class_counter)}"
            self._stopped = False

        # -- public -------------------------------------------------------------- #
        @property
        def title(self) -> str:
            return self._title

        @title.setter
        def title(self, text) -> None:
            self._title = str(text)[:127]
            if self.visible:
                nid = self._nid(NIF_TIP)
                self._api.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

        def run_detached(self) -> None:
            self._thread = threading.Thread(target=self._run, name="tray", daemon=True)
            self._thread.start()
            self._ready.wait(15)
            if self._error:
                raise RuntimeError(self._error)

        def update_menu(self) -> None:
            pass                              # the menu is built from the callable each time it opens, so it is never stale

        def notify(self, message, title=None) -> None:
            if not self.visible:
                return
            nid = self._nid(NIF_INFO)
            nid.szInfo = str(message)[:255]
            nid.szInfoTitle = str(title or self.name)[:63]
            nid.dwInfoFlags = NIIF_INFO
            self._api.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

        def stop(self) -> None:
            self._stopped = True
            t = self._thread
            if self.hwnd and t is not None and t.is_alive():
                self._api.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
                t.join(3)
                if t.is_alive() and self.visible:      # e.g. a menu is open and holds the tray thread: remove the icon anyway
                    self._api.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid(0)))
                    self.visible = False

        # -- inside the tray thread ------------------------------------------------ #
        def _report(self, text: str) -> None:
            try:
                if self.on_error:
                    self.on_error(text)
            except Exception:
                pass

        def _nid(self, flags: int) -> NOTIFYICONDATAW:
            nid = NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            nid.hWnd = self.hwnd
            nid.uID = 1
            nid.uFlags = flags
            nid.uCallbackMessage = CALLBACK_MESSAGE
            nid.hIcon = self._hicon
            nid.szTip = self._title
            return nid

        def _make_icon(self) -> None:
            """An icon handle from the Pillow image: saved as a small multi-size .ico and loaded by Windows (which then
            picks the size the tray wants). Falls back to the stock application icon."""
            api = self._api
            try:
                img = self._image.convert("RGBA").resize((64, 64))
                buf = io.BytesIO()
                img.save(buf, format="ICO", sizes=[(16, 16), (20, 20), (24, 24), (32, 32), (48, 48), (64, 64)])
                fd, path = tempfile.mkstemp(suffix=".ico", prefix="usbl_")
                try:
                    with os.fdopen(fd, "wb") as f:
                        f.write(buf.getvalue())
                    h = api.LoadImageW(None, path, IMAGE_ICON, api.GetSystemMetrics(SM_CXSMICON), api.GetSystemMetrics(SM_CYSMICON),
                                       LR_LOADFROMFILE)
                finally:
                    try:
                        os.unlink(path)
                    except OSError:
                        pass
                if h:
                    self._hicon, self._own_icon = h, True
                    return
            except Exception as e:
                self._report(f"tray icon image failed: {e}")
            self._hicon, self._own_icon = api.LoadIconW(None, IDI_APPLICATION), False

        def _add(self) -> bool:
            nid = self._nid(NIF_MESSAGE | NIF_ICON | NIF_TIP)
            self.visible = bool(self._api.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)))
            return self.visible

        def _run(self) -> None:
            api = None
            try:
                api = self._api = _Api()
                self._make_icon()
                self._taskbar_msg = api.RegisterWindowMessageW("TaskbarCreated")
                self._wndproc = WNDPROC(self._on_message)
                inst = api.GetModuleHandleW(None)
                wc = WNDCLASSEXW()
                wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
                wc.lpfnWndProc = self._wndproc
                wc.hInstance = inst
                wc.lpszClassName = self._class
                if not api.RegisterClassExW(ctypes.byref(wc)):
                    raise OSError(f"RegisterClassEx failed ({ctypes.get_last_error()})")
                # a normal (never shown) top-level window: message-only windows do not get the TaskbarCreated broadcast
                self.hwnd = api.CreateWindowExW(0, self._class, self.name, 0, 0, 0, 0, 0, None, None, inst, None)
                if not self.hwnd:
                    raise OSError(f"CreateWindowEx failed ({ctypes.get_last_error()})")
                for _ in range(8):                # at log-in the taskbar can be a moment late
                    if self._add():
                        break
                    time.sleep(0.4)
                if not self.visible:
                    raise OSError("Windows would not add the tray icon (no taskbar?)")
            except Exception as e:
                self._error = str(e)
                self._ready.set()
                self._cleanup()
                return
            self._ready.set()
            try:
                msg = MSG()
                while api.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    api.TranslateMessage(ctypes.byref(msg))
                    api.DispatchMessageW(ctypes.byref(msg))
            finally:
                self._cleanup()

        def _cleanup(self) -> None:
            api = self._api
            if api is None:
                return
            if self.visible and self.hwnd:
                api.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid(0)))
                self.visible = False
            if self.hwnd:
                api.DestroyWindow(self.hwnd)
                self.hwnd = 0
            api.UnregisterClassW(self._class, api.GetModuleHandleW(None))
            if self._own_icon and self._hicon:
                api.DestroyIcon(self._hicon)
            self._hicon = 0

        def _on_message(self, hwnd, msg, wparam, lparam):
            api = self._api
            try:
                if msg == CALLBACK_MESSAGE:
                    event = lparam & 0xFFFF
                    if event == WM_LBUTTONUP:
                        self._activate_default()
                    elif event == WM_RBUTTONUP:
                        self._popup()
                    return 0
                if msg == self._taskbar_msg and self._taskbar_msg:
                    # Explorer restarted: its tray is empty, so put the icon back. Adding an icon that is already there fails,
                    # so any stale entry is removed first (that call just fails when there is none).
                    api.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid(0)))
                    self._add()
                    return 0
                if msg == WM_CLOSE:
                    api.DestroyWindow(hwnd)
                    self.hwnd = 0
                    return 0
                if msg == WM_DESTROY:
                    if self.visible:
                        api.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid(0)))
                        self.visible = False
                    api.PostQuitMessage(0)
                    return 0
            except Exception as e:
                self._report(f"tray message failed: {e}")
            return api.DefWindowProcW(hwnd, msg, wparam, lparam)

        def _items(self) -> list:
            return self.menu.items() if self.menu is not None else []

        def _call(self, item) -> None:
            if item is None or item.action is None or not item.enabled:
                return
            try:
                item.action(self, item)
            except Exception as e:
                self._report(f"tray action {item.text!r} failed: {e}")

        def _activate_default(self) -> None:
            for it in self._items():
                if it is not Menu.SEPARATOR and it.default and it.enabled:
                    self._call(it)
                    return

        def _popup(self) -> None:
            api = self._api
            commands: dict = {}
            handle = build_native_menu(api, self._items(), commands)
            try:
                pt = wt.POINT()
                api.GetCursorPos(ctypes.byref(pt))
                api.SetForegroundWindow(self.hwnd)        # without this the menu would not close when you click elsewhere
                cmd = api.TrackPopupMenu(handle, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY, pt.x, pt.y, 0, self.hwnd, None)
                api.PostMessageW(self.hwnd, WM_NULL, 0, 0)
            finally:
                api.DestroyMenu(handle)                   # also destroys the submenus
            if cmd:
                self._call(commands.get(cmd))
