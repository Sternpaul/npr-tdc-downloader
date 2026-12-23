"""Genres of all catalogue artists from MusicBrainz's official database download.

    tar -xOJf artist.tar.xz mbdump/artist | python tools/genres_from_dump.py out.json

Same rules as backfill_genres.py (only unique names count, "picked" ones are kept), without its thousands of requests.
Download: https://data.metabrainz.org/pub/musicbrainz/data/json-dumps/
"""
import json
import sys
from pathlib import Path

from backfill_genres import RESULT, ROOT, artist_names, read, top_genres, words, write

try:
    from orjson import loads
except ImportError:
    from json import loads


def collect(lines, names):
    wanted = {}
    for n in names:
        wanted.setdefault(tuple(words(n)), []).append(n)
    found, total = {}, 0
    for line in lines:
        total += 1
        a = loads(line)
        key = tuple(words(a["name"]))
        if key in wanted:
            found.setdefault(key, []).append({"mbid": a["id"], "genres": top_genres(a)})
    out = {}
    for key, same_names in wanted.items():
        hits = found.get(key, [])
        for n in same_names:
            out[n] = {"status": "ok", **hits[0]} if len(hits) == 1 else {"status": "ambiguous" if hits else "none"}
    return out, total


if __name__ == "__main__":
    items = json.loads((ROOT / "assets" / "catalogue-seed.json").read_text(encoding="utf-8"))["items"]
    out, total = collect(sys.stdin.buffer, artist_names(items))
    if total < 1_000_000:
        sys.exit(f"Only {total} artists in the download: incomplete?")
    # shared names that were matched by hand (against NPR's descriptions) stay as they are
    out.update({n: v for n, v in read(RESULT).items() if v["status"] == "picked"})
    write(Path(sys.argv[1]), out)
    print(f"{total} MusicBrainz artists read; {len(out)} catalogue artists, "
          f"{sum(bool(v.get('genres')) for v in out.values())} with genres")
