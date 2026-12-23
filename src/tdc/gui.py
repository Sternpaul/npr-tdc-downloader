"""Tk user interface: catalogue browser, paste-a-link tab and a download queue."""
from __future__ import annotations

import os
import queue
import re
import threading
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, scrolledtext, ttk

from . import asio, core, updater
from .catalogue import Catalogue
from .core import FORMAT_BY_KEY, FORMATS, APP_DIR, BUNDLE_DIR, __version__
from .ffmpeg import ffmpeg
from .jobqueue import ACTIVE, CANCELLED, FAILED, SAVED, WAITING, JobQueue
from .player import Player
from .waveform import COLUMNS, WaveBar, measure
from .youtube import Blocked

ALL_YEARS = "All years"
STATUS = {WAITING: "Waiting", ACTIVE: "Starting …", SAVED: "Saved", FAILED: "Failed", CANCELLED: "Cancelled"}


def windows_dark_mode():
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                           r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except Exception:
        return False


def fmt_time(sec):
    sec = int(sec)
    return f"{sec // 60}:{sec % 60:02d}"


def fmt_eta(sec):
    if sec is None:
        return ""
    sec = int(sec)
    return f"{sec // 60}:{sec % 60:02d} min left" if sec >= 60 else f"{sec} s left"


def use_large_tiles(root, theme):
    """Make big windows fast to draw.

    The theme fills everything with copies of small images: thousands of them on a large
    screen, which took over a second and left black areas until then. Their middle is
    one colour (or the same along one side), so stretched images look the same.
    An image is also the smallest size of its control, so most must stay below 100 px.
    """
    both, wide = (512, 512), (90, 0)
    for name, border, (new_w, new_h) in (
            ("notebook-border", 5, both), ("card", 5, both),
            ("textbox-rest", 5, wide), ("textbox-hover", 5, wide), ("textbox-focus", 5, wide),
            ("textbox-dis", 5, wide), ("textbox-error", 5, wide),
            ("heading-rest", 5, wide), ("heading-hover", 5, wide), ("heading-pressed", 5, wide),
            ("slider-trough-hor", 5, wide), ("progressbar-trough-hor", 1, wide), ("progressbar-bar-hor", 2, wide)):
        image = root.tk.eval(f"set ttk::theme::{theme}::I({name})")
        w, h = (int(root.tk.call("image", side, image)) for side in ("width", "height"))
        old = tk.PhotoImage(master=root)
        root.tk.call(old, "copy", image)

        def parts(length, new):  # (from, to) of the start, the stretched middle and the end
            if not new:
                return [((0, length), (0, length))]
            return [((0, border), (0, border)), ((border, length - border), (border, new - border)),
                    ((length - border, length), (new - border, new))]
        root.tk.call(image, "configure", "-width", new_w or w, "-height", new_h or h)
        for (x0, x1), (to_x0, to_x1) in parts(w, new_w):
            for (y0, y1), (to_y0, to_y1) in parts(h, new_h):
                root.tk.call(image, "copy", old, "-from", x0, y0, x1, y1, "-to", to_x0, to_y0, to_x1, to_y1,
                             "-compositingrule", "set")
    # the tab area must be allowed to get smaller than its image
    border = root.tk.eval(f"set ttk::theme::{theme}::I(notebook-border)")
    root.tk.eval(f"ttk::style element create Panel.border image {border} -border 5 -padding 5 -width 0 -height 0")
    root.tk.eval("ttk::style layout TNotebook {Panel.border -children {TNotebook.Tab -expand 1}}")


