"""Offline tests for the download loop (network and ffmpeg are faked)."""
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from tdc import core as m  # noqa: E402

HTML = ('<meta property="og:title" content="Jungle: Tiny Desk Concert">'
        '"embedUrl":"https:\\/\\/cdn.jwplayer.com\\/manifests\\/PlKLO4B7.m3u8"')
ITEM = {"title": "Jungle TDC", "duration": 1092.5, "images": [],
        "sources": [{"label": "Passthrough", "filesize": 1000, "file": "orig"}]}


class FakeFfmpeg:
    """Each call 'writes' the temp file and returns the next (rc, seconds) result."""

    def __init__(self, results):
        self.results = list(results)
        self.calls = 0

    def __call__(self, url, tmp, duration):
        self.calls += 1
        Path(tmp).write_bytes(b"x")
        rc, got = self.results.pop(0)
        return rc, got, ""


class DownloadLoop(unittest.TestCase):
    def run_job(self, results, tag=None):
        fake = FakeFfmpeg(results)
        logs = []
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(m, "fetch", return_value=HTML), \
                mock.patch.object(m, "jw_item", return_value=ITEM), \
                mock.patch.object(m, "write_tags", side_effect=tag), \
                mock.patch.object(m, "stream_codecs", return_value=("h264", "aac")), \
                mock.patch.object(m.Job, "_ffmpeg", fake):
            job = m.Job("https://www.npr.org/x", m.FORMAT_BY_KEY["audio"], d, logs.append,
                        lambda *a: None)
            try:
                out = job.run()
                files = sorted(p.name for p in Path(d).iterdir())
                return out, files, fake.calls, logs
            except RuntimeError as e:
                files = sorted(p.name for p in Path(d).iterdir())
                return e, files, fake.calls, logs

    def test_complete_first_try(self):
        out, files, calls, _ = self.run_job([(0, 1092.5)])
        self.assertEqual(calls, 1)
        self.assertEqual(files, ["Jungle - Tiny Desk Concert.m4a"])

    def test_file_gets_its_name_only_when_the_tags_are_written(self):
        seen = []

        def tag(path, *_a, **_k):
            seen.append((Path(path).name, [p.name for p in Path(path).parent.iterdir()]))
        with mock.patch.object(m, "genres", return_value={}):
            _, files, _, _ = self.run_job([(0, 1092.5)], tag)
        part = "Jungle - Tiny Desk Concert.m4a.part.m4a"
        self.assertEqual(seen, [(part, [part])])
        self.assertEqual(files, ["Jungle - Tiny Desk Concert.m4a"])

    def test_truncated_then_retry_succeeds(self):
        out, files, calls, logs = self.run_job([(0, 33.8), (0, 1092.4)])
        self.assertEqual(calls, 2)
        self.assertEqual(files, ["Jungle - Tiny Desk Concert.m4a"])
        self.assertTrue(any("connection dropped" in l for l in logs))

    def test_always_truncated_fails_and_leaves_nothing(self):
        err, files, calls, _ = self.run_job([(0, 33.8)] * 3)
        self.assertIsInstance(err, RuntimeError)
        self.assertEqual(calls, 3)
        self.assertEqual(files, [])

    def test_ffmpeg_error_retries(self):
        out, files, calls, _ = self.run_job([(1, 0), (0, 1092.5)])
        self.assertEqual(calls, 2)
        self.assertEqual(files, ["Jungle - Tiny Desk Concert.m4a"])


class Fetch(unittest.TestCase):
    def test_links_with_other_letters(self):
        with mock.patch.object(m.urllib.request, "urlopen") as net:
            net.return_value.__enter__.return_value.read.return_value = b"ok"
            for link, sent in (("https://x.org/ye\u0438dry?a=1&b=2", "https://x.org/ye%D0%B8dry?a=1&b=2"),
                               ("https://x.org/a%20b/(c)~d", None)):
                m.fetch(link)
                self.assertEqual(urllib.parse.unquote(net.call_args[0][0].full_url), urllib.parse.unquote(link))
                if sent:
                    self.assertEqual(net.call_args[0][0].full_url, sent)


class RawOriginals(unittest.TestCase):
    """A few original uploads are raw studio files with uncompressed sound."""
    ITEM = {"duration": 10, "sources": [
        {"label": "720p", "type": "video/mp4", "filesize": 5, "file": "720"},
        {"label": "1080p", "type": "video/mp4", "filesize": 9, "file": "1080"},
        {"label": "Passthrough", "filesize": 1000, "file": "orig"}]}

    def use(self, fmt, codecs, kbps=None):
        fmt = m.FORMAT_BY_KEY[fmt]
        with mock.patch.object(m, "jw_item", return_value=self.ITEM), \
                mock.patch.object(m, "stream_codecs", return_value=codecs) as probe:
            src, item = m.resolve(HTML, fmt)
            src, ext = m.usable_source(src, item, fmt, kbps=kbps)
        self.sound = src.get("sound", "copy")
        return src["file"], src["suffix"] + ext, probe.called

    def test_sound_is_kept_lossless(self):
        self.assertEqual(self.use("audio", ("prores", "pcm_s24le")), ("orig", ".flac", True))

    def test_video_uses_the_best_normal_version(self):
        same_name = self.use("video1080", ("", ""))[1]
        for codecs in (("dvvideo", "pcm_s16le"), ("mpeg2video", "pcm_s16le")):
            self.assertEqual(self.use("video", codecs), ("1080", same_name, True))

    def test_normal_picture_is_kept_with_lossless_sound(self):
        self.assertEqual(self.use("video", ("h264", "pcm_s16le")), ("orig", ".mp4", True))
        self.assertEqual(self.sound, "flac")

    def test_measured_quality_helps_if_the_file_cannot_be_read(self):
        self.assertEqual(self.use("audio", ("", ""), 1536), ("orig", ".flac", True))
        self.assertEqual(self.sound, "flac")
        self.assertEqual(self.use("video", ("", ""), 1536)[0], "1080")
        self.assertEqual(self.use("audio", ("", ""), 317), ("orig", ".m4a", True))
        self.assertEqual(self.sound, "copy")

    def test_normal_or_unknown_files_are_left_alone(self):
        for codecs in (("h264", "aac"), ("", "")):
            self.assertEqual(self.use("audio", codecs), ("orig", ".m4a", True))
            self.assertEqual(self.use("video", codecs), ("orig", ".mp4", True))
        self.assertEqual(self.use("video720", ("", "")), ("720", self.use("video720", ("", ""))[1], False))


if __name__ == "__main__":
    unittest.main()
