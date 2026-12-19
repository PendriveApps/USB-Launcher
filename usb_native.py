#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""
USB Launcher - the program itself: the Tk window, the tray icon and its menu, the global hotkey (Windows), the drive icon, the
one-instance control socket and the log, on top of the scanner, library and data layer.

* Needs no browser, no web server, nothing installed on the PC: Python's own Tk toolkit draws the window, Pillow makes the
  thumbnails, miniaudio plays music, and an optional ffmpeg program next to the launcher plays video and the rarer audio types.
* The scanner, library, tags, documents, trash and duplicate hiding live in the usb_*.py modules; the window is nat_*.py.

Run `python usb_native.py --list` to print how your drive gets categorised without starting anything.
"""
from __future__ import annotations

import ctypes
import os
import queue
import socket
import sys
import tempfile
import threading
import time

import usb_common
import usb_core
from usb_common import APP_NAME, IS_WIN
from usb_core import Core, app_dir, parse_hotkey

try:
    from PIL import Image          # (ImageDraw/ImageFont are not used: they pull in FreeType and slow start-up)
except Exception:
    Image = None

FROZEN = usb_core.FROZEN
if IS_WIN:
    from ctypes import wintypes as wt
    _user32, _kernel32 = ctypes.windll.user32, ctypes.windll.kernel32


LOG_PATH = ""


def log(msg: str) -> None:
    """Append to .launcher/launcher.log (a windowed exe has no console, so this is where problems get written)."""
    try:
        if LOG_PATH:
            if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > 200_000:
                os.remove(LOG_PATH)
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# one launcher per drive: a second start just asks the first to show its window
# --------------------------------------------------------------------------- #
def instance_file(core: Core) -> str:
    return os.path.join(core.data_dir, "instance.json")


class Control:
    """A tiny local socket (127.0.0.1 only) so a second start can say 'show your window' or 'quit'."""

    def __init__(self, core: Core, cmds: queue.Queue):
        self.core, self.cmds = core, cmds
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.port = self.sock.getsockname()[1]
        self.token = os.urandom(8).hex()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            try:
                conn.settimeout(2)
                line = conn.recv(200).decode("utf-8", "replace").strip().split()
                if len(line) == 2 and line[0] == self.token:
                    self.cmds.put(line[1])
                    conn.sendall(b"ok")
            except Exception:
                pass
            finally:
                conn.close()

    def write_info(self):
        os.makedirs(self.core.data_dir, exist_ok=True)
        usb_core.write_json(instance_file(self.core), {"pid": os.getpid(), "port": self.port, "token": self.token})

    def stop(self):
        try:
            self.sock.close()
        except OSError:
            pass
        try:
            os.remove(instance_file(self.core))
        except OSError:
            pass


def send_command(core: Core, cmd: str) -> bool:
    info = usb_core.read_json(instance_file(core), {})
    if not isinstance(info, dict) or "port" not in info:
        return False
    try:
        with socket.create_connection(("127.0.0.1", int(info["port"])), timeout=1.5) as s:
            s.sendall(f"{info.get('token', '')} {cmd}".encode())
            return s.recv(8) == b"ok"
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# The tray icon and the drive icon
# --------------------------------------------------------------------------- #
def make_tray_image(base: str):
    for name in ("launcher.png", "launcher.ico"):
        p = os.path.join(base, name)
        if os.path.exists(p):
            try:
                return Image.open(p).convert("RGBA").resize((64, 64))
            except Exception:
                pass
    import base64
    import io
    return Image.open(io.BytesIO(base64.b64decode(usb_common.TRAY_PNG_B64))).convert("RGBA")


def ensure_drive_icon(core) -> None:
    """Windows ignores autorun commands on USB sticks but still honours the icon and label in autorun.inf."""
    if not IS_WIN or not core.cfg.data.get("drive_icon", True) or not FROZEN:
        return
    exe = next((c for c in (sys.argv[0], sys.executable) if c and c.lower().endswith(".exe") and os.path.isfile(c)
                and os.path.basename(c).lower() not in ("python.exe", "pythonw.exe")), None)
    if not exe:
        return
    exe = os.path.abspath(exe)
    root = os.path.splitdrive(exe)[0] + "\\"
    if ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root)) != 2:      # removable drives only
        return
    inf = os.path.join(root, "autorun.inf")
    if os.path.exists(inf):
        return
    rel = os.path.relpath(exe, root)
    try:
        with open(inf, "w", encoding="ascii", errors="replace", newline="\r\n") as f:
            f.write(f"[AutoRun]\nlabel={APP_NAME}\nicon={rel},0\n")
        ctypes.windll.kernel32.SetFileAttributesW(ctypes.c_wchar_p(inf), 0x2 | 0x4)    # hidden + system
        log(f"wrote {inf}")
    except Exception as e:
        log(f"could not write autorun.inf: {e!r}")


# --------------------------------------------------------------------------- #
class Shell:
    """The program: owns the data layer, the tray icon, the hotkeys and the window."""

    def __init__(self, core: Core, use_tray: bool = True):
        import usb_service
        self.core = core
        self.use_tray = use_tray
        self.service = usb_service.Service(core)           # the data layer, used in-process
        self.cmds: queue.Queue = queue.Queue()
        self.app = None
        self.icon = None
        self.hotkey_tid = 0

    def launch(self, it):
        try:
            self.core.launch(it)
        except Exception as e:
            self.core.notify("Could not start", f"{it.name}: {e}")

    # -- tray --------------------------------------------------------------- #
    def _entry(self, it):
        import usb_tray
        def act(icon, item):                      # the tray calls every action as action(icon, item)
            self._safe(self.launch, it)
        return usb_tray.MenuItem(it.name.replace("&", "&&"), act)

    def _groups(self) -> dict:
        try:
            g = self.service.prefs().get("groups", {})
            return {str(n): [r for r in v if isinstance(r, str)] for n, v in g.items() if isinstance(v, list) and v} if isinstance(g, dict) else {}
        except Exception:
            return {}

    def _group_entry(self, name, rels):
        import usb_tray
        def act(icon, item):                      # the tray calls every action as action(icon, item)
            self._safe(self._start_group, rels)
        return usb_tray.MenuItem(f"{name} ({len(rels)})".replace("&", "&&"), act)

    def _start_group(self, rels):
        for rel in rels:
            it = self.core.find(rel)
            if it is not None:
                self.launch(it)
                time.sleep(0.5)

    def _menu_items(self):
        try:
            return self._build_menu()
        except Exception:
            import traceback
            log("building the tray menu failed: " + traceback.format_exc())
            import usb_tray
            MI = usb_tray.MenuItem           # a menu that always works, so the icon is never dead
            return [MI("Open launcher", lambda i, m: self._safe(self.open), default=True),
                    MI("Quit", lambda i, m: self._safe(self.quit))]

    def _build_menu(self):
        import usb_tray
        MI, M = usb_tray.MenuItem, usb_tray.Menu
        c, cfg = self.core, self.core.cfg
        out = [MI("Open launcher", lambda i, m: self._safe(self.open), default=True),
               MI("Search…", lambda i, m: self._safe(self.open, True))]
        if c.pins:
            out.append(M.SEPARATOR)
            out += [self._entry(i) for i in c.pins]
        groups = self._groups()
        if groups:
            out.append(M.SEPARATOR)
            out.append(MI("Launch groups", M(*[self._group_entry(n, g) for n, g in groups.items()])))
        out.append(M.SEPARATOR)
        rec = c.recent_items()[:cfg.recent_count]
        if rec:
            out.append(MI("Recent", M(*[self._entry(i) for i in rec])))
        for cat in c.category_names():
            if cat in ("Music", "Pictures", "Movies", "Documents"):
                continue                      # these are browsed in the window, not in a menu
            its = c.cat_items(cat)
            sub = [self._entry(i) for i in its[:cfg.menu_limit]]
            if len(its) > cfg.menu_limit:
                sub += [M.SEPARATOR, MI(f"Show all {len(its)}…", lambda i, m: self._safe(self.open, True))]
            out.append(MI(f"{cat} ({len(its)})".replace("&", "&&"), M(*sub)))
        if not c.items:
            out.append(MI("(nothing found yet)", None, enabled=False))
        out += [M.SEPARATOR,
                MI("Rescan drive", lambda i, m: self._safe(c.rescan, True, True)),
                MI("Open drive folder", lambda i, m: self._safe(c.open_drive)),
                MI("Eject drive", lambda i, m: self._safe(self._eject)),
                MI("Edit config", lambda i, m: self._safe(c.edit_config_file)),
                MI("Quit", lambda i, m: self._safe(self.quit))]
        return self._now_playing_menu() + out

    def _now_playing_menu(self) -> list:
        """For when the window is closed: the current song with Play/Pause, Next, Previous and Stop at the top of the tray menu."""
        try:
            pl = self.app.player if self.app else None
            cur = getattr(pl, "cur", None)
            if cur is None:
                return []
            import usb_tray
            MI, M = usb_tray.MenuItem, usb_tray.Menu
            name = cur.name if len(cur.name) < 40 else cur.name[:37] + "…"
            paused = bool(pl.paused)
            put = self.cmds.put
            return [MI(("❚❚ " if paused else "♪ ") + name.replace("&", "&&"), None, enabled=False),
                    MI("Play" if paused else "Pause", lambda i, m: put("pp")),
                    MI("Next song", lambda i, m: put("next")),
                    MI("Previous song", lambda i, m: put("prev")),
                    MI("Stop music", lambda i, m: put("stop")),
                    M.SEPARATOR]
        except Exception:
            log("now-playing tray menu failed")
            return []

    def _safe(self, fn, *a):
        """Run a tray action off the tray's message thread, logging any failure."""
        def run():
            try:
                fn(*a)
            except Exception:
                import traceback
                log("tray action failed: " + traceback.format_exc())
        threading.Thread(target=run, daemon=True).start()

    def _eject(self):
        err = self.core.eject()
        if err:
            self.core.notify("Eject", err)
        else:
            self.quit()

    def start_tray(self) -> bool:
        if not self.use_tray or Image is None:
            return False
        try:
            import usb_tray
            if not usb_tray.available():
                return False                      # no tray on this system: the window opens instead
            self.icon = usb_tray.Icon("usb_launcher", make_tray_image(self.core.base), APP_NAME,
                                      menu=usb_tray.Menu(self._menu_items))
            self.icon.on_error = log
            self.icon.run_detached()
        except Exception as e:
            print("No tray icon:", e, file=sys.stderr)
            self.icon = None
            return False
        self.core.listeners.append(self._refresh_menu)
        self.core.notify_hook = self._balloon
        return True

    def _refresh_menu(self):
        try:
            if self.icon:
                self.icon.update_menu()
        except Exception:
            pass

    def _balloon(self, title, msg):
        try:
            if self.icon:
                self.icon.notify(msg, title)
        except Exception:
            pass

    # -- hotkeys (Windows) ---------------------------------------------------- #
    def start_hotkey(self):
        if IS_WIN:
            self._open_hotkey()                   # the one set in launcher.json (if any)
            self._media_keys()                    # the keyboard's play/pause, next, previous, stop

    def _open_hotkey(self):
        cfg = self.core.cfg
        if not IS_WIN or not cfg.hotkey:
            return
        try:
            mods, vk = parse_hotkey(cfg.hotkey)
        except ValueError as e:
            self.core.notify("Hotkey", f"Invalid hotkey in launcher.json: {e}")
            return

        def run():
            self.hotkey_tid = _kernel32.GetCurrentThreadId()
            if not _user32.RegisterHotKey(None, 1, mods | 0x4000, vk):  # MOD_NOREPEAT
                self.core.notify("Hotkey", f"'{cfg.hotkey}' is already used by another program.")
                return
            msg = wt.MSG()
            while _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == 0x0312:  # WM_HOTKEY
                    self.open(True)
            _user32.UnregisterHotKey(None, 1)
        threading.Thread(target=run, daemon=True).start()

    def _media_keys(self):
        keys = {0xB3: "pp", 0xB0: "next", 0xB1: "prev", 0xB2: "stop"}       # play/pause, next, previous, stop

        def run():
            try:
                got = [vk for n, vk in enumerate(keys, 21) if _user32.RegisterHotKey(None, n, 0x4000, vk)]
                if not got:
                    return
                msg = wt.MSG()
                while _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    if msg.message == 0x0312:
                        vk = list(keys)[msg.wParam - 21]
                        self.cmds.put(keys[vk])
            except Exception:
                log("media keys unavailable")
        threading.Thread(target=run, daemon=True).start()

    # -- the window: tray and hotkey threads hand their work to the Tk thread through `cmds` -------------- #
    def open(self, search: bool = False):
        self.cmds.put("search" if search else "show")

    def quit(self):
        self.cmds.put("quit")

    def now_changed(self):
        """Called by the player when the song or play/pause state changes: refresh the tray menu and tooltip."""
        icon = getattr(self, "icon", None)
        if not icon:
            return
        try:
            cur = self.app.player.cur
            icon.title = APP_NAME if cur is None else f"{APP_NAME} - {cur.name}"[:120]
            icon.update_menu()
        except Exception:
            pass

    def _poll(self):
        app = self.app
        try:
            while True:
                cmd = self.cmds.get_nowait()
                if cmd in ("pp", "next", "prev", "stop"):
                    pl = app.player
                    if cmd == "pp":
                        pl.toggle()
                    elif pl.cur is not None:
                        {"next": pl.next, "prev": pl.prev, "stop": pl.stop}[cmd]()
                elif cmd in ("show", "search"):
                    app.show(search=(cmd == "search"))
                elif cmd == "quit":
                    app.quit()
                    return
        except queue.Empty:
            pass
        if not app.closing:
            app.root.after(150, self._poll)

    def run(self, open_now: bool) -> int:
        c = self.core
        c.rescan()
        os.makedirs(c.data_dir, exist_ok=True)
        import nat_app
        control = Control(c, self.cmds)
        control.write_info()
        try:
            self.app = nat_app.App(c, self.service, shell=self)
        except Exception:
            import traceback
            log("could not start the window: " + traceback.format_exc())
            raise
        self.service._after_scan()
        tray = self.start_tray()
        log(f"native window ready tray={tray}")
        self.start_hotkey()
        ensure_drive_icon(c)
        want_open = open_now or c.cfg.data.get("open_on_start", True) or not tray
        if want_open:
            self.app.show()
        self.app.root.after(150, self._poll)
        try:
            self.app.root.mainloop()
        finally:
            self.shutdown()
            control.stop()
        return 0

    def shutdown(self):
        try:
            if self.icon:
                self.icon.stop()
        except Exception:
            pass
        if IS_WIN and self.hotkey_tid:
            _user32.PostThreadMessageW(self.hotkey_tid, 0x12, 0, 0)


