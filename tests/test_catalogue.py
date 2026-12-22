"""Offline tests for the archive scan and the older-page source detection."""
import sys
import tempfile
import unittest
import urllib.error
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from tdc import catalogue as c  # noqa: E402
from tdc import core  # noqa: E402

ARCHIVE_HTML = """
<article class="item event-more-article article-type-video">
  <div class="image"><a href="https://www.npr.org/2025/12/19/g-s1-97419/giveon-tiny-desk-concert"></a></div>
  <div class="info">
    <h2 class="title"><a href="https://www.npr.org/2025/12/19/g-s1-97419/giveon-tiny-desk-concert">GIV&#274;ON</a></h2>
    <p class="teaser"> <time datetime="2025-12-19"><span class="date">December 19, 2025 &#149; </span></time>
      The R&amp;B singer treats us to <em>ballads</em>.</p>
  </div>
</article>
<article class="item"><div class="info"><h2 class="title"><a href="https://x/no-date">No date</a></h2></div></article>
"""


def fake_archive(items):
    """Fake NPR archive: 15 newest items on or before the cursor date."""
    ordered = sorted(items, key=lambda i: i["date"], reverse=True)

    def get(cursor):
        return [i for i in ordered if i["date"] <= cursor.isoformat()][:15]
    return get


def make_items(start, end, per_day=1):
    out, d = [], start
    while d <= end:
        for k in range(per_day):
            out.append({"url": f"u/{d}/{k}", "artist": f"A{d}{k}", "date": d.isoformat(), "teaser": ""})
        d += timedelta(days=3)
    return out


class Archive(unittest.TestCase):
    def test_parse_archive(self):
        items = c.parse_archive(ARCHIVE_HTML)
        self.assertEqual(len(items), 1)
        it = items[0]
        self.assertEqual(it["artist"], "GIVĒON")
        self.assertEqual(it["date"], "2025-12-19")
        self.assertEqual(it["teaser"], "The R&B singer treats us to ballads.")

    def test_crawl_year_gets_everything_once(self):
        items = make_items(date(2019, 6, 1), date(2021, 6, 1))
        get = fake_archive(items)
        got = c.crawl_year(2020, date(2026, 1, 1), get)
        expected = {i["url"] for i in items if i["date"].startswith("2020")}
        self.assertEqual(set(got), expected)

    def test_crawl_year_busy_days_span_pages(self):
        # 20 concerts on one day: more than one page per cursor date
        items = make_items(date(2020, 3, 1), date(2020, 3, 1), per_day=20) + make_items(date(2020, 1, 1), date(2020, 2, 20))
        got = c.crawl_year(2020, date(2026, 1, 1), fake_archive(items))
        # pages can only return 15 for the same day; everything else must still be found
        self.assertGreaterEqual(len(got), len(items) - 5)
        self.assertTrue(all(i["url"] in got for i in items if i["date"] != "2020-03-01"))

    def test_full_scan(self):
        items = make_items(date(2008, 1, 1), date(2010, 12, 31))
        got = c.full_scan(today=date(2010, 12, 31), get=fake_archive(items), workers=2)
        self.assertEqual(set(got), {i["url"] for i in items})

    def test_update_scan_stops_at_known(self):
        items = make_items(date(2024, 1, 1), date(2024, 12, 31))
        known = {i["url"]: i for i in items if i["date"] < "2024-10-01"}
        new = c.update_scan(known, today=date(2024, 12, 31), get=fake_archive(items))
        self.assertEqual(set(new), {i["url"] for i in items if i["date"] >= "2024-10-01"})


FEED_XML = """<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>NPR Series: Tiny Desk</title>
<item><title>Gracie&apos;s Corner: Tiny Desk Concert</title><description>Fun &amp;amp; games.</description>
<pubDate>Mon, 16 Nov 2026 23:30:00 -0500</pubDate><link>https://x/gracie</link></item>
<item><title>No link</title><pubDate>Mon, 16 Nov 2026 05:00:00 -0500</pubDate></item>
</channel></rss>""".encode()


