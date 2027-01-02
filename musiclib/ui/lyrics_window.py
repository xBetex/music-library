"""Lyrics in the app: the ones of the song playing, following the music, in the side panel and in a window; finding them;
and songs by their words."""
import os
import re
import sqlite3
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from .. import lyrics, theme
from ..db import Library
from . import placement
from .common import _fmt, _mmss
from .side_scroll import SideScroll
from .tooltip import tooltip

SIZE = (480, 620)
AHEAD = 0.15       # seconds a line shows before it is sung, to be read
HANDS_OFF = 5.0    # seconds the text stays where you scrolled it
PAD = 8            # empty lines around the text, so that its first and last lines can stand in the middle
STEP = 0.5         # seconds a press of the timing buttons moves the lines
READ_AFTER = 4000  # ms from the start, or from new songs, to reading the lyrics in their files
ASK = ("Look for lyrics online, at lrclib.net?\n\nIt is a free site that needs no account. musiclib sends it the artist and "
       "the title of the song, nothing else. The lyrics found are kept in your library; your music files are not changed.")
_IN_SEARCH = re.compile(r'(?<!-)\blyrics:\s*(?:"([^"]*)"?|(.*))', re.I)


class Lyrics:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    def _init_lyrics(self):
        self.lyrics = None      # the LyricsWindow, while it is open
        self.lyrics_tab = None  # the LyricsView in the side panel
        self._lyrics_asked = set()  # ids of the songs being looked for online just now
        self._lyrics_next = None    # the call for the next line, if it comes before the next _lyrics_tick
        self.lyrics_online = tk.BooleanVar(value=self.lib.get_setting(lyrics.ONLINE) == "1")
        self._lyrics_geometry = self.lib.get_setting("lyrics_window") or ""
        self._lyrics_reading = False  # the files are being read for lyrics
        self._lyrics_all = None       # the search for all songs, while it runs and after it (_lyrics_all_go)
        self._lyrics_all_win = None
        self._lyrics_quit = threading.Event()

    # ---- work on threads of their own: looking for lyrics takes long and must not keep downloads or scans waiting ----
    def _lyrics_thread(self, work):
        """Run work(lib) with a connection of its own. A library another task is writing to is waited for."""
        def run():
            try:
                lib = Library(self.db_path)
                try:
                    lib.conn.execute("PRAGMA busy_timeout=60000")
                    work(lib)
                finally:
                    lib.close()
            except Exception as exc:
                self.q.put(("trouble", self.errors.write("lyrics", exc)))

        threading.Thread(target=run, daemon=True, name="lyrics").start()

    def _read_lyrics_soon(self):
        """Read the lyrics in the files not read for them yet, quietly: the whole library the first time, then new files."""
        if not self._lyrics_reading:
            self._lyrics_reading = True
            self.after(READ_AFTER, self._read_lyrics)

    def _read_lyrics(self):
        todo = [] if self._closed else lyrics.unread(self.lib)
        if not todo:
            self._lyrics_reading = False
            return

        def work(lib):
            try:
                for at in range(0, len(todo), 100):
                    found = []
                    for tid, path in todo[at:at + 100]:
                        if self._lyrics_quit.is_set():
                            return
                        if os.path.exists(path):  # else its drive is not connected, or the file check will say it is gone
                            found.append((tid, path, lyrics.from_file(path)))
                            time.sleep(0.001)  # the window goes first
                    lyrics.save_read(lib, found)
            finally:
                self.q.put(("lyrics", "read", None, None))

        self._lyrics_thread(work)

    def _lyrics_look(self, row):
        """Look for the lyrics of this song online, if that is on and may bring something."""
        if row["id"] in self._lyrics_asked:  # for the tab, and now for the window too
            return True
        if not self.lyrics_online.get() or not lyrics.worth_looking(lyrics.get(self.lib, row["id"])):
            return False
        self._lyrics_asked.add(row["id"])

        def work(lib):
            said = "Something went wrong (Help > Error log)"
            try:
                lyrics.look(lib, row)
                said = None
            except (lyrics.SiteBusy, OSError) as exc:
                said = f"lrclib.net could not be asked: {exc}"
            finally:
                self.q.put(("lyrics", "song", row["id"], said))

        self._lyrics_thread(work)
        return True

    def _lyrics_news(self, what, value, said):
        """What those threads tell, in the window's own."""
        if what == "read":
            self._lyrics_reading = False
        elif what == "song":
            self._lyrics_asked.discard(value)
            for view in self._lyrics_views():
                if view.row is None or view.row["id"] != value or not view.winfo_viewable():
                    view.stale = True
                    continue
                view.show(view.row, look=False)
                if said:
                    view.note.set(said)
        elif what == "results":
            value.results(said)
        elif what == "all":
            self._lyrics_all.update(said)
            self._fill_lyrics_all()

    def _ask_lyrics_online(self, parent=None):
        """Is looking online on, or will you have it on now?"""
        if not self.lyrics_online.get() and messagebox.askyesno("Lyrics online", ASK, parent=parent or self):
            self.lyrics_online.set(True)
            self._toggle_lyrics_online()
        return self.lyrics_online.get()

    def _toggle_lyrics_online(self):
        self.lib.set_setting(lyrics.ONLINE, "1" if self.lyrics_online.get() else "0")
        self._lyrics_follow()

    # ---- the window ----
    def toggle_lyrics(self):
        self.lyrics.close() if self.lyrics else self.open_lyrics()

    def open_lyrics(self):
        if self.lyrics is None:
            self.lyrics = LyricsWindow(self)
            self.lyrics.view.show(self.player.current)

    def _lyrics_key(self, _event):
        """Ctrl+L, in any of the windows."""
        self.toggle_lyrics()
        return "break"

    def _build_lyrics_tab(self, parent):
        self.lyrics_tab = LyricsView(self, parent, small=True)
        self.lyrics_tab.pack(fill="both", expand=True)

    def _lyrics_views(self):
        return [v for v in (self.lyrics_tab, self.lyrics and self.lyrics.view) if v]

    def _lyrics_follow(self):
        """Another song, or other lyrics for it. What cannot be seen waits until it can."""
        for view in self._lyrics_views():
            view.stale = True
        self._lyrics_tick()

    def _lyrics_tick(self):
        """Four times a second, from the player's clock: the line sung, where lyrics are on screen. A line that starts before
        the next time is called for on its own, so that it is not late."""
        if self._lyrics_next is not None:
            self.after_cancel(self._lyrics_next)
            self._lyrics_next = None
        soon = None
        for view in self._lyrics_views():
            if view.winfo_viewable():
                if view.stale:
                    view.show(self.player.current)
                if view.lines:
                    left = view.follow(self.player.position())
                    if left is not None and left < .25 and not self.player.paused:
                        soon = left if soon is None else min(soon, left)
        if soon is not None:
            self._lyrics_next = self.after(max(1, int(soon * 1000) + 5), self._lyrics_line)

    def _lyrics_line(self):
        self._lyrics_next = None
        for view in self._lyrics_views():
            if view.lines and not view.stale and view.winfo_viewable():
                view.follow(self.player.position())

    def find_lyrics(self, row):
        """Choose, correct or type in the lyrics of a song."""
        return LyricsFinder(self, row)

    def _stop_lyrics(self):
        self._lyrics_quit.set()
        if self._lyrics_all:
            self._lyrics_all["stop"].set()

    # ---- songs by words of their lyrics ----
    def search_by_lyrics(self):
        """Library > Find songs by words of their lyrics."""
        self._to_songs()
        self.search.set("lyrics:")
        self.search_entry.focus_set()
        self.search_entry.icursor("end")
        n = len(lyrics.having(self.lib))
        self.status.set(f"Type words you remember after lyrics: in the search box. {n:,} songs have lyrics; "
                        "Library > Get lyrics for all songs... finds more")

    def _split_search(self, text):
        """(the search without it, what follows "lyrics:" in it). It needs no quotes when it comes last."""
        m = _IN_SEARCH.search(text)
        if not m:
            return text, ""
        words = m[1] if m[1] is not None else m[2]
        return f"{text[:m.start()]} {text[m.end():]}", words.strip()

    # ---- lyrics for all songs ----
    def lyrics_all_window(self):
        """Library > Get lyrics for all songs."""
        if self._lyrics_all_win is not None:
            return self._lyrics_all_win["win"].lift()
        win = self._toplevel("Lyrics for all songs", "560x330", (False, False))
        said, state = tk.StringVar(), tk.StringVar()
        ttk.Label(win, textvariable=said, wraplength=530, justify="left").pack(anchor="w", padx=14, pady=(12, 8))
        bar = ttk.Progressbar(win, length=530)
        bar.pack(padx=14, fill="x")
        ttk.Label(win, textvariable=state, style="Dim.TLabel", wraplength=530, justify="left").pack(
            anchor="w", padx=14, pady=(6, 0))
        row = ttk.Frame(win)
        row.pack(side="bottom", fill="x", padx=14, pady=12)
        go = ttk.Button(row, style="Accent.TButton", command=self._lyrics_all_go)
        go.pack(side="left")
        ttk.Button(row, text="Close", width=9, command=win.destroy).pack(side="right")
        self._lyrics_all_win = dict(win=win, said=said, state=state, bar=bar, go=go)

        def closed(event):
            if event.widget is win:
                self._lyrics_all_win = None

        win.bind("<Destroy>", closed)
        win.bind("<Escape>", lambda e: win.destroy())
        return self._fill_lyrics_all()

    def _lyrics_all_go(self):
        """Start looking, or stop."""
        job = self._lyrics_all
        if job and job["running"]:
            job["stop"].set()
            job["text"] = "Stopping..."
            return self._fill_lyrics_all()
        if self.path_now() and self._path == "lyrics":
            return self.status.set("musiclib is looking for lyrics already.")  # one at a time at lrclib.net
        if not self._ask_lyrics_online(self._lyrics_all_win and self._lyrics_all_win["win"]):
            return None
        stop = threading.Event()
        self._lyrics_all = dict(stop=stop, running=True, text="Starting...", done=0, total=0, told=False)
        tell = lambda said: self.q.put(("lyrics", "all", None, said))  # noqa: E731

        def work(lib):
            why, last = "something went wrong (Help > Error log)", {"found": 0}

            def each(done, total, found, row):
                last["found"] = found
                tell(dict(done=done, total=total, text=f"{done:,} of {total:,} looked for, {found:,} found"
                          + (f"\nNow: {_fmt(row)}" if row is not None else "")))

            try:
                why = lyrics.look_for_all(lib, stop, each)
            finally:
                tell(dict(running=False, text=f"{last['found']:,} found. " + (
                    "Every song was looked for." if why is None else
                    "Stopped. The next time goes on from here." if why == "stopped" else
                    f"Ended early: {why}. The next time goes on from here.")))

        self._lyrics_thread(work)
        return self._fill_lyrics_all()

    def _fill_lyrics_all(self):
        w, job = self._lyrics_all_win, self._lyrics_all
        if job and not job["running"] and not job["told"]:
            job["told"] = True
            self.status.set(f"Lyrics for all songs: {job['text']}")
        if w is None:
            return
        running = bool(job and job["running"])
        n = lyrics.counts(self.lib)
        minutes = n["left"] * (lyrics.PAUSE + 0.7) / 60
        long = "a minute" if minutes < 1.5 else f"{round(minutes)} minutes" if minutes < 90 else f"{minutes / 60:.1f} hours"
        w["said"].set(
            f"{n['lyrics']:,} of your {n['files']:,} songs with a file have lyrics, {n['timed']:,} of them with times, so that "
            f"they follow the music.\n\nmusiclib can look for {n['left']:,} songs at lrclib.net, the ones without lyrics first. "
            f"It sends the artist and title of one song at a time, with a pause after each, which takes about {long}. Meanwhile you can "
            "close this window, play music, download or scan. Stopping or quitting loses nothing: the next time goes on from "
            "there.")
        w["state"].set(job["text"] if job else "")
        w["bar"].configure(maximum=max(1, job["total"]) if job else 1, value=job["done"] if job else 0)
        w["go"].configure(text="Stop" if running else "Look for them", state="normal" if running or n["left"] else "disabled")