# --------------------------------------------------------------------------- #
def print_listing(core: Core, force: bool) -> None:
    items = usb_core.Scanner(core.cfg, core.data_dir, core.self_paths).scan(force)
    by_cat: dict[str, list] = {}
    for it in items:
        by_cat.setdefault(it.category, []).append(it)
    print(f"Launcher folder : {core.base}")
    print(f"Scanning        : {', '.join(core.cfg.scan_roots)}")
    for cat in core.cfg.order:
        its = by_cat.get(cat)
        if not its:
            continue
        print(f"\n[{cat}] {len(its)}")
        for it in its[:40]:
            print(f"  {it.name:<40} {it.rel}")
        if len(its) > 40:
            print(f"  … {len(its) - 40} more")
    if core.pins:
        print("\n[Pinned]")
        for p in core.pins:
            print(f"  {p.name:<40} {p.rel}{'' if os.path.exists(p.path) else '   (MISSING)'}")
    print(f"\n{len(items)} items total")


def main() -> int:
    global LOG_PATH
    args = sys.argv[1:]
    base = app_dir()
    if "--selftest" in args:
        return selftest(base)
    if "--licenses" in args:
        for n in ("LICENSE", "THIRD_PARTY_NOTICES.txt"):
            print(usb_common.read_bundled(n) or f"({n} not found next to the program)")
        return 0
    if "--help" in args or "-h" in args:
        print(__doc__)
        print("Options:  --list  print categorisation and exit   --rescan  ignore the folder cache\n"
              "          --no-tray  no tray icon (quits when you close the window)\n"
              "          --open  always open the window on start\n"
              "          --quit  stop the launcher that is already running\n"
              "          --selftest  check that every component works (useful for a built exe)\n"
              "          --licenses  print the licence and third-party notices")
        return 0
    core = Core(base, main_file=__file__)
    if "--list" in args:
        print_listing(core, "--rescan" in args)
        return 0
    if "--quit" in args:
        send_command(core, "quit")
        return 0
    if send_command(core, "show"):                  # already running: bring its window forward
        return 0
    if IS_WIN:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
        try:
            os.makedirs(core.data_dir, exist_ok=True)
            ctypes.windll.kernel32.SetFileAttributesW(core.data_dir, 0x2)
        except Exception:
            pass
    os.chdir(tempfile.gettempdir())                 # never hold the drive open as a working directory
    LOG_PATH = os.path.join(core.data_dir, "launcher.log")
    log(f"starting {APP_NAME} {usb_common.VERSION} (native) frozen={usb_core.FROZEN} args={args}")
    shell = Shell(core, use_tray="--no-tray" not in args)
    try:
        return shell.run(open_now="--open" in args)
    except KeyboardInterrupt:
        shell.shutdown()
        return 0


