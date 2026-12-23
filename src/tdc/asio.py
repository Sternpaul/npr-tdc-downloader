"""Sound through the DAC maker's own driver (ASIO), called through ctypes.

Windows' sound system is not involved at all. The driver asks for the next samples by
calling _switch() from its own thread.
"""
from __future__ import annotations

import ctypes
import threading
import time
import uuid
import winreg
from collections import deque

from .direct import OutputError

# sample type of the driver -> (what ffmpeg makes, its bytes, empty bytes in front, bits shown)
TYPES = {16: ("s16le", 2, 0, 16), 17: ("s24le", 3, 0, 24), 18: ("s24le", 3, 1, 24), 19: ("f32le", 4, 0, 24)}
OK = (0, 0x3F4847A0)
RESET, BUFFER_SIZE, RESYNC = 3, 4, 5  # requests by the driver
SAFE = 1024                           # frames; smaller buffers could run empty while the window is drawn

_long, _ptr, _double = ctypes.c_long, ctypes.c_void_p, ctypes.c_double
_Switch = ctypes.CFUNCTYPE(None, _long, _long)
_RateChanged = ctypes.CFUNCTYPE(None, _double)
_Message = ctypes.CFUNCTYPE(_long, _long, _long, _ptr, _ptr)
_SwitchTime = ctypes.CFUNCTYPE(_ptr, _ptr, _long, _long)
_kept = []  # callbacks: a driver might still call one shortly after it was stopped


class _Buffer(ctypes.Structure):
    _pack_ = 4
    _layout_ = "ms"
    _fields_ = [("is_input", _long), ("channel", _long), ("halves", _ptr * 2)]


class _Channel(ctypes.Structure):
    _fields_ = [("channel", _long), ("is_input", _long), ("active", _long), ("group", _long), ("type", _long),
                ("name", ctypes.c_char * 32)]


class _Callbacks(ctypes.Structure):
    _fields_ = [("switch", _Switch), ("rate_changed", _RateChanged), ("message", _Message), ("switch_time", _SwitchTime)]


def drivers():
    """{name: class id} of the installed ASIO drivers."""
    found = {}
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\ASIO") as top:
            for i in range(winreg.QueryInfoKey(top)[0]):
                name = winreg.EnumKey(top, i)
                try:
                    with winreg.OpenKey(top, name) as k:
                        found[name] = str(uuid.UUID(winreg.QueryValueEx(k, "CLSID")[0]))
                except (OSError, ValueError):
                    pass
    except OSError:
        pass
    return found


