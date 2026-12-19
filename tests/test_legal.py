# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""Licence hygiene: these fail if a release would go out without the notices it needs."""
import os
import stat
import sys
import sysconfig
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "legal"))


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read().replace("\r\n", "\n")


class Hygiene(unittest.TestCase):
    def test_every_python_file_has_licence_and_copyright_header(self):
        bad = []
        for base, dirs, files in os.walk(ROOT):
            dirs[:] = [d for d in dirs if d not in ("__pycache__", ".git", "dist", "build")]
            for f in files:
                if f.endswith(".py"):
                    head = "".join(open(os.path.join(base, f), encoding="utf-8").readlines()[:4])
                    if "SPDX-License-Identifier: GPL-3.0-or-later" not in head or "Copyright" not in head:
                        bad.append(os.path.relpath(os.path.join(base, f), ROOT))
        self.assertEqual(bad, [])

    def test_licence_file_is_the_gpl_3(self):
        lic = read(os.path.join(ROOT, "LICENSE"))
        for must in ("GNU GENERAL PUBLIC LICENSE", "Version 3, 29 June 2007", "END OF TERMS AND CONDITIONS", "NO WARRANTY"):
            self.assertIn(must, lic, must)
        self.assertEqual(lic.strip(), read(os.path.join(ROOT, "legal", "texts", "GPL-3")).strip())

    def test_the_gpl_texts_a_bundled_ffmpeg_needs_are_still_shipped(self):
        for t in ("GPL-3", "LGPL-3"):
            self.assertTrue(read(os.path.join(ROOT, "legal", "texts", t)).strip(), t)

    def test_nothing_in_the_program_still_calls_itself_freeware_or_proprietary(self):
        for f in ("README.md", "usb_common.py", "CHANGELOG.md", "build_exe.py"):
            text = read(os.path.join(ROOT, f)).lower()
            for gone in ("freeware", "proprietary", "not open source", "not open-source"):
                self.assertNotIn(gone, text, f"{f}: {gone}")

    def test_no_stray_local_run_output_in_the_source_tree(self):
        self.assertFalse(os.path.exists(os.path.join(ROOT, ".launcher")), "a .launcher data folder from a test run is in the tree")
        self.assertFalse(os.path.exists(os.path.join(ROOT, "launcher.json")))


