"""Discover all Tiny Desk concerts from NPR's RSS feed and archive pages.

https://www.npr.org/series/tiny-desk-concerts/archive?date=MM-DD-YYYY lists the
15 most recent concerts published on or before that date (newest first). We
page backwards with that date as a cursor. A full scan runs one cursor per
year in parallel.

NPR may refuse automated access to the archive (HTTP 403), so updates read the
series' public RSS feed instead. It only holds the 10 newest concerts: if none
of them is known yet, there may be a gap, and only then the archive is tried.
To keep such gaps rare, a weekly GitHub action adds new concerts to
assets/catalogue-seed.json, and the app merges that shared list first.
"""
from __future__ import annotations

import html as htmllib
import json
import os
import re
import urllib.error
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime

from . import core

ARCHIVE = "https://www.npr.org/series/tiny-desk-concerts/archive"
FEED = "https://feeds.npr.org/92071316/rss.xml"  # NPR series "Tiny Desk"
SHARED = "https://raw.githubusercontent.com/Sternpaul/npr-tdc-downloader/main/assets/catalogue-seed.json"
FIRST_YEAR = 2008
CACHE = "catalogue.json"
SEED = "catalogue-seed.json"
MAX_PAGES_PER_YEAR = 80

_ARTICLE = re.compile(r'<article class="item[^"]*">(.*?)</article>', re.S)
_TITLE = re.compile(r'<h2 class="title">\s*<a href="([^"]+)"[^>]*>(.*?)</a>', re.S)
_DATE = re.compile(r'<time datetime="(\d{4}-\d{2}-\d{2})')
_TEASER = re.compile(r'<p class="teaser">(.*?)</p>', re.S)
_TAG = re.compile(r"<[^>]+>")


def _text(s):
    return re.sub(r"\s+", " ", htmllib.unescape(_TAG.sub("", s))).strip()


def parse_archive(html):
    """Return [{url, artist, date, teaser}] for every concert on an archive page."""
    items = []
    for art in _ARTICLE.findall(html):
        t, d = _TITLE.search(art), _DATE.search(art)
        if not t or not d:
            continue
        teaser = ""
        m = _TEASER.search(art)
        if m:
            teaser = _text(re.sub(r"<time.*?</time>", "", m.group(1), flags=re.S))
        items.append({"url": t.group(1).strip(), "artist": _text(t.group(2)),
                      "date": d.group(1), "teaser": teaser})
    return items


def parse_feed(xml):
    """Return the same items as parse_archive for the series' RSS feed."""
    items = []
    for node in ET.fromstring(xml).iter("item"):
        url, title, pub = (node.findtext(k, "").strip() for k in ("link", "title", "pubDate"))
        if not url or not title or not pub:
            continue
        artist, rest = core.split_artist(title)
        items.append({"url": url, "artist": artist or rest,
                      "date": parsedate_to_datetime(pub).date().isoformat(),
                      "teaser": _text(node.findtext("description", ""))})
    return items


def fetch_feed():
    return parse_feed(core.fetch(FEED, binary=True, timeout=30))


def fetch_shared():
    """The list kept up to date on GitHub: ({url: item}, complete)."""
    data = json.loads(core.fetch(SHARED, timeout=20, tries=2))
    items = {}
    for i in data["items"]:
        item = {k: i[k] for k in ("url", "artist", "date", "teaser")}
        if all(isinstance(v, str) for v in item.values()) and item["url"].startswith("https://www.npr.org/"):
            date.fromisoformat(item["date"])
            items[item["url"]] = item
    return items, bool(items) and data.get("complete") is True


def fetch_page(cursor: date):
    return parse_archive(core.fetch(f"{ARCHIVE}?date={cursor:%m-%d-%Y}", timeout=30))


def crawl_year(year, today, get=fetch_page):
    """All concerts published in `year`, walking backwards from Dec 31 (or today)."""
    cursor = min(date(year, 12, 31), today)
    found = {}
    for _ in range(MAX_PAGES_PER_YEAR):
        items = get(cursor)
        if not items:
            break
        new = 0
        for it in items:
            if it["date"].startswith(str(year)) and it["url"] not in found:
                found[it["url"]] = it
                new += 1
        oldest = min(date.fromisoformat(i["date"]) for i in items)
        if oldest.year < year:
            break
        # same day again if it brought something new (a day may span pages), else step back
        cursor = oldest if new else oldest - timedelta(days=1)
    return found


