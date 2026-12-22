"""Look for a newer release on GitHub and replace the running exe with it."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from dataclasses import dataclass

from . import core

REPO = "Sternpaul/npr-tdc-downloader"
API = f"https://api.github.com/repos/{REPO}/releases/latest"  # never a pre-release
PAGE = f"https://github.com/{REPO}/releases/latest"
ASSET = "NPR-TDC-Downloader.exe"


@dataclass(frozen=True)
class Release:
    version: str
    url: str
    size: int
    sha256: str


def version_key(v):
    """'1.2.0' -> comparable; a pre-release sorts before its release. None if not a version."""
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)(-.+)?", v or "")
    return (*map(int, m.groups()[:3]), 0 if m.group(4) else 1) if m else None


def newer_release(data, current):
    """Release described by GitHub's answer if it is newer than `current`, else None."""
    new, cur = version_key(data.get("tag_name")), version_key(current)
    if not new or not cur or new <= cur:
        return None
    for a in data.get("assets", []):
        digest = re.fullmatch(r"sha256:([0-9a-f]{64})", a.get("digest") or "")
        url = a.get("browser_download_url", "")
        if a.get("name") == ASSET and digest and url.startswith(f"https://github.com/{REPO}/releases/download/"):
            return Release(data["tag_name"].lstrip("v"), url, int(a["size"]), digest.group(1))
    return None


def check(current=core.__version__):
    if not core.FROZEN or not version_key(current) or current.startswith("0.0.0"):
        return None
    return newer_release(json.loads(core.fetch(API, timeout=20, tries=2)), current)


def download(release, path, progress=lambda pct: None):
    """Fetch the new exe to `path`; it only stays there if size and checksum are right."""
    digest, got = hashlib.sha256(), 0
    try:
        with urllib.request.urlopen(urllib.request.Request(release.url, headers=core.UA), timeout=60) as r, \
                open(path, "wb") as f:
            while chunk := r.read(1 << 18):
                f.write(chunk)
                digest.update(chunk)
                got += len(chunk)
                progress(min(100, got / release.size * 100))
        if got != release.size or digest.hexdigest() != release.sha256:
            raise RuntimeError("the downloaded file is damaged (wrong checksum)")
    except BaseException:
        core._remove(path)
        raise


def swap(exe, new):
    """Put `new` in place of `exe`. Windows can rename a running exe, but not overwrite it."""
    old = exe + ".old"
    core._remove(old)
    os.replace(exe, old)
    try:
        os.replace(new, exe)
    except OSError:
        os.replace(old, exe)
        raise


def install(release, progress=lambda pct: None):
    exe = sys.executable
    download(release, exe + ".new", progress)
    swap(exe, exe + ".new")


def restart():
    # without this, the new exe would reuse the unpacked files of the old one
    env = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
    subprocess.Popen([sys.executable], env=env, cwd=os.path.dirname(sys.executable), close_fds=True)


def clean_up():
    """Delete the previous version once it has closed."""
    old = sys.executable + ".old"
    if not core.FROZEN or not os.path.exists(old):
        return

    def work():
        for _ in range(30):
            core._remove(old)
            if not os.path.exists(old):
                return
            time.sleep(1)
    threading.Thread(target=work, daemon=True).start()
