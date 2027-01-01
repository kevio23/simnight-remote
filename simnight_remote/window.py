"""The rig window: your live lap and the leaderboard, on a second monitor.

A plain desktop window (tkinter, part of Python). It opens no network port:
it only shows what the app already has, refreshing a few times a second.

    F11  full screen on the monitor the window is on      Esc  leave full screen
    T    switch the board between Tonight and All time
    H    leaderboard, head to head, and the coach when it's on
    C    live coach on or off (Ctrl+Alt+C does it while iRacing has the screen)
    V    the coach's voice on or off
"""
from __future__ import annotations

import itertools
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
    def __init__(self, drv, sender, me_name, stop, load_config, save_config, show=False):
        self.drv, self.sender, self.me, self.stop = drv, sender, me_name, stop
        self.load_config, self.save_config = load_config, save_config
        self.period = "night"
        self.view = "board"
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
        self.root.bind("<h>", lambda e: self.toggle_view())
        self.root.bind("<H>", lambda e: self.toggle_view())
        if self.drv.coaching:
            for k, fn in (("c", self.drv.coaching.press), ("v", self.drv.coaching.next_voice)):
                self.root.bind(f"<{k}>", lambda e, fn=fn: fn())
                self.root.bind(f"<{k.upper()}>", lambda e, fn=fn: fn())
        self.was_on = False
        self.root.bind("<Configure>", self._resized)
        self.fonts = {}
        self._build()
        self._scale = 0
        if show:        # the startup shortcut opens the console minimised; this window should still show
            self.root.after(300, self.root.deiconify)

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
        self.body = body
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
        self.view_btn = tk.Button(head, text="HEAD TO HEAD  (H)", command=self.toggle_view, bg=BG, fg=ACCENT,
                                  activebackground=LINE, activeforeground=ACCENT, relief="flat",
                                  font=self._font("btn", 11), padx=10)
        self.view_btn._font_name = "btn"
        self.view_btn.pack(side="right", padx=(0, 8))
        self.coach_btn = tk.Button(head, text="COACH OFF  (C)", bg=BG, fg=ACCENT, relief="flat",
                                   command=lambda: self.drv.coaching and self.drv.coaching.press(),
                                   activebackground=LINE, activeforeground=ACCENT, font=self._font("btn", 11), padx=10)
        self.coach_btn._font_name = "btn"
        self.coach_btn.pack(side="right", padx=(0, 8))
        table = tk.Frame(right, bg=PANEL)
        table.pack(fill="both", expand=True, padx=16, pady=(0, 12))
        self.table = table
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
        self._build_h2h(right)
        self._build_coach(right)

    def _build_coach(self, right):
        """The next corner and what to change there, big enough to catch at a glance."""
        f = self.coach_frame = tk.Frame(right, bg=PANEL)
        self.tip_box = tk.Frame(f, bg=BG)
        self.tip_box.pack(fill="x", padx=16)
        self.tip_where = self._label(self.tip_box, "mid", 16, anchor="w")
        self.tip_where.pack(fill="x", padx=16, pady=(12, 0))
        self.tip_title = self._label(self.tip_box, "tip", 34, anchor="w", justify="left", wraplength=600)
        self.tip_title.pack(fill="x", padx=16)
        self.tip_why = self._label(self.tip_box, "why", 15, weight="normal", anchor="nw", justify="left", wraplength=600)
        self.tip_why.pack(fill="x", padx=16, pady=(2, 14))
        self.work_cap = self._label(f, "cap", 11, DIM, anchor="w")
        self.work_cap.pack(fill="x", padx=16, pady=(12, 0))
        self.work = []
        for _ in range(3):
            t = self._label(f, "rowsm", 14, TEXT, anchor="w", justify="left", wraplength=640)
            t.pack(fill="x", padx=16, pady=(4, 0))
            self.work.append(t)
        self.coach_note = self._label(f, "small", 11, DIM, "normal", anchor="w", justify="left", wraplength=640)
        self.coach_note.pack(fill="x", padx=16, pady=(10, 12), side="bottom")

    def _coach(self, u):
        c = u.get("coach") or {}
        self.board_title.config(text="LIVE COACH")
        nxt = c.get("next") if u.get("on_track") else None
        cue = nxt and nxt["cue"]
        bg, fg = (ACCENT, BG) if cue else (BG, TEXT)
        for w in (self.tip_box, self.tip_where, self.tip_title, self.tip_why):
            w.config(bg=bg)
        for w in (self.tip_where, self.tip_title, self.tip_why):
            w.config(fg=fg)
        if nxt:
            self.tip_where.config(text=f"NEXT: {nxt['n']}  in {nxt['dist']} m")
            self.tip_title.config(text=cue["title"] if cue else "GOOD HERE" if c.get("laps", 0) >= 3 else "LEARNING")
            self.tip_why.config(text=f"{cue['why']} You lose about {cue['loss']:.2f}s here." if cue else "Same again." if c.get("laps", 0) >= 3 else c.get("status") or "")
        else:
            self.tip_where.config(text="")
            self.tip_title.config(text="READY" if c.get("ready") else "SET A CLEAN LAP")
            self.tip_why.config(text=(c.get("status") or "Tips show as you drive.") if c.get("ready")
                                else "Out lap, then one clean lap to compare with. Tips start three laps later.")
        work = c.get("work") or []
        self.work_cap.config(text="CORNERS TO WORK ON" if work else "")
        for lab, w in itertools.zip_longest(self.work, work):
            lab.config(text=f"{w['n']}   {w['title'].capitalize().replace('abs', 'ABS')}   +{w['loss']:.2f}s" if w else "")
        voice = ("No voice on this PC, so tips only show here." if not c.get("voice_ok") else
                 "Voice on (V)." if c.get("voice") else "Voice off (V).")
        if c.get("voice_ok") and not c.get("natural"):
            voice += " For the natural voice, see the README."
        self.coach_note.config(text=voice + " Coached from your own laps, on this PC only.")

    H2H_ROWS = (("best", "BEST TONIGHT"), ("gap", "GAP"), ("last", "LAST LAP"), ("avg", "CLEAN AVG"),
                ("spread", "SPREAD"), ("clean", "CLEAN LAPS"), ("pb", "ALL-TIME PB"),
                ("s0", "SECTOR 1"), ("s1", "SECTOR 2"), ("s2", "SECTOR 3"))

    def _build_h2h(self, right):
        """Head to head: up to four drivers side by side, then where the time is."""
        f = tk.Frame(right, bg=PANEL)
        self.h2h_frame = f
        cols = tk.Frame(f, bg=PANEL)
        cols.pack(fill="x", padx=16)
        self.h2h_grid = cols
        self.h2h_cols = []
        for i in range(4):
            cols.columnconfigure(i, weight=1, uniform="h")
            c = tk.Frame(cols, bg=BG, highlightbackground=LINE, highlightthickness=1)
            c.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 6, 0))
            bar = tk.Frame(c, bg=DIM, height=5)
            bar.pack(fill="x")
            name = self._label(c, "mid", 15, TEXT, anchor="w")
            name.pack(fill="x", padx=8, pady=(6, 0))
            where = self._label(c, "cap", 10, DIM, anchor="w")
            where.pack(fill="x", padx=8)
            grid = tk.Frame(c, bg=BG)
            grid.pack(fill="x", padx=8, pady=(4, 8))
            grid.columnconfigure(1, weight=1)
            vals = {}
            for j, (k, cap) in enumerate(self.H2H_ROWS):
                a = self._label(grid, "cap", 10, DIM, anchor="w")
                a.config(text=cap)
                a.grid(row=j, column=0, sticky="w")
                v = self._label(grid, "rowsm", 13, TEXT, anchor="e")
                v.grid(row=j, column=1, sticky="e")
                vals[k] = v
            self.h2h_cols.append({"frame": c, "bar": bar, "name": name, "where": where, "vals": vals})
        self.h2h_text = self._label(f, "small", 12, DIM, "normal", wraplength=900, justify="left", anchor="w")
        self.h2h_text.pack(fill="x", padx=16, pady=(10, 12))

    def _resized(self, event):
        if event.widget is not self.root:
            return
        scale = max(0.6, min(2.5, event.height / 720))
        if abs(scale - self._scale) < 0.05:
            return
        self._scale = scale
        for w in self.root.winfo_children():
            self._rescale(w, scale)
        side = max(240, int(event.width * 6 / 11) - 90)          # the right hand panel
        for w in (self.tip_title, self.tip_why, *self.work, self.coach_note):
            w.config(wraplength=side)

    def _rescale(self, w, scale):
        name = getattr(w, "_font_name", None)
        if name and name in self.fonts:
            size, weight = self.fonts[name]
            w.config(font=("Segoe UI", max(8, int(size * scale)), weight))
        for c in w.winfo_children():
            self._rescale(c, scale)

    # ---------------------------------------------------------- updates
    def toggle_view(self):
        views = ["board", "h2h"] + (["coach"] if self.was_on else [])
        self.show_view(views[(views.index(self.view) + 1) % len(views)] if self.view in views else "board")

    def show_view(self, view):
        if self.view == "coach":
            self.coach_frame.pack_forget()
            self.show_board()
        if view == "coach":
            if self.view == "h2h":
                self.show_view("board")
            self.view = view
            self.period_btn.pack_forget()
            self.table.pack_forget()
            self.board_note.pack_forget()
            self.coach_frame.pack(fill="both", expand=True, pady=(0, 4))
            self.refresh(once=True)
            return
        self.view = view
        if self.view == "h2h":
            self.period_btn.pack_forget()
            self.table.pack_forget()
            self.board_note.pack_forget()
            self.h2h_frame.pack(fill="both", expand=True, pady=(0, 4))
            self.body.columnconfigure(0, weight=3, uniform="c")
            self.body.columnconfigure(1, weight=8, uniform="c")
        else:
            self.h2h_frame.pack_forget()
            self.show_board()
            self.body.columnconfigure(0, weight=5, uniform="c")
            self.body.columnconfigure(1, weight=6, uniform="c")
        self.refresh(once=True)

    def show_board(self):
        self.period_btn.pack(side="right", before=self.view_btn)
        self.table.pack(fill="both", expand=True, padx=16, pady=(0, 12))
        self.board_note.pack(anchor="w", padx=16, pady=(0, 12))

    def toggle_period(self):
        self.period = "all" if self.period == "night" else "night"
        self.refresh(once=True)

    def refresh(self, once=False):
        try:
            self._live(self.drv.ui)
            on = bool((self.drv.ui.get("coach") or {}).get("on"))
            self.coach_btn.config(text="COACH ON  (C)" if on else "COACH OFF  (C)", fg=GREEN if on else ACCENT)
            if on != self.was_on:             # show the coach when it's switched on; H goes back to the board
                self.was_on = on
                if on or self.view == "coach":
                    self.show_view("coach" if on else "board")
                return self.root.after(REFRESH_MS, self.refresh) if not once else None
            if self.view == "coach":
                self.view_btn.config(text="LEADERBOARD  (H)")
                self._coach(self.drv.ui)
            elif self.view == "h2h":
                self._h2h(self.drv.ui)
            else:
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
        self.view_btn.config(text="HEAD TO HEAD  (H)")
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

    def pick_h2h(self, u):
        """The head to head for this driver's track, from the host's snapshot."""
        snap = (self.sender.board or {}).get("snapshot") or {}
        lst = [h for h in snap.get("h2h") or [] if isinstance(h, dict) and h.get("drivers")]
        tid = u.get("track_id")
        mine = lambda h: any(d.get("name") == self.me for d in h["drivers"])
        for test in (lambda h: h.get("track_id") == tid and mine(h), lambda h: h.get("track_id") == tid,
                     lambda h: mine(h), lambda h: True):
            for h in lst:
                if test(h):
                    return h
        return None

    def _h2h(self, u):
        self.view_btn.config(text="LEADERBOARD  (H)")
        h = self.pick_h2h(u)
        if not h:
            self.board_title.config(text="HEAD TO HEAD")
            for c in self.h2h_cols:
                c["frame"].grid_remove()
            self.h2h_text.config(text="Head to head appears when two or more drivers are on the same track in "
                                      "the same class, or have clean laps there tonight." if not self.sender.dry_run
                                 else "Dry run: the leaderboard isn't fetched.")
            return
        live = "on track now" if h.get("mode") == "live" else "tonight"
        self.board_title.config(text=f"HEAD TO HEAD · {h.get('track')} · {h.get('class')} · {live}")
        ds = h["drivers"][:4]
        for i, c in enumerate(self.h2h_cols):
            self.h2h_grid.columnconfigure(i, weight=1 if i < len(ds) else 0,   # share the width out
                                          uniform="h" if i < len(ds) else "")
            if i >= len(ds):
                c["frame"].grid_remove()
                continue
            d = ds[i]
            c["frame"].grid()
            c["bar"].config(bg=d.get("colour") or DIM)
            c["name"].config(text=str(d.get("name", "")).upper(), fg=ACCENT if d.get("name") == self.me else TEXT)
            c["where"].config(text="FROM HOME" if d.get("where") == "home" else "SHED RIG")
            gap = d.get("gap")
            v = c["vals"]
            v["best"].config(text=d.get("best") or "--", fg=PURPLE if gap == 0 else TEXT)
            v["gap"].config(text="--" if gap is None else "FASTEST" if gap == 0 else f"+{gap:.3f}")
            v["last"].config(text=d.get("last") or "--", fg=TEXT if d.get("last_clean") else ORANGE)
            v["avg"].config(text=d.get("avg") or "--")
            v["spread"].config(text="--" if d.get("spread") is None else f"{d['spread']:.3f}")
            v["clean"].config(text=f"{d.get('clean', 0)}/{d.get('laps', 0)}")
            v["pb"].config(text=(d.get("pb") or "--") + (f"  P{d['pos']}" if d.get("pos") else ""))
            for k in range(3):
                s = (d.get("sectors") or [None] * 3)[k]
                king = (d.get("kings") or [False] * 3)[k]
                v[f"s{k}"].config(text="--" if s is None else f"{s:.3f}", fg=PURPLE if king else TEXT)
        lines = []
        for a in h.get("analysis") or []:
            lines.append(str(a.get("summary", "")))
            cs = a.get("corners") or []
            if cs:
                lines.append("   " + "   ".join(f"{c['n']} +{c['dt']:.3f} {c['why']}" for c in cs))
        self.h2h_text.config(text="\n".join(lines))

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