class LyricsView(ttk.Frame):
    """The lyrics of the song playing. With times, the line sung stands out in the middle and a click on one goes there,
    unless Auto-scroll is off for the song (`still`), which is for times that do not fit it.
    In its own window, and `small` in the side panel's Lyrics tab.

    It has no clock of its own: the app's looks after it (_lyrics_tick), and only while it can be seen."""

    def __init__(self, app, parent, small=False):
        super().__init__(parent)
        self.app, self.row, self.lines, self.now, self.shift = app, None, [], -1, 0.0
        self.still = False
        self.stale = True  # another song, or other lyrics: shown once it can be seen
        self._shown, self._hands_off, self._moving, self.font = None, 0.0, None, 10 if small else 13
        self.title, self.note, self.timing_text = tk.StringVar(), tk.StringVar(), tk.StringVar()
        edge = 0 if small else 14
        top = ttk.Frame(self, padding=(edge, 0 if small else 10, edge, 4))
        top.pack(fill="x")
        if not small:  # the player bar says it
            ttk.Label(top, textvariable=self.title, font=theme.FONT_BOLD, wraplength=440).pack(anchor="w")
        self.small, second = small, ttk.Frame(top)
        second.pack(fill="x")
        ttk.Label(second, textvariable=self.note, style="Dim.TLabel", wraplength=230 if small else 330).pack(side="left")
        if small:  # no empty line above the text: there is little room
            self.note.trace_add("write", lambda *a: top.pack(fill="x", before=bar) if self.note.get() else top.pack_forget())
        self.bar = bar = ttk.Frame(self, padding=(edge, 6, edge, 0 if small else 10))
        bar.pack(side="bottom", fill="x")
        self.find_btn = ttk.Button(bar, text="Find..." if small else "Find others...", style="Side.TButton", command=self.find)
        if small:
            self.find_btn.configure(width=7)  # there is little room
        self.find_btn.pack(side="left")
        self.timing = ttk.Frame(bar)
        for text, by, tip in (("−", -STEP, "The lines come too late: show them sooner"),
                              ("+", STEP, "The lines come too soon: show them later")):
            b = ttk.Button(self.timing, text=text, width=2 if small else 3, style="Side.TButton", command=lambda by=by: self.move(by))
            b.pack(side="left", padx=1)
            tooltip(b, tip, app)
        if not small:
            ttk.Label(self.timing, textvariable=self.timing_text, style="Dim.TLabel", width=6).pack(side="left", padx=4)
        else:
            b = ttk.Button(bar, text="⤢", width=3, style="Side.TButton", command=app.toggle_lyrics)
            b.pack(side="right")
            tooltip(b, "The lyrics in a window of their own (Ctrl+L)", app)
        self.auto = tk.BooleanVar(value=True)  # what its button shows: not `still`
        self.auto_btn = ttk.Checkbutton(bar if small else second, text="Auto-scroll", variable=self.auto, takefocus=False,
                                        style="Seg.TCheckbutton", command=self._auto_changed)
        tooltip(self.auto_btn, "Follow the song. Off: this song's lyrics stay still, for when their times do not fit it", app)
        self.online = online = ttk.Checkbutton(bar, text="Online" if small else "Look online", variable=app.lyrics_online,
                                               command=self._online)
        online.pack(side="right", padx=4 if small else 8)
        tooltip(online, "Look at lrclib.net when a song has no lyrics, or none with times", app)
        body = ttk.Frame(self)
        body.pack(fill="both", expand=True)
        self.text = tk.Text(body, wrap="word", borderwidth=0, highlightthickness=0, font=("Segoe UI", self.font), width=10, height=4,
                            padx=6 if small else 18, spacing1=3, spacing3=3, state="disabled", takefocus=False)
        sb = SideScroll(body, self._dragged, lambda: app.p)
        self.text.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)
        for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.text.bind(event, self._hand)
        self.text.bind("<ButtonRelease-1>", self._clicked)
        self.text.bind("<Configure>", lambda e: self.lines and self._middle(steps=1))
        self.text.bind("<Map>", lambda e: app.after_idle(app._lyrics_tick))  # its tab was chosen
        self.restyle()

    # ---- what it shows ----
    def show(self, row, look=True):
        """The lyrics of this song, unless they are there already."""
        app = self.app
        self.row, self.stale = row, False
        self.find_btn.configure(state="normal" if row is not None else "disabled")
        if row is None:
            return self._put("Lyrics", "Nothing is playing", "", [])
        have, path = lyrics.get(app.lib, row["id"]), row["local_path"]
        if path and (have is None or have["path"] != path):  # its file was not read yet
            text = lyrics.from_file(path)
            try:
                lyrics.save_read(app.lib, [(row["id"], path, text)])
                have = lyrics.get(app.lib, row["id"])
            except sqlite3.Error:  # the library is busy: it is read again the next time
                pass
            if have is None and text:
                have = dict(text=text, timed=bool(lyrics.parse(text)), source=lyrics.FILE, shift=0.0, still=0)
        looking = look and app._lyrics_look(row)
        text, source = (have["text"], have["source"]) if have else (None, "")
        lines = lyrics.parse(text) if text and have["timed"] else []
        note = {lyrics.FILE: "From its file", lyrics.LRCLIB: "From lrclib.net", lyrics.YOURS: "Yours"}.get(source, "")
        if source == lyrics.INSTRUMENTAL:
            text = "An instrumental: it has no words."
        elif source == lyrics.NONE:
            text = "You chose no lyrics for this song."
        elif not text:
            find, online = ("Find...", "Online") if self.small else ("Find others...", "Look online")
            text = "" if looking else (
                f"No lyrics were found for this song.\n\n\"{find}\" looks by another name, or takes them from you."
                if app.lyrics_online.get() else
                f"This song's file has no lyrics.\n\nTick \"{online}\" to look for them at lrclib.net.")
        elif not lines:
            note += ", without times"
        if self.small:
            note = ""
        if looking:
            note = (note + ". " if note else "") + "Looking at lrclib.net..."
        self.shift = have["shift"] if have else 0.0
        return self._put(_fmt(row), note, text, lines, bool(have and have["still"]))

    def _put(self, title, note, text, lines, still=False):
        self.title.set(title)
        self.note.set(note)
        if (title, text) != self._shown:
            self._shown, self.lines, self.now, self._hands_off = (title, text), lines, -1, 0.0
            t = self.text
            t.configure(state="normal")
            t.delete("1.0", "end")
            body = "\n" * PAD + "\n".join(words for _, words in lines) + "\n" * PAD if lines else text
            t.insert("end", body, "line")
            t.configure(state="disabled")
            t.yview_moveto(0)
            if lines and still:
                t.yview(f"{PAD + 1}.0")  # past the empty lines
        self._set_still(still)
        self.timing_text.set(f"{self.shift:+.1f} s" if self.shift else "")

    def _set_still(self, still):
        """Leave the lines where they are, with none of them standing out, or have them follow the song."""
        self.still = still
        self.auto.set(not still)
        self.text.configure(cursor="hand2" if self.lines and not still else "arrow")
        self.timing.pack_forget()
        self.auto_btn.pack_forget()
        if self.lines:
            self.auto_btn.pack(side="right", padx=4 if self.small else 0)  # first: in a narrow panel it keeps its place
            if not still:
                self.timing.pack(side="left", padx=(6, 0))
        if self.small:  # the buttons just fit, and lyrics with times are not looked for online
            self.online.pack_forget() if self.lines else self.online.pack(side="right", padx=4)
        if still:
            self.now = -1
            self.text.tag_remove("now", "1.0", "end")
            self.text.tag_remove("sung", "1.0", "end")
            if self._moving is not None:
                self.after_cancel(self._moving)
                self._moving = None

    def _auto_changed(self):
        still = not self.auto.get()
        try:
            lyrics.keep_still(self.app.lib, self.row["id"], still)
        except sqlite3.Error:
            self.auto.set(not self.still)
            return self.note.set("The library is busy: try that again in a moment")
        for view in self.app._lyrics_views():
            view.stale = view is not self
        self._hands_off = 0.0  # on again: to the line sung, at once
        self._set_still(still)
        return self.app._lyrics_tick()

    def restyle(self):
        p, t = self.app.p, self.text
        t.configure(bg=p["bg"], fg=p["fg"], selectbackground=p["select"], selectforeground=p["fg"])
        t.tag_configure("line", justify="center", foreground=p["fg"])
        t.tag_configure("sung", foreground=p["fg2"])
        t.tag_configure("now", foreground=p["accent"], font=("Segoe UI", self.font, "bold"))
        t.tag_raise("sel")

    # ---- following the song ----
    def follow(self, seconds):
        """Show the line sung at this time. Returns the seconds until the next one, or None."""
        if self.still:
            return None
        at = seconds - self.shift + AHEAD
        n = now = lyrics.line_at(self.lines, at)
        while now > 0 and not self.lines[now][1]:
            now -= 1  # a break: the line before it stays
        if now != self.now:
            self.now = now
            self.text.tag_remove("now", "1.0", "end")
            self.text.tag_remove("sung", "1.0", "end")
            if now >= 0:
                line = now + 1 + PAD
                self.text.tag_add("sung", "1.0", f"{line}.0")
                self.text.tag_add("now", f"{line}.0", f"{line}.end")
            self._middle()
        elif self._hands_off and time.monotonic() > self._hands_off:
            self._middle()
        return self.lines[n + 1][0] - at if n + 1 < len(self.lines) else None

    def _middle(self, steps=6):
        """Bring the line sung to the middle, smoothly."""
        if self._moving is not None:
            self.after_cancel(self._moving)
            self._moving = None
        if self.still or time.monotonic() < self._hands_off:
            return
        self._hands_off = 0.0
        high = self._pixels("end")
        if not high:
            return
        line = self._pixels(f"{max(self.now, 0) + 1 + PAD}.0")
        goal = max(0.0, (line - self.text.winfo_height() / 2 + 16) / high)
        here = self.text.yview()[0]
        self.text.yview_moveto(goal if steps <= 1 else here + (goal - here) / 2.2)
        if steps > 1:
            self._moving = self.after(25, lambda: self._middle(steps - 1))

    def _pixels(self, index):
        n = self.text.count("1.0", index, "ypixels")  # a tuple, or a number since Python 3.13
        return (n[0] if isinstance(n, tuple) else n) or 0

    def _hand(self, _event=None):
        if self.lines:
            self._hands_off = time.monotonic() + HANDS_OFF

    def _dragged(self, *args):
        self._hand()
        self.text.yview(*args)

    def _clicked(self, event):
        if not self.lines or self.still or self.text.tag_ranges("sel"):  # marked, to copy
            return
        n = int(self.text.index(f"@{event.x},{event.y}").split(".")[0]) - 1 - PAD
        if 0 <= n < len(self.lines) and self.lines[n][1]:
            self._hands_off = 0.0
            self.app.player.seek(max(0.0, self.lines[n][0] + self.shift))

    def move(self, by):
        """Have the lines of this song come sooner or later."""
        to = round(self.shift + by, 1)
        try:
            lyrics.shift(self.app.lib, self.row["id"], to)
        except sqlite3.Error:
            return self.note.set("The library is busy: try that again in a moment")
        self.shift = to
        for view in self.app._lyrics_views():
            view.stale = view is not self
        return self.timing_text.set(f"{to:+.1f} s" if to else "")

    # ---- its buttons ----
    def find(self):
        if self.row is not None:
            self.app.find_lyrics(self.row)

    def _online(self):
        if self.app.lyrics_online.get():  # just ticked: say first what that means
            self.app.lyrics_online.set(False)
            self.app._ask_lyrics_online(self)
        else:
            self.app._toggle_lyrics_online()


