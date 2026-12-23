import array
import os
import sys
import tempfile
import tkinter as tk
import unittest
import wave
from tkinter import ttk

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from tdc import gui  # noqa: E402
from tdc.waveform import WaveBar, measure  # noqa: E402


class WindowTest(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as e:
            self.skipTest(f"no display: {e}")
        self.addCleanup(self.root.destroy)
        self.root.attributes("-alpha", 0)
        self.root.geometry("600x200-5000-5000")

    def test_click_on_the_waveform_skips_to_that_place(self):
        jumps = []
        bar = WaveBar(self.root, jumps.append, dark=True)
        bar.pack(fill="x")
        self.root.update()
        w = bar.winfo_width()
        bar.event_generate("<Button-1>", x=50, y=5)
        bar.event_generate("<ButtonRelease-1>", x=50, y=5)
        self.assertEqual(jumps, [])  # nothing is playing
        bar.enabled = True
        for part in (0.3, 0.8, 0.5):
            bar.event_generate("<Button-1>", x=int(w * part), y=5)
            bar.event_generate("<ButtonRelease-1>", x=int(w * part), y=5)
            self.assertAlmostEqual(jumps[-1], part, delta=0.01)
        bar.event_generate("<Button-1>", x=int(w * .2), y=5)
        bar.event_generate("<B1-Motion>", x=int(w * .7), y=5)
        bar.event_generate("<ButtonRelease-1>", x=int(w * .7), y=5)
        self.assertAlmostEqual(jumps[-1], 0.7, delta=0.01)
        self.assertEqual(len(jumps), 4)

    def test_waveform_shows_the_pause_between_songs(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "x.wav")
            with wave.open(path, "wb") as f:
                f.setparams((1, 2, 8000, 0, "NONE", ""))
                loud = array.array("h", [16000, -16000] * 8000).tobytes()  # 2 s
                f.writeframes(loud + bytes(16000) + loud)                  # 1 s of silence between
            try:
                levels = measure({"file": path, "duration": 5}, lambda x: None, lambda: False)
            except FileNotFoundError:
                self.skipTest("no ffmpeg")
        self.assertAlmostEqual(len(levels), 1200, delta=15)
        self.assertGreater(levels[len(levels) // 5][1], 0.4)
        self.assertLess(levels[len(levels) // 2][0], 0.01)

    def test_large_tiles_keep_the_size_of_controls(self):
        import sv_ttk
        for name in ("dark", "light"):
            sv_ttk.set_theme(name, self.root)
            make = (lambda: ttk.Combobox(self.root, width=10), lambda: ttk.Entry(self.root),
                    lambda: ttk.Scale(self.root), lambda: ttk.Progressbar(self.root),
                    lambda: ttk.Notebook(self.root), lambda: ttk.Treeview(self.root))
            sizes = [(w.winfo_reqwidth(), w.winfo_reqheight()) for w in [m() for m in make]]
            gui.use_large_tiles(self.root, f"sv_{name}")
            now = [(w.winfo_reqwidth(), w.winfo_reqheight()) for w in [m() for m in make]]
            self.assertEqual(sizes[:4] + sizes[5:], now[:4] + now[5:])
            self.assertLessEqual(now[4][0], sizes[4][0])  # an empty tab area may be smaller
            self.assertEqual(self.root.tk.call("image", "width", self.root.tk.eval(
                f"set ttk::theme::sv_{name}::I(notebook-border)")), 512)


if __name__ == "__main__":
    unittest.main()