class Notices(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import make_notices
        sites = sorted({sysconfig.get_paths()[k] for k in ("purelib", "platlib")} | set(__import__("site").getsitepackages()))
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = os.path.join(cls.tmp.name, "N.txt")
        cls.rc, cls.text = make_notices.generate(sites, cls.out, roots=["pillow", "miniaudio", "pypdfium2"])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_generation_succeeds(self):
        self.assertEqual(self.rc, 0)

    def test_bundled_components_are_credited(self):
        t = self.text
        for needle in ("Pillow", "miniaudio", "pypdfium2", "Tcl/Tk", "----- Tcl-Tk.txt -----", "----- Apache-2.0 -----"):
            self.assertIn(needle.lower(), t.lower(), needle)

    def test_no_copyleft_texts_when_nothing_copyleft_is_bundled(self):
        low = self.text.lower()
        for gone in ("----- gpl-3 -----", "----- lgpl-3 -----"):
            self.assertNotIn(gone, low, gone)

    def test_a_bundled_ffmpeg_brings_its_gpl_and_lgpl_texts(self):
        import make_notices
        sites = sorted({sysconfig.get_paths()[k] for k in ("purelib", "platlib")} | set(__import__("site").getsitepackages()))
        rc, text = make_notices.generate(sites, os.path.join(self.tmp.name, "F.txt"), roots=["pillow"],
                                         extras=[("FFmpeg program", "LGPL-2.1-or-later as built", "https://ffmpeg.org/", "", "copyright-ffmpeg.txt")])
        self.assertEqual(rc, 0)
        for t in ("----- GPL-3 -----", "----- LGPL-3 -----", "----- LGPL-2.1 -----"):
            self.assertIn(t, text)


class BundleGuard(unittest.TestCase):
    """build_exe.check_bundle: a package that an optional import pulled in from the build PC must stop the build."""

    def test_the_expected_contents_pass(self):
        import build_exe
        mods = ["PIL.Image", "miniaudio", "_miniaudio", "_cffi_backend", "usb_core", "nat_app", "tkinter.ttk", "os", "json", "encodings.utf_8",
                "pypdfium2._helpers", "pypdfium2_raw.bindings", "pyimod01_archive", "__main__", "usb_native", "multiprocessing-preLoad"]
        paths = ["PIL/_imaging.so", "pillow.libs/libz-abc.so.1", "pypdfium2_raw/libpdfium.so", "pypdfium2-5.6.0.dist-info/METADATA",
                 "_tcl_data/init.tcl", "_tk_data/tk.tcl", "python3.12/lib-dynload/_ssl.so", "libpython3.12.so.1.0", "THIRD_PARTY_NOTICES.txt", "tcl/tcl8.6/init.tcl"]
        self.assertEqual(build_exe.unexpected_bundled(mods, paths), [])

    def test_opencv_pypdf_and_friends_are_caught(self):
        import build_exe
        bad = build_exe.unexpected_bundled(["PIL.Image", "cv2", "cv2-preLoad", "pypdf._reader", "defusedxml.ElementTree", "numpy.core"],
                                           ["opencv_contrib_python.libs/libopenblas.so", "cv2/data/haar.xml", "somepkg-1.0.dist-info/METADATA", "pillow.libs/ok.so"])
        self.assertEqual(bad, ["cv2", "defusedxml", "numpy", "opencv_contrib_python.libs", "pypdf", "somepkg-1.0.dist-info"])

    def test_check_bundle_stops_the_build_and_names_the_package(self):
        import build_exe
        with self.assertRaises(SystemExit) as cm:
            build_exe.check_bundle((["cv2"], []), "Nuitka")
        self.assertIn("cv2", str(cm.exception))
        self.assertIn("EXCLUDE", str(cm.exception))
        build_exe.check_bundle((["PIL"], ["PIL/x.so"]), "Nuitka")           # does not raise

    def test_what_nuitka_and_pyinstaller_wrote_is_read_correctly(self):
        import build_exe
        with tempfile.TemporaryDirectory() as d:
            rep = os.path.join(d, "r.xml")
            with open(rep, "w", encoding="utf-8") as f:
                f.write('<r><module name="PIL.Image"/><module name="cv2"/><included_dll dest_path="cv2/qt/x.so"/>'
                        '<included_extension dest_path="PIL/_imaging.so"/><data_file dest_path="pypdf/data.bin"/></r>')
            mods, paths = build_exe.nuitka_contents(rep)
            self.assertEqual(mods, ["PIL.Image", "cv2"])
            self.assertEqual(sorted(paths), ["PIL/_imaging.so", "cv2/qt/x.so", "pypdf/data.bin"])
            self.assertEqual(build_exe.unexpected_bundled(mods, paths), ["cv2", "pypdf"])
            self.assertIsNone(build_exe.nuitka_contents(os.path.join(d, "missing.xml")))
            work = os.path.join(d, "work", "App")
            os.makedirs(work)
            with open(os.path.join(work, "PKG-00.toc"), "w") as f:
                f.write("('x.pkg', {}, [('opt', '', 'OPTION'), ('miniaudio', 'p', 'PYMODULE'), ('cv2/cv2.so', 'p', 'EXTENSION'), ('libx.so', 'p', 'BINARY')])")
            with open(os.path.join(work, "PYZ-00.toc"), "w") as f:
                f.write("('x.pyz', [('pypdf', 'p', 'PYMODULE'), ('os', 'p', 'PYMODULE')])")
            mods, paths = build_exe.pyinstaller_contents(os.path.join(d, "work"), "App")
            self.assertEqual(sorted(mods), ["miniaudio", "os", "pypdf"])
            self.assertEqual(paths, ["cv2/cv2.so"])
            self.assertIsNone(build_exe.pyinstaller_contents(os.path.join(d, "work"), "Nope"))

    def test_the_known_offenders_are_excluded_and_the_allow_list_matches_the_notices(self):
        import build_exe
        import make_notices
        for m in ("cv2", "pypdf", "defusedxml", "pypdfium2._cli", "pypdfium2_cfg", "pypdfium2_cli"):
            self.assertIn(m, build_exe.EXCLUDE)
        for root in make_notices.ROOTS:                          # everything the notices cover may be bundled ...
            self.assertIn(root.lower().replace("pillow", "pil"), {x.lower() for x in build_exe.ALLOWED_THIRD_PARTY}, root)
        for allowed in ("PIL", "miniaudio", "pypdfium2"):        # ... and nothing is allowed that the notices do not cover
            self.assertIn(allowed.lower().replace("pil", "pillow"), {r.lower() for r in make_notices.ROOTS} | {"miniaudio", "pypdfium2"})
        self.assertNotIn("pypdf", {x.lower() for x in build_exe.ALLOWED_THIRD_PARTY})


@unittest.skipIf(os.name == "nt", "uses a shell script as a stand-in for ffmpeg")
class FfmpegNotice(unittest.TestCase):
    def fake(self, d, banner):
        p = os.path.join(d, "ffmpeg")
        with open(p, "w") as f:
            f.write("#!/bin/sh\ncat <<'EOF'\n" + banner + "\nEOF\n")
        os.chmod(p, os.stat(p).st_mode | stat.S_IEXEC)
        return p

    def test_licence_follows_the_build_configuration(self):
        import build_exe
        cases = [("--enable-gpl --enable-version3", "GPL-3.0-or-later"), ("--enable-gpl", "GPL-2.0-or-later"),
                 ("--enable-version3", "LGPL-3.0-or-later"), ("--disable-gpl", "LGPL-2.1-or-later")]
        with tempfile.TemporaryDirectory() as d:
            for conf, want in cases:
                p = self.fake(d, f"ffmpeg version 7.1.2 Copyright (c) 2000-2025\nconfiguration: {conf}")
                entry = build_exe.ffmpeg_notice(p)
                self.assertTrue(entry[1].startswith(want), (conf, entry[1]))
                self.assertIn("7.1.2", entry[2])
                self.assertEqual(entry[4], "copyright-ffmpeg.txt")

    def test_gpl_and_lgpl_builds_are_accepted(self):
        import build_exe
        with tempfile.TemporaryDirectory() as d:
            p = self.fake(d, "ffmpeg version 7.1.2\nconfiguration: --enable-gpl --enable-version3")
            self.assertIn("GPL", build_exe.ffmpeg_notice(p)[1])
            q = self.fake(d, "ffmpeg version 7.1.2\nconfiguration: --enable-version3 --disable-gpl")
            self.assertTrue(build_exe.ffmpeg_notice(q)[1].startswith("LGPL"))

    def test_nonfree_build_is_refused(self):
        import build_exe
        with tempfile.TemporaryDirectory() as d:
            p = self.fake(d, "ffmpeg version 7.1\nconfiguration: --enable-gpl --enable-nonfree")
            with self.assertRaises(SystemExit):
                build_exe.ffmpeg_notice(p)

    def test_development_build_asks_for_exact_source(self):
        import build_exe
        with tempfile.TemporaryDirectory() as d:
            p = self.fake(d, "ffmpeg version N-118000-gabcdef Copyright\nconfiguration: --enable-gpl --enable-version3")
            self.assertIn("exact source", build_exe.ffmpeg_notice(p)[2])

    def test_bundled_ffmpeg_appears_in_the_notices(self):
        import build_exe
        import make_notices
        sites = sorted({sysconfig.get_paths()[k] for k in ("purelib", "platlib")} | set(__import__("site").getsitepackages()))
        with tempfile.TemporaryDirectory() as d:
            p = self.fake(d, "ffmpeg version 7.1.2\nconfiguration: --enable-gpl --enable-version3")
            rc, text = make_notices.generate(sites, os.path.join(d, "N.txt"), roots=["pillow"], extras=[build_exe.ffmpeg_notice(p)])
            self.assertEqual(rc, 0)
            self.assertIn("FFmpeg program (bundled with --ffmpeg)", text)
            self.assertIn("----- copyright-ffmpeg.txt -----", text)


class NoWebLayer(unittest.TestCase):
    """The README promises: no browser, no web server, nothing leaves the PC. These make that checkable."""

    NETWORK = ("http", "urllib", "webbrowser", "socketserver", "ftplib", "smtplib", "ssl", "xmlrpc", "telnetlib", "imaplib", "poplib")

    def program_files(self):
        for f in sorted(os.listdir(ROOT)):
            if f.endswith(".py") and f != "build_exe.py":
                yield f, read(os.path.join(ROOT, f))

    def test_no_module_imports_network_or_browser_libraries(self):
        import re
        pat = re.compile(r"^\s*(?:import|from)\s+(%s)\b" % "|".join(self.NETWORK), re.M)
        bad = [(f, m.group(0).strip()) for f, t in self.program_files() for m in pat.finditer(t)]
        self.assertEqual(bad, [])

    def test_the_only_socket_is_the_loopback_control_socket(self):
        import re
        users = [f for f, t in self.program_files() if re.search(r"^\s*import socket\b|^\s*from socket\b", t, re.M)]
        self.assertEqual(users, ["usb_native.py"])
        t = read(os.path.join(ROOT, "usb_native.py"))
        for call in re.findall(r"(?:\.bind|create_connection|\.connect)\(\(([^,]*),", t):
            self.assertEqual(call.strip(), '"127.0.0.1"')
        self.assertIn(".bind((", t)

    def test_importing_the_program_pulls_in_no_server_or_browser_launcher(self):
        import subprocess
        code = ("import sys; sys.path.insert(0, %r); import usb_service, usb_native; "
                "bad = [m for m in ('http.server', 'socketserver', 'webbrowser', 'urllib.request') if m in sys.modules]; "
                "print(bad)") % ROOT
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.stdout.strip(), "[]", out.stderr)

    def test_the_sound_library_is_only_used_for_local_files(self):
        """miniaudio contains an internet-radio client (it imports urllib); this program must never call it."""
        import re
        for f, t in self.program_files():
            self.assertIsNone(re.search(r"IceCastClient|stream_any|stream_url|SoundCloud|urlopen", t), f)

    def test_the_service_object_has_no_way_to_listen(self):
        import usb_service
        for name in ("start", "stop", "url", "secret", "port", "boot", "status", "_srv"):
            self.assertFalse(hasattr(usb_service.Service, name), name)
        self.assertFalse(os.path.exists(os.path.join(ROOT, "webui")))