class LyricsWindow:
    """The lyrics in a window of their own, which can stay on top of the others."""

    def __init__(self, app):
        self.app = app
        self.win = win = tk.Toplevel(app)  # not App._toplevel: those hide with the big window, and the mini player hides it
        win.withdraw()
        win.title("Lyrics")
        win.minsize(440, 260)
        self.view = LyricsView(app, win)
        self.view.pack(fill="both", expand=True)
        self.top = tk.BooleanVar(value=app.lib.get_setting("lyrics_on_top") == "1")
        ttk.Checkbutton(self.view.bar, text="On top", variable=self.top, command=self._keep_on_top).pack(side="right")
        area = lambda x, y: placement.work_area_at(app, x, y)  # noqa: E731
        win.geometry(placement.fit_geometry(app._lyrics_geometry, area, (440, 260)) or f"{SIZE[0]}x{SIZE[1]}")
        self.restyle()
        self._keep_on_top(save=False)
        win.bind("<Escape>", lambda e: self.close())
        win.bind("<space>", self._space)
        win.bind("<Configure>", self._moved)
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.deiconify()

    def restyle(self):
        self.win.configure(bg=self.app.p["bg"])
        self.view.restyle()
        theme.title_bar(self.win, self.app.p)

    def _keep_on_top(self, save=True):
        self.win.attributes("-topmost", self.top.get())
        if save:
            self.app.lib.set_setting("lyrics_on_top", "1" if self.top.get() else "0")

    def _space(self, _event):
        self.app.toggle_play()
        return "break"

    def _moved(self, event):
        if event.widget is self.win and self.win.state() == "normal":
            self.app._lyrics_geometry = self.win.geometry()

    def close(self):
        self.app.lyrics = None
        self.win.destroy()


