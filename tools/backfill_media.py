"""Collect where NPR's own media files are, for concerts whose pages NPR hides from apps.

    python tools/backfill_media.py            # start, or continue where it stopped
    python tools/backfill_media.py --status   # only show how far it is
    python tools/backfill_media.py --export   # write what is there so far to assets/media.json
    python tools/backfill_media.py --new      # add concerts whose pages NPR does show (run weekly on GitHub)

Reads the Internet Archive's copy of each page, slowly, so that it is not a
burden. Stop it at any time: every concert is saved right away in
%LOCALAPPDATA%\\NPR Tiny Desk Downloader\\media-progress.json. When all are done,
the result is written to assets/media.json, which the app reads from GitHub.
"""
import argparse
import json
import shutil
import subprocess
import sys
import time
import urllib.error
from concurrent.futures import ThreadPoolExecutor

from backfill_genres import MAX_WAIT, PROGRESS as GENRES, ROOT, only_one, read, write
from tdc import core  # backfill_genres put src on the path

RESULT = ROOT / "assets" / "media.json"
PROGRESS = GENRES.with_name("media-progress.json")
PAUSE = 5


def ask(url, sleep=time.sleep):
    """Archived page, or "" if there is none; waits while the Archive is busy or the computer is offline."""
    wait = 30
    while True:
        sleep(PAUSE)
        try:
            return core.fetch(url, timeout=40, tries=1)
        except urllib.error.HTTPError as e:
            if e.code < 500 and e.code != 429:
                return ""
            reason = f"HTTP {e.code}"
        except OSError as e:
            reason = type(e).__name__
        print(f"  The Archive does not answer ({reason}), next try in {wait} s", flush=True)
        sleep(wait)
        wait = min(wait * 2, MAX_WAIT)


def entry(html):
    """What the app needs to know about a concert page, or None if it has no media file."""
    title = core.page_title(html)
    mid = core.jw_media_id(html)
    src = None if mid else core.npr_direct_source(html)
    if not title or not (mid or src):
        return None
    meta = core.collect_meta(html, "", title, None)
    e = {"title": title, **({"jw": mid} if mid else {k: src[k] for k in ("file", "kind", "duration")})}
    return {**e, **{k: meta[k] for k in ("cover", "setlist", "musicians") if meta.get(k)}}


def audio_kbps(e):
    """Audio bitrate of the file the app would download, or None if it cannot be read now."""
    try:
        file = e.get("file")
        if "jw" in e:
            src, _ = core.resolve(f"cdn.jwplayer.com/players/{e['jw']}", core.FORMAT_BY_KEY["audio"])
            file = src["file"]
        r = subprocess.run(["ffprobe", "-v", "error", "-rw_timeout", "20000000", "-select_streams", "a:0",
                            "-show_entries", "stream=bit_rate", "-of", "csv=p=0", file],
                           capture_output=True, text=True, timeout=60)
        return round(int(r.stdout.split()[0]) / 1000)
    except (OSError, ValueError, KeyError, IndexError, TypeError, subprocess.TimeoutExpired):
        return None


def look_up(url, ask=ask):
    for year in (2024, 2019):
        found = entry(ask(core.ARCHIVE.format(year=year, url=url)))
        if found:
            return found
    return {}


def newer(items, done, fetch=core.fetch, measure=audio_kbps):
    """Complete `done` with the concerts NPR shows to apps. Returns the links that changed."""
    def look(url):
        e = done.get(url)
        try:
            e = dict(e) if e else entry(fetch(url))
        except OSError as err:
            print(f"  {url}: {type(err).__name__} {err}", flush=True)
            return url, None
        if e:
            e["kbps"] = measure(e) or measure(e)  # may time out once
        return url, e
    todo = [i["url"] for i in items if "/g-s1-" in i["url"] and not (done.get(i["url"]) or {}).get("kbps")]
    changed = []
    with ThreadPoolExecutor(3) as pool:
        for url, e in pool.map(look, todo):
            if e and e != done.get(url):
                done[url] = e
                changed.append(url)
                print(f"{url.rsplit('/', 1)[-1]}: {e.get('kbps')} kbps", flush=True)
    print(f"{len(changed)} of {len(todo)} newer concerts added")
    return changed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--export", action="store_true")
    ap.add_argument("--new", action="store_true")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    items = json.loads((ROOT / "assets" / "catalogue-seed.json").read_text(encoding="utf-8"))["items"]
    if a.new:
        if not shutil.which("ffprobe"):
            sys.exit("ffprobe (part of FFmpeg) is needed to measure the sound quality.")
        done = read(RESULT)
        if newer(items, done):
            write(RESULT, done)
        return
    items = [i for i in items if "/g-s1-" not in i["url"]]  # NPR shows the newer pages to apps
    done = {**read(RESULT), **read(PROGRESS)}
    todo = [i for i in items if i["url"] not in done]
    print(f"{len(items) - len(todo)} of {len(items)} concerts done, "
          f"{sum(bool(done.get(i['url'])) for i in items)} files found.", flush=True)

    def export():
        write(RESULT, {k: v for k, v in done.items() if v})
        print(f"Result: {RESULT}")
    if a.export:
        export()
    if a.status or a.export:
        return
    if not shutil.which("ffprobe"):
        sys.exit("ffprobe (part of FFmpeg) is needed to measure the sound quality.")
    lock = only_one(PROGRESS)
    try:
        for n, i in enumerate(todo, len(items) - len(todo) + 1):
            e = done[i["url"]] = look_up(i["url"])
            if e:
                e["kbps"] = audio_kbps(e)
            write(PROGRESS, done)
            print(f"{n}/{len(items)}  {i['date']}  {i['artist']}: "
                  + ("player video" if "jw" in e else e["file"].rsplit("/", 1)[-1] if e else "no file")
                  + (f", {e['kbps']} kbps" if e.get("kbps") else ""), flush=True)
        for e in [e for e in done.values() if e and not e.get("kbps")]:  # once more for those that failed
            e["kbps"] = audio_kbps(e)
            write(PROGRESS, done)
    except KeyboardInterrupt:
        print("\nStopped. Run the same command again to continue.")
        return
    finally:
        lock.close()
    export()


if __name__ == "__main__":
    main()