class StaticChecks(unittest.TestCase):
    """Code that only runs on Windows (hotkeys, drive icon, DPI) cannot be run in a Linux test, but a misspelt or missing name in
    it can still be found by reading it: pyflakes looks at every branch, whatever the platform."""

    def test_no_undefined_or_unused_names_in_the_program(self):
        try:
            import ast
            from pyflakes import checker, messages
        except ImportError:
            self.skipTest("pyflakes is not installed (pip install pyflakes)")
        bad = []
        files = [f for f in sorted(os.listdir(ROOT)) if f.endswith(".py")] + [d + "/" + f for d in ("tests", "tools") for f in sorted(os.listdir(os.path.join(ROOT, d))) if f.endswith(".py")]
        kinds = (messages.UndefinedName, messages.UndefinedLocal, messages.UnusedImport, messages.UnusedVariable)
        for f in files:
            src = read(os.path.join(ROOT, f))
            for m in checker.Checker(ast.parse(src, f), filename=f).messages:
                if isinstance(m, kinds):
                    bad.append(f"{f}:{m.lineno}: {m.message % m.message_args}")
        self.assertEqual(bad, [])


class Packaging(unittest.TestCase):
    """The first frozen build crashed at start-up for want of these (found by running it, not by the self-test)."""

    def test_modules_the_packagers_cannot_see_are_named(self):
        import build_exe
        self.assertIn("_cffi_backend", build_exe.AUDIO)
        self.assertNotIn("cffi", build_exe.AUDIO)          # the package drags in distutils, which the build excludes
        self.assertIn("PIL._tkinter_finder", build_exe.PIL_TK)
        self.assertIn("PIL._imagingtk", build_exe.PIL_TK)

    def test_the_release_folder_is_the_exe_and_three_text_files_and_nothing_else(self):
        import build_exe
        with tempfile.TemporaryDirectory() as d:
            stage = os.path.join(d, "stage")
            os.makedirs(stage)
            for f in build_exe.LEGAL_FILES:
                with open(os.path.join(stage, f), "w") as fh:
                    fh.write("x")
            res = os.path.join(d, "res")
            os.makedirs(res)
            exe = "USBLauncher" + (".exe" if build_exe.IS_WIN else "")
            with open(os.path.join(res, exe), "wb") as fh:
                fh.write(b"MZ")
            rel = build_exe.make_release(d, res, stage, "USBLauncher")
            self.assertEqual(sorted(os.listdir(rel)), sorted([exe] + list(build_exe.LEGAL_FILES)))
            self.assertEqual(sorted(build_exe.LEGAL_FILES), ["LICENSE", "README.md", "THIRD_PARTY_NOTICES.txt"])

    def test_a_missing_exe_is_reported_instead_of_copying_the_output_folder_into_itself(self):
        import build_exe
        with tempfile.TemporaryDirectory() as d:
            stage = os.path.join(d, "stage")
            os.makedirs(stage)
            with self.assertRaises(SystemExit) as cm:
                build_exe.make_release(d, d, stage, "USBLauncher")
            self.assertIn("no USBLauncher", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