class LyricsFinder:
    """Find, correct or type in the lyrics of one song."""

    def __init__(self, app, row):
        self.app, self.row, self.items, self.chosen, self.busy = app, row, [], None, False
        self.win = win = app._toplevel(f"Lyrics of {_fmt(row)}", "920x560")
        if app.lyrics:
            win.transient(app.lyrics.win)
            theme.title_bar(win, app.p)  # its window is made anew, with a white title bar
        artist, title = lyrics.query_of(row)
        self.artist, self.title, self.note = tk.StringVar(value=artist), tk.StringVar(value=title), tk.StringVar()
        top = ttk.Frame(win, padding=(12, 10, 12, 4))
        top.pack(fill="x")
        for text, var, width in (("Artist", self.artist, 26), ("Title", self.title, 34)):
            ttk.Label(top, text=text, style="Dim.TLabel").pack(side="left")
            box = ttk.Entry(top, textvariable=var, width=width)
            box.pack(side="left", padx=(4, 10))
            box.bind("<Return>", lambda e: self.search())
        self.go = ttk.Button(top, text="Search online", style="Side.TButton", command=self.search)
        self.go.pack(side="left")
        ttk.Label(win, textvariable=self.note, style="Dim.TLabel", wraplength=890).pack(anchor="w", padx=12)
        bar = ttk.Frame(win, padding=(12, 6, 12, 12))
        bar.pack(side="bottom", fill="x")
        ttk.Button(bar, text="Use these lyrics", style="Accent.TButton", command=self.use).pack(side="left")
        ttk.Button(bar, text="No lyrics for this song", style="Side.TButton", command=self.none).pack(side="left", padx=8)
        ttk.Button(bar, text="Cancel", width=9, command=win.destroy).pack(side="right")
        body = ttk.Frame(win, padding=(12, 4))
        body.pack(fill="both", expand=True)
        right = ttk.Frame(body)
        right.pack(side="right", fill="both", expand=True, padx=(10, 0))
        ttk.Label(right, text="Correct the text here, or paste your own", style="Dim.TLabel").pack(anchor="w")
        p = app.p
        self.text = tk.Text(right, wrap="word", width=36, borderwidth=0, highlightthickness=1, highlightbackground=p["border"],
                            bg=p["field"], fg=p["fg"], insertbackground=p["fg"], padx=8, pady=6, undo=True)
        sb = SideScroll(right, self.text.yview, lambda: app.p)
        self.text.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)
        self.tree = tv = ttk.Treeview(body, columns=("name", "album", "length", "kind"), show="headings", selectmode="browse")
        for c, heading, width in (("name", "Song", 210), ("album", "Album", 110), ("length", "Length", 95), ("kind", "Lyrics", 80)):
            tv.heading(c, text=heading, anchor="w")
            tv.column(c, width=width, stretch=c in ("name", "album"))
        tv.pack(side="left", fill="both", expand=True)
        tv.bind("<<TreeviewSelect>>", self._pick)
        win.bind("<Escape>", lambda e: win.destroy())
        have = lyrics.get(app.lib, row["id"])
        inside = lyrics.from_file(row["local_path"]) if row["local_path"] else None
        self.mine = []
        if have and have["text"] and have["text"] != inside:
            self.mine.append(dict(name="The ones in use now", text=have["text"], source=have["source"]))
        if inside:
            self.mine.append(dict(name="The ones in its file", text=inside, source=lyrics.FILE))
        self._fill([])
        if app.lyrics_online.get():
            self.search()
        else:
            self.note.set("Search online looks at lrclib.net. That is off now: musiclib asks before it starts.")

    def search(self):
        if self.busy or not self.app._ask_lyrics_online(self.win):
            return
        artist, title, length = self.artist.get(), self.title.get(), self.row["duration"]
        if not title.strip():
            return self.note.set("Type a title to look for")
        self.busy = True
        self.go.configure(state="disabled")
        self.note.set("Looking at lrclib.net...")

        def work(_lib):
            found = "Something went wrong (Help > Error log)"
            try:
                found = [r for r in lyrics.search(artist, title) if r["words"].strip()]
                found.sort(key=lambda r: (bool(length) and abs((r["duration"] or 0) - length) > lyrics.SAME_LENGTH,
                                          not lyrics.parse(r["text"])))
            except (lyrics.SiteBusy, OSError) as exc:
                found = f"lrclib.net could not be asked: {exc}"
            finally:
                self.app.q.put(("lyrics", "results", self, found))

        return self.app._lyrics_thread(work)

    def results(self, found):
        if not self.win.winfo_exists():
            return
        self.busy = False
        self.go.configure(state="normal")
        if isinstance(found, str):
            return self.note.set(found)
        self._fill(found)
        length = f" ({_mmss(self.row['duration'])})" if self.row["duration"] else ""
        return self.note.set(f"{len(found)} found. The times fit best when the length is the one of your file{length}."
                             if found else "Nothing found. Try fewer words, or the title alone.")

    def _fill(self, found):
        self.items = self.mine + [dict(name=f"{r['artist']} - {r['title']}", album=r["album"], duration=r["duration"],
                                       text=r["text"], source=lyrics.LRCLIB) for r in found]
        tv, length = self.tree, self.row["duration"]
        tv.delete(*tv.get_children())
        for n, i in enumerate(self.items):
            its = i.get("duration")
            off = its - length if its and length else 0
            tv.insert("", "end", iid=str(n), values=(
                i["name"], i.get("album", ""), (_mmss(its) if its else "") + (f" ({off:+.0f} s)" if abs(off) >= 1 else ""),
                "with times" if lyrics.parse(i["text"]) else "text"))
        kept = next((n for n, i in enumerate(self.items) if i is self.chosen), None)
        if kept is not None or self.items and not self.text.get("1.0", "end").strip():
            tv.selection_set(str(kept or 0))

    def _pick(self, _event=None):
        sel = self.tree.selection()
        if sel and self.items[int(sel[0])] is not self.chosen:
            self.chosen = self.items[int(sel[0])]
            self.text.delete("1.0", "end")
            self.text.insert("1.0", lyrics.plain(self.chosen["text"]).strip("\n"))

    def use(self):
        typed, was = self.text.get("1.0", "end").strip(), self.chosen
        if not typed:
            self.note.set("There is no text to use")
        elif was and typed == lyrics.plain(was["text"]).strip():
            self._save(was["text"], was["source"])
        else:
            self._save(lyrics.edited(typed, was["text"]) if was else typed, lyrics.YOURS)

    def none(self):
        self._save(None, lyrics.NONE)

    def _save(self, text, source):
        try:
            lyrics.save(self.app.lib, self.row["id"], text, source)
        except sqlite3.Error:
            return self.note.set("The library is busy: try again in a moment")
        self.win.destroy()
        self.app.status.set(f"Lyrics of {_fmt(self.row)}: {'saved' if text else 'none, as you chose'}")
        return self.app._lyrics_follow()
