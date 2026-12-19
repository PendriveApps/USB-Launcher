# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 PDA (Pendriveapps.com). Licensed under the GNU GPL v3 or later: see LICENSE.
"""Sound and video without a browser.

* Audio: miniaudio (small, public domain C library with Python bindings) decodes MP3, FLAC, WAV and Ogg Vorbis itself and
  plays through the PC's sound device. Other formats (M4A/AAC/WMA/Opus) and all video go through FFmpeg when an ffmpeg
  program sits next to the launcher (or on the PATH). Nothing is installed on the PC.
* Video: FFmpeg decodes frames at the size of the window and this module hands them to Tk; the sound clock keeps picture
  and audio in step.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time


try:
    import miniaudio
except Exception:                       # the launcher still works (no sound) without it
    miniaudio = None
try:
    import audioop                      # removed in Python 3.13; a slower fallback is used then
except Exception:
    audioop = None

MA_EXT = {".mp3", ".flac", ".wav", ".ogg", ".oga"}
CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def find_ffmpeg() -> str | None:
    """ffmpeg(.exe) next to the launcher, in a tools/ffmpeg/bin folder beside it, or on the PATH."""
    exe = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
    import usb_core
    base = usb_core.app_dir()
    for d in (base, os.path.join(base, "ffmpeg"), os.path.join(base, "ffmpeg", "bin"), os.path.join(base, "bin"),
              os.path.join(base, "tools"), os.path.dirname(os.path.abspath(__file__)),
              os.path.join(os.path.dirname(os.path.abspath(__file__)), "ffmpeg")):
        p = os.path.join(d, exe)
        if os.path.isfile(p):
            return p
    return shutil.which("ffmpeg")


_FFMPEG = "unset"


def ffmpeg() -> str | None:
    global _FFMPEG
    if _FFMPEG == "unset":
        _FFMPEG = find_ffmpeg()
    return _FFMPEG


def _run(args, timeout=20, **kw):
    return subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW, **kw)


def probe(path: str) -> dict:
    """duration (s), width, height, fps, has_audio, has_video - read from ffmpeg's banner."""
    out = {"duration": 0.0, "w": 0, "h": 0, "fps": 25.0, "audio": False, "video": False}
    ff = ffmpeg()
    if not ff:
        return out
    try:
        txt = _run([ff, "-hide_banner", "-i", path], 15).stderr.decode("utf-8", "replace")
    except Exception:
        return out
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", txt)
    if m:
        out["duration"] = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
    in_video = False
    sar = 1.0
    rot = 0
    for line in txt.splitlines():
        if "Stream #" in line:
            in_video = False
            if " Video:" in line and "attached pic" not in line and not out["video"]:
                in_video = True
                out["video"] = True
                mm = re.search(r"(\d{2,5})x(\d{2,5})", line.split("Video:")[1])
                if mm:
                    out["w"], out["h"] = int(mm[1]), int(mm[2])
                ms = re.search(r"SAR\s+(\d+):(\d+)", line)       # non-square pixels: the picture must be widened/narrowed
                if ms and int(ms[1]) > 0 and int(ms[2]) > 0:
                    sar = int(ms[1]) / int(ms[2])
                f = re.search(r"([\d.]+) fps", line)
                if f:
                    out["fps"] = max(1.0, min(120.0, float(f[1])))
            elif " Audio:" in line:
                out["audio"] = True
        elif in_video:                                              # side data / metadata lines of the video stream
            mr = re.search(r"rotation of\s+(-?[\d.]+)\s*degrees", line) or re.search(r"\brotate\s*:\s*(-?\d+)", line)
            if mr:
                rot = int(round(float(mr[1]))) % 360
    if out["w"] and abs(sar - 1.0) > 0.01:
        out["w"] = int(round(out["w"] * sar))                       # width as it is meant to be seen
    if rot in (90, 270):                                            # ffmpeg turns such videos upright, so width and height swap
        out["w"], out["h"] = out["h"], out["w"]
    return out


def video_frame(path: str, size: int) -> bytes | None:
    """One JPEG frame (for thumbnails): about a tenth of the way in, or the first second for short clips."""
    ff = ffmpeg()
    if not ff:
        return None
    info = probe(path)
    at = max(0.0, min(info["duration"] * 0.1, 30.0)) if info["duration"] > 3 else 0.5
    for t in (at, 0.0):
        try:
            r = _run([ff, "-hide_banner", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", path, "-frames:v", "1",
                      "-vf", f"scale=trunc(iw*sar/2)*2:ih,setsar=1,scale={size * 2}:-2", "-f", "image2pipe", "-vcodec", "mjpeg", "-"], 25)
            if r.stdout[:2] == b"\xff\xd8":
                return r.stdout
        except Exception:
            pass
    return None


