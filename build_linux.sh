#!/bin/sh
# Builds the one-file Linux program (dist/USBLauncher) with PyInstaller, in a clean virtual environment (.venv-build).
# Extra arguments go to build_exe.py, e.g.  ./build_linux.sh --without pdf     or     ./build_linux.sh --ffmpeg /usr/bin/ffmpeg
# The output is shown live and saved to build.log.
cd "$(dirname "$0")" || exit 1

fail() {
  echo
  echo "*** BUILD FAILED: $1"
  [ -f build.log ] && echo "    The full output is in $(pwd)/build.log (send me its last 40 lines)."
  exit 1
}

PY=$(command -v python3) || fail "python3 was not found. On Debian/Ubuntu: sudo apt install python3 python3-venv python3-tk"
echo "Using: $PY ($($PY --version 2>&1))"

# what the build needs from the system (pip cannot supply these)
$PY -c "import tkinter" 2>/dev/null || fail "Tk for Python is missing. On Debian/Ubuntu: sudo apt install python3-tk   (Fedora: sudo dnf install python3-tkinter)"
$PY -m venv --help >/dev/null 2>&1 || fail "the venv module is missing. On Debian/Ubuntu: sudo apt install python3-venv"

echo
echo "=== Preparing a clean build environment (.venv-build) ==="
if [ ! -x .venv-build/bin/python ]; then
  $PY -m venv .venv-build || fail "could not create the virtual environment"
fi
VPY=.venv-build/bin/python
$VPY -m pip install --upgrade pip >/dev/null 2>&1
$VPY -m pip install --upgrade -r requirements-build.txt || fail "installing the build requirements failed"

echo
echo "=== Building (log: build.log) ==="
# PIPESTATUS is not in plain sh, so the build's exit code goes through a temp file
RC=$(mktemp)
{ $VPY build_exe.py --tool pyinstaller "$@" 2>&1; echo $? > "$RC"; } | tee build.log
CODE=$(cat "$RC"); rm -f "$RC"
[ "$CODE" = "0" ] || fail "build_exe.py stopped with code $CODE"

echo
echo "Done. Your program is dist/USBLauncher (copies of the licence files are in dist/release)."
echo "Check it with:   dist/USBLauncher --selftest"
echo
echo "The tray icon needs GTK on the computer that RUNS it (not for building):"
echo "  sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1"
