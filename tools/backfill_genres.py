"""Look up the genres of all catalogue artists on MusicBrainz (no API key needed).

    python tools/backfill_genres.py            # start, or continue where it stopped
    python tools/backfill_genres.py --status   # only show how far it is
    python tools/backfill_genres.py --new      # only add new artists to assets/artists.json (weekly on GitHub)

For the whole catalogue at once, genres_from_dump.py is much faster.

Slow on purpose: MusicBrainz allows one request per second and is often busy.
Stop it at any time (Ctrl+C, shutdown): every artist is saved right away in
%LOCALAPPDATA%\\NPR Tiny Desk Downloader\\genres-progress.json. When all are
done, the result is written to assets/artists.json.

An artist only gets genres if exactly one MusicBrainz artist has that name.
Others stay empty, because wrong genres are worse than none.
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from tdc.youtube import words  # noqa: E402

API = "https://musicbrainz.org/ws/2/"
AGENT = {"User-Agent": "TinyDeskCatalogue/1.0", "Accept": "application/json"}
RESULT = ROOT / "assets" / "artists.json"
PROGRESS = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "NPR Tiny Desk Downloader" / "genres-progress.json"
PAUSE, MAX_WAIT = 1.5, 600
BUSY = (3, 15)  # first and longest wait: when overloaded, MusicBrainz asks to retry after 1 s


def artist_names(items):
    """Catalogue names without '(Home) Concert'; shows with several acts are left out."""
    names = {re.sub(r"\s*\(home\) concert$", "", i["artist"], flags=re.I).strip() for i in items}
    return sorted(n for n in names if n and not re.search(r"tiny desk", n, re.I))


def choose(name, found):
    """(MusicBrainz artist, status): 'ok', 'none' or 'ambiguous'."""
    same = [a for a in found if words(a["name"]) == words(name)]
    if not same:
        return None, "none"
    return (same[0], "ok") if len(same) == 1 else (None, "ambiguous")


def top_genres(artist, limit=5):
    votes = sorted(artist.get("genres", []), key=lambda g: (-g["count"], g["name"]))
    return [g["name"] for g in votes if g["count"] > 0][:limit]


def ask(path, params, sleep=time.sleep, opener=urllib.request.urlopen):
    """One request; waits longer and longer while MusicBrainz is busy or the computer is offline."""
    url = API + path + "?" + urllib.parse.urlencode({**params, "fmt": "json"})
    wait, failed = BUSY[0], 0
    while True:
        sleep(PAUSE)
        try:
            with opener(urllib.request.Request(url, headers=AGENT), timeout=20) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code < 500 and e.code != 429:
                raise
            reason = f"HTTP {e.code}"
        except (OSError, ValueError) as e:
            reason = type(e).__name__
        failed += 1
        if failed % 10 == 0:
            print(f"  MusicBrainz does not answer ({reason}), tried {failed} times, still trying", flush=True)
        sleep(wait)
        wait = min(wait * 2, BUSY[1])


def look_up(name, ask=ask):
    quoted = re.sub(r'(["\\])', r"\\\1", name)
    artist, status = choose(name, ask("artist", {"query": f'artist:"{quoted}"', "limit": 10}).get("artists", []))
    if not artist:
        return {"status": status}
    full = ask("artist/" + artist["id"], {"inc": "genres"})
    return {"status": "ok", "mbid": artist["id"], "genres": top_genres(full)}


def read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    rows = ",\n".join(f"{json.dumps(k, ensure_ascii=False)}: {json.dumps(v, ensure_ascii=False)}"
                      for k, v in sorted(data.items()))
    tmp.write_text("{\n" + rows + "\n}\n", encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def only_one(progress):
    """Keep a second copy from running at the same time (released when this one ends)."""
    import msvcrt
    progress.parent.mkdir(parents=True, exist_ok=True)
    f = open(progress.with_suffix(".lock"), "w")
    try:
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        sys.exit("The backfill is already running in another window.")
    return f


def add_new(names, done, look=look_up, save=lambda d: write(RESULT, d)):
    """Saved after every artist, so that a time limit loses nothing."""
    todo = [n for n in names if n not in done]
    for n in todo:
        done[n] = look(n)
        save(done)
        print(f"{n}: {', '.join(done[n].get('genres', [])) or done[n]['status']}", flush=True)
    print(f"{len(todo)} new artists")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--max", type=int, help="stop after this many artists")
    ap.add_argument("--new", action="store_true")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    items = json.loads((ROOT / "assets" / "catalogue-seed.json").read_text(encoding="utf-8"))["items"]
    names = artist_names(items)
    if a.new:
        add_new(names, read(RESULT))
        return
    done = {**read(RESULT), **read(PROGRESS)}
    todo = [n for n in names if n not in done]

    def summary():
        with_genres = sum(bool(done[n].get("genres")) for n in names if n in done)
        print(f"{len(names) - len(todo)} of {len(names)} artists done, {with_genres} with genres.", flush=True)

    summary()
    if a.status:
        return
    lock = only_one(PROGRESS)
    try:
        for name in todo[:a.max]:
            done[name] = look_up(name)
            write(PROGRESS, done)
            shown = ", ".join(done[name].get("genres", [])) or {"ok": "no genres listed", "none": "not found",
                                                                 "ambiguous": "several artists with this name"
                                                                 }[done[name]["status"]]
            print(f"{sum(n in done for n in names)}/{len(names)}  {name}: {shown}", flush=True)
    except KeyboardInterrupt:
        print("\nStopped. Run the same command again to continue.")
        return
    finally:
        lock.close()
    todo = [n for n in names if n not in done]
    if not todo:
        write(RESULT, done)
        print(f"All done. Result: {RESULT}")
    summary()


if __name__ == "__main__":
    main()
