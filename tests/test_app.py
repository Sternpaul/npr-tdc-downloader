"""Offline tests: download queue, updater and unpacking FFmpeg."""
import hashlib
import io
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from tdc import core, ffmpeg, jobqueue as q, updater as u  # noqa: E402


class Queue(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = mock.patch.object(core, "data_path", lambda n: str(Path(d.name, n)))
        p.start()
        self.addCleanup(p.stop)

    def test_order_duplicates_and_retry(self):
        j = q.JobQueue()
        a, b = j.add("a", "audio", "A"), j.add("b", "audio", "B")
        self.assertIsNone(j.add("a", "audio", "A"))
        self.assertIsNotNone(j.add("a", "video", "A"))
        j.to_front({b["id"]})
        self.assertIs(j.next(), b)
        j.finish(b, q.FAILED, "why")
        self.assertEqual(j.retry(), 1)
        self.assertEqual(b["status"], q.WAITING)
        j.remove({a["id"]})
        self.assertNotIn(a, j.items)

    def test_running_download_cannot_be_dropped(self):
        j = q.JobQueue()
        a = j.add("a", "audio", "A")
        j.next()
        j.remove({a["id"]})
        j.clear_finished()
        self.assertEqual(j.items, [a])

    def test_restart_keeps_unfinished(self):
        j = q.JobQueue()
        for n in "abc":
            j.add(n, "audio", n)
        j.finish(j.next(), q.SAVED)
        j.next()  # running when the app closes
        self.assertEqual([(i["url"], i["status"]) for i in q.JobQueue().items],
                         [("b", q.WAITING), ("c", q.WAITING)])

    def test_damaged_file(self):
        core.save_json(q.FILE, [{"url": "a"}, 3, {"url": "b", "fmt": "gone", "name": "", "status": "waiting"}])
        self.assertEqual(q.JobQueue().items, [])


def answer(tag="v2.1.0", **asset):
    return {"tag_name": tag, "assets": [{
        "name": u.ASSET, "size": 3, "digest": "sha256:" + hashlib.sha256(b"new").hexdigest(),
        "browser_download_url": f"https://github.com/{u.REPO}/releases/download/{tag}/{u.ASSET}", **asset}]}


class Updater(unittest.TestCase):
    def test_versions(self):
        self.assertTrue(u.newer_release(answer(), "2.0.0"))
        self.assertTrue(u.newer_release(answer("v2.0.0"), "2.0.0-beta.1"))
        self.assertTrue(u.newer_release(answer("v2.10.0"), "2.9.0"))
        for current in ("2.1.0", "3.0.0", "dev"):
            self.assertIsNone(u.newer_release(answer(), current), current)

    def test_needs_checksum_and_own_address(self):
        self.assertIsNone(u.newer_release(answer(digest=None), "2.0.0"))
        self.assertIsNone(u.newer_release(answer(browser_download_url="https://example.com/x.exe"), "2.0.0"))

    def test_download_and_swap(self):
        rel = u.newer_release(answer(), "2.0.0")
        with tempfile.TemporaryDirectory() as d:
            exe, new = Path(d, "app.exe"), Path(d, "app.exe.new")
            exe.write_bytes(b"old")
            with mock.patch("urllib.request.urlopen", return_value=io.BytesIO(b"bad")):
                self.assertRaises(RuntimeError, u.download, rel, str(new))
            self.assertFalse(new.exists())
            with mock.patch("urllib.request.urlopen", return_value=io.BytesIO(b"new")):
                u.download(rel, str(new))
            u.swap(str(exe), str(new))
            self.assertEqual((exe.read_bytes(), Path(d, "app.exe.old").read_bytes()), (b"new", b"old"))

    def test_failed_swap_keeps_the_old_version(self):
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d, "app.exe")
            exe.write_bytes(b"old")
            self.assertRaises(OSError, u.swap, str(exe), str(Path(d, "missing")))
            self.assertEqual(exe.read_bytes(), b"old")


class BetterSound(unittest.TestCase):
    def test_only_clearly_better_and_still_there(self):
        with tempfile.TemporaryDirectory() as d:
            opus, m4a = Path(d, "a.opus"), Path(d, "b.m4a")
            opus.touch()
            m4a.touch()
            saved = {"good": {"audio": str(opus)}, "same": {"audio": str(opus)}, "unknown": {"audio": str(opus)},
                     "original": {"audio": str(m4a)}, "deleted": {"audio": str(Path(d, "gone.opus"))},
                     "video": {"video": str(opus)}}
            media = {k: {"kbps": 317} for k in saved} | {"same": {"kbps": 129}, "unknown": {"kbps": None}}
            self.assertEqual(core.better_audio(saved, media), {"good"})


class SoundColumn(unittest.TestCase):
    def test_label(self):
        for kbps, text in ((317, "317 kbps"), (1536, "Lossless"), (2304, "Lossless"), (None, ""), ("x", ""), (0, "")):
            self.assertEqual(core.sound_label({"kbps": kbps}), text)
        self.assertEqual(core.sound_label(None), "")


class NewConcerts(unittest.TestCase):
    """tools/backfill_media.py --new"""

    def test_adds_only_what_is_missing(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
        import backfill_media as b
        page = ('<meta property="og:title" content="A: Tiny Desk Concert">'
                '"embedUrl":"https:\\/\\/cdn.jwplayer.com\\/manifests\\/PlKLO4B7.m3u8"')
        new, known, old, gone = ("https://www.npr.org/2026/1/1/g-s1-1/a", "https://www.npr.org/2026/1/1/g-s1-2/b",
                                 "https://www.npr.org/2010/1/1/1/c", "https://www.npr.org/2026/1/1/g-s1-3/d")

        def fetch(url):
            if url == gone:
                raise OSError("offline")
            return page
        done = {known: {"jw": "x", "kbps": 317}}
        with mock.patch("builtins.print"):
            changed = b.newer([{"url": u} for u in (new, known, old, gone)], done, fetch, lambda e: 317)
        self.assertEqual(changed, [new])
        self.assertEqual((done[new]["jw"], done[new]["kbps"]), ("PlKLO4B7", 317))
        self.assertEqual(set(done), {new, known})


class UnpackFfmpeg(unittest.TestCase):
    def test_once_repair_and_clean_up(self):
        data = b"ffmpeg" * 100
        sha, read = hashlib.sha256(data).hexdigest(), mock.Mock(return_value=zlib.compress(data))
        with tempfile.TemporaryDirectory() as d:
            Path(d, "ffmpeg-older").mkdir()
            Path(d, "settings.json").write_text("{}")
            path = Path(ffmpeg.unpack(d, sha, read))
            ffmpeg.unpack(d, sha, read)
            self.assertEqual(read.call_count, 1)
            path.write_bytes(b"damaged")
            ffmpeg.unpack(d, sha, read)
            self.assertEqual(path.read_bytes(), data)
            self.assertEqual(sorted(p.name for p in Path(d).iterdir()), [f"ffmpeg-{sha[:12]}", "settings.json"])


if __name__ == "__main__":
    unittest.main()
