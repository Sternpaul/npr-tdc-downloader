import os
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from tdc import asio, core, direct, player  # noqa: E402

HEAD = "  Duration: 00:15:17.65, start: 0.000000, bitrate: 900 kb/s\n  Stream #0:0: Video: h264, yuv420p, 720x406, 25 fps\n"


class DetailsTest(unittest.TestCase):
    def details(self, audio):
        return core.sound_details(HEAD + "  Stream #0:1[0x2](eng): Audio: " + audio)

    def test_rate_and_depth(self):
        for audio, rate, bits in (("aac (LC) (mp4a / 0x6134706D), 44100 Hz, stereo, fltp, 317 kb/s", 44100, 24),
                                  ("pcm_s16le (sowt / 0x74776F73), 48000 Hz, stereo, s16, 1536 kb/s", 48000, 16),
                                  ("pcm_s24le (in24 / 0x34326E69), 48000 Hz, 2 channels, s32 (24 bit), 2304 kb/s", 48000, 24)):
            self.assertEqual(self.details(audio), {"rate": rate, "bits": bits, "duration": 917.65})

    def test_unreadable_file(self):
        self.assertEqual(core.sound_details(""), {})


class DirectTest(unittest.TestCase):
    def test_16_bit_sound_stays_16_bit_if_possible(self):
        self.assertEqual(direct.formats(16)[0], (16, 16))
        self.assertGreaterEqual(direct.formats(24)[0][1], 24)

    def test_spare_bits_are_empty(self):
        self.assertEqual(direct.pad(bytes([1, 2, 3, 4, 5, 6])), bytes([0, 1, 2, 3, 0, 4, 5, 6]))

    def test_asio_gets_each_channel_separately(self):
        self.assertEqual(asio.split(bytes([1, 2, 3, 4, 5, 6, 7, 8]), 2, 0), [bytes([1, 2, 5, 6]), bytes([3, 4, 7, 8])])
        self.assertEqual(asio.split(bytes([1, 2, 3, 4, 5, 6]), 3, 1), [bytes([0, 1, 2, 3]), bytes([0, 4, 5, 6])])

    def test_asio_buffer_is_large_enough_if_the_driver_allows_it(self):
        self.assertEqual(asio.buffer_size(64, 4096, 512, -1), 1024)
        self.assertEqual(asio.buffer_size(512, 512, 512, 0), 512)
        self.assertEqual(asio.buffer_size(48, 1000, 480, 48), 960)

    @unittest.skipUnless(player.AVAILABLE, "Windows only")
    def test_falls_back_to_windows_sound_and_says_why(self):
        refuse = mock.Mock(side_effect=direct.DirectError(0x8889000A - (1 << 32)))
        with mock.patch.object(player, "DirectSpeaker", refuse), \
                mock.patch.object(player, "_Speaker", side_effect=RuntimeError("no sound output found")) as normal:
            p = player.Player()
            run = p._run = {"stop": threading.Event(), "paused": False, "proc": None}
            p._work(run, {"file": "x", "rate": 48000, "bits": 16, "output": "direct"}, 0)
        normal.assert_called_once()
        self.assertEqual(p.output, "")
        self.assertEqual(p.state, "error")


if __name__ == "__main__":
    unittest.main()
