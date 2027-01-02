"""From a link, or a song's name, to a song that has its lyrics and a place on the map, with one question.

The steps run one after the other as background tasks (_go_through); each keeps what it has done, so a path that was
stopped goes on from there the next time. The Map page shows which step it is at."""
import tkinter as tk
from tkinter import messagebox, ttk

from .. import download as dl
from .. import importers, lyrics
from ..songmap import parts
from .song_map import NO_FFMPEG, SHORT, TITLE, _mb

ASKS_LRCLIB = "it is sent the artist and title of each"


def _minutes(songs):
    """How long looking for the lyrics of so many songs takes."""
    minutes = songs * (lyrics.PAUSE + 0.7) / 60
    return "a minute" if minutes < 1.5 else f"{round(minutes)} minutes" if minutes < 90 else f"{minutes / 60:.1f} hours"


class GetMusic:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    _path = None         # which step is running: "songs", "lyrics" or "map"
    _path_window = None  # the question, while it is open

    # ---- one thing after the other ----
    def _go_through(self, steps, end, last=True):
        """Run steps (which, label, fn(lib, job), can it be cancelled) one after the other, then end(what the last one
        returned). One that returns None was cancelled: end(None). After an error, which is shown, nothing follows."""
        if not steps:
            self._page_news()
            return end(last)
        (which, label, work, cancellable), *rest = steps

        def done(result):
            if result is None:
                self._page_news()
                return end(None)
            return self._go_through(rest, end, result)

        self.run_bg(label, work, done, cancellable=cancellable)
        return self._path_at(which)

    def _path_at(self, which):
        self._path = which
        self._page_news()

    def path_now(self):
        """(which step is running, how far it is); None without one."""
        if not self.busy or self._path is None:
            return None
        done, total = self._progress_now or (0, 0)
        if self._path != "map":
            return self._path, f"{done:,} of {total:,}" if total else "working..."
        word = SHORT.get(self._progress_label, "working...")
        return self._path, f"{word} {100 * done // total}%" if total else word

    def _page_news(self):
        page = self.pages["map"]
        if page.on_screen():
            page.show_steps()
            page.draw_soon()

    def _path_goes(self):
        """The progress bar moved."""
        now, page = self.path_now(), self.pages["map"]
        if now and page.on_screen():
            page.step_goes(*now)

    # ---- the box on the Map page ----
    def get_music(self, text):
        """A link or "Artist - Title": look up what it is, and ask what to do with it."""
        if self.busy:
            return messagebox.showinfo("Busy", "Another task is still running.")
        self.run_bg("Looking it up", lambda lib, job: importers.look_up(lib, text), self._ask_path)
        return self._path_at("songs")

    def make_map(self):
        """The third step, or Library > Make or update the map."""
        if self.busy:
            return messagebox.showinfo("Busy", "Another task is still running.")
        if not parts.has_ffmpeg():
            return messagebox.showinfo(TITLE, NO_FFMPEG)
        return self._ask_path(None)

    def _ask_path(self, found):
        """What will happen with the songs found, or with all songs (None): whatever goes online or is large is said here,
        and nothing happens before the yes."""
        if self._path_window is not None:
            self._path_window.destroy()
        songs = len(found["tracks"]) if found else 0
        missing = songs - found["have"] if found else 0
        there = (parts.folder(self.db_path) / "map.json").is_file()
        win = self._path_window = self._toplevel("Get this music" if found else TITLE, "600x400", (False, False))
        win.bind("<Destroy>", lambda e: setattr(self, "_path_window", None) if e.widget is win else None)
        win.bind("<Escape>", lambda e: win.destroy())
        dest = tk.StringVar(value=self.lib.get_setting("download_dir") or "")
        place = tk.StringVar(value=dest.get() or "(you will be asked for a folder)")
        left = lyrics.counts(self.lib)["left"]
        words = tk.BooleanVar(value=self.lib.get_setting(lyrics.ONLINE) != "0" if found else False)
        on_map = tk.BooleanVar(value=not found or parts.has_ffmpeg())
        by_lyrics = tk.BooleanVar(value=self._by_lyrics())
        afresh = tk.BooleanVar(value=False)
        keeps_up = tk.BooleanVar(value=self.lib.get_setting("map_keeps_up") != "0")
        fetching = tk.StringVar()

        def text(said, style="TLabel", **pad):
            ttk.Label(win, text=said, wraplength=568, justify="left", style=style).pack(anchor="w", padx=14, **pad)

        def tick(said, variable):
            box = ttk.Checkbutton(win, text=said, variable=variable, command=say_size)
            box.pack(anchor="w", padx=14, pady=2)
            return box

        def say_size():
            size = parts.to_fetch(self.db_path, by_lyrics.get()) if on_map.get() else 0
            fetching.set(f"The map needs about {_mb(size)} of models, downloaded once." if size else "")

        if found:
            ttk.Label(win, text=found["name"], wraplength=568, font=("Segoe UI", 12, "bold")).pack(
                anchor="w", padx=14, pady=(12, 4))
            one = songs == 1
            if not missing:
                text("You have it already." if one else f"{songs:,} songs, and you have them all.", pady=(0, 8))
            else:
                text(("It" if one else f"{songs:,} songs." + (f" You have {found['have']:,} of them; the other {missing:,}"
                                                            if found["have"] else " They"))
                     + " will be downloaded from YouTube as tagged mp3 into:", pady=(0, 2))
                row = ttk.Frame(win)
                row.pack(fill="x", padx=14, pady=(0, 2))

                def change():
                    if self._ask_dest():
                        dest.set(self.lib.get_setting("download_dir"))
                        place.set(dest.get())

                ttk.Button(row, text="Change...", style="Side.TButton", command=change).pack(side="right", padx=(8, 0))
                ttk.Label(row, textvariable=place, style="Dim.TLabel").pack(side="left")
                if missing > dl.LARGE_DOWNLOAD:
                    text(f"That can take hours and roughly {missing * 6 / 1024:.0f} GB. You can cancel at any time; what is "
                         "done is kept.", pady=(2, 0))
            ttk.Frame(win, height=8).pack()
            tick(f"Get the lyrics from lrclib.net ({ASKS_LRCLIB} song)", words)
            if parts.has_ffmpeg():
                tick(("Put it" if one else "Put them") + " on the map" if there else "Make a map of all my songs", on_map)
        else:
            text("Your songs as stars: the ones that sound alike are close together, and a click plays them.", pady=(12, 6))
            text("musiclib listens to a little of each song, in the background and at the lowest priority: thousands of "
                 "songs take a while. You can cancel; it goes on from there the next time. Nothing about your music leaves "
                 "this computer.", pady=(0, 8))
            if left:
                tick(f"First look for the lyrics of {left:,} songs at lrclib.net: about {_minutes(left)}\n"
                     f"({ASKS_LRCLIB} song)", words)
            tick("Also a map by what the lyrics are about", by_lyrics)
            if there:
                tick("Arrange the whole map afresh: takes a minute or more, and the stars move.\n"
                     "Otherwise new songs are put beside the ones they are most like", afresh)
        tick("Keep the map up to date: whatever I download later gets there by itself", keeps_up)
        ttk.Label(win, textvariable=fetching).pack(anchor="w", padx=14, pady=(8, 2))
        if parts.models_wanted(self.db_path, parts.uses(True)):
            text(parts.LICENCES, "Dim.TLabel", pady=(2, 4))

        def go():
            if missing and not dest.get():
                change()
                if not dest.get():
                    return
            self.lib.set_settings({"map_lyrics": "1" if by_lyrics.get() else "0",
                                   "map_keeps_up": "1" if keeps_up.get() else "0"})
            if words.get() and not self.lyrics_online.get():
                self.lyrics_online.set(True)
                self._toggle_lyrics_online()
            win.destroy()
            self._start_path(found, dest.get(), words.get(), on_map.get(), afresh.get())

        row = ttk.Frame(win)
        row.pack(side="bottom", fill="x", padx=14, pady=12)
        said = ("Get it" if songs == 1 else "Get them") if missing else "Go on" if found else \
            "Update my map" if there else "Make my map"
        ttk.Button(row, text=said, command=go, style="Accent.TButton").pack(side="right")
        ttk.Button(row, text="Not now", command=win.destroy).pack(side="right", padx=8)
        say_size()
        win.geometry("")  # as high as what is in it

    def _start_path(self, found, dest, with_lyrics, on_map, afresh=False):
        if self.busy:
            return messagebox.showinfo("Busy", "Another task is still running.")
        ids = importers.add_found(self.lib, found) if found else None
        steps, notes = self._path_steps(ids, with_lyrics, on_map, afresh)
        rows = []
        if found:
            self.pages["map"].got_it()
            rows = [r for r in (self._song_row(i) for i in ids) if dl.is_missing(r)]

        def end(result):
            self._path_over(result, ids, notes, on_map)

        if not rows:
            return self._go_through(steps, end)
        self._run_download("Downloading", rows, lambda rows: lambda lib, job: dl.download_missing(
            lib, dest, progress=job, failed_log=self.failed_log, rows=rows, on_count=job.count, cancel=job.cancel),
            then=lambda: self._go_through(steps, end))
        return self._path_at("songs")

    def _path_steps(self, ids, with_lyrics, on_map, afresh=False):
        """What follows the downloads, and a list that will have whatever there is to say about it at the end."""
        steps, notes = [], []
        if with_lyrics and not (self._lyrics_all and self._lyrics_all["running"]):  # one at a time at lrclib.net
            def look(lib, job):
                why = lyrics.look_for_all(lib, job.cancel, lambda done, total, found, row: job.count(done, total),
                                          only=None if ids is None else set(ids))
                if why not in (None, "stopped"):
                    notes.append(f"The lyrics ended early: {why}.")
                return None if why == "stopped" else True

            steps.append(("lyrics", "Looking for lyrics", look, True))
        if on_map:
            steps += self._map_steps(self._by_lyrics(), afresh)
        return steps, notes

    def _path_over(self, result, ids, notes, on_map):
        page = self.pages["map"]
        page.refresh()
        if result is None:
            return self.status.set("Stopped. What is done so far is kept, and the next time goes on from there.")
        said = ["Done."] if not on_map else [f"The map is ready, with {result:,} songs."]
        if on_map and result <= 0:
            said = [f"The map needs at least 20 songs with a file, and there are {-result}."]
            if ids is None:
                messagebox.showinfo(TITLE, said[0])
        elif ids:
            page.show_song(ids[0])
        elif on_map:
            self.set_view("map")
        return self.status.set(" ".join(said + notes))

    # ---- other downloads ----
    def download_all_missing(self):
        """The first step: choose from all songs without a file which to download."""
        rows = [r for r in self.lib.tracks() if dl.is_missing(r)]
        if not rows:
            return messagebox.showinfo("Download", "Every song in your library has a file. New ones come in through the box "
                                       "above: paste a link, or type Artist - Title.")
        rows = self.choose_tracks(rows)
        return self.download(rows) if rows else None

    def _after_download(self, rows):
        """If the map is to be kept up to date: what goes on after these songs were downloaded in any other way."""
        if self.lib.get_setting("map_keeps_up") != "1" or not (parts.folder(self.db_path) / "map.json").is_file() or \
                not parts.ready(self.db_path, self._by_lyrics()):
            return None
        ids = [r["id"] for r in rows]
        steps, notes = self._path_steps(ids, self.lyrics_online.get(), True)
        return lambda: self._go_through(steps, lambda result: self._path_over(result, ids, notes, True))

    def _song_row(self, track_id):
        return self.lib.conn.execute("SELECT * FROM tracks WHERE id=?", (track_id,)).fetchone()