# --------------------------------------------------------------------------- #
class Audio:
    """One sound output. play(path, start) streams a file; position is counted from the frames handed to the device."""

    RATE, CH = 44100, 2
    PERIOD_MS = 40                  # the sound device asks for data every PERIOD_MS ...
    LATENCY = -0.1                  # picture/sound alignment in seconds, found by testing (launcher.json: audio_latency_ms)

    def __init__(self, on_end=None, backend_null=False):
        self.on_end = on_end
        self.dev = None
        self.volume = 0.8
        self.paused = False
        self.length = 0.0
        self._base = 0.0            # seconds at the start of the current stream
        self._frames = 0            # frames delivered since then
        self._gen_id = 0
        self._proc = None
        self.ok = miniaudio is not None
        self.error = ""
        self.null = backend_null or bool(os.environ.get("USBL_NULL_AUDIO"))
        self._lock = threading.Lock()
        self.playing = False
        self._fetch_t = 0.0
        self._last_pos = 0.0

    # -- position ---------------------------------------------------------- #
    @property
    def pos(self) -> float:
        """Seconds of the file that are being heard right now. Frames are counted when the device fetches them (in
        small steps), so the time since the last fetch is added for a smooth clock, and the audio still waiting in the
        device's buffer (LATENCY) is taken off, so a picture driven by this clock stays in step with what you hear."""
        p = self._base + self._frames / float(self.RATE)
        if self.playing and not self.paused and self._fetch_t:
            p += min(time.monotonic() - self._fetch_t, 0.1)
        if self.playing and not self.null:
            p -= self.LATENCY
        p = max(self._base, p)
        if self._last_pos - 1.0 < p < self._last_pos:       # never step backwards (pause / buffer hiccups)
            p = self._last_pos
        self._last_pos = p
        return p

    # -- streams ------------------------------------------------------------- #
    def _gen_ma(self, path, start, gid):
        s = miniaudio.stream_file(path, output_format=miniaudio.SampleFormat.SIGNED16, nchannels=self.CH, sample_rate=self.RATE,
                                  seek_frame=int(start * self.RATE), frames_to_read=4096)
        return self._wrap(s, gid)

    def _gen_ff(self, path, start, gid):
        ff = ffmpeg()
        if not ff:
            raise RuntimeError("This format needs ffmpeg next to the launcher.")
        args = [ff, "-hide_banner", "-loglevel", "quiet", "-ss", f"{start:.3f}", "-i", path, "-vn", "-f", "s16le", "-ac", str(self.CH),
                "-ar", str(self.RATE), "-"]
        self._proc = proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                             creationflags=CREATE_NO_WINDOW)

        def raw():
            import array
            chunk = self.RATE * self.CH * 2 // 5
            while True:
                b = proc.stdout.read(chunk)
                if not b:
                    return
                a = array.array("h")
                a.frombytes(b[:len(b) - len(b) % 2])
                yield a
        return self._wrap(raw(), gid)

    def _scale(self, data: bytes) -> bytes:
        """Apply the volume to 16-bit samples (cheap: C code when audioop exists, plain Python otherwise)."""
        if self.volume >= 0.995 or not data:
            return data
        v = self.volume * self.volume                        # a gentler curve than linear
        if audioop is not None:
            return audioop.mul(data, 2, v)
        import array
        a = array.array("h")
        a.frombytes(data)
        return array.array("h", (int(x * v) for x in a)).tobytes()

    def _wrap(self, src, gid):
        """Generator in the form miniaudio's callback wants. A reader thread decodes ahead into a buffer, so the
        sound device is never kept waiting by a busy window; the callback always gets exactly the frames it asks for
        (silence if the buffer ran dry) and the playback position counts only the frames really played."""
        BPF = 2 * self.CH                                    # bytes per frame
        buf = bytearray()
        cv = threading.Condition()
        st = {"eof": False}
        cap = self.RATE * BPF * 3                            # decode at most ~3 s ahead

        def fill():
            try:
                for chunk in src:
                    if gid != self._gen_id:
                        break
                    b = chunk.tobytes() if hasattr(chunk, "tobytes") else bytes(chunk)
                    with cv:
                        while len(buf) > cap and gid == self._gen_id:
                            cv.wait(0.05)
                        buf.extend(b)
            except Exception:
                pass
            finally:
                st["eof"] = True
        threading.Thread(target=fill, daemon=True).start()
        t0 = time.monotonic()                                # prebuffer a little before the device starts
        while len(buf) < self.RATE * BPF // 4 and not st["eof"] and time.monotonic() - t0 < 2.0:
            time.sleep(0.005)
        required = yield b""
        while gid == self._gen_id:
            n = max(1, int(required or 1024)) * BPF
            if self.paused:
                required = yield bytes(n)
                continue
            with cv:
                data = bytes(buf[:n])
                del buf[:n]
                cv.notify()
            got = len(data) - len(data) % BPF
            data = data[:got]
            if got:
                self._frames += got // BPF
                self._fetch_t = time.monotonic()
                data = self._scale(data)
            if got < n:
                if st["eof"] and not buf:                    # the end of the song: hand over what is left, then finish
                    if got:
                        yield data
                    threading.Thread(target=self._ended, args=(gid,), daemon=True).start()
                    return
                data += bytes(n - got)                       # buffer ran dry for a moment: silence, not a glitch
            required = yield data

    def _ended(self, gid):
        time.sleep(0.35)
        if gid == self._gen_id and self.on_end:
            self.on_end()

    def play(self, path: str, start: float = 0.0, length: float = 0.0, via_ffmpeg: bool = False) -> None:
        if not self.ok:
            raise RuntimeError("Sound is not available (the miniaudio part is missing).")
        self.stop()
        with self._lock:
            self._gen_id += 1
            gid = self._gen_id
            self._base, self._frames, self.length, self.paused = start, 0, length, False
            self._fetch_t, self._last_pos = 0.0, 0.0
            ext = os.path.splitext(path)[1].lower()
            use_ff = via_ffmpeg or ext not in MA_EXT
            try:
                gen = self._gen_ff(path, start, gid) if use_ff else self._gen_ma(path, start, gid)
                next(gen)
            except Exception:
                if use_ff or not ffmpeg():
                    raise
                gen = self._gen_ff(path, start, gid)             # a file miniaudio cannot decode: let ffmpeg try
                next(gen)
            kw = {"output_format": miniaudio.SampleFormat.SIGNED16, "nchannels": self.CH, "sample_rate": self.RATE, "buffersize_msec": self.PERIOD_MS}
            if self.null:
                kw["backends"] = [miniaudio.Backend.NULL]
            self.dev = miniaudio.PlaybackDevice(**kw)
            self.dev.start(gen)
            self.playing = True

    def pause(self, v: bool) -> None:
        self.paused = v

    def stop(self) -> None:
        with self._lock:
            self._gen_id += 1
            self.playing = False
            if self.dev is not None:
                try:
                    self.dev.stop()
                    self.dev.close()
                except Exception:
                    pass
                self.dev = None
            if self._proc is not None:
                try:
                    self._proc.kill()
                except Exception:
                    pass
                self._proc = None

    def set_volume(self, v: float) -> None:
        self.volume = max(0.0, min(1.0, v))


