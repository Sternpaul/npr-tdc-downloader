"""Sound straight to the DAC: WASAPI exclusive mode, called through ctypes.

Windows normally mixes all sound and converts it to one fixed sample rate. In exclusive
mode the device runs at the concert's own rate and gets the samples unchanged. No other
program can play sound on it meanwhile.
"""
from __future__ import annotations

import ctypes
import threading
import time
import uuid
from collections import deque

BUFFER = 5_000_000  # 0.5 s, in 100 ns steps
EXCLUSIVE = 1
NOT_ALIGNED = 0x88890019
REASONS = {0x8889000A: "another program is using the sound device exclusively",
           0x8889000E: "exclusive use is switched off in the Windows settings of the sound device",
           0x88890008: "the sound device does not support this sample rate",
           0x88890004: "the sound device was disconnected"}


def _guid(text):
    return ctypes.create_string_buffer(uuid.UUID(text).bytes_le, 16)


ENUMERATOR = _guid("bcde0395-e52f-467c-8e3d-c4579291692e")
IENUMERATOR = _guid("a95664d2-9614-4f35-a746-de8db63617e6")
ICLIENT = _guid("1cb9ad4c-dbfa-4c32-b178-c2f568a703b2")
IRENDER = _guid("f294acfc-3146-4483-a7bf-addca7c260e2")
IVOLUME = _guid("5cdf2c82-841e-4546-9722-0cf74078229a")
NAME_KEY = _guid("a45c254e-df1c-4efd-8020-67d146a850e0").raw + (14).to_bytes(4, "little")  # the device's name
PCM = uuid.UUID("00000001-0000-0010-8000-00aa00389b71").bytes_le


class OutputError(RuntimeError):
    """This way of playing is not possible; the text says why."""


class DirectError(OutputError):
    def __init__(self, code):
        self.code = code & 0xFFFFFFFF
        super().__init__(REASONS.get(self.code, f"Windows error {self.code:#x}"))


class _Com:
    """A COM object; methods are called by their position in its table."""

    def __init__(self):
        self.p = ctypes.c_void_p()

    def __call__(self, index, *args, types=()):
        table = ctypes.cast(self.p, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        call = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *types)(table[index])
        code = call(self.p, *args)
        if code < 0:
            raise DirectError(code)
        return code

    def release(self):
        if self.p:
            self(2)
            self.p = ctypes.c_void_p()


class _Format(ctypes.Structure):
    _pack_ = 1
    _layout_ = "ms"
    _fields_ = [("tag", ctypes.c_ushort), ("channels", ctypes.c_ushort), ("rate", ctypes.c_uint32),
                ("bytes_per_sec", ctypes.c_uint32), ("align", ctypes.c_ushort), ("bits", ctypes.c_ushort),
                ("extra", ctypes.c_ushort), ("valid_bits", ctypes.c_ushort), ("mask", ctypes.c_uint32),
                ("subformat", ctypes.c_ubyte * 16)]


def formats(bits):
    """(container bits, valid bits) to try. None of them loses anything of a `bits` deep recording, except the last."""
    deep = [(32, 24), (24, 24), (32, 32)]
    return [(16, 16), *deep] if bits <= 16 else [*deep, (16, 16)]