def split(data, size, empty):
    """Left and right channel of interleaved samples, with `empty` zero bytes in front of each sample."""
    out = []
    for channel in range(2):
        one = bytearray(len(data) // (2 * size) * (size + empty))
        for i in range(size):
            one[empty + i::size + empty] = data[channel * size + i::2 * size]
        out.append(bytes(one))
    return out


def buffer_size(low, high, preferred, step):
    """The driver's preferred size, or a larger one if it allows that."""
    size = preferred
    while size < SAFE and size < high:
        bigger = size * 2 if step < 0 else size + step
        if step == 0 or bigger > high:
            break
        size = bigger
    return size


class AsioSpeaker:
    """Same methods as player._Speaker. `played` counts frames."""

    buffers, enough, frame = 30, 5, 1

    def __init__(self, name, rate):
        self.name, self.rate = name, rate
        self.chunks, self.now, self.at = deque(), None, 0
        self.played, self.finished, self.error, self.about = 0, False, None, ""
        self._waiting, self._paused, self._stop, self._reset = True, False, False, False
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        if not self._ready.wait(15):
            self._stop = True
            raise OutputError("the driver does not answer")
        if self.error:
            raise self.error

    @property
    def sample(self):
        return self.kind[0]

    @property
    def sample_bits(self):
        return self.kind[1] * 8

    @property
    def valid(self):
        return self.kind[3]

    def collect(self):
        if self.error:
            raise self.error
        return len(self.chunks) + (self.now is not None)

    def write(self, data):
        self.chunks.append(split(data, *self.kind[1:3]))

    def pause(self, on):
        self._paused = on

    def close(self):
        self._stop = True
        self._thread.join(5)

    # ------------------------------------------------------------------ driver
    def _call(self, index, *args, types=()):
        table = ctypes.cast(self._driver, ctypes.POINTER(ctypes.POINTER(_ptr))).contents
        return ctypes.WINFUNCTYPE(_long, _ptr, *types)(table[index])(self._driver, *args)

    def _need(self, what, index, *args, types=()):
        if self._call(index, *args, types=types) not in OK:
            raise OutputError(what)

    def _run(self):
        ole, user = ctypes.WinDLL("ole32"), ctypes.WinDLL("user32")
        ole.CoInitializeEx(None, 2)
        try:
            for _ in range(5):  # a driver may ask for a restart, e.g. after changing the sample rate
                self._reset = False
                self._session(ole, user)
                if self._stop:
                    break
            else:
                raise OutputError("the driver keeps restarting")
        except OutputError as e:
            self.error = e
        except Exception as e:
            self.error = OutputError(f"the driver failed ({e})")
        finally:
            ole.CoUninitialize()
            self._ready.set()

    def _session(self, ole, user):
        known = drivers().get(self.name)
        if not known:
            raise OutputError("the driver is not installed")
        clsid = ctypes.create_string_buffer(uuid.UUID(known).bytes_le, 16)
        self._driver = _ptr()
        if ole.CoCreateInstance(clsid, None, 1, clsid, ctypes.byref(self._driver)) < 0 or not self._driver:
            raise OutputError("the driver cannot be loaded")
        started = made = False
        try:
            user.GetDesktopWindow.restype = _ptr
            if not self._call(3, user.GetDesktopWindow(), types=(_ptr,)):
                raise OutputError("the device is not connected or in use")
            made = self._prepare()
            self._need("the driver does not start", 7)
            started = True
            self._ready.set()
            message = ctypes.create_string_buffer(64)
            while not self._stop and not self._reset:
                while user.PeekMessageW(message, None, 0, 0, 1):  # some drivers need a message loop
                    user.DispatchMessageW(message)
                time.sleep(0.02)
        finally:
            if started:
                self._call(8)
            if made:
                self._call(20)
            self._call(2)

    def _prepare(self):
        inputs, outputs = _long(), _long()
        self._need("the device is not ready", 9, ctypes.byref(inputs), ctypes.byref(outputs), types=(_ptr, _ptr))
        if outputs.value < 2:
            raise OutputError("the device has no stereo output")
        rate = _double(self.rate)
        self._need(f"the device does not support {self.rate / 1000:g} kHz", 12, rate, types=(_double,))
        self._need(f"the device does not switch to {self.rate / 1000:g} kHz", 14, rate, types=(_double,))
        sizes = [_long() for _ in range(4)]
        self._need("the driver has no buffer", 11, *map(ctypes.byref, sizes), types=(_ptr,) * 4)
        self._frames = buffer_size(*(s.value for s in sizes))
        channel = _Channel(channel=0, is_input=0)
        self._need("the driver does not describe its output", 18, ctypes.byref(channel), types=(_ptr,))
        if channel.type not in TYPES:
            raise OutputError(f"unknown sample format {channel.type}")
        self.kind = TYPES[channel.type]
        self._width = self.kind[1] + self.kind[2]
        self._halves = (_Buffer * 2)(_Buffer(0, 0), _Buffer(0, 1))
        self._callbacks = _Callbacks(_Switch(self._switch), _RateChanged(lambda rate: None), _Message(self._message),
                                     _SwitchTime(self._switch_time))
        _kept.append(self._callbacks)
        self._need("the driver has no buffer", 19, self._halves, 2, self._frames, ctypes.byref(self._callbacks),
                   types=(_ptr, _long, _long, _ptr))
        for b in self._halves:
            for half in b.halves:
                ctypes.memset(half, 0, self._frames * self._width)
        self._early = self._call(23) in OK  # the driver wants to know when the samples are there
        self.about = f"{self.name} (ASIO), {self.rate / 1000:g} kHz, {self.valid} bit, buffer {self._frames}"
        return True

    # ------------------------------------------------------------------ called by the driver
    def _switch(self, half, _direct):
        try:
            self._fill(half)
            if self._early:
                self._call(23)
        except Exception as e:  # must not reach the driver
            self.error = OutputError(f"the driver failed ({e})")

    def _switch_time(self, _time, half, direct):
        self._switch(half, direct)
        return None

    def _message(self, selector, value, _text, _option):
        if selector == 1:
            return int(value in (1, 2, RESET, BUFFER_SIZE, RESYNC))
        if selector == 2:
            return 2  # ASIO version
        if selector in (RESET, BUFFER_SIZE):
            self._reset = True
            return 1
        return int(selector == RESYNC)

    def _fill(self, half):
        width, need, done = self._width, self._frames * self._width, 0
        places = [b.halves[half] for b in self._halves]
        if self._waiting and (len(self.chunks) >= self.enough or self.finished):
            self._waiting = False
        while done < need and not self._paused and not self._waiting:
            if self.now is None:
                if not self.chunks:
                    self._waiting = not self.finished
                    break
                self.now, self.at = self.chunks.popleft(), 0
            count = min(need - done, len(self.now[0]) - self.at)
            for place, samples in zip(places, self.now):
                ctypes.memmove(place + done, samples[self.at:self.at + count], count)
            done += count
            self.at += count
            if self.at >= len(self.now[0]):
                self.now = None
        for place in places:
            if done < need:
                ctypes.memset(place + done, 0, need - done)
        self.played += done // width