def full_scan(progress=lambda msg: None, today=None, get=fetch_page, workers=6):
    today = today or date.today()
    years = list(range(today.year, FIRST_YEAR - 1, -1))
    found, done = {}, 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(crawl_year, y, today, get): y for y in years}
        for fut in as_completed(futures):
            found.update(fut.result())
            done += 1
            progress(f"Reading NPR's archive … {done} of {len(years)} years, {len(found)} concerts")
    return found


def update_scan(known, today=None, get=fetch_page, max_pages=30):
    """New concerts since the last scan (stops at the first page with nothing new)."""
    cursor = today or date.today()
    new = {}
    for _ in range(max_pages):
        items = get(cursor)
        fresh = [i for i in items if i["url"] not in known and i["url"] not in new]
        for it in fresh:
            new[it["url"]] = it
        if not fresh:
            break
        cursor = min(date.fromisoformat(i["date"]) for i in items)
    return new


def sort_items(items):
    return sorted(items, key=lambda i: (i["date"], i["artist"].lower()), reverse=True)


def seed_path():
    if core.FROZEN:
        return os.path.join(core.BUNDLE_DIR, SEED)
    return os.path.join(os.path.dirname(__file__), "..", "..", "assets", SEED)


def read_seed(path=None):
    try:
        with open(path or seed_path(), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


class Catalogue:
    def __init__(self, data=None):
        if data is None:
            data = core.load_json(CACHE, {})
            if not data.get("items"):  # first start: use the list bundled with the app
                data = read_seed()     # (a list the user already has is never replaced)
        self.items = data.get("items", [])
        self.updated = data.get("updated")
        self.complete = data.get("complete", False)
        self.note = None  # what the last refresh could not cover

    def age_hours(self):
        try:
            return (datetime.now() - datetime.fromisoformat(self.updated)).total_seconds() / 3600
        except (TypeError, ValueError):
            return None

    def refresh(self, progress=lambda msg: None, save=True, shared=True):
        """Add concerts that are not listed yet; existing entries are never changed. Returns the new items.

        Reads the shared list on GitHub, then NPR's feed for anything newer. Either may
        fail. Sets `note` if concerts may be missing.
        """
        self.note = None
        old = {i["url"]: i for i in self.items}
        known, complete, got_shared = dict(old), self.complete, False
        progress("Checking for new concerts …")
        if shared:
            try:
                items, all_there = fetch_shared()
                known = {**items, **known}
                complete = complete or all_there
                got_shared = bool(items)
            except Exception:
                pass  # offline or GitHub unavailable: NPR's feed is enough most of the time
        if complete and known:
            try:
                feed = fetch_feed()
            except Exception as e:
                if not got_shared:
                    raise
                feed = []
                self.note = f"the very newest concerts may be missing, because NPR's feed could not be read ({e})"
            fresh = {i["url"]: i for i in feed if i["url"] not in known}
            if feed and len(fresh) == len(feed):  # no overlap: the feed may not reach back far enough
                try:
                    fresh.update(update_scan(known))
                except urllib.error.HTTPError as e:
                    self.note = (f"concerts published between {max(i['date'] for i in known.values())} and "
                                 f"{min(i['date'] for i in feed)} may be missing, because NPR's feed only lists "
                                 f"the newest {len(feed)} and its archive refused access (HTTP {e.code})")
        else:
            try:
                fresh = full_scan(progress)
                complete = True
            except urllib.error.HTTPError as e:
                fresh = {i["url"]: i for i in fetch_feed()}
                self.note = f"only the newest concerts are listed, because NPR's archive refused access (HTTP {e.code})"
        self.complete = complete
        known = {**fresh, **known}
        new = {u: i for u, i in known.items() if u not in old}
        self.items = sort_items(known.values())
        self.updated = datetime.now().isoformat(timespec="seconds")
        if save:
            core.save_json(CACHE, self.as_dict())
        return sort_items(new.values())

    def as_dict(self):
        return {"updated": self.updated, "complete": self.complete, "items": self.items}


def update_seed(path=None, progress=print):
    """Add new concerts to the bundled list (weekly GitHub action, build.py --catalogue).

    Leaves the file alone if there are none. Returns (new items, total, note).
    """
    path = path or seed_path()
    cat = Catalogue(read_seed(path))
    new = cat.refresh(progress, save=False, shared=False)
    if new:
        write_seed(path, cat.as_dict())
    return new, len(cat.items), cat.note


def write_seed(path, data):
    """One concert per line, so that updates give readable diffs."""
    rows = ",\n".join(json.dumps(i, ensure_ascii=False) for i in data["items"])
    head = json.dumps({k: v for k, v in data.items() if k != "items"})[:-1]
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(f'{head}, "items": [\n{rows}\n]}}\n')
