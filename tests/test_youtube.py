"""Offline tests: finding the right concert on YouTube, set list and musicians."""
import io
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from tdc import core, details, youtube as y  # noqa: E402


def entry(vid, title, channel=y.CHANNEL):
    return {"id": vid, "title": title, "channel_id": channel}


class Matching(unittest.TestCase):
    def test_names(self):
        for artist, title in [("Tom Misch", "Tom Misch: NPR Music Tiny Desk Concert"),
                              ("Chris Thile And Michael Daves", "Chris Thile & Michael Daves: Tiny Desk Concert"),
                              ("Carin León (Home) Concert", "Carin Leon: Tiny Desk (Home) Concert"),
                              ("Tiny Desk Concert: 311", "311: Tiny Desk Concert"),
                              ("Sunny Jain's Wild Wild East", "Sunny Jain’s Wild Wild East: Tiny Desk Concert")]:
            self.assertEqual(y.rank(artist, [entry("a", title)]), [("a", True)], artist)

    def test_rejects_other_channels_artists_and_shows(self):
        self.assertEqual(y.rank("Dr. Dog", [
            entry("a", "Dr. Dog: NPR Music Tiny Desk Concert", "someone else"),
            entry("b", "Dr. Dog, \"Critical Equation\" Night Owl | NPR Music"),
            entry("c", "Snoop Dogg: Tiny Desk Concert")]), [])

    def test_exact_name_first(self):
        got = y.rank("Cristina Pato", [entry("a", "Cristina Pato Trio: Tiny Desk Concert"),
                                       entry("b", "Cristina Pato: Tiny Desk Concert")])
        self.assertEqual(got, [("b", True), ("a", False)])

    def test_dates(self):
        self.assertTrue(y.date_fits("20180608", "2018-06-01", True))
        self.assertTrue(y.date_fits("20090407", "2008-06-25", True))    # early ones came later
        self.assertFalse(y.date_fits("20240521", "2010-08-30", True))   # same artist, other concert
        self.assertFalse(y.date_fits("20180708", "2018-06-01", False))  # similar name: stricter
        self.assertFalse(y.date_fits(None, "2018-06-01", True))

    def test_link(self):
        c = y.concert_from_url("https://www.npr.org/2018/06/01/615754426/tom-misch-tiny-desk-concert")
        self.assertEqual((c["artist"], c["date"]), ("Tom Misch", "2018-06-01"))
        self.assertIsNone(y.concert_from_url("https://example.com/"))

    def test_blocked_is_recognised(self):
        self.assertIsInstance(y.explain("ERROR: Sign in to confirm you’re not a bot."), y.Blocked)
        self.assertNotIsInstance(y.explain("ERROR: Video unavailable"), y.Blocked)


class RefusedPage(unittest.TestCase):
    def run_job(self, code, results):
        """results: what run_ytdlp returns for each candidate."""
        err = urllib.error.HTTPError("u", code, "x", {}, io.BytesIO())
        core._youtube_ids.clear()
        with tempfile.TemporaryDirectory() as d, mock.patch.object(core, "fetch", side_effect=err), \
                mock.patch.object(y, "search", return_value=[("v1", True), ("v2", True)]), \
                mock.patch.object(core.Job, "run_ytdlp", side_effect=results) as run:
            job = core.Job("https://www.npr.org/2010/08/30/1/ana-tijoux-tiny-desk-concert",
                           core.FORMAT_BY_KEY["audio"], d, lambda m: None, lambda *a: None)
            try:
                return job.run(), run.call_count
            except Exception as e:
                return e, run.call_count

    def test_tries_the_next_video_if_the_date_is_wrong(self):
        self.assertEqual(self.run_job(403, [None, "file"]), ("file", 2))

    def test_never_saves_another_concert(self):
        err, n = self.run_job(403, [None, None])
        self.assertIsInstance(err, RuntimeError)
        self.assertEqual(n, 2)

    def test_other_errors_do_not_use_youtube(self):
        err, n = self.run_job(500, [])
        self.assertIsInstance(err, urllib.error.HTTPError)
        self.assertEqual(n, 0)


class Details(unittest.TestCase):
    def test_npr_page(self):
        html = ('<p>Intro.</p><p><strong>SET LIST</strong><br></p>  <ul class="x"><li>"Try Peace…"</li>'
                '<li>Handel: “Ombra mai fù” (from <em>Xerxes</em>)\xa0</li></ul> <p><strong>MUSICIANS</strong></p>'
                '<ul><li>Ari O&#39;Neal:\xa0guitar</li></ul><p><strong>TINY DESK TEAM</strong></p><ul><li>Producer: X</li></ul>')
        self.assertEqual(details.parse_details(details.html_to_text(html)),
                         {"setlist": ["Try Peace…", "Handel: “Ombra mai fù” (from Xerxes)"],
                          "musicians": ["Ari O'Neal: guitar"]})

    def test_youtube_description(self):
        text = 'Text\n\nSet List\n"Ballad of a Hero" 00:00\n"The Truth (Remix)" 08:45\n\nMore: text\n\nCREDITS\nProducer: Y'
        self.assertEqual(details.parse_details(text),
                         {"setlist": ["Ballad of a Hero", "The Truth (Remix)"], "musicians": []})

    def test_performers(self):
        self.assertEqual(details.performers({"musicians": ["Tom: vocals, guitar"]}), ["Tom (vocals, guitar)"])


if __name__ == "__main__":
    unittest.main()