def selftest(base: str) -> int:
    import importlib
    lines, ok = [f"{APP_NAME} self-test (native)  (frozen={usb_core.FROZEN}, python {sys.version.split()[0]}, {sys.platform})", f"launcher folder: {base}", ""], True

    def check(label, fn, required=False):
        nonlocal ok
        try:
            lines.append(f"  OK    {label}: {fn()}")
        except Exception as e:
            lines.append(f"  {'FAIL' if required else 'skip'}  {label}: {str(e)[:160]}")
            ok = ok and not required
    check("Pillow", lambda: importlib.import_module("PIL").__version__, True)
    check("Tk", lambda: importlib.import_module("tkinter").TkVersion, True)

    def tk_pictures():
        """Draw a picture in a real Tk window: catches a build that is missing Pillow's Tk bridge (the window would not open)."""
        import tkinter
        from PIL import Image, ImageTk
        try:
            r = tkinter.Tk()
        except tkinter.TclError:
            return "no display here, not tested"
        try:
            r.withdraw()
            ImageTk.PhotoImage(Image.new("RGB", (4, 4)), master=r)
        finally:
            r.destroy()
        return "pictures can be drawn in the window"
    check("Pillow in Tk (pictures)", tk_pictures, True)
    def tray():
        import usb_tray
        if not usb_tray.available():
            raise RuntimeError("the tray icon needs Windows")
        return "tray icon functions present (own code)"
    check("tray icon", tray, IS_WIN)
    def snd():
        import io
        import wave
        mod = importlib.import_module("miniaudio")
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(8000)
            w.writeframes(b"\x00\x00" * 160)
        if mod.decode(buf.getvalue()).num_frames <= 0:
            raise RuntimeError("decoded nothing")
        return f"{mod.__version__}, decodes audio"
    check("miniaudio (sound)", snd, True)
    check("pypdfium2 (PDF pages)", lambda: importlib.import_module("pypdfium2") and "present")

    def ff():
        import nat_player
        p = nat_player.ffmpeg()
        if not p:
            raise RuntimeError("not found (video and M4A/AAC/WMA/Opus need ffmpeg next to the launcher)")
        return p
    check("ffmpeg (video, other audio)", ff)
    def sevenzip():
        import bz2
        import lzma
        import zlib
        raw = b"7z reader self-test " * 20
        f = [{"id": lzma.FILTER_LZMA2, "preset": 1}]
        if lzma.decompress(lzma.compress(raw, format=lzma.FORMAT_RAW, filters=f), format=lzma.FORMAT_RAW, filters=f) != raw:
            raise RuntimeError("lzma gave back different data")
        if bz2.decompress(bz2.compress(raw)) != raw:
            raise RuntimeError("bz2 gave back different data")
        if zlib.decompress(zlib.compress(raw)) != raw:
            raise RuntimeError("zlib gave back different data")
        importlib.import_module("usb_7z")
        return ".7z archives can be read (lzma, bz2, zlib)"
    check("7-Zip reader", sevenzip, True)
    for mod in ("usb_core", "usb_lib", "usb_tags", "usb_docs", "usb_trash", "usb_extra", "usb_service", "nat_theme", "nat_widgets", "nat_data",
                "nat_views", "nat_viewers", "nat_dialogs", "nat_playerbar", "nat_app"):
        check(mod, lambda m=mod: importlib.import_module(m) and "ok", True)
    check("licence text", lambda: "present" if usb_common.read_bundled("LICENSE") else (_ for _ in ()).throw(RuntimeError("LICENSE not found")))
    lines += ["", "RESULT: " + ("all required parts present" if ok else "something required is missing")]
    print("\n".join(lines))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
