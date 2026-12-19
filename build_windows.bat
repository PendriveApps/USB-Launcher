@echo off
setlocal
cd /d "%~dp0"

rem ---- find Python (the "py" launcher first, then python on PATH) ----------
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY (
  echo Python 3 was not found. Install it from https://www.python.org/downloads/ ^(tick "Add python.exe to PATH"^).
  echo Do not use the Microsoft Store version: Nuitka does not support it.
  goto :fail
)

echo Using: %PY%
%PY% --version

echo.
echo === Installing build requirements ===
%PY% -m pip install --upgrade pip
%PY% -m pip install --upgrade -r requirements-build.txt
if errorlevel 1 goto :fail

echo.
echo === Building (log: build.log) ===
rem Arguments given to this .bat go to build_exe.py, e.g.  build_windows.bat --mode standalone
rem Output is shown live and also saved to build.log (Nuitka's first build can take 10-20 minutes).
powershell -NoProfile -Command "& { %PY% build_exe.py %* 2>&1 | Tee-Object -FilePath build.log; exit $LASTEXITCODE }"
if errorlevel 1 goto :fail

echo.
echo Done. Your exe is in "%~dp0dist". Copy USBLauncher.exe to the root of the USB drive.
echo Then run   USBLauncher.exe --selftest   to check everything was packaged.
goto :end

:fail
echo.
echo *** BUILD FAILED. The full output is in "%~dp0build.log" - send me its last 40 lines. ***
exit /b 1

:end
endlocal
