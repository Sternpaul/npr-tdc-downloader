"""Offline tests for the release description."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import release_notes as r  # noqa: E402

TEXT = "# Changelog\n\nIntro\n\n## [1.10.0] - 2026-01-31\n\n- Ten\n\n## 1.1.0\n\n- One\n- Two\n\n## 1.0.0\n"


class ReleaseNotes(unittest.TestCase):
    def test_section(self):
        self.assertEqual(r.changelog_section(TEXT, "1.1.0"), "- One\n- Two")
        self.assertEqual(r.changelog_section(TEXT, "1.10.0"), "- Ten")

    def test_missing_empty_or_similar_version(self):
        for v in ("1.0.0", "1.1", "1.1.0-beta.1", "2.0.0"):
            self.assertIsNone(r.changelog_section(TEXT, v), v)

    def test_unwrap_keeps_bullets_and_paragraphs(self):
        self.assertEqual(r.unwrap("- One\n  more\n  - Sub\n- Two\n\nText"), "- One more\n  - Sub\n- Two\n\nText")

    def test_commit_list_skips_automatic_commits(self):
        self.assertEqual(r.commit_list(["Add player", "Update catalogue", "Fix icon"]), "- Add player\n- Fix icon")


if __name__ == "__main__":
    unittest.main()
