import os
import sys
import tkinter as tk
import unittest
from tkinter import ttk
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from tdc import gui  # noqa: E402


class WindowTest(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as e:
            self.skipTest(f"no display: {e}")
        self.addCleanup(self.root.destroy)
        self.root.attributes("-alpha", 0)
        self.root.geometry("600x200-5000-5000")

    def test_click_on_the_slider_skips_to_that_place(self):
        jumps = []
        app = SimpleNamespace(player=SimpleNamespace(duration=1000, seek=jumps.append), finding=False, dragging=False)
        app.seek = ttk.Scale(self.root, from_=0, to=1)
        app._seek_move = lambda e: gui.App._seek_move(app, e)
        app.seek.bind("<Button-1>", lambda e: gui.App._seek_start(app, e))
        app.seek.bind("<B1-Motion>", app._seek_move)
        app.seek.bind("<ButtonRelease-1>", lambda e: gui.App._seek_end(app, e))
        app.seek.pack(fill="x")
        self.root.update()
        w, y = app.seek.winfo_width(), app.seek.winfo_height() // 2
        for part in (0.3, 0.8, 0.5):
            app.seek.event_generate("<Button-1>", x=int(w * part), y=y)
            app.seek.event_generate("<ButtonRelease-1>", x=int(w * part), y=y)
            self.assertAlmostEqual(jumps[-1], part * 1000, delta=40)
        app.seek.event_generate("<Button-1>", x=int(w * .2), y=y)
        app.seek.event_generate("<B1-Motion>", x=int(w * .7), y=y)
        app.seek.event_generate("<ButtonRelease-1>", x=int(w * .7), y=y)
        self.assertAlmostEqual(jumps[-1], 700, delta=40)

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
