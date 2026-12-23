"""The picture of a concert's loudness in the player, and skipping by clicking on it."""
from __future__ import annotations

import array
import math
import subprocess
import time
import tkinter as tk

from . import core
from .ffmpeg import ffmpeg

COLUMNS = 1200
RATE = 8000


def measure(source, report, stopped):
    """Decode the whole concert and call report([(peak, average), …]) as the list grows. Values are 0 to 1.

    Newer concerts take a few seconds. Older ones exist only as videos and can take a minute.
    """
    size = max(1, round(source["duration"] * RATE / COLUMNS)) * 2
    headers = "".join(f"{k}: {v}\r\n" for k, v in (source.get("headers") or {}).items())
    cmd = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-nostdin", *(["-headers", headers] if headers else []),
           *(["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "10", "-rw_timeout", "30000000"]
             if source["file"].startswith("http") else []),
           "-i", source["file"], "-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "pipe:1"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                            creationflags=core.NO_WINDOW)
    levels, told = [], time.monotonic()
    try:
        while not stopped() and len(levels) < COLUMNS:
            data = proc.stdout.read(size)
            data = data[:len(data) // 2 * 2]
            if not data:
                break
            s = array.array("h", data)
            levels.append((max(max(s), -min(s)) / 32768, math.sqrt(math.sumprod(s, s) / len(s)) / 32768))
            if time.monotonic() - told > 0.3:
                told = time.monotonic()
                report(list(levels))
    finally:
        proc.kill()
        proc.stdout.close()
        proc.wait()
    if not stopped():
        report(levels)
    return levels


class WaveBar(tk.Canvas):
    """Position bar with the waveform. `on_seek(fraction)` is called after a click or drag."""

    def __init__(self, parent, on_seek, dark, height=64):
        back, rest, rest_core, played, played_core = (
            ("#1c1c1c", "#4a4a4a", "#7d7d7d", "#2b6f94", "#57c8ff") if dark else
            ("#fafafa", "#c8c8c8", "#949494", "#8dbde6", "#005fb8"))
        super().__init__(parent, height=height, bg=back, highlightthickness=0, borderwidth=0)
        self.on_seek, self.enabled, self.dragging = on_seek, False, False
        self.levels, self.position, self._x = [], 0.0, None
        self.label = lambda fraction: ""  # text for the place under the mouse
        self._shapes = [self.create_polygon(0, 0, 0, 0, 0, 0, fill=c, outline="")
                        for c in (rest, rest_core, played, played_core)]
        self._line = self.create_line(0, 0, 0, 0, fill="#ffffff" if dark else "#1c1c1c", width=2)
        self._hover = self.create_text(0, 0, anchor="n", fill="#ffffff" if dark else "#1c1c1c", font=("Segoe UI", 9))
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._move)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Motion>", self._show_time)
        self.bind("<Leave>", lambda e: self.itemconfigure(self._hover, text=""))

    def load(self, levels):
        self.levels = levels
        self._draw()

    def set(self, position):
        self.position = min(1.0, max(0.0, position))
        if round(self.position * self.winfo_width()) != self._x:
            self._draw_played()

    # ------------------------------------------------------------------ drawing
    def _draw(self):
        w, h = self.winfo_width(), self.winfo_height()
        top = max((p for p, _ in self.levels), default=0) or 1
        middle, reach = h / 2, h / 2 - 2
        n = len(self.levels)
        # one point per pixel at most; a thin line where nothing is known yet
        step = max(1, math.ceil(COLUMNS / max(1, w)))
        self._points = [(i * w / COLUMNS,
                         max(1, max(p for p, _ in self.levels[i:i + step]) / top * reach) if i < n else 1,
                         max(1, max(a for _, a in self.levels[i:i + step]) / top * reach) if i < n else 1)
                        for i in range(0, COLUMNS, step)]
        self._points.append((w, *self._points[-1][1:]))
        self._middle = middle
        for shape, which in zip(self._shapes[:2], (1, 2)):
            self._outline(shape, which, self._points)
        self._draw_played()

    def _outline(self, shape, which, points):
        m = self._middle
        self.coords(shape, *[v for p in points for v in (p[0], m - p[which])],
                    *[v for p in reversed(points) for v in (p[0], m + p[which])])

    def _draw_played(self):
        w = self.winfo_width()
        self._x = x = round(self.position * w)
        if not getattr(self, "_points", None):
            return
        part = [p for p in self._points if p[0] <= x] or self._points[:1]
        part.append((x, *part[-1][1:]))
        for shape, which in zip(self._shapes[2:], (1, 2)):
            self._outline(shape, which, part)
        self.coords(self._line, x, 0, x, self.winfo_height())

    # ------------------------------------------------------------------ mouse
    def _press(self, e):
        self.dragging = self.enabled
        self._move(e)

    def _move(self, e):
        if self.dragging:
            self.set(e.x / max(1, self.winfo_width()))
        self._show_time(e)

    def _release(self, _e):
        if self.dragging:
            self.dragging = False
            self.on_seek(self.position)

    def _show_time(self, e):
        w = max(1, self.winfo_width())
        self.itemconfigure(self._hover, text=self.label(min(1, max(0, e.x / w))) if self.enabled else "")
        self.coords(self._hover, min(w - 24, max(24, e.x)), 0)