class Refresh(unittest.TestCase):
    def refresh(self, known, feed, archive, complete=True, shared=None):
        def blocked(*a, **k):
            raise urllib.error.HTTPError("u", 403, "Forbidden", {}, None)
        cat = c.Catalogue.__new__(c.Catalogue)
        cat.items, cat.complete, cat.updated, cat.note = known, complete, None, None
        scan = blocked if archive is None else lambda *a, **k: {i["url"]: i for i in archive}
        def fetch_shared():
            if shared is None:
                raise OSError("offline")
            return {i["url"]: i for i in shared}, True

        def fetch_feed():
            if feed is None:
                raise OSError("feed down")
            return feed
        with mock.patch.object(c, "fetch_feed", fetch_feed), mock.patch.object(c, "fetch_shared", fetch_shared), mock.patch.object(c, "update_scan", scan), \
                mock.patch.object(c, "full_scan", scan), mock.patch.object(c.core, "save_json"):
            return cat, cat.refresh()

    def test_parse_feed(self):
        self.assertEqual(c.parse_feed(FEED_XML), [
            {"url": "https://x/gracie", "artist": "Gracie's Corner", "date": "2026-11-16", "teaser": "Fun & games."}])

    def test_feed_overlap_needs_no_archive(self):
        items = make_items(date(2026, 1, 1), date(2026, 1, 10))
        cat, new = self.refresh(items[:2], items[1:], None)
        self.assertEqual(len(new), 2)
        self.assertIsNone(cat.note)

    def test_gap_with_blocked_archive_is_reported(self):
        items = make_items(date(2026, 1, 1), date(2026, 1, 10))
        cat, new = self.refresh(items[:1], items[2:], None)
        self.assertEqual(len(new), 2)
        self.assertIn("between 2026-01-01 and 2026-01-07", cat.note)

    def test_gap_filled_from_archive(self):
        items = make_items(date(2026, 1, 1), date(2026, 1, 10))
        cat, new = self.refresh(items[:1], items[2:], items[1:])
        self.assertEqual(len(new), 3)
        self.assertIsNone(cat.note)

    def test_shared_list_fills_gap_and_keeps_own_entries(self):
        items = make_items(date(2026, 1, 1), date(2026, 1, 20))
        mine = [{**items[0], "artist": "Mine"}, {**items[0], "url": "only-mine"}]
        cat, new = self.refresh(mine, items[4:], None, shared=items[:5])
        self.assertEqual({i["url"] for i in new}, {i["url"] for i in items[1:]})
        self.assertEqual({i["url"] for i in cat.items}, {i["url"] for i in items} | {"only-mine"})
        self.assertIn("Mine", [i["artist"] for i in cat.items])
        self.assertIsNone(cat.note)

    def test_feed_down_but_shared_list_there(self):
        items = make_items(date(2026, 1, 1), date(2026, 1, 10))
        cat, new = self.refresh(items[:1], None, None, shared=items)
        self.assertEqual(len(new), 3)
        self.assertIn("feed down", cat.note)

    def test_everything_down_is_an_error(self):
        with self.assertRaises(OSError):
            self.refresh(make_items(date(2026, 1, 1), date(2026, 1, 10)), None, None)

    def test_shared_list_completes_an_incomplete_one(self):
        items = make_items(date(2026, 1, 1), date(2026, 1, 10))
        cat, new = self.refresh([], items[2:], None, complete=False, shared=items)
        self.assertTrue(cat.complete)
        self.assertEqual(len(new), 4)

    def test_shared_list_only_accepts_npr_links(self):
        good = {"url": "https://www.npr.org/a", "artist": "A", "date": "2026-01-01", "teaser": ""}
        text = c.json.dumps({"complete": True, "items": [good, {**good, "url": "https://evil.example/a"}]})
        with mock.patch.object(c.core, "fetch", lambda *a, **k: text):
            self.assertEqual(c.fetch_shared(), ({good["url"]: good}, True))

    def test_first_scan_blocked_falls_back_to_feed(self):
        items = make_items(date(2026, 1, 1), date(2026, 1, 10))
        cat, new = self.refresh([], items, None, complete=False)
        self.assertEqual(len(new), 4)
        self.assertFalse(cat.complete)
        self.assertIn("403", cat.note)


