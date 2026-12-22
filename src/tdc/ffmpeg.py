"""Where ffmpeg.exe is.

The release exe carries it compressed as a Windows resource. It is unpacked
once to %LOCALAPPDATA% and reused, because unpacking 130 MB on every start (as
PyInstaller would) made the app slow to open.
"""
from __future__ import annotations

import ctypes
import hashlib
import os
import shutil
import sys
import threading
import zlib

RESOURCE, RT_RCDATA = "FFMPEG", 10
_lock = threading.Lock()
_path = None


def _resource():
    k = ctypes.WinDLL("kernel32")
    k.FindResourceW.restype = k.LoadResource.restype = k.LockResource.restype = ctypes.c_void_p
    k.FindResourceW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_void_p]
    k.SizeofResource.argtypes = k.LoadResource.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    k.LockResource.argtypes = [ctypes.c_void_p]
    found = k.FindResourceW(None, RESOURCE, RT_RCDATA)
    if not found:
        raise RuntimeError("FFmpeg is missing from this exe")
    return ctypes.string_at(k.LockResource(k.LoadResource(None, found)), k.SizeofResource(None, found))


def _is_good(path, sha256):
    try:
        with open(path, "rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest() == sha256
    except OSError:
        return False


def unpack(base, sha256, read=_resource):
    """Path of the unpacked ffmpeg.exe below `base`; versions of older releases are removed."""
    folder = os.path.join(base, f"ffmpeg-{sha256[:12]}")
    path = os.path.join(folder, "ffmpeg.exe")
    if not _is_good(path, sha256):
        os.makedirs(folder, exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "wb") as f:
            f.write(zlib.decompress(read()))
        if not _is_good(tmp, sha256):
            os.remove(tmp)
            raise RuntimeError("FFmpeg could not be unpacked")
        os.replace(tmp, path)
    for name in os.listdir(base):
        if name.startswith("ffmpeg-") and name != os.path.basename(folder):
            shutil.rmtree(os.path.join(base, name), ignore_errors=True)
    return path


def ffmpeg():
    """Path of ffmpeg.exe. The first call in a new version takes about a second."""
    global _path
    with _lock:
        if _path is None:
            _path = _find()
        return _path


def _find():
    if getattr(sys, "frozen", False):
        from _version import FFMPEG_SHA256
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return unpack(os.path.join(base, "NPR Tiny Desk Downloader"), FFMPEG_SHA256)
    local = os.path.join(os.getcwd(), "ffmpeg.exe")
    return local if os.path.isfile(local) else shutil.which("ffmpeg") or "ffmpeg"