class App:
    def __init__(self, root, url=None, fmt_key=None, autostart=False):
        self.root = root
        self.q = queue.Queue()
        self.settings = core.load_settings()
        self.history = core.History()
        self.catalogue = Catalogue()
        self.jobs = JobQueue()
        self.job = None                 # running core.Job
        self.job_item = None            # its entry in self.jobs
        self.worker = None
        self.batch = {"ok": 0, "failed": 0}
        self.paused = bool(self.jobs.with_status(WAITING))  # left from last time: ask before starting
        self.player = Player()
        self.listening = None           # link of the concert in the player
        self.listen_id = 0
        self.waves = {}                 # link -> loudness of concerts listened to
        self.told_output = ""          # last direct output in the log
        self.wave_url = None           # the one being measured
        self.release = None
        self.media = {}                # shared list: link -> what is known about NPR's file
        self.better = set()             # saved concerts with better sound available
        self.closed = False
        self.cat_busy = False
        self.sort = ("date", True)
        self.dark = windows_dark_mode()

        root.attributes("-alpha", 0)  # invisible until everything is drawn
        self._setup_window()
        self._build()
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self.poll)

        self.render_catalogue()
        self.render_queue()
        if self.paused:
            n = len(self.jobs.with_status(WAITING))
            self.log(f"{n} download{'s' if n != 1 else ''} left from last time – "
                     "open the Queue tab and click “Start queue” to continue.")

        if url:
            self.nb.select(self.link_tab)
            self.url.set(url)
            if fmt_key in FORMAT_BY_KEY:
                self.fmt.set(FORMAT_BY_KEY[fmt_key].label)
            if autostart:
                root.after(500, self.download_link)
        root.bind("<Unmap>", self._hide, add="+")
        root.bind("<Map>", self._show_when_drawn, add="+")
        self._show_when_drawn()
        root.after(400, self._start_background_work)  # not earlier: it would slow down drawing

    def _start_background_work(self):
        # full scan if there is no list yet; otherwise a quick check for new concerts
        self.refresh_catalogue(quiet=bool(self.catalogue.items))
        self._in_background(lambda: core.shared("media.json"), self._media_loaded, lambda e: None)
        updater.clean_up()
        self._in_background(ffmpeg, lambda p: None, lambda e: self.log(f"Problem with FFmpeg: {e}"))
        self._in_background(updater.check, self._update_found, lambda e: None)

    # ------------------------------------------------------------------ smooth appearance
    # Windows shows a restored window at once, but Tk needs a moment to draw its
    # controls, which stay black until then. So it is transparent in the meantime.
    def _hide(self, e=None):
        if e is None or e.widget is self.root:
            self.root.attributes("-alpha", 0)

    def _show_when_drawn(self, e=None):
        if e is None or e.widget is self.root:
            self.root.after_idle(self._show)

    def _show(self):
        try:
            self.root.update()
        finally:
            if self.root.winfo_exists() and self.root.state() != "iconic":
                self.root.attributes("-alpha", 1)

    # ------------------------------------------------------------------ layout
    def _setup_window(self):
        r = self.root
        r.title(core.APP_NAME)
        r.geometry("940x760")
        r.minsize(760, 680)
        try:
            r.iconbitmap(default=os.path.join(BUNDLE_DIR, "icon.ico"))
        except Exception:
            pass
        self._set_native_icons()
        try:
            import sv_ttk
            sv_ttk.set_theme("dark" if self.dark else "light")
            use_large_tiles(r, "sv_dark" if self.dark else "sv_light")
        except Exception:
            pass
        if self.dark:
            try:
                import ctypes
                r.update()
                hwnd = ctypes.windll.user32.GetParent(r.winfo_id())
                v = ctypes.c_int(1)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(v), ctypes.sizeof(v))
            except Exception:
                pass
        s = ttk.Style()
        s.configure("Title.TLabel", font=("Segoe UI Semibold", 18))
        s.configure("Sub.TLabel", font=("Segoe UI", 10), foreground="#888888")
        s.configure("Field.TLabel", font=("Segoe UI Semibold", 10))
        s.configure("Status.TLabel", font=("Segoe UI", 10))
        s.configure("Treeview", rowheight=28, font=("Segoe UI", 10))
        s.configure("Treeview.Heading", font=("Segoe UI Semibold", 10))

    def _set_native_icons(self, big_size=None):
        """Give Windows the icon at the exact pixel sizes it draws (Tk only hands over
        a 16 and a 32 px icon, which the taskbar then rescales and blurs)."""
        if os.name != "nt":
            return
        try:
            import ctypes
            from ctypes import wintypes
            u = ctypes.windll.user32
            u.LoadImageW.restype = wintypes.HANDLE
            u.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                     ctypes.c_int, ctypes.c_int, wintypes.UINT]
            u.SendMessageW.restype = ctypes.c_ssize_t
            u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            self.root.update_idletasks()
            hwnd = u.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            try:
                dpi = u.GetDpiForWindow(hwnd) or 96
            except Exception:
                dpi = 96
            ico = os.path.join(BUNDLE_DIR, "icon.ico")
            small = u.GetSystemMetricsForDpi(49, dpi)              # SM_CXSMICON: title bar
            big = big_size or u.GetSystemMetricsForDpi(11, dpi)    # SM_CXICON: taskbar, Alt+Tab
            WM_SETICON, IMAGE_ICON, LR_LOADFROMFILE = 0x0080, 1, 0x0010
            self._icons = []  # keep handles alive for the window's lifetime
            for which, px in ((0, small), (1, big)):
                h = u.LoadImageW(None, ico, IMAGE_ICON, px, px, LR_LOADFROMFILE)
                if h:
                    self._icons.append(h)
                    u.SendMessageW(hwnd, WM_SETICON, which, h)
        except Exception:
            pass

    def _build(self):
        outer = ttk.Frame(self.root, padding=(20, 16, 20, 14))
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(1, weight=1)

        head = ttk.Frame(outer)
        head.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        self.update_box = ttk.Frame(head)  # shown when there is a new version
        self.update_text = tk.StringVar()
        ttk.Label(self.update_box, textvariable=self.update_text, style="Field.TLabel").pack(side="left", padx=(0, 10))
        ttk.Button(self.update_box, text="What's new",
                   command=lambda: webbrowser.open(updater.PAGE)).pack(side="left", padx=(0, 6))
        self.update_btn = ttk.Button(self.update_box, text="Update now", style="Accent.TButton",
                                     command=self.install_update)
        self.update_btn.pack(side="left")
        ttk.Label(head, text="Tiny Desk Downloader", style="Title.TLabel").pack(anchor="w")
        ttk.Label(head, text="Save NPR Tiny Desk concerts in the best quality NPR offers.",
                  style="Sub.TLabel").pack(anchor="w")

        self.nb = ttk.Notebook(outer)
        self.nb.grid(row=1, column=0, sticky="nsew")
        self.cat_tab = ttk.Frame(self.nb, padding=12)
        self.link_tab = ttk.Frame(self.nb, padding=12)
        self.nb.add(self.cat_tab, text="  Catalogue  ")
        self.queue_tab = ttk.Frame(self.nb, padding=12)
        self.nb.add(self.link_tab, text="  Paste a link  ")
        self.nb.add(self.queue_tab, text="  Queue  ")
        self._build_catalogue(self.cat_tab)
        self._build_link(self.link_tab)
        self._build_queue(self.queue_tab)

        bottom = ttk.Frame(outer)
        bottom.grid(row=2, column=0, sticky="nsew", pady=(12, 0))
        self._build_bottom(bottom)

    def _build_catalogue(self, f):
        f.columnconfigure(1, weight=1)
        f.rowconfigure(1, weight=1)

        bar = ttk.Frame(f)
        bar.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 10))
        bar.columnconfigure(1, weight=1)
        ttk.Label(bar, text="Search", style="Field.TLabel").grid(row=0, column=0, padx=(0, 8))
        self.search = tk.StringVar()
        e = ttk.Entry(bar, textvariable=self.search, font=("Segoe UI", 10))
        e.grid(row=0, column=1, sticky="ew")
        self.search.trace_add("write", lambda *a: self.render_catalogue())
        self.year = tk.StringVar(value=ALL_YEARS)
        self.year_box = ttk.Combobox(bar, textvariable=self.year, state="readonly", width=10,
                                     values=[ALL_YEARS])
        self.year_box.grid(row=0, column=2, padx=8)
        self.year_box.bind("<<ComboboxSelected>>", lambda e: self.render_catalogue())
        self.only_new = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="Not saved yet", variable=self.only_new,
                        command=self.render_catalogue).grid(row=0, column=3, padx=(0, 8))
        self.refresh_btn = ttk.Button(bar, text="Refresh", command=self.refresh_catalogue)
        self.refresh_btn.grid(row=0, column=4)

        cols = ("date", "artist", "sound", "saved")
        tv = ttk.Treeview(f, columns=cols, show="headings", selectmode="extended")
        for c, w, anchor, title in (("date", 110, "w", "Date"), ("artist", 430, "w", "Artist"),
                                    ("sound", 90, "center", "Sound"),
                                    ("saved", 140, "center", "Saved")):
            tv.heading(c, text=title, command=lambda c=c: self.sort_by(c))
            tv.column(c, width=w, anchor=anchor, stretch=(c == "artist"))
        tv.grid(row=1, column=0, columnspan=2, sticky="nsew")
        sb = ttk.Scrollbar(f, orient="vertical", command=tv.yview)
        sb.grid(row=1, column=2, sticky="ns")
        tv.configure(yscrollcommand=sb.set)
        tv.bind("<<TreeviewSelect>>", lambda e: self.show_selection())
        tv.bind("<Double-1>", lambda e: self.listen() if tv.identify_row(e.y) else None)
        tv.bind("<Control-a>", lambda e: tv.selection_set(tv.get_children()))
        self.tree = tv

        self.teaser = tk.StringVar(value="")
        ttk.Label(f, textvariable=self.teaser, wraplength=820, justify="left",
                  style="Sub.TLabel").grid(row=2, column=0, columnspan=3, sticky="ew", pady=(8, 6))

        act = ttk.Frame(f)
        act.grid(row=4, column=0, columnspan=3, sticky="ew")
        self.btn_audio = ttk.Button(act, text="Download best audio", style="Accent.TButton",
                                    command=lambda: self.enqueue_selected("audio"))
        self.btn_audio.pack(side="left")
        self.btn_video = ttk.Button(act, text="Download best video",
                                    command=lambda: self.enqueue_selected("video"))
        self.btn_video.pack(side="left", padx=8)
        ttk.Button(act, text="Listen", command=self.listen).pack(side="left")
        self.better_btn = ttk.Button(act, command=self.get_better)  # shown if there is something to get
        self.cat_status = tk.StringVar(value="")
        ttk.Label(act, textvariable=self.cat_status, style="Sub.TLabel").pack(side="right")

        pl = self.player_box = ttk.Frame(f)  # only visible while listening
        pl.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(0, 10))
        pl.columnconfigure(2, weight=1)
        self.play_btn = ttk.Button(pl, text="Pause", width=8, command=self.player.toggle_pause)
        self.play_btn.grid(row=0, column=0)
        self.play_text = tk.StringVar()
        ttk.Label(pl, textvariable=self.play_text, style="Status.TLabel").grid(row=0, column=1, padx=10)
        self.wave = WaveBar(pl, self._seek, self.dark)
        self.wave.label = lambda part: fmt_time(part * self.player.duration)
        self.wave.grid(row=1, column=0, columnspan=5, sticky="ew", pady=(8, 0))
        ttk.Button(pl, text="Stop", width=8, command=self.stop_listening).grid(row=0, column=4, padx=(10, 0))
        self.outputs = {"Windows sound": "", "Direct to DAC": "direct",
                        **{f"ASIO: {name}": f"asio:{name}" for name in asio.drivers()}}
        # 2.2 and 2.3 had only the switch "direct"
        saved = self.settings.get("output", "direct" if self.settings.get("direct") else "")
        self.used_output = saved
        self.output = tk.StringVar(value=next((k for k, v in self.outputs.items() if v == saved), "Windows sound"))
        box = ttk.Combobox(pl, textvariable=self.output, state="readonly", width=24, values=list(self.outputs))
        box.grid(row=0, column=3, padx=(10, 0))
        box.bind("<<ComboboxSelected>>", lambda e: self.change_output())
        pl.grid_remove()

    def _build_queue(self, f):
        f.columnconfigure(0, weight=1)
        f.rowconfigure(0, weight=1)
        tv = ttk.Treeview(f, columns=("name", "format", "status"), show="headings", selectmode="extended")
        for c, w, title in (("name", 330, "Concert"), ("format", 90, "Format"), ("status", 350, "Status")):
            tv.heading(c, text=title, anchor="w")
            tv.column(c, width=w, anchor="w", stretch=(c != "format"))
        tv.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(f, orient="vertical", command=tv.yview)
        sb.grid(row=0, column=1, sticky="ns")
        tv.configure(yscrollcommand=sb.set)
        tv.bind("<Delete>", lambda e: self.remove_selected())
        tv.bind("<Control-a>", lambda e: tv.selection_set(tv.get_children()))
        self.qtree = tv
        b = ttk.Frame(f)
        b.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        self.pause_btn = ttk.Button(b, text="Pause queue", command=self.toggle_queue)
        self.pause_btn.pack(side="left")
        self.retry_btn = ttk.Button(b, text="Retry failed", command=self.retry_failed)
        self.retry_btn.pack(side="left", padx=8)
        ttk.Button(b, text="Download next", command=self.move_first).pack(side="left")
        ttk.Button(b, text="Remove", command=self.remove_selected).pack(side="left", padx=8)
        ttk.Button(b, text="Clear finished", command=self.clear_finished).pack(side="right")

    def _build_link(self, f):
        f.columnconfigure(1, weight=1)
        ttk.Label(f, text="Concert link", style="Field.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 12))
        self.url = tk.StringVar()
        self.entry = ttk.Entry(f, textvariable=self.url, font=("Segoe UI", 11))
        self.entry.grid(row=0, column=1, sticky="ew", ipady=2)
        self.entry.bind("<Return>", lambda e: self.download_link())
        ttk.Button(f, text="Paste", command=self.paste).grid(row=0, column=2, padx=(8, 0), sticky="ew")

        ttk.Label(f, text="Format", style="Field.TLabel").grid(row=1, column=0, sticky="w", pady=(12, 0))
        start = FORMAT_BY_KEY.get(self.settings.get("format"), FORMATS[0])
        self.fmt = tk.StringVar(value=start.label)
        box = ttk.Combobox(f, textvariable=self.fmt, state="readonly",
                           values=[x.label for x in FORMATS], font=("Segoe UI", 10))
        box.grid(row=1, column=1, columnspan=2, sticky="ew", pady=(12, 0))
        box.bind("<<ComboboxSelected>>", lambda e: self._remember_format())

        ttk.Button(f, text="Download", style="Accent.TButton", width=16,
                   command=self.download_link).grid(row=2, column=0, columnspan=3, sticky="w", pady=(18, 0))
        ttk.Label(f, text="Tip: copy a concert's address from your browser – it is pasted "
                          "automatically when you open this tab.", style="Sub.TLabel").grid(
            row=3, column=0, columnspan=3, sticky="w", pady=(18, 0))
        self.nb.bind("<<NotebookTabChanged>>", self._tab_changed)

    def _build_bottom(self, f):
        f.columnconfigure(1, weight=1)
        ttk.Label(f, text="Save to", style="Field.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 12))
        d = self.settings.get("out_dir")
        self.out_dir = tk.StringVar(value=d if d and os.path.isdir(d) else APP_DIR)
        ttk.Entry(f, textvariable=self.out_dir, state="readonly", font=("Segoe UI", 10)).grid(
            row=0, column=1, sticky="ew")
        b = ttk.Frame(f)
        b.grid(row=0, column=2, padx=(8, 0))
        ttk.Button(b, text="Change…", command=self.choose_folder).pack(side="left")
        ttk.Button(b, text="Open", command=lambda: os.startfile(self.out_dir.get())).pack(side="left", padx=(6, 0))

        row = ttk.Frame(f)
        row.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(12, 4))
        self.status = tk.StringVar(value="Ready")
        ttk.Label(row, textvariable=self.status, style="Status.TLabel").pack(side="left")
        self.cancel_btn = ttk.Button(row, text="Cancel all", command=self.cancel, state="disabled")
        self.cancel_btn.pack(side="right")
        self.bar = ttk.Progressbar(f, maximum=100)
        self.bar.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(0, 8))

        self.logbox = scrolledtext.ScrolledText(f, height=6, font=("Consolas", 9), state="disabled",
                                                wrap="word", relief="flat", borderwidth=0, padx=10, pady=6)
        if self.dark:
            self.logbox.configure(bg="#1c1c1c", fg="#e0e0e0")
        else:
            self.logbox.configure(bg="#f7f7f7", fg="#202020")
        self.logbox.grid(row=3, column=0, columnspan=3, sticky="ew")
        ttk.Label(f, text=f"v{__version__}", style="Sub.TLabel").grid(row=4, column=2, sticky="e", pady=(6, 0))

    # ------------------------------------------------------------------ bridge
    def log(self, msg):
        self.q.put(("log", msg))

    def set_progress(self, pct, eta):
        self.q.put(("pct", (pct, eta)))

    def poll(self):
        try:
            while not self.closed:
                kind, val = self.q.get_nowait()
                if kind == "log":
                    self.logbox.configure(state="normal")
                    self.logbox.insert("end", val + "\n")
                    self.logbox.see("end")
                    self.logbox.configure(state="disabled")
                elif kind == "pct":
                    self._show_progress(*val)
                elif kind == "job_done":
                    self._job_done(*val)
                elif kind == "call":
                    val()
                elif kind == "cat_status":
                    self.cat_status.set(val)
                elif kind == "cat_done":
                    self._catalogue_done(*val)
        except queue.Empty:
            pass
        if self.closed:
            return
        self._show_player()
        self._poll_id = self.root.after(100, self.poll)

    def _in_background(self, work, done, failed):
        """Run work() in a thread, then done(result) or failed(error) in the window's thread."""
        def run():
            try:
                result = work()
            except Exception as e:
                error = e
                self.q.put(("call", lambda: failed(error)))
            else:
                self.q.put(("call", lambda: done(result)))
        threading.Thread(target=run, daemon=True).start()

    # ------------------------------------------------------------------ catalogue
    def refresh_catalogue(self, quiet=False):
        if self.cat_busy:
            return
        self.cat_busy = True
        self.refresh_btn.configure(state="disabled")
        first = not self.catalogue.items
        self.cat_status.set("Reading NPR's archive – the first time takes about a minute …"
                            if first else "Checking for new concerts …")

        def work():
            try:
                new = self.catalogue.refresh(progress=lambda m: self.q.put(("cat_status", m)))
                self.q.put(("cat_done", (new, None, quiet)))
            except Exception as e:
                self.q.put(("cat_done", ([], e, quiet)))

        threading.Thread(target=work, daemon=True).start()

    def _catalogue_done(self, new, err, quiet):
        self.cat_busy = False
        self.refresh_btn.configure(state="normal")
        total = len(self.catalogue.items)
        if err:
            self.log(f"Catalogue: could not check for new concerts ({err}).")
        elif not new:
            self.log(f"Catalogue checked: no new concerts ({total:,} in total).")
        else:
            n = len(new)
            names = ", ".join(f"{i['artist']} ({i['date']})" for i in new[:8])
            more = f" and {n - 8} more" if n > 8 else ""
            self.log(f"Catalogue updated: {n} new concert{'s' if n != 1 else ''} – {names}{more}.")
        if not err and self.catalogue.note:
            self.log(f"Catalogue: {self.catalogue.note}. Missing concerts can still be downloaded by pasting their link.")
        self.render_catalogue()

    def filtered_items(self):
        words = self.search.get().lower().split()
        year = self.year.get()
        out = []
        for it in self.catalogue.items:
            if year != ALL_YEARS and not it["date"].startswith(year):
                continue
            hay = (it["artist"] + " " + it.get("teaser", "")).lower()
            if words and not all(w in hay for w in words):
                continue
            if self.only_new.get() and self.history.saved(it["url"]):
                continue
            out.append(it)
        key, rev = self.sort
        if key == "artist":
            out.sort(key=lambda i: i["artist"].lower(), reverse=rev)
        elif key == "sound":
            out.sort(key=lambda i: (self.media.get(i["url"]) or {}).get("kbps") or 0, reverse=rev)
        elif key == "saved":
            out.sort(key=lambda i: self.saved_label(i["url"]), reverse=rev)
        else:
            out.sort(key=lambda i: i["date"], reverse=rev)
        return out

    def saved_label(self, url):
        s = self.history.saved(url)
        audio, video = "audio" in s, bool(s & {"video", "video1080", "video720"})
        text = "Audio + Video" if audio and video else "Audio" if audio else "Video" if video else ""
        return text + "  ↑" if url in self.better else text

    def render_catalogue(self):
        years = sorted({i["date"][:4] for i in self.catalogue.items}, reverse=True)
        self.year_box.configure(values=[ALL_YEARS] + years)
        sel = set(self.tree.selection())
        self.tree.delete(*self.tree.get_children())
        items = self.filtered_items()
        self.items_by_url = {i["url"]: i for i in self.catalogue.items}
        for it in items:
            self.tree.insert("", "end", iid=it["url"],
                             values=(it["date"], it["artist"], core.sound_label(self.media.get(it["url"])),
                                     self.saved_label(it["url"])))
        keep = [u for u in sel if self.tree.exists(u)]
        if keep:
            self.tree.selection_set(keep)
        if not self.cat_busy:
            total = len(self.catalogue.items)
            shown = f"{len(items):,} of {total:,} concerts" if len(items) != total else f"{total:,} concerts"
            upd = (self.catalogue.updated or "")[:16].replace("T", " ")
            self.cat_status.set(shown + (f"  ·  checked {upd}" if upd else ""))

    def sort_by(self, col):
        key, rev = self.sort
        self.sort = (col, not rev if key == col else col != "artist")
        self.render_catalogue()

    def show_selection(self):
        sel = self.tree.selection()
        if len(sel) == 1:
            it = self.items_by_url.get(sel[0], {})
            self.teaser.set(it.get("teaser", ""))
        elif sel:
            self.teaser.set(f"{len(sel)} concerts selected")
        else:
            self.teaser.set("")

    def enqueue_selected(self, fmt_key):
        sel = self.tree.selection()
        if not sel:
            self.teaser.set("Select one or more concerts first (Ctrl or Shift + click to select several).")
            return
        fmt = FORMAT_BY_KEY[fmt_key]
        items = [self.items_by_url[u] for u in sel if u in self.items_by_url]
        items.sort(key=lambda i: i["date"], reverse=True)
        self.enqueue([(i["url"], fmt, i["artist"]) for i in items])

    # ------------------------------------------------------------------ better versions
    def _media_loaded(self, media):
        self.media = media
        for url in self.tree.get_children():
            self.tree.set(url, "sound", core.sound_label(media.get(url)))
        self._better_found(core.better_audio(self.history.data, media))

    def _better_found(self, urls):
        self.better = urls
        if urls:
            n = len(urls)
            self.log(f"Better sound available: {n} saved concert{'s' if n != 1 else ''} came from YouTube, and NPR's "
                     "own file sounds better. They are marked with ↑ in the Saved column. "
                     "Click “Get better sound” to download them again.")
            self.render_catalogue()
        self._better_button()

    def _better_button(self):
        if self.better:
            self.better_btn.configure(text=f"Get better sound ({len(self.better)})")
            self.better_btn.pack(side="left", padx=8)
        else:
            self.better_btn.pack_forget()

    def get_better(self):
        items = [self.items_by_url[u] for u in self.better if u in self.items_by_url]
        items.sort(key=lambda i: i["date"], reverse=True)
        self.enqueue([(i["url"], FORMAT_BY_KEY["audio"], i["artist"]) for i in items])

    # ------------------------------------------------------------------ preview
    def listen(self):
        sel = self.tree.selection()
        if len(sel) != 1:
            self.teaser.set("Select one concert to listen to.")
            return
        url = sel[0]
        if url == self.listening:
            self.player.toggle_pause()
            return
        self._start_listening(url)

    def _start_listening(self, url, start=0.0):
        self.player.stop()
        it = self.items_by_url[url]
        self.listening, self.listen_name = url, it["artist"]
        output = self.outputs[self.output.get()]
        self.listen_id += 1
        this = self.listen_id
        self.finding = True

        def ready(source):
            if this == self.listen_id:
                self.finding = False
                self.player.play({**source, "output": output}, start)
                # NPR's original can be a huge video: use the small preview for the picture
                self._load_wave(url, (lambda: core.preview_source(url, it)) if output else lambda: source)
                if output and not source.get("rate"):
                    self.log("NPR has no file of its own for this concert – playing the normal preview.")

        def failed(e):
            if this == self.listen_id:
                self.log(f"Preview of {it['artist']} is not possible: {e}")
                self.stop_listening()
                self.teaser.set("No preview available – see the log below.")

        if not start:
            self.wave.set(0)
            self.wave.load(self.waves.get(url, []))
        self.player_box.grid()
        find = core.original_source if output else core.preview_source
        self._in_background(lambda: find(url, it), ready, failed)

    def change_output(self):
        output, before = self.outputs[self.output.get()], self.used_output
        if output == before:
            return
        if output and not before and not messagebox.askokcancel(core.APP_NAME, (
                "Plays NPR's original file and sends it to your sound device unchanged, at its own sample rate. "
                "“ASIO” uses the driver of the device's maker.\n\n"
                "Turn down your amplifier or headphones first: the Windows volume may have no effect.\n\n"
                "Other programs have no sound on this device while you listen."), parent=self.root):
            self.output.set("Windows sound")
            return
        self.used_output = self.settings["output"] = output
        core.save_settings(self.settings)
        if self.listening:
            self._start_listening(self.listening, self.player.position)

    def stop_listening(self):
        self.listen_id += 1
        self.listening, self.finding = None, False
        self.wave_url = None
        self.player.stop()
        self.player_box.grid_remove()

    def _seek(self, part):
        self.player.seek(part * self.player.duration)

    def _load_wave(self, url, find):
        """Measure the loudness in the background; it appears from left to right."""
        if url in self.waves or self.wave_url == url:
            self.wave.load(self.waves.get(url, self.wave.levels))
            return
        self.wave_url = url
        self.wave.load([])

        def stopped():
            return self.closed or self.wave_url != url

        def work():
            source = find()
            return measure(source, lambda levels: self.q.put(("call", lambda: show(levels))), stopped) \
                if source.get("duration") else []

        def show(levels):
            if not stopped():
                self.wave.load(levels)

        def done(levels):
            if not stopped():
                self.wave_url = None
                if len(levels) > 0.9 * COLUMNS:
                    self.waves[url] = levels
        self._in_background(work, done, lambda e: done([]))

    def _show_player(self):
        if not self.listening:
            return
        p = self.player
        if p.about and p.about != self.told_output:
            self.told_output = p.about
            self.log(f"Sound goes directly to {p.about}.")
        if p.refused:
            self.log(f"{self.output.get()} is not possible: {p.refused}. Playing through Windows instead.")
            p.refused = ""
        if not self.finding and p.state in ("stopped", "error"):
            if p.state == "error":
                self.log(f"Preview stopped: {p.error}.")
            self.stop_listening()
            return
        self.play_btn.configure(text="Resume" if p.state == "paused" else "Pause")
        self.wave.enabled = bool(p.duration) and not self.finding
        if self.finding or p.state == "loading":
            self.play_text.set(f"{self.listen_name}  ·  loading …")
            return
        pos = self.wave.position * p.duration if self.wave.dragging else p.position
        self.play_text.set(f"{self.listen_name}  ·  {fmt_time(pos)}" + (f" / {fmt_time(p.duration)}" if p.duration else "")
                           + (f"  ·  {p.output}" if p.output else ""))
        if p.duration and not self.wave.dragging:
            self.wave.set(pos / p.duration)

    # ------------------------------------------------------------------ link tab
    def _tab_changed(self, _e):
        if self.nb.select() == str(self.link_tab) and not self.url.get().strip():
            self.paste(auto=True)

    def paste(self, auto=False):
        try:
            clip = self.root.clipboard_get().strip()
        except tk.TclError:
            return
        if not auto or re.match(r"https?://(www\.)?npr\.org/", clip):
            self.url.set(clip)

    def current_format(self):
        return next((f for f in FORMATS if f.label == self.fmt.get()), FORMATS[0])

    def _remember_format(self):
        self.settings["format"] = self.current_format().key
        core.save_settings(self.settings)

    def download_link(self):
        url = self.url.get().strip()
        if not re.match(r"https?://", url):
            self.status.set("Paste a link first")
            self.log("Please paste the link of a Tiny Desk concert page (https://www.npr.org/…).")
            return
        known = self.items_by_url.get(url)
        self.enqueue([(url, self.current_format(), known["artist"] if known else url.rstrip("/").rsplit("/", 1)[-1])])

    # ------------------------------------------------------------------ queue
    def enqueue(self, jobs):
        if not self.job:
            self.batch = {"ok": 0, "failed": 0}
        added = [i for i in (self.jobs.add(url, fmt.key, name) for url, fmt, name in jobs) if i]
        if not added:
            self.status.set("Already in the queue")
            return
        if len(added) > 1:
            self.log(f"Added {len(added)} concerts to the queue.")
        self.paused = False
        self.render_queue()
        self.start_next()

    def render_queue(self):
        sel = set(self.qtree.selection())
        self.qtree.delete(*self.qtree.get_children())
        for i in self.jobs.items:
            fmt = {"audio": "Audio", "video": "Video"}.get(i["fmt"]) or i["fmt"].replace("video", "Video ") + "p"
            self.qtree.insert("", "end", iid=i["id"], values=(i["name"], fmt, self._status_text(i)))
        self.qtree.selection_set([x for x in sel if self.qtree.exists(x)])
        self._queue_buttons()

    @staticmethod
    def _status_text(item):
        return STATUS[item["status"]] + (f": {item['error']}" if item["error"] else "")

    def _queue_buttons(self):
        waiting = len(self.jobs.with_status(WAITING))
        open_ = waiting + bool(self.job)
        self.nb.tab(self.queue_tab, text=f"  Queue ({open_})  " if open_ else "  Queue  ")
        self.pause_btn.configure(text="Start queue" if self.paused else "Pause queue",
                                 state="normal" if waiting or self.paused else "disabled")
        self.retry_btn.configure(state="normal" if self.jobs.with_status(FAILED, CANCELLED) else "disabled")
        self.cancel_btn.configure(state="normal" if open_ else "disabled")

    def toggle_queue(self):
        self.paused = not self.paused
        if self.paused and self.job:
            self.log("Queue paused: the running download is finished first.")
        self._queue_buttons()
        self.start_next()

    def retry_failed(self):
        if not self.job:
            self.batch = {"ok": 0, "failed": 0}
        self.jobs.retry()
        self.paused = False
        self.render_queue()
        self.start_next()

    def move_first(self):
        self.jobs.to_front(set(self.qtree.selection()))
        self.render_queue()

    def remove_selected(self):
        sel = set(self.qtree.selection())
        if self.job and self.job_item["id"] in sel:
            self.status.set("Cancelling …")
            self.job.cancel()
        self.jobs.remove(sel)
        self.render_queue()

    def clear_finished(self):
        self.jobs.clear_finished()
        self.render_queue()

    def _count(self):
        """(number of the running download, total) of this batch."""
        n = self.batch["ok"] + self.batch["failed"] + 1
        return n, n + len(self.jobs.with_status(WAITING))

    def start_next(self):
        if self.job or self.paused:
            return
        item = self.jobs.next()
        if not item:
            return
        fmt = FORMAT_BY_KEY[item["fmt"]]
        self.job_item = item
        n, total = self._count()
        self.log(f"\n── {item['name']}  ({'video' if fmt.video else 'audio'}"
                 + (f", {n} of {total}" if total > 1 else "") + ")")
        self.job = core.Job(item["url"], fmt, self.out_dir.get(), self.log, self.set_progress,
                            self.items_by_url.get(item["url"]))
        self._show_progress(0, None)
        self.render_queue()
        self.worker = threading.Thread(target=self._worker, args=(self.job,), daemon=True)
        self.worker.start()

    def _worker(self, job):
        try:
            path = job.run()
            self.log(f"Saved: {path}")
            self.q.put(("job_done", (SAVED, path, None)))
        except core.Cancelled:
            self.q.put(("job_done", (CANCELLED, None, None)))
        except Exception as e:
            self.log(f"Failed: {e}")
            self.q.put(("job_done", (FAILED, None, e)))

    def _show_progress(self, pct, eta):
        self.bar["value"] = pct
        if not self.job_item:
            return
        n, total = self._count()
        text = f"{pct:.0f} %" + (f"  ·  {fmt_eta(eta)}" if eta else "")
        self.status.set((f"{n} of {total}  ·  " if total > 1 else "") + f"{self.job_item['name']}  ·  {text}")
        if self.qtree.exists(self.job_item["id"]):
            self.qtree.set(self.job_item["id"], "status", text)

    def _job_done(self, status, path, err):
        item = self.job_item
        self.job = self.job_item = None
        self.jobs.finish(item, status, str(err) if err else "")
        if status == SAVED:
            self.batch["ok"] += 1
            if path and os.path.isfile(path):
                old = self.history.data.get(item["url"], {}).get(item["fmt"])
                self.history.add(item["url"], item["fmt"], path)
                if item["url"] in self.better and not path.lower().endswith(".opus"):
                    self.better.discard(item["url"])
                    self._better_button()
                    self.log(f"This is the better version. You can delete the old file: {old}")
                if self.tree.exists(item["url"]):
                    self.tree.set(item["url"], "saved", self.saved_label(item["url"]))
        elif status == FAILED:
            self.batch["failed"] += 1
            if isinstance(err, Blocked) and self.jobs.with_status(WAITING):
                self.paused = True  # the others would fail for the same reason
                self.log("Queue paused. Later, click “Retry failed” in the Queue tab.")
        self.start_next()
        self.render_queue()
        if self.job:
            return
        b, waiting = self.batch, len(self.jobs.with_status(WAITING))
        if waiting:
            self.status.set(f"Queue paused – {waiting} waiting")
        elif status == CANCELLED:
            self.status.set("Cancelled")
            self.bar["value"] = 0
        elif b["ok"] + b["failed"] > 1:
            self.status.set(f"Finished: {b['ok']} saved" + (f", {b['failed']} failed" if b["failed"] else ""))
        else:
            self.status.set("Done" if status == SAVED else "Failed – see details below")
        if self.only_new.get():
            self.render_catalogue()

    def cancel(self):
        self.jobs.cancel_waiting()
        self.paused = False
        if self.job:
            self.status.set("Cancelling …")
            self.job.cancel()
        self.render_queue()

    # ------------------------------------------------------------------ update
    def _update_found(self, release):
        if release:
            self.release = release
            self.update_text.set(f"Version {release.version} is available")
            self.update_box.place(relx=1, rely=0, anchor="ne")

    def install_update(self):
        if self.job and not messagebox.askyesno(
                core.APP_NAME, "A download is running. If you update now, it stops and starts again "
                               "from the queue after the update.\n\nUpdate now?", parent=self.root):
            return
        self.update_btn.configure(state="disabled")

        def progress(pct):
            self.q.put(("call", lambda: self.update_text.set(f"Downloading update … {pct:.0f} %")))

        def done(_):
            self.log(f"Updated to version {self.release.version}. Restarting …")
            self.close()
            updater.restart()

        def failed(e):
            self.update_btn.configure(state="normal")
            self.update_text.set(f"Version {self.release.version} is available")
            self.log(f"The update could not be installed ({e}). “What's new” opens the download page instead.")

        self._in_background(lambda: updater.install(self.release, progress), done, failed)

    # ------------------------------------------------------------------ misc
    def choose_folder(self):
        d = filedialog.askdirectory(initialdir=self.out_dir.get(), title="Save downloads to")
        if d:
            self.out_dir.set(os.path.normpath(d))
            self.settings["out_dir"] = self.out_dir.get()
            core.save_settings(self.settings)

    def close(self):
        self.closed = True
        self.jobs.save()  # what is still waiting or running is offered again next time
        self.player.stop()
        try:
            self.root.after_cancel(self._poll_id)
        except Exception:
            pass
        self.root.withdraw()
        if self.job:
            self.job.cancel()
            self.worker.join(timeout=5)  # lets it delete the unfinished file
        self.root.destroy()
