"""Audio preview: ffmpeg decodes the stream, Windows' own waveOut plays it."""
from __future__ import annotations

import ctypes
import os
import subprocess
import threading
import time

from . import core
from .ffmpeg import ffmpeg

RATE, FRAME = 44100, 4                  # 16 bit stereo
CHUNK = RATE * FRAME // 5               # 0.2 s
BUFFERS = 6
WHDR_DONE = 1


class _Format(ctypes.Structure):
    _pack_ = 1
    _layout_ = "ms"
    _fields_ = [("tag", ctypes.c_ushort), ("channels", ctypes.c_ushort), ("rate", ctypes.c_uint32),
                ("bytes_per_sec", ctypes.c_uint32), ("align", ctypes.c_ushort),
                ("bits", ctypes.c_ushort), ("extra", ctypes.c_ushort)]


class _Header(ctypes.Structure):
    _fields_ = [("data", ctypes.c_void_p), ("length", ctypes.c_uint32), ("recorded", ctypes.c_uint32),
                ("user", ctypes.c_void_p), ("flags", ctypes.c_uint32), ("loops", ctypes.c_uint32),
                ("next", ctypes.c_void_p), ("reserved", ctypes.c_void_p)]


class _Speaker:
    """A waveOut device with a ring of buffers."""

    def __init__(self):
        self.mm = ctypes.WinDLL("winmm")
        self.h = ctypes.c_void_p()
        fmt = _Format(1, 2, RATE, RATE * FRAME, FRAME, 16, 0)
        for name in ("waveOutPrepareHeader", "waveOutWrite", "waveOutUnprepareHeader"):
            getattr(self.mm, name).argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
        for name in ("waveOutPause", "waveOutRestart", "waveOutReset", "waveOutClose"):
            getattr(self.mm, name).argtypes = [ctypes.c_void_p]
        self.mm.waveOutOpen.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p,
                                        ctypes.c_size_t, ctypes.c_size_t, ctypes.c_uint32]
        if self.mm.waveOutOpen(ctypes.byref(self.h), 0xFFFFFFFF, ctypes.byref(fmt), 0, 0, 0):
            raise RuntimeError("no sound output found")
        self.busy = []  # (header, buffer), oldest first
        self.played = 0

    def collect(self):
        """Free finished buffers. Returns how many are still queued."""
        while self.busy and self.busy[0][0].flags & WHDR_DONE:
            hdr, _ = self.busy.pop(0)
            self.played += hdr.length
            self.mm.waveOutUnprepareHeader(self.h, ctypes.byref(hdr), ctypes.sizeof(hdr))
        return len(self.busy)

    def write(self, data):
        buf = ctypes.create_string_buffer(data, len(data))
        hdr = _Header(data=ctypes.addressof(buf), length=len(data))
        self.busy.append((hdr, buf))
        size = ctypes.sizeof(hdr)
        if self.mm.waveOutPrepareHeader(self.h, ctypes.byref(hdr), size) \
                or self.mm.waveOutWrite(self.h, ctypes.byref(hdr), size):
            self.busy.pop()
            raise RuntimeError("the sound output stopped working")

    def pause(self, on):
        (self.mm.waveOutPause if on else self.mm.waveOutRestart)(self.h)

    def close(self):
        self.mm.waveOutReset(self.h)
        self.collect()
        self.mm.waveOutClose(self.h)


class Player:
    """Plays one stream at a time. `state`: stopped, loading, playing, paused or error."""

    def __init__(self, filters=()):
        self.filters = list(filters)  # extra ffmpeg arguments (tests play silently)
        self.source = None
        self.state, self.error, self.position = "stopped", "", 0.0
        self._run = None

    @property
    def duration(self):
        return (self.source or {}).get("duration") or 0

    def play(self, source, start=0.0):
        self.stop()
        self.source, self.position, self.error = source, start, ""
        self.state = "loading"
        run = self._run = {"stop": threading.Event(), "paused": False, "proc": None}
        threading.Thread(target=self._work, args=(run, source, start), daemon=True).start()

    def seek(self, seconds):
        if self.source:
            self.play(self.source, max(0.0, min(seconds, max(0, self.duration - 1))))

    def toggle_pause(self):
        if self._run and self.state in ("playing", "paused"):
            self._run["paused"] = not self._run["paused"]
            self.state = "paused" if self._run["paused"] else "playing"

    def stop(self):
        run, self._run = self._run, None
        if run:
            run["stop"].set()
            if run["proc"]:
                run["proc"].kill()
        self.state = "stopped"

    def _work(self, run, source, start):
        speaker, paused, error = None, False, ""

        def current():  # a newer play() or stop() takes over the public state
            return self._run is run
        try:
            headers = "".join(f"{k}: {v}\r\n" for k, v in (source.get("headers") or {}).items())
            cmd = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-nostdin",
                   *(["-headers", headers] if headers else []),
                   *(["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "10",
                      "-rw_timeout", "30000000",
                      "-multiple_requests", "1"] if source["file"].startswith("http") else []),
                   "-ss", str(start), "-i", source["file"], "-map", "0:a:0", "-vn", *self.filters,
                   "-f", "s16le", "-ac", "2", "-ar", str(RATE), "pipe:1"]
            run["proc"] = proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                                  stdin=subprocess.DEVNULL, creationflags=core.NO_WINDOW)
            if run["stop"].is_set():
                proc.kill()
            speaker = _Speaker()
            ended = False
            while not run["stop"].is_set():
                if run["paused"] != paused:
                    paused = run["paused"]
                    speaker.pause(paused)
                queued = speaker.collect()
                if current():
                    self.position = start + speaker.played / (RATE * FRAME)
                if ended and not queued:
                    break
                if ended or paused or queued >= BUFFERS:
                    time.sleep(0.02)
                    continue
                data = proc.stdout.read(CHUNK)
                if not data:
                    ended = True
                    if not speaker.played and not queued:
                        error = "the stream could not be opened"
                    continue
                speaker.write(data)
                if current() and self.state == "loading":
                    self.state = "playing"
        except Exception as e:
            error = str(e)
        finally:
            if run["proc"]:
                run["proc"].kill()
                run["proc"].stdout.close()
                run["proc"].wait()
            if speaker:
                speaker.close()
            if current():
                self._run = None
                self.error, self.state = error, "error" if error else "stopped"


AVAILABLE = os.name == "nt"
