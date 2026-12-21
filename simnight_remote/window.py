"""The rig window: your live lap and the leaderboard, on a second monitor.

A plain desktop window (tkinter, part of Python). It opens no network port:
it only shows what the app already has, refreshing a few times a second.

    F11  full screen on the monitor the window is on      Esc  leave full screen
    T    switch the board between Tonight and All time
"""
from __future__ import annotations

import time
import tkinter as tk

from simnight.analysis import fmt_lap

BG, PANEL, LINE = "#06080D", "#111723", "#232C3D"
TEXT, DIM, ACCENT = "#E9EEF7", "#8A96AB", "#FFB020"
GREEN, ORANGE, RED, PURPLE = "#35D07F", "#FF9F43", "#FF6B6B", "#B36BFF"
REFRESH_MS = 200
ROWS = 10


def fmt_delta(d):
    return "--" if d is None else f"{'+' if d > 0 else '−' if d < 0 else ''}{abs(d):.2f}"


class RigWindow:
    def __init__(self, drv, sender, me_name, stop, load_config, save_config):
        self.drv, self.sender, self.me, self.stop = drv, sender, me_name, stop
        self.load_config, self.save_config = load_config, save_config
        self.period = "night"
        self.root = tk.Tk()
        self.root.title("SimNight Remote")
        self.root.configure(bg=BG)
        self.root.minsize(640, 360)
        cfg = load_config()
        self.root.geometry(cfg.get("window") or "1280x720")
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.bind("<F11>", lambda e: self.root.attributes(
            "-fullscreen", not self.root.attributes("-fullscreen")))
        self.root.bind("<Escape>", lambda e: self.root.attributes("-fullscreen", False))
        self.root.bind("<t>", lambda e: self.toggle_period())
        self.root.bind("<T>", lambda e: self.toggle_period())
        self.root.bind("<Configure>", self._resized)
        self.fonts = {}
        self._build()
        self._scale = 0

    # ---------------------------------------------------------- layout
    def _font(self, name, size, weight="bold"):
        self.fonts[name] = (size, weight)
        return ("Segoe UI", size, weight)

    def _label(self, parent, font, size, colour=TEXT, weight="bold", **kw):
        lab = tk.Label(parent, text="", bg=parent["bg"], fg=colour, font=self._font(font, size, weight), **kw)
        lab._font_name = font
        return lab

    def _build(self):
        r = self.root
        top = tk.Frame(r, bg=BG)
        top.pack(fill="x", padx=16, pady=(12, 4))
        self.title = self._label(top, "title", 22, ACCENT)
        self.title.pack(side="left")
        self.status = self._label(top, "small", 12, DIM, "normal")
        self.status.pack(side="right")

        body = tk.Frame(r, bg=BG)
        body.pack(fill="both", expand=True, padx=16, pady=8)
        body.columnconfigure(0, weight=5, uniform="c")
        body.columnconfigure(1, weight=6, uniform="c")
        body.rowconfigure(0, weight=1)

        left = tk.Frame(body, bg=PANEL, highlightbackground=LINE, highlightthickness=1)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self.combo = self._label(left, "small", 12, DIM, "normal", wraplength=600, justify="left")
        self.combo.pack(anchor="w", padx=16, pady=(12, 0))
        self._label(left, "cap", 11, DIM).pack(anchor="w", padx=16, pady=(10, 0))
        left.winfo_children()[-1].config(text="CURRENT LAP")
        self.cur = self._label(left, "huge", 64)
        self.cur.pack(anchor="w", padx=12)
        self._label(left, "cap", 11, DIM).pack(anchor="w", padx=16)
        left.winfo_children()[-1].config(text="VS YOUR BEST THIS SESSION")
        self.delta = self._label(left, "big", 44)
        self.delta.pack(anchor="w", padx=12)
        grid = tk.Frame(left, bg=PANEL)
        grid.pack(fill="x", padx=16, pady=(8, 0))
        self.cells = {}
        for i, (k, cap) in enumerate((("last", "LAST LAP"), ("best", "SESSION BEST"), ("speed", "SPEED"), ("gear", "GEAR"))):
            f = tk.Frame(grid, bg=PANEL)
            f.grid(row=0, column=i, sticky="w", padx=(0, 24))
            c = self._label(f, "cap", 11, DIM)
            c.config(text=cap)
            c.pack(anchor="w")
            v = self._label(f, "mid", 22)
            v.pack(anchor="w")
            self.cells[k] = v
        self.flag = self._label(left, "mid", 16, DIM, wraplength=600, justify="left")
        self.flag.pack(anchor="w", padx=16, pady=(14, 0))
        self.logbox = self._label(left, "small", 12, DIM, "normal", justify="left", anchor="w", wraplength=600)
        self.logbox.pack(anchor="sw", fill="x", padx=16, pady=(10, 12), side="bottom")

        right = tk.Frame(body, bg=PANEL, highlightbackground=LINE, highlightthickness=1)
        right.grid(row=0, column=1, sticky="nsew")
        head = tk.Frame(right, bg=PANEL)
        head.pack(fill="x", padx=16, pady=(12, 6))
        self.board_title = self._label(head, "mid", 16, TEXT, wraplength=700, justify="left")
        self.board_title.pack(side="left")
        self.period_btn = tk.Button(head, text="", command=self.toggle_period, bg=BG, fg=ACCENT,
                                    activebackground=LINE, activeforeground=ACCENT, relief="flat",
                                    font=self._font("btn", 11), padx=10)
        self.period_btn._font_name = "btn"
        self.period_btn.pack(side="right")
        table = tk.Frame(right, bg=PANEL)
        table.pack(fill="both", expand=True, padx=16, pady=(0, 12))
        table.columnconfigure(1, weight=1)
        self.rows = []
        for i in range(ROWS):
            cells = []
            for j, (anchor, font) in enumerate((("e", "row"), ("w", "row"), ("e", "row"), ("e", "rowdim"))):
                lab = self._label(table, font, 17, DIM if j in (0, 3) else TEXT, anchor=anchor)
                lab.grid(row=i, column=j, sticky="ew", padx=(0, 12), pady=2)
                cells.append(lab)
            self.rows.append(cells)
        self.board_note = self._label(right, "small", 12, DIM, "normal", wraplength=700, justify="left")
        self.board_note.pack(anchor="w", padx=16, pady=(0, 12))

    def _resized(self, event):
        if event.widget is not self.root:
            return
        scale = max(0.6, min(2.5, event.height / 720))
        if abs(scale - self._scale) < 0.05:
            return
        self._scale = scale
        for w in self.root.winfo_children():
            self._rescale(w, scale)

    def _rescale(self, w, scale):
        name = getattr(w, "_font_name", None)
        if name and name in self.fonts:
            size, weight = self.fonts[name]
            w.config(font=("Segoe UI", max(8, int(size * scale)), weight))
        for c in w.winfo_children():
            self._rescale(c, scale)

    # ---------------------------------------------------------- updates
    def toggle_period(self):
        self.period = "all" if self.period == "night" else "night"
        self.refresh(once=True)

    def refresh(self, once=False):
        try:
            self._live(self.drv.ui)
            self._board(self.drv.ui)
        except Exception as e:          # never let a display hiccup stop the app
            self.status.config(text=f"display error: {type(e).__name__}")
        if self.stop.is_set():
            self.close()
            return
        if not once:
            self.root.after(REFRESH_MS, self.refresh)

    def _live(self, u):
        self.title.config(text=f"DRIVING AS {self.me.upper()}" if self.me else "SIMNIGHT REMOTE")
        net = "● leaderboard connected" if self.sender.online else (
            "dry run: nothing is sent" if self.sender.dry_run else "○ leaderboard not reachable")
        self.status.config(text=("iRacing connected · " if u.get("connected") else "waiting for iRacing · ") + net)
        if not u.get("connected"):
            self.combo.config(text="Start iRacing and get in the car.")
            for w in (self.cur, self.delta):
                w.config(text="--", fg=TEXT)
            for v in self.cells.values():
                v.config(text="--")
            self.flag.config(text="")
        else:
            track = u["track"] + (f" · {u['config']}" if u["config"] else "")
            self.combo.config(text=f"{track}\n{u['car']}")
            on = u["on_track"]
            self.cur.config(text=fmt_lap(u["lap_time"]) if on and u["lap_time"] is not None else "--")
            d = u["delta"] if on else None
            self.delta.config(text=fmt_delta(d), fg=TEXT if d is None else GREEN if d <= 0 else ORANGE)
            self.cells["last"].config(text=fmt_lap(u["last"]) if u["last"] else "--")
            self.cells["best"].config(text=fmt_lap(u["best"]) if u["best"] else "--")
            self.cells["speed"].config(text=f"{u['speed']} km/h" if on else "--")
            g = u.get("gear")
            self.cells["gear"].config(text="--" if not on or g is None else "N" if g == 0 else "R" if g < 0 else str(g))
            if not u["setup_ok"]:
                self.flag.config(text=f"{u['setup_why'].capitalize()}: laps won't count. Load an iRacing setup.", fg=RED)
            elif not on:
                self.flag.config(text="In the pits", fg=DIM)
            elif u["pit"] or not u["valid"]:
                self.flag.config(text="Out lap / not timed", fg=DIM)
            elif u["incidents"] or u["off_tracks"]:
                self.flag.config(text="Incident this lap: won't count", fg=ORANGE)
            else:
                self.flag.config(text="Clean so far", fg=GREEN)
        self.logbox.config(text="\n".join(list(self.sender.log)[:4]))

    def _board(self, u):
        self.period_btn.config(text="TONIGHT  (T)" if self.period == "night" else "ALL TIME  (T)")
        data = self.sender.board or {}
        snap = data.get("snapshot") or {}
        boards = [b for b in snap.get("boards") or [] if b.get("period") == self.period]
        track = (u.get("track") or "").lower()
        here = [b for b in boards if track and str(b.get("track", "")).lower().startswith(track)]
        car = (u.get("car") or "").lower()
        # this car's class first, if the board names it
        here.sort(key=lambda b: 0 if car and (str(b.get("class", "")).lower() in car or car in str(b.get("class", "")).lower()) else 1)
        b = here[0] if here else None
        if self.sender.dry_run:
            note = "Dry run: the leaderboard isn't fetched."
        elif not data:
            note = "The leaderboard appears once it's reachable."
        elif not track:
            note = "The board for your track appears when you load into a session."
        elif not b:
            note = ("No clean laps here tonight yet." if self.period == "night" else "No laps on the board here yet.")
        else:
            note = f"{len(here)} boards at this track: showing {b.get('class')}" if len(here) > 1 else ""
        self.board_title.config(text=(f"{b.get('track')} · {b.get('class')}" if b else "LEADERBOARD"))
        self.board_note.config(text=note)
        rows = (b or {}).get("rows") or []
        for i, cells in enumerate(self.rows):
            r = rows[i] if i < len(rows) else None
            if not r:
                for c in cells:
                    c.config(text="")
                continue
            mine = self.me and r.get("name") == self.me
            colour = ACCENT if mine else TEXT
            cells[0].config(text=f"P{r.get('pos')}")
            cells[1].config(text=str(r.get("name", "")) + ("  · " + str(r.get("car")) if r.get("car") else ""), fg=colour)
            cells[2].config(text=str(r.get("time", "")), fg=PURPLE if i == 0 else colour)
            gap = r.get("gap")
            cells[3].config(text="" if gap is None else f"+{gap:.3f}")

    # ---------------------------------------------------------- life
    def run(self):
        self.root.after(REFRESH_MS, self.refresh)
        self.root.mainloop()

    def close(self):
        self.stop.set()
        try:
            if not self.root.attributes("-fullscreen"):
                cfg = self.load_config()
                cfg["window"] = self.root.geometry()
                self.save_config(cfg)
        except Exception:
            pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass
