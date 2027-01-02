"""The map of your songs in the app: making it, playing from it, and the browser window for what Tk can't draw (the map in
3D, and the world inside a song), which takes the song over from the player and gives it back."""
import os
import time
import webbrowser
from tkinter import messagebox

from ..songmap import parts, work

TITLE = "Map of your songs"
NO_FFMPEG = ("The map listens to your songs with ffmpeg, and that is not installed (or not on the PATH).\n\n"
             "On Windows 11 or 10, open a terminal and run:\nwinget install Gyan.FFmpeg\n\nThen start musiclib again.")
SHORT = {"Installing what the map needs": "installing...", "Downloading the map's models (MB)": "fetching models",
         work.STAGES["hear"]: "listening", work.STAGES["read"]: "reading lyrics", work.STAGES["place"]: "placing",
         work.STAGES["afresh"]: "arranging"}


def _mb(size):
    return f"{max(1, round(size / 1e6))} MB"


class SongMap:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    _map_server = None
    _stepped_at = 0.0

    def open_map(self):
        """Library > Map of your songs: the Map page, which also makes the map."""
        self.set_view("map")

    # ---- making it ----
    def _by_lyrics(self):
        """Is there to be a map by lyrics too? As you chose, and otherwise as the map is now."""
        chosen = self.lib.get_setting("map_lyrics")
        return "lyrics" in self.pages["map"].read_map() if chosen is None else chosen == "1"

    def _map_steps(self, by_lyrics, afresh=False):
        """The steps (see GetMusic._go_through) from nothing, or from the map there is, to one with all songs. `afresh`: the
        songs on it do not stay where they are."""
        def install(lib, job):
            parts.install_packages(by_lyrics)
            return True

        def fetch(lib, job):
            try:
                parts.fetch(self.db_path, parts.uses(by_lyrics),
                            lambda done, total: job.count(done // 10**6, max(1, total // 10**6)), job.cancel.is_set)
            except parts.Cancelled:
                return None
            return True

        def stage(name):
            def do(lib, job):
                result = work.run(self.db_path, name, job.count, job.cancel.is_set)
                return None if job.cancel.is_set() else (result or 0)
            return "map", work.STAGES[name], do, True

        steps = []
        if parts.packages_wanted(by_lyrics):
            steps.append(("map", "Installing what the map needs", install, False))
        if parts.models_wanted(self.db_path, parts.uses(by_lyrics)):
            steps.append(("map", "Downloading the map's models (MB)", fetch, True))
        last = "afresh" if afresh else "place"
        return steps + [stage(name) for name in (("hear", "read", last) if by_lyrics else ("hear", last))]

    # ---- playing from it ----
    def play_from_map(self, track_id):
        """Play a song, and after it always the closest one not played yet."""
        now = self.player.current
        if now is not None and now["id"] == track_id and self.player.position() < 1.5:
            return True  # the second half of a double-click
        ids = self.pages["map"].walk_from(track_id)
        rows = [r for r in (self._song_row(i) for i in ids) if r is not None and r["local_path"]]
        if not rows or rows[0]["id"] != track_id:
            self.status.set("This song has no file any more. Update the map to take it off.")
            return False
        return self._start_queue(rows, 0, as_given=True)

    def play_similar(self, row):
        """This song, and then the ones that sound most like it. If it is playing already, it just plays on."""
        ids = self.pages["map"].similar_to(row["id"])
        if ids is None:
            there = bool(self.pages["map"].songs)
            if messagebox.askyesno("Play similar songs", (
                    "This song is not on the map of your songs yet, and that is how musiclib knows what sounds alike."
                    "\n\nUpdate the map now?" if there else
                    "musiclib knows what sounds alike from the map of your songs, and there is no map yet.\n\nMake it now?")):
                self.make_map()
            return None
        rows = [r for r in (self._song_row(i) for i in ids) if r is not None and r["local_path"]]
        if not rows:
            return self.status.set("Nothing on the map sounds like this song.")
        now = self.player.current
        if now is not None and now["id"] == row["id"]:
            self.player.go_on_with(rows)
        elif not self._start_queue([row, *rows], 0, as_given=True):
            return None
        return self.status.set(f"{len(rows)} songs that sound like '{row['title']}' follow it")

    # ---- the browser window ----
    def _map_window(self, query="", whole_screen=False):
        from ..songmap import server

        here = parts.folder(self.db_path)
        if self._map_server is None:
            here.mkdir(exist_ok=True)
            self._map_server = server.MapServer(
                self.db_path, here / "map.json", now=self._map_now,
                on_playing=lambda: self.q.put(("map", "playing", None)),
                on_heard=lambda track_id: self.q.put(("map", "heard", track_id)),
                on_back=lambda song: self.q.put(("map", "back", song))).start()
        self._map_server.tell_pages("close")  # one window of it is enough
        server.open_window(self._map_server.address + query, here / "browser", whole_screen)

    def show_big_map(self):
        """The map in 3D, in a window of its own."""
        if not (parts.folder(self.db_path) / "map.json").is_file():
            return self.make_map()
        self._map_window()
        return self.status.set("The map is open in a window of its own. It has music for as long as musiclib runs.")

    def step_inside(self):
        """Into the world the song playing makes, from where the song is. Esc there comes back here."""
        row = self.player.current
        if row is None:
            return self.status.set("Play a song first, then step inside it.")
        if not parts.has_ffmpeg():
            return messagebox.showinfo("Step inside", NO_FFMPEG.replace("The map", "musiclib", 1))
        if "numpy" in parts.packages_wanted(False):
            if self.busy:
                return messagebox.showinfo("Busy", "Another task is still running.")
            if messagebox.askyesno("Step inside", "The song turns into a full-screen world that moves with its beats. To "
                                   "find them, musiclib needs one more package, numpy "
                                   f"({_mb(parts.PACKAGES['numpy'])}).\n\nGet it now?"):
                self.run_bg("Installing numpy", lambda lib, job: parts.install_packages(False, ["numpy"]),
                            lambda _: self.step_inside())
            return None
        if time.monotonic() - self._stepped_at < 3:  # it is opening: the browser takes a moment
            return None
        self._stepped_at = time.monotonic()
        self._map_window(f"?inside={row['id']}", whole_screen=True)
        return self.status.set("Stepping inside the song. Esc brings you back.")

    def open_visitors(self):
        """Library > Your own cats: the folder for them, in the right place, and what is used of what is in it."""
        from ..songmap import server

        folder = parts.folder(self.db_path) / "visitors"
        folder.mkdir(parents=True, exist_ok=True)
        files = [f for f in folder.iterdir() if f.is_file()]
        used = len(server.videos_in(folder))
        other = len(files) - used
        said = f"{used} video{'' if used == 1 else 's'} here drift{'s' if used == 1 else ''} by inside a song (C calls them)."
        if other:
            said += f" {other} can't be used: only transparent .webm videos can."
        self.status.set(said if files else "Put transparent .webm videos here: they drift by inside a song, and C calls them.")
        try:
            if os.name == "nt":
                os.startfile(folder)
            else:
                webbrowser.open(folder.as_uri())
        except OSError as exc:
            messagebox.showerror("Your own cats", f"{folder}\n\n{exc}")

    def _inside_key(self, _event):
        """Ctrl+I, in any of the windows."""
        self.step_inside()
        return "break"

    def _map_now(self):
        """For the page that takes over, on the server's thread: it only reads the player."""
        row = self.player.current
        if row is None:
            return {}
        return {"id": row["id"], "at": round(self.player.position(), 2), "counted": self.player.counted}

    def _map_says(self, what, about):
        """The page started to play, a listen to one of its songs counts, or it gives the song back."""
        if what == "playing":
            self.player.pause()
        elif what == "back":
            self._take_back(about)
        else:
            row = self._song_row(about)
            if row is not None:
                self._play_counted(row)

    def _take_back(self, song):
        """Go on where the page left: the same song, or the one it had got to."""
        now = self.player.current
        if (now is None or now["id"] != song["id"]) and not self.play_from_map(song["id"]):
            return
        self.player.seek(song["at"])
        self.player.counted = self.player.counted or song["counted"]
        if song["playing"]:
            self.player.resume()
        else:
            self.player.pause()
        self.show_window()

    def _map_follow(self, state):
        """musiclib's own player started: the page's pauses. And the Map page shows which star it is."""
        if self._map_server is not None and state == "playing":
            self._map_server.pause_page()
        if self.pages["map"].on_screen():
            self.pages["map"].follow()

    def _stop_map(self):
        if self._map_server is not None:
            self._map_server.stop()
            self._map_server = None
