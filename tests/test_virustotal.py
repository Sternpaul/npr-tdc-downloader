"""Offline tests for the virus scan line in release descriptions."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import virustotal as v  # noqa: E402


class Scan(unittest.TestCase):
    def test_line(self):
        self.assertIn("0 of 70 scanners", v.line("ab", {"undetected": 70, "malicious": 0, "type-unsupported": 5}))
        self.assertIn("3 of 73 scanners", v.line("ab", {"undetected": 70, "malicious": 2, "suspicious": 1}))
        self.assertIn("still running", v.line("ab", None))

    def test_waits_through_errors_and_gives_up(self):
        answers = [{"attributes": {"status": "queued"}}, ConnectionResetError(),
                   {"attributes": {"status": "completed", "stats": {"undetected": 1}}}]

        def call(*_a):
            x = answers.pop(0)
            if isinstance(x, Exception):
                raise x
            return x
        self.assertEqual(v.wait_for("id", "key", lambda s: None, call), {"undetected": 1})
        self.assertIsNone(v.wait_for("id", "key", lambda s: None, lambda *a: {"attributes": {"status": "queued"}}))


if __name__ == "__main__":
    unittest.main()
