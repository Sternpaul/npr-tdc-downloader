"""Find a concert on NPR Music's own YouTube channel.

NPR's website refuses apps (HTTP 403) on most pages from before mid-2024. A
concert is only accepted if channel, name and upload date fit: some artists
played several times, and the wrong concert is worse than none.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date

CHANNEL = "UC4eYXhJI4-7wSWc8UNRwD4A"  # NPR Music
_FILLER = {"npr", "music", "tiny", "desk", "concert", "concerts", "home", "the", "and"}


class Blocked(RuntimeError):
    """YouTube refuses for now; further downloads would fail as well."""


def explain(error):
    """yt-dlp error -> exception with a message for the user."""
    msg = str(error).replace("ERROR: ", "")
    if re.search(r"not a bot|HTTP Error 429|rate.?limit", msg, re.I):
        return Blocked("YouTube is limiting downloads from your connection for now. "
                       "Wait a while (up to an hour), then try again.")
    return RuntimeError(msg)


def words(name):
    s = unicodedata.normalize("NFKD", name.replace("&", " and ")).lower()
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"['’`.]", "", s)
    all_words = re.findall(r"\w+", s)
    return [w for w in all_words if w not in _FILLER] or all_words


def rank(artist, entries):
    """Search results that may be this concert: [(id, exact name match)], best first."""
    want, out = words(artist), []
    for e in entries:
        title = e.get("title") or ""
        if e.get("channel_id") != CHANNEL or "tiny desk" not in title.lower():
            continue
        have = words(title)
        if have == want:
            out.append((e["id"], True))
        elif set(want) <= set(have) or set(have) <= set(want):
            out.append((e["id"], False))
    return sorted(out, key=lambda c: not c[1])[:4]


def date_fits(upload, concert, exact):
    """Is a video uploaded on `upload` (YYYYMMDD) the concert published on `concert` (ISO)?"""
    try:
        up = date(int(upload[:4]), int(upload[4:6]), int(upload[6:8]))
        day = date.fromisoformat(concert)
    except (TypeError, ValueError):
        return False
    diff = (up - day).days
    if not exact:
        return -14 <= diff <= 14
    # the first concerts were put on YouTube up to two years later
    return -30 <= diff <= (800 if day.year <= 2009 else 120)


def search(artist, options):
    import yt_dlp
    try:
        with yt_dlp.YoutubeDL({**options, "extract_flat": True}) as ydl:
            r = ydl.extract_info(f"ytsearch10:{artist} NPR Music Tiny Desk Concert", download=False)
    except yt_dlp.utils.DownloadError as e:
        raise explain(e) from None
    return rank(artist, r.get("entries") or [])


def concert_from_url(url):
    """Artist and date from a concert link, for pages that cannot be opened."""
    m = re.search(r"npr\.org/(\d{4})/(\d{2})/(\d{2})/[^/]+/([a-z0-9-]+)", url)
    if not m:
        return None
    slug = re.sub(r"-?tiny-desk(-home)?-concert$", "", m.group(4)).replace("-", " ").strip()
    return {"artist": slug.title(), "date": "-".join(m.groups()[:3]), "teaser": ""} if slug else None