def pad(data):
    """24 bit samples in 32 bit containers. The spare bits must be empty: a DAC may check all 32."""
    out = bytearray(len(data) // 3 * 4)
    for i in range(3):
        out[i + 1::4] = data[i::3]
    return bytes(out)


def _format(rate, container, valid):
    frame = 2 * container // 8
    return _Format(0xFFFE, 2, rate, rate * frame, frame, container, 22, valid, 3, (ctypes.c_ubyte * 16)(*PCM))


_ptr, _u32 = ctypes.c_void_p, ctypes.c_uint32


class DirectSpeaker:
    """Exclusive output. Same methods as player._Speaker; a thread keeps the device fed."""

    buffers = 30               # chunks of 0.2 s: some originals are large and arrive unevenly
    enough = 5                 # chunks to have before the sound starts, or goes on after a gap

    def __init__(self, rate, bits, device=None):
        self.rate, self.bits, self.device = rate, bits, device
        self.chunks, self.lock = deque(), threading.Lock()
        self.played = 0            # bytes
        self.in_device = 0         # frames of the concert the device has not played yet
        self.error = None
        self.about = ""            # device, format and Windows volume, for the log
        self.finished = False      # nothing more will be written
        self._paused, self._stop, ready = False, False, threading.Event()
        self._thread = threading.Thread(target=self._run, args=(ready,), daemon=True)
        self._thread.start()
        ready.wait()
        if self.error:
            raise self.error

    def collect(self):
        if self.error:
            raise self.error
        with self.lock:
            return len(self.chunks) + (self.in_device > 0)

    @property
    def sample_bits(self):
        """What write() expects."""
        return 24 if self.valid == 24 else self.container

    @property
    def sample(self):
        return f"s{self.sample_bits}le"

    def write(self, data):
        if self.container > self.sample_bits:
            data = pad(data)
        with self.lock:
            self.chunks.append(data)

    def pause(self, on):
        self._paused = on

    def close(self):
        self._stop = True
        self._thread.join(2)

    # ------------------------------------------------------------------ feeding thread
    def _run(self, ready):
        ole = ctypes.WinDLL("ole32")
        ole.CoInitializeEx(None, 0)
        self._objects = []
        try:
            client, render, size = self._open(ole)
            ready.set()
            self._feed(client, render, size)
        except Exception as e:
            self.error = e
        finally:
            for o in reversed(self._objects):
                try:
                    o.release()
                except Exception:
                    pass
            ole.CoUninitialize()
            ready.set()

    def _new(self):
        o = _Com()
        self._objects.append(o)
        return o

    def _open(self, ole):
        enum, device = self._new(), self._new()
        code = ole.CoCreateInstance(ENUMERATOR, None, 23, IENUMERATOR, ctypes.byref(enum.p))
        if code < 0:
            raise DirectError(code)
        if self.device:
            enum(5, self.device, ctypes.byref(device.p), types=(ctypes.c_wchar_p, _ptr))
        else:
            enum(4, 0, 0, ctypes.byref(device.p), types=(ctypes.c_int, ctypes.c_int, _ptr))
        error = None
        for container, valid in formats(self.bits):
            fmt = _format(self.rate, container, valid)
            try:
                client = self._client(device, fmt, BUFFER)
            except DirectError as e:
                error = e
                if e.code in (0x8889000A, 0x8889000E):
                    break
                continue
            self.frame, self.container, self.valid = fmt.align, container, valid
            size = _u32()
            client(4, ctypes.byref(size), types=(_ptr,))
            render = self._new()
            client(14, IRENDER, ctypes.byref(render.p), types=(_ptr, _ptr))
            self.about = f"{self._describe(ole, device)}, {self.rate / 1000:g} kHz, {valid} bit" \
                         + (f" in {container}" if container != valid else "")
            return client, render, size.value
        raise error

    def _describe(self, ole, device):
        """Name and Windows volume of the device. Only information: never stops the sound."""
        name, volume = "sound device", ""
        try:
            store, value = self._new(), (ctypes.c_void_p * 3)()
            device(4, 0, ctypes.byref(store.p), types=(_u32, _ptr))
            store(5, NAME_KEY, value, types=(ctypes.c_char_p, _ptr))
            name = ctypes.wstring_at(value[1])
            ole.PropVariantClear(value)
            control, level, hardware = self._new(), ctypes.c_float(), _u32()
            device(3, IVOLUME, 23, None, ctypes.byref(control.p), types=(_ptr, _u32, _ptr, _ptr))
            control(9, ctypes.byref(level), types=(_ptr,))
            control(19, ctypes.byref(hardware), types=(_ptr,))
            volume = f", Windows volume {level.value:.0%} ({'set in the device' if hardware.value & 1 else 'no effect'})"
        except (OSError, RuntimeError, ValueError):
            pass
        return name + volume

    def _client(self, device, fmt, duration, again=True):
        client = self._new()
        device(3, ICLIENT, 23, None, ctypes.byref(client.p), types=(_ptr, _u32, _ptr, _ptr))
        client(7, EXCLUSIVE, ctypes.byref(fmt), None, types=(ctypes.c_int, _ptr, _ptr))
        period = ctypes.c_longlong()
        client(9, ctypes.byref(period), None, types=(_ptr, _ptr))
        try:
            client(3, EXCLUSIVE, 0, duration, period, ctypes.byref(fmt), None,
                   types=(ctypes.c_int, _u32, ctypes.c_longlong, ctypes.c_longlong, _ptr, _ptr))
        except DirectError as e:
            if e.code != NOT_ALIGNED or not again:
                raise
            size = _u32()  # the driver wants a particular size and tells which
            client(4, ctypes.byref(size), types=(_ptr,))
            client.release()
            return self._client(device, fmt, round(1e7 * size.value / fmt.rate), again=False)
        return client

    def _feed(self, client, render, size):
        running, waiting, written, silence, rest = False, True, 0, 0, b""
        padding, place = _u32(), ctypes.c_void_p()
        while not self._stop:
            if self._paused:
                if running:
                    client(11)
                    running = False
                time.sleep(0.02)
                continue
            client(6, ctypes.byref(padding), types=(_ptr,))
            free = size - padding.value
            with self.lock:
                if waiting and (len(self.chunks) >= self.enough or self.finished):
                    waiting = False
                while not waiting and len(rest) < free * self.frame and self.chunks:
                    rest += self.chunks.popleft()
                self.in_device = max(0, padding.value - silence)
                self.played = (written - self.in_device) * self.frame
                data, rest = rest[:free * self.frame], rest[free * self.frame:]
                frames = len(data) // self.frame
                self.in_device += frames + len(rest) // self.frame
            fill = not frames and running and padding.value < size // 4  # nothing to play yet: silence, not old sound
            count = size // 4 if fill else frames
            waiting = waiting or (fill and not self.finished)
            if count:
                render(3, count, ctypes.byref(place), types=(_u32, _ptr))
                ctypes.memmove(place, bytes(count * self.frame) if fill else data, count * self.frame)
                render(4, count, 0, types=(_u32, _u32))
                written += frames
                silence = silence + count if fill else 0
            if not running and (written or count):
                client(10)
                running = True
            time.sleep(0.02)
        if running:
            client(11)