class Seed(unittest.TestCase):
    def load(self, saved):
        with mock.patch.object(c.core, "load_json", lambda name, default: saved):
            return c.Catalogue()

    def test_new_user_gets_bundled_list(self):
        cat = self.load({})
        self.assertTrue(cat.complete)
        self.assertGreater(len(cat.items), 1800)
        self.assertEqual(len({i["url"] for i in cat.items}), len(cat.items))
        self.assertEqual(cat.items, c.sort_items(cat.items))

    def test_existing_list_is_kept(self):
        mine = make_items(date(2026, 1, 1), date(2026, 1, 10))
        self.assertEqual(self.load({"items": mine, "complete": True}).items, mine)

    def test_update_seed(self):
        items = c.sort_items(make_items(date(2026, 1, 1), date(2026, 1, 10)))
        with tempfile.TemporaryDirectory() as d, mock.patch.object(c, "fetch_feed", lambda: items), \
                mock.patch.object(c.core, "save_json") as save:
            path = Path(d) / "seed.json"
            c.write_seed(path, {"updated": None, "complete": True, "items": items[2:]})
            new, total, note = c.update_seed(path, progress=lambda m: None)
            self.assertEqual((new, total, note), (items[:2], 4, None))
            self.assertEqual(c.read_seed(path)["items"], items)
            before = path.read_bytes()
            self.assertEqual(c.update_seed(path, progress=lambda m: None)[0], [])
            self.assertEqual(path.read_bytes(), before)  # nothing new: no change to commit
            save.assert_not_called()  # building must not touch the developer's own list


class OlderPages(unittest.TestCase):
    def test_npr_mp4_best_bitrate(self):
        html = ('"sources":[{"file":"http:\\/\\/ivideo.akamaihd.net\\/x\\/master.m3u8"},'
                '{"file":"https:\\/\\/ondemand.npr.org\\/npr-mp4\\/a\\/sun ra-n-500000.mp4"},'
                '{"file":"https:\\/\\/ondemand.npr.org\\/npr-mp4\\/a\\/sun ra-n-1200000.mp4"}],"duration":"1077"')
        s = core.npr_direct_source(html)
        self.assertEqual(s["kind"], "mp4")
        self.assertEqual(s["file"], "https://ondemand.npr.org/npr-mp4/a/sun%20ra-n-1200000.mp4")
        self.assertEqual(s["duration"], 1077)

    def test_npr_mp3(self):
        html = ('<a href="https://ondemand.npr.org/anon.npr-mp3/npr/asc/2013/11/x.mp3?d=953&amp;e=1">')
        s = core.npr_direct_source(html)
        self.assertEqual(s["kind"], "mp3")
        self.assertEqual(s["file"], "https://ondemand.npr.org/anon.npr-mp3/npr/asc/2013/11/x.mp3")
        self.assertEqual(s["duration"], 953)

    def test_nothing(self):
        self.assertIsNone(core.npr_direct_source("<html></html>"))

    def test_youtube(self):
        self.assertEqual(core.youtube_url('<iframe src="https://www.youtube.com/embed/coMyNfnNBs4?rel=0">'),
                         "https://www.youtube.com/watch?v=coMyNfnNBs4")
        self.assertEqual(core.youtube_url('"embedUrl":"https:\\/\\/www.youtube.com\\/watch?v=coMyNfnNBs4"'),
                         "https://www.youtube.com/watch?v=coMyNfnNBs4")
        self.assertIsNone(core.youtube_url('<symbol id="icon-youtube">'))


if __name__ == "__main__":
    unittest.main()
