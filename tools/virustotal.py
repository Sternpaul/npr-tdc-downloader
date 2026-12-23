"""Scan a file with VirusTotal and print one line for the release description.

    python tools/virustotal.py dist/NPR-TDC-Downloader.exe     (API key in VT_API_KEY)

Never fails the release: a few false alarms are normal for unsigned PyInstaller
programs, and VirusTotal may be busy. The line then only says what is known.
"""
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

API = "https://www.virustotal.com/api/v3/"
MAX_WAIT = 10 * 60
PAUSE = 30  # free keys: 4 requests per minute


def call(url, key, data=None, headers=None, timeout=60):
    req = urllib.request.Request(url, data=data, headers={"x-apikey": key, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)["data"]


def upload(path, key):
    """Analysis id. Files over 32 MB need a special address."""
    boundary = uuid.uuid4().hex
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{path.name}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n").encode() + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    return call(call(API + "files/upload_url", key), key, body,
                {"Content-Type": f"multipart/form-data; boundary={boundary}"}, timeout=300)["id"]


def wait_for(analysis, key, sleep=time.sleep, call=call):
    """Result counts and "alarms" ({scanner: what it says}), or None if the scan takes too long."""
    for _ in range(MAX_WAIT // PAUSE):
        sleep(PAUSE)
        try:
            a = call(API + "analyses/" + analysis, key)["attributes"]
        except OSError as e:
            print(f"VirusTotal: {type(e).__name__}, trying again", file=sys.stderr)
            continue
        if a["status"] == "completed":
            alarms = {n: r.get("result") or "suspicious" for n, r in (a.get("results") or {}).items()
                      if r.get("category") in ("malicious", "suspicious")}
            return {**a["stats"], "alarms": alarms}
    return None


def line(sha256, stats):
    link = f"[VirusTotal report](https://www.virustotal.com/gui/file/{sha256})"
    if not stats:
        return f"Virus scan: still running when this was published, see the {link}."
    bad = stats.get("malicious", 0) + stats.get("suspicious", 0)
    total = bad + stats.get("undetected", 0) + stats.get("harmless", 0)
    text = f"Virus scan: {bad} of {total} scanners raised an alarm"
    alarms = stats.get("alarms") or {}
    if alarms:
        text += " (" + ", ".join(f"{n}: {r}" for n, r in sorted(alarms.items())) + ")"
    text += f", see the {link}."
    return text + (" A few false alarms are common for small unsigned apps." if bad else "")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    path, key = Path(sys.argv[1]), os.environ.get("VT_API_KEY")
    if not key:
        print("::warning::VT_API_KEY is not set, no virus scan", file=sys.stderr)
        return
    try:
        stats = wait_for(upload(path, key), key)
    except Exception as e:  # the message never contains the key
        print(f"::warning::VirusTotal scan failed ({type(e).__name__}: {e})", file=sys.stderr)
        return
    print(line(hashlib.sha256(path.read_bytes()).hexdigest(), stats))


if __name__ == "__main__":
    main()
