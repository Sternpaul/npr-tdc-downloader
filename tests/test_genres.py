"""Offline tests for the MusicBrainz backfill."""
import io
import sys
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import backfill_genres as b  # noqa: E402


class Genres(unittest.TestCase):
    def test_names(self):
        items = [{"artist": a} for a in ("FKJ (Home) Concert", "FKJ", "Tiny Desk Playlists", "Eve")]
        self.assertEqual(b.artist_names(items), ["Eve", "FKJ"])

    def test_only_a_unique_name_is_accepted(self):
        eve = [{"name": "Eve", "id": "1"}, {"name": "Eve", "id": "2"}, {"name": "Eve 6", "id": "3"}]
        self.assertEqual(b.choose("Eve", eve), (None, "ambiguous"))
        self.assertEqual(b.choose("Of Montreal", [{"name": "of Montreal", "id": "1"}])[1], "ok")
        self.assertEqual(b.choose("Wicked", [{"name": "Wicked Lester"}]), (None, "none"))

    def test_genres_by_votes(self):
        got = b.top_genres({"genres": [{"name": "pop", "count": 1}, {"name": "soul", "count": 4}, {"name": "x", "count": 0}]})
        self.assertEqual(got, ["soul", "pop"])

    def test_keeps_trying_while_busy(self):
        answers = [urllib.error.HTTPError("u", 503, "busy", {}, io.BytesIO()), ConnectionResetError(), io.BytesIO(b'{"a": 1}')]
        waits = []

        def opener(*_a, **_k):
            x = answers.pop(0)
            if isinstance(x, Exception):
                raise x
            return x
        self.assertEqual(b.ask("artist", {}, waits.append, opener), {"a": 1})
        self.assertEqual([w for w in waits if w != b.PAUSE], [5, 10])


if __name__ == "__main__":
    unittest.main()