# --------------------------------------------------------------------------- #
class VideoStream:
    """FFmpeg -> raw RGB frames at the size asked for. frames() yields (index, bytes); stop() ends the process."""

    def __init__(self, path: str, start: float, w: int, h: int, fps: float):
        ff = ffmpeg()
        self.w, self.h, self.fps = w, h, fps
        self.proc = subprocess.Popen(
            [ff, "-hide_banner", "-loglevel", "quiet", "-hwaccel", "auto", "-ss", f"{start:.3f}", "-i", path, "-an", "-sn", "-vf",
             f"fps={fps:.3f},scale=trunc(iw*sar/2)*2:ih,setsar=1,scale={w}:{h}:flags=fast_bilinear", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW, bufsize=w * h * 3 * 3)
        self.start = start
        self.q: list = []
        self.cv = threading.Condition()
        self.done = False
        self.dead = False
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        n = self.w * self.h * 3
        i = 0
        try:
            while not self.dead:
                with self.cv:
                    while len(self.q) >= 8 and not self.dead:
                        self.cv.wait(0.05)
                if self.dead:
                    break
                b = self.proc.stdout.read(n)
                if len(b) < n:
                    break
                with self.cv:
                    self.q.append((i, b))
                i += 1
        except Exception:
            pass
        self.done = True

    def take(self, upto: int):
        """The newest frame whose index is <= upto (older ones are dropped); None if nothing is due yet."""
        got = None
        with self.cv:
            while self.q and self.q[0][0] <= upto:
                got = self.q.pop(0)
            self.cv.notify_all()
        return got

    def stop(self):
        self.dead = True
        try:
            self.proc.kill()
        except Exception:
            pass
