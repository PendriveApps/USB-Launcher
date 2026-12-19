# USB Launcher

A portable launcher and media/file browser for the tools, music, video, photos and documents on a USB drive.
It builds a **virtual**, categorised view of the drive. It never moves or edits your files, and renames or trashes a file only when you ask it to (see *Renaming* and *Trash*; switch them off with `"allow_rename": false` / `"allow_delete": false`).

**Official review and download:** [USB Launcher on PendriveApps.com](https://pendriveapps.com/usb-launcher-portable-start-menu/), including setup instructions, screenshots and Windows/Linux downloads.

## Screenshots

<p align="center">
  <img src="https://pendriveapps.com/wp-content/uploads/USB-Launcher-Tools.webp" alt="USB Launcher Tools tab showing pinned programs" width="190" />
  <img src="https://pendriveapps.com/wp-content/uploads/USB-Launcher-Photos.webp" alt="USB Launcher Photos tab showing pictures grouped by date" width="190" />
  <img src="https://pendriveapps.com/wp-content/uploads/USB-Launcher-Videos.webp" alt="USB Launcher Videos tab showing video thumbnails" width="190" />
</p>
<p align="center">
  <img src="https://pendriveapps.com/wp-content/uploads/usb-launcher-music-player.webp" alt="USB Launcher Music tab and player bar" width="420" />
  <img src="https://pendriveapps.com/wp-content/uploads/usb-launcher-documents.webp" alt="USB Launcher Documents tab" width="420" />
</p>


**Quick start:** download the official Windows or Linux package from [PendriveApps.com](https://pendriveapps.com/usb-launcher-portable-start-menu/). On Windows, extract the ZIP, copy the EXE to the top of your USB drive and double-click it. On Linux, extract the ZIP and TAR.GZ, copy `USBLauncher` to the drive, make it executable with `chmod +x USBLauncher`, and run it. A small window opens and an icon appears in the tray when the desktop supports it. The launcher lists supported files and programs, subject to its built-in exclusions and scan limits. The first scan may take a moment. Nothing is installed on the PC. This GitHub repository contains the source code; official compiled downloads are provided on PendriveApps.com.

* **A native window, no browser:** the interface is drawn by Python's own Tk toolkit. No Edge, Chrome, web server or other program is needed on the PC. Pillow makes the thumbnails and draws the pictures, miniaudio plays MP3, FLAC, WAV and Ogg Vorbis, and an optional `ffmpeg` program placed next to the launcher plays video and the rarer audio types (M4A, AAC, WMA, Opus). Without ffmpeg everything else still works; video items open with the PC's default player instead.
* **Tray icon and hotkey:** the tray icon (and `Ctrl+Alt+Space` on Windows) open the window; the tray menu starts pinned and recent tools directly.
* **Free software:** GNU GPL version 3 or later, with no warranty. See [Licence](#licence).
* **Drive-letter proof:** every path is resolved relative to the launcher, so `E:` vs `H:` doesn't matter.
* **Portable:** everything it writes (`launcher.json`, `.launcher/` cache, thumbnails, library, window settings) stays on the drive. Nothing in the registry or `%AppData%`.

## Files

| File | Purpose |
|---|---|
| `usb_tray.py` | The tray icon and its menu (Windows: the program's own code, ctypes and the Win32 shell API; Linux: a small helper run under the system python3 and GTK 3) |
| `usb_native.py` | Entry point and the program itself: the tray icon and menu, hotkeys, drive icon, one-instance control and log, and the Tk window; `--list`, `--selftest`, `--licenses` |
| `nat_app.py`, `nat_views.py`, `nat_viewers.py`, `nat_dialogs.py` | The window and its tabs, the picture/video/document viewers, and the dialogs and menus |
| `nat_widgets.py`, `nat_theme.py`, `nat_icons.py`, `nat_data.py` | Canvas widgets (virtual grids and lists, sliders, buttons), colours and icons, and the view of the library the tabs draw |
| `nat_player.py`, `nat_playerbar.py` | Audio (miniaudio, ffmpeg fallback), video frames from ffmpeg, and the music player bar |
| `usb_core.py` | Scanner, categories, config, pins/recents, launching, renaming, eject (no user interface) |
| `usb_lib.py` | Library database (favourites, playlists, albums, notes), thumbnails, tag/date loading, duplicate finder, storage report |
| `usb_service.py` | The data layer the window calls directly (listings, rename, trash, copy, duplicates, documents, archives). Nothing in it listens on a port. |
| `usb_extra.py` | Copy/move-to-PC and speed-test jobs, the drop-in inbox, the document text index |
| `usb_tags.py` | Reads music tags, cover art, song length and video dates in plain Python (MP3/ID3, M4A/MP4, FLAC, Ogg, WAV); guesses from file and folder names |
| `usb_trash.py` | The launcher's own trash (`.launcher/trash/`): moved-not-deleted files with restore, kept 30 days |
| `usb_docs.py` | Readers for text, tables, Word/Excel/PowerPoint and archives |
| `usb_7z.py` | The launcher's own 7-Zip reader (list and extract; standard library only): LZMA, LZMA2, BZip2, Deflate, Copy, with the BCJ and Delta filters. PPMd, BCJ2 and encrypted archives are refused with a message |
| `usb_common.py` | Name, version, bundled-file lookup |
| `build_exe.py`, `build_windows.bat`, `build_linux.sh` | Build the exe and a release folder (`requirements.txt` / `requirements-build.txt` list what it needs) |
| `LICENSE`, `THIRD_PARTY_NOTICES.txt` | The licence, and the licences of everything bundled in the exe (generated by the build) |
| `tools/make_icons.py` | Draws the icons and writes `nat_icons.py` (`pip install shapely`, needed only for this script) |
| `legal/` | The third-party notices generator and the licence texts it uses |
| `tests/` | Scanner, data-layer, native-window, licence-hygiene and no-web-layer tests: `python -m unittest discover -s tests` (the window tests need a display; on Linux use `xvfb-run -a python -m unittest discover -s tests`) |
| `CHANGELOG.md` | What changed in each release |

## Run from source

```
pip install -r requirements.txt
python usb_native.py --list       # print how your drive is categorised, no UI
python usb_native.py              # start (tray icon; click it to open the window)
python usb_native.py --no-tray    # no tray: opens the window, quits when you close it
python usb_native.py --selftest   # check every component works
```

Starting it a second time just brings up the window of the one already running.

## Build the self-contained exe

**Windows (Nuitka):**

```
build_windows.bat                          # one-file USBLauncher.exe in .\dist
build_windows.bat --mode standalone        # a folder instead: faster start, nothing is unpacked
```

The .bat installs the requirements, shows the build live and saves it to `build.log`. Equivalent: `pip install -r requirements-build.txt` then `python build_exe.py`. Use python.org Python, not the Microsoft Store one (Nuitka doesn't support it). Nuitka needs a C compiler and will offer to download MinGW64. The first build takes a while (compiling, then a long quiet linking step that prints "no progress information available"); the build turns link-time optimisation off to keep that step short. If you want the quickest route, `python build_exe.py --tool pyinstaller` builds in about a minute.

**Linux (PyInstaller):** `sudo apt install python3-venv python3-tk` once, then `./build_linux.sh`. It builds in a clean virtual environment (`.venv-build`), shows the build live, saves it to `build.log`, and passes extra arguments to `build_exe.py` (for example `./build_linux.sh --without pdf`). Equivalent by hand: `python3 build_exe.py --tool pyinstaller` after `pip install -r requirements-build.txt`. The result, `dist/USBLauncher`, is a single file of about 25 MB. It runs on Linux systems with the same or a newer glibc than the one you built on, so build on the oldest distribution you want to support. On a Linux desktop the tray icon works too (see below); without a desktop session or the GTK packages the window simply opens and the launcher quits when you close it. The Windows-only features listed below are absent. macOS is untested.

**A clean build environment:** the build checks what ended up inside the exe and stops if it finds a package that is not on the allow-list (for example OpenCV, which gets pulled in through an optional import when it is installed on the build PC, and would add 80 MB and a licence nobody listed). A fresh virtual environment with only `requirements-build.txt` installed avoids the problem.

**Smaller exe:** `--without pdf` leaves out PDF page drawing (pypdfium2 with PDFium, the biggest optional part; the viewer then shows the PDF's text). The notices are written for what was actually included.

Anything after `--` goes straight to the build tool. Every build also writes `dist\release\`: the exe, `LICENSE`, `THIRD_PARTY_NOTICES.txt`, and `README.md`. The licence, the third-party notices and this README are also inside the exe (☰ menu → *About and licences…*, or `USBLauncher --licenses`); the files beside it are copies for a download page. If you hand out the exe, the GPL also requires you to give the recipient the matching source code (this repository at the same version) or a written offer for it. The build stops if a bundled library has no licence entry in `legal/make_notices.py`.

After building, run `USBLauncher.exe --selftest`. It checks that Tk, Pillow, miniaudio, pypdfium2, ffmpeg and every module made it into the package.

**Video and more audio formats:** download an ffmpeg build you are happy with and put `ffmpeg.exe` next to `USBLauncher.exe` (or in a `bin`, `ffmpeg` or `tools` folder beside it; an ffmpeg on the PC's PATH is used too), or bundle it with `build_exe.py --ffmpeg path\to\ffmpeg.exe`. ffmpeg is not part of this project: it stays a separate program under its own licence, and the launcher only runs it. If you hand out a build that includes it, you must also include its licence text and give or offer its source (see ffmpeg.org/legal.html). With `--ffmpeg` the build writes ffmpeg's licence (read from the program itself) into `THIRD_PARTY_NOTICES.txt` and refuses a `--enable-nonfree` build, which may not be redistributed. Supplying the source of the exact build is up to you. Some codecs carry patents in some countries; that is for you to check.

**Layout on the stick:** put the one-file exe at the drive root and it scans the whole drive. For a `--mode standalone` folder, the build writes `launcher.json` with `"scan": [".."]` so it scans the drive above the folder.

Things to know:
* A one-file build unpacks itself on start; the standalone folder avoids that.
* An unsigned exe that starts other programs can trigger SmartScreen or antivirus warnings. Code signing is the only real fix.
* **Platforms:** Windows 10/11 is the main target. The test suite (the window included, run under a virtual display) and a PyInstaller build also run on Linux; macOS is untested. The tray icon works on Windows and on Linux desktops (elsewhere the window simply opens and the launcher quits when you close it). Hotkey, window docking, shell icons, run-as-admin and drive ejecting are Windows-specific.

### Faster start, smaller exe

* A one-file exe unpacks itself to the PC's temp folder on every start, which (plus antivirus scanning) is most of the wait. `python build_exe.py --mode standalone` builds a folder instead: nothing is unpacked, so it starts noticeably faster, and nothing is left behind on the PC.
* `--without pdf` leaves out PDF page drawing (pypdfium2 and PDFium are the biggest optional part).
* Builds leave out parts of Python and Pillow the program never uses (AVIF, colour-profile code, numpy and friends).

## How it works and how it is kept private

The native window calls the library code directly, in the same process: no web server runs and no port is opened for the interface. (A tiny socket on `127.0.0.1` lets a second start tell the first to show its window; it only accepts a random per-run token.) The program itself makes no network connections. The only network-capable code in the bundle is inside the sound library (miniaudio has an internet-radio client), which this program never calls; a test checks that. **Privacy:** the launcher makes no network connections except to itself on this PC, has no telemetry and no update check, and nothing is uploaded anywhere. Links inside documents open in your default browser only when you click them.

Without a tray icon the launcher quits when you close the window. With one, closing or minimising hides the window to the tray (`"minimize_to_tray": false` to turn that off); use ☰ → Quit or the tray menu to exit.

## Using it

| Action | Result |
|---|---|
| Click the tray icon, or the hotkey (default `Ctrl+Alt+Space`) | Opens the window (hotkey: with the search box focused) |
| Right-click the tray icon | Open launcher, Search, Pinned, Recent, a submenu per tool category, Rescan / Open drive folder / Eject / Edit config / Quit |
| Click a tool | Runs it. Right-click for *Run as administrator* (Windows), *Show in folder*, *Pin*, *Hide* |

### Where it looks

The launcher scans the folder containing the executable and its subfolders, down to `max_depth` levels. Put it at the top of a USB drive to scan the drive, but note that built-in exclusions, supported file types and the `max_files` limit determine what appears. If you run it from an ordinary PC folder, it behaves the same way; on a non-removable disk it also skips Windows' own top-level folders. A standalone (folder) build scans the drive above its own folder.

### The window

* **Tabs:** Tools · Files · Photos · Videos · Music · Documents, and a search box (`/` focuses it) that looks at file and folder names, music tags, your own tags and notes, and the year of photos and videos.
  * **Tools:** pinned and recent tools, and everything categorised as Tools.
  * **Files:** an expandable folder tree (click a folder to open or close it; it remembers what you had open), plus a breadcrumb Folders view and an everything-by-type view.
  * **Photos:** Timeline grouped by month of the *date taken*, Albums you create, Favorites. Pictures open in a viewer with a thumbnail strip, zoom, slideshow and details.
  * **Videos:** All, Continue watching (resume where you stopped), Favorites. Thumbnails are a frame a few seconds in, captured with ffmpeg if you provided it (otherwise a type tile), and saved on the drive (`.launcher/thumbs`).
  * **Music:** Songs, Albums, Artists, Genres (from the tags), Playlists you create, Favorites, Recently played. Click an album/artist/genre to open it, with Play and Shuffle.
  * **Documents:** text, Markdown, JSON, CSV, Word, Excel, PowerPoint, PDF (pages drawn with pypdfium2, or the text if it is not included) and archives (browse, save one file, or extract everything to a new folder next to the archive).
* **Player bar:** music plays in a bar at the bottom, so it keeps going while you browse. Shuffle, repeat, seek, volume, ♥, and a queue panel. **Play next** and **Add to queue** are in the right-click menu. The bar works with your keyboard's media keys.
* **Docked or expanded:** the window starts small in the lower-right corner of the screen (Windows; elsewhere it just starts small). The button next to ☰ expands it to a large centred window and back; the layout adapts so all six tabs always fit without scrolling. Your choice is remembered on the drive.
* **List or grid** with sizes S/M/L (Tools too) and sorting; your choice is remembered on the drive.
* **Selection:** click the tick in a corner, `Ctrl`/`Shift`-click, or `Ctrl+A`. The bar at the top then offers play, queue, playlist/album, favourite and trash for all selected.
* **Details panel:** right-click → *Show info…* (or `I` in a viewer): tags, EXIF and codec details, rating, your own tags and notes, rename, show in folder, download a copy.
* **Theme:** ☰ → *Theme* cycles Auto (follows the system) → Light → Dark.
* **Hiding things:** right-click a file for **Hide this file** or **Hide this folder** (or a folder tile in Files). Select several files and use Actions → *Hide from launcher*. ☰ → **Hidden items…** lists everything hidden, lets you **Unhide**, and lets you add a path or a name pattern such as `Thumbnails` or `*_thumb.jpg` (a name without a slash hides every file or folder with that name anywhere). Nothing is deleted; it edits the `hidden` list in `launcher.json`.
* **Tools tab:** shows your pinned tools; *Recent* and *All tools* are collapsed until you open them. Hidden items still appear (dimmed) in Files and Tools so you can unhide them with a right-click.
* **Tools:** hover a tool and click the pin to pin it (pinned tools also appear in the tray menu). A program found in several folders is shown once, with a `+N` badge for the other places.
* **Identical copies:** by default Photos, Videos, Music, Documents and Tools show identical files only once, and the list header says how many copies are hidden. Only files of the same size are compared, in the background and gently, and results are remembered in `.launcher/dupcache.json`. Turn it off in ☰ → *Identical copies*.
* **Storage and duplicates** (☰ menu): drive usage, size by type, biggest folders and files, and a duplicate finder that compares by content.
* **Library data** (favorites, ratings, tags, notes, resume positions, playlists, albums, cached tags and dates) lives in `.launcher/library.db`, keyed by drive-relative path, so it follows the drive between PCs.

### Keys

| Key | Where | Does |
|---|---|---|
| `/` | anywhere | focus search |
| `Space` | anywhere (nothing open) | play / pause the music bar |
| `Esc` | anywhere | close the open viewer or panel, clear selection |
| `←` `→` | picture viewer / video viewer | previous, next picture / skip 10 s |
| `N` `P` | video viewer | next / previous video (or click the ‹ › arrows at the sides of the video) |
| `+` `-` `0`, Ctrl+wheel, drag | picture viewer | zoom, fit, pan |
| wheel / two-finger swipe | picture viewer | previous / next picture (pans when zoomed in) |
| `Space`, `F`, `I`, `M` | viewers | slideshow or play/pause, favourite, details, mute |
| `Enter` | video viewer | fullscreen |
| `Ctrl+A` | lists | select all |

### Extras

* **Nothing browser-related:** the window is native, so there is no browser profile, private window or leftover process. Launcher settings, cache and library stay in `.launcher/` on the drive.
* **Copy / move to this PC:** right-click a file (or select several) → *Copy to this PC* or *Move to this PC* (copies, checks the size, then trashes the original). Files go to `Downloads\USB Launcher` (`"pc_folder"` changes it). ☰ → *Transfers…* shows progress and lets you cancel. Eject refuses while a copy is running.
* **Add files:** ☰ → *Add files from this PC…* copies files from the PC into the `Inbox` folder on the drive (`"inbox"` in `launcher.json` changes the name). Dragging files from Explorer onto the window is not supported.
* **Scan from…:** ☰ → *Scan from…* chooses where the launcher starts looking: this launcher's own folder, the whole drive it is on, any other drive (with its free space), or any folder with *Choose a folder…*. The choice is saved in `launcher.json` and the rescan starts at once. A folder under the launcher, or above it, is saved relative to the launcher, so it still works when the stick is plugged into another PC; another folder on the same Windows drive is saved as `/Folder` ("whichever drive I'm on"), and only a different drive is saved as a full path. If a saved folder is not there when the launcher starts (an unplugged drive, a moved folder) it says so instead of showing an empty list. Choosing a whole system drive (`C:\` or `/`) is allowed: the operating-system folders at its top (Windows, Program Files, `/proc`, `/usr` …) are still skipped, and the scan stops at `max_files`.
* **Search inside documents:** a search also reads the text of text files, Markdown, CSV, Word, Excel, PowerPoint, OpenDocument and (if `pypdfium2` or `pypdf` is installed) PDF files, and lists matches under *Inside documents*. The index is built in the background into `.launcher/textindex.db` (`"index_text": false` turns it off).
* **Continue listening:** recordings longer than 10 minutes remember where you stopped (Music → *Continue listening*). The position lives on the drive, so it follows it from PC to PC.
* **Drive health:** ☰ → *Storage, health and duplicates…* warns when the drive is nearly full and can run a speed test; the duplicate finder can keep one copy of each file and trash the rest.
* **Launch groups:** right-click a tool (or select several) → *Add to launch group…* / *Save as launch group…*; saved groups are listed under *Launch groups* at the top of the Tools page (click one to start everything in it, right-click to delete it) and in the tray menu.
* **Drive icon (Windows):** Windows will not start programs from a USB stick by itself, and the launcher installs nothing on the PC to work around that. Instead it writes an `autorun.inf` at the drive's root, once, so Explorer shows the launcher's icon and the name *USB Launcher* for the drive; one double-click on it opens the launcher. It never overwrites an existing `autorun.inf` (`"drive_icon": false` turns this off).
* **Tray menu:** a *Launch groups* submenu starts a whole group from the tray.

### Trash

Right-click any file and choose **Move to trash** (and the duplicate finder's Trash button) moves files to `.launcher/trash/` and shows an **Undo**. *Trash…* in the ☰ menu restores files or empties it; anything older than 30 days is removed. With `"allow_delete": false` nothing can be deleted from the launcher at all.

### What plays

MP3, FLAC, WAV and Ogg Vorbis play with nothing else. **M4A, AAC, WMA, Opus, and all video** need `ffmpeg` next to the launcher; with it, mp4, mkv, avi, wmv, webm, mov and so on play (frames are shown in the window, so very large videos on a slow PC may drop frames). Without ffmpeg those items show a message that points to *Open with default app*. HEIC pictures are not read by Pillow here and stay hidden unless you set `show_heic`.

## Renaming

Right-click a file (or press **Show info…** and use the button) and choose **Rename…**. A small box opens with the name selected but not the extension. Enter confirms, Esc cancels.

* It renames the real file in place (same folder) and **never overwrites**: if the name is taken you get a message and nothing changes.
* Your favourites, ratings, tags, notes, resume positions, cached tags, playlists and albums stay attached, and `launcher.json` (pins, hidden paths, folder rules, scan folders) and the Recent list are updated to the new name. 
* Names Windows can't use (`: * ? " < > | \ /`, trailing space or dot, `CON`, `NUL` ...) are refused with the reason. Changing the extension asks first.
* Not allowed: the launcher program itself, its `.launcher` data folder, or any folder that contains the launcher. A file that is playing (or open in another program, so Windows locks it) is refused with a message.
* Set `"allow_rename": false` to remove the feature entirely.


## How files get categorised

Highest precedence first: `hidden`/`exclude` → `pins` → `folder_rules` → extension table (extendable via `categories`) → dropped, or "Other" if `"show_other": true`. A folder rule applies to everything under that folder. Executables run directly (with `args`/`admin` if pinned); documents and anything the viewer can't play open with the category's `open_with` portable app or the system default.


## Config reference (`launcher.json`)

See `launcher.example.json`. Every key is optional.

| Key | Meaning | Default |
|---|---|---|
| `scan` | Folders to scan, relative to the launcher folder (`..` is fine). ☰ → *Scan from…* sets it for you | `["."]` |
| `exclude` | Extra glob patterns added to the built-ins (`.*`, `*.tmp`, `$RECYCLE.BIN`, ...) | `[]` |
| `hidden` | Paths (file or folder) or globs to hide; Pin/Hide in the UI adds here | `[]` |
| `max_depth`, `tool_max_depth` | Folder depth overall / for Tools (keeps helper exes out of the menu) | `6`, `3` |
| `include_hidden`, `show_other` | Show Windows hidden/system files; show uncategorised files | `false` |
| `categories` | `{Name: {ext, remove_ext, open_with}}` | `{}` |
| `category_order`, `folder_rules`, `pins` | See the example | |
| `hotkey` | Windows only. e.g. `ctrl+alt+u`; `""` disables (restart to change) | `ctrl+alt+space` |
| `allow_rename` | Lets you rename files and folders (right-click → Rename…) | `true` |
| `hide_duplicates` | Photos, Videos, Music and Documents list identical files once (the oldest copy; favourites and album/playlist members are never hidden). The Files tab and search still show every copy. Also in ☰ → *Identical copies* | `true` |
| `allow_delete` | Allows moving files to the trash (duplicate finder, right-click *Move to trash*) | `true` |
| `autoplay_next`, `autoplay_video_next` | Advance when a track / video ends | `true`, `false` |
| `slideshow_seconds` | Photo slideshow interval | `4` |
| `volume` | Starting volume, 0-1 | `0.8` |
| `dock` | The window starts small, docked in the lower-right corner (use the ⤢ button in the window to expand it). `false` starts expanded | `true` |
| `minimize_to_tray` | Windows: minimising the window hides it into the tray (music keeps playing); the tray icon or hotkey brings the same window back, on the same view | `true` |
| `inbox`, `pc_folder` | Folder (on the drive) for dropped files; folder on the PC for *Copy to this PC* | `Inbox`, `Downloads/USB Launcher` |
| `include_thumbs` | Folders named `thumb`, `thumbs`, `thumbnail(s)`, `@eaDir` or `__MACOSX` are skipped by default; `true` lists them | `false` |
| `include_clutter`, `include_sidecars`, `include_helpers` | Show developer/system clutter (`node_modules`, `__pycache__` …), camera sidecar files (`.thm`, `.xmp` …) or helper programs (updaters, uninstallers, redistributables) that are skipped by default. ☰ → *What is skipped…* switches each group back on | `false` |
| `min_photo_kb` | Pictures smaller than this stay out of Photos (still in Files) | `20` |
| `max_files` | Stop listing after this many files (protects against running the exe from a huge folder) | `60000` |
| `show_heic` | `.heic` / `.heif` pictures are hidden by default (not drawn natively); `true` lists them | `false` |
| `drive_icon` | Windows: write `autorun.inf` so the drive shows the launcher icon and name | `true` |
| `index_text` | Index document text for search | `true` |
| `open_on_start` | Open the (docked) window when the launcher starts, i.e. when you click the exe. `false` = tray only | `true` |

**Paths** (`scan`, `pins`, `folder_rules`, `hidden`, `open_with`) are relative to the launcher's folder. On Windows a leading slash means "root of whichever drive I'm on", e.g. `/Media/Clips`.

To reset thumbnails delete `.launcher/thumbs/`; to reset favorites, ratings, tags and notes delete `.launcher/library.db`.


## Known limits

* Which video and audio files play depends on ffmpeg being present (see above). The launcher can't convert anything.
* Music tags are read by the launcher's own reader: the common cases (ID3v1/v2, iTunes atoms, Vorbis comments) work, unusual or damaged tags may show less. Titles and artists missing from the tags are guessed from the file and folder names; `cover.jpg` / `folder.jpg` in a folder is used as album art.
* Closing the window hides it to the tray (when there is a tray icon) and the music keeps playing: the tray menu shows the current song with Play/Pause, Next, Previous and Stop, and on Windows the keyboard's media keys work too. A playing video is paused when the window is hidden. Without a tray icon, closing the window quits the launcher.
* Eject exits the launcher and asks Windows to eject; it fails if programs started from the drive are still running.
* The tray icon works on Windows and supported Linux desktops. Linux needs the system GTK 3 Python bindings and a compatible tray host; GNOME also needs the AppIndicator extension (see [Linux tray icon](#linux-tray-icon)). macOS has no tray icon and is untested.

## Support and contributions

Bug reports, questions, feature requests and contributions are handled through [pendriveapps.com](https://pendriveapps.com). Issues and pull requests are not accepted on GitHub.

## Licence

USB Launcher is free software: you can redistribute it and/or modify it under the terms of the GNU General Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version. It is distributed in the hope that it will be useful, but **without any warranty**; without even the implied warranty of merchantability or fitness for a particular purpose. See `LICENSE` for the full text. Copyright (C) 2026 PDA (Pendriveapps.com).

It bundles other people's software, and each keeps its own licence: Pillow (MIT-CMU), miniaudio (MIT) with cffi and pycparser (MIT / BSD), pypdfium2 with PDFium (BSD-3-Clause / Apache-2.0, plus the licences of PDFium's own dependencies), Python (PSF), Tcl/Tk (BSD-style), plus whatever `THIRD_PARTY_NOTICES.txt` lists, which also gives where each one's source can be had. All of these are compatible with the GPL version 3. The tray icon, the 7-Zip reader and the icons were written for this program and are covered by its licence.

Nuitka and PyInstaller are only build tools; their licences don't apply to the exe they produce.

## Linux tray icon

On a Linux desktop the launcher shows the same tray icon and menu as on Windows. It needs the system's GTK bindings (the launcher does not install anything):

```
sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1
```

KDE, XFCE, Cinnamon and MATE show the icon as it is. GNOME needs the "AppIndicator and KStatusNotifierItem Support" extension. Most desktops open the menu on a left click rather than the window (the menu's "Open launcher" item does that); the notification balloons use `notify-send` when it is installed. If the icon cannot start (no GTK packages, no tray host), the window opens and the launcher quits when you close it, as before; the reason is in the launcher's log.

On light desktops (Openbox + tint2, lxpanel) the launcher uses the classic tray icon (left-click opens the launcher, right-click shows the menu); desktops with the newer tray protocol (KDE, GNOME with the AppIndicator extension, XFCE) use the app-indicator. `snixembed` is not needed.
