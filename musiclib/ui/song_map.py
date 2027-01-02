"""The map of your songs in the app: making it, playing from it, and the browser window for what Tk can't draw (the map in
3D, and the world inside a song). That window follows musiclib's player and steers it, but makes no sound of its own."""
import os
import threading
import time
import webbrowser
from tkinter import messagebox

from .. import browse, export
from .. import player as audio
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
    _map_pin = None      # does the small window stay on top? None where it can't
    _volume_kept = None  # the call that saves the volume set on the page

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
        """Play a song, and after it always the closest one not played yet; those mixed while shuffle is on."""
        now = self.player.current
        if now is not None and now["id"] == track_id and self.player.position() < 1.5:
            return True  # the second half of a double-click
        ids = self.pages["map"].walk_from(track_id)
        rows = [r for r in (self._song_row(i) for i in ids) if r is not None and r["local_path"]]
        if not rows or rows[0]["id"] != track_id:
            self.status.set("This song has no file any more. Update the map to take it off.")
            return False
        return self._start_queue(rows, 0)

    def play_similar(self, row):
        """This song, and then the ones that sound most like it. If it is playing already, it just plays on. Returns how many
        follow."""
        ids = self.pages["map"].similar_to(row["id"])
        if ids is None:
            self._not_on_map("Play similar songs", "This song is not on the map of your songs yet, and that is how "
                             "musiclib knows what sounds alike.")
            return 0
        rows = [r for r in (self._song_row(i) for i in ids) if r is not None and r["local_path"]]
        if not rows:
            self.status.set("Nothing on the map sounds like this song.")
            return 0
        now = self.player.current
        if now is not None and now["id"] == row["id"]:
            self.player.go_on_with(rows)
        elif not self._start_queue([row, *rows], 0):
            return 0
        self.status.set(f"{len(rows)} songs that sound like '{row['title']}' follow it")
        return len(rows)

    def _not_on_map(self, title, why):
        """Say so, and offer to change that."""
        if self.pages["map"].songs:
            question = f"{why}\n\nUpdate the map now?"
        else:
            question = "This needs the map of your songs, and there is no map yet.\n\nMake it now?"
        if messagebox.askyesno(title, question):
            self.make_map()

    # ---- finding songs on it ----
    def show_on_map(self, rows, called=None):
        """Turn the map to this song; of several, light up their stars. `called`: what they are."""
        page = self.pages["map"]
        page.read_map()
        there = [r["id"] for r in rows if r["id"] in page.index]
        if not there:
            return self._not_on_map("Show on the map", (
                "This song is" if len(rows) == 1 else "None of these songs is") + " on the map yet. It has the songs with a file.")
        self.set_view("map")
        if len(rows) == 1 and called is None:
            return page.show_song(there[0])
        return page.light_up([r["id"] for r in rows], called or "The songs you chose")

    def show_list_on_map(self, name, smart=None):
        self.show_on_map(export.playlist_rows(self.lib, name, smart), name)

    def show_groups_on_map(self, kind, keys):
        """Albums or folders."""
        groups = {key: browse.songs_of(self.lib, kind, key) for key in keys}
        rows = {r["id"]: r for songs in groups.values() for r in songs}
        first = browse.label(kind, keys[0], groups[keys[0]])
        if kind == "folder":
            first = os.path.basename(first) or first
        self.show_on_map(list(rows.values()), first + (f" and {len(keys) - 1} more" if len(keys) > 1 else ""))

    # ---- the browser window ----
    def _map_window(self, query="", **how):
        """Open it. `how`: see server.open_window."""
        from ..songmap import server

        here = parts.folder(self.db_path)
        if self._map_server is None:
            here.mkdir(exist_ok=True)
            self._map_server = server.MapServer(self.db_path, here / "map.json", now=self._map_now,
                                                on_wish=lambda wish: self.q.put(("map", wish))).start()
        self._map_pin = self._pinned() if os.name == "nt" else None
        self._map_server.tell_pages("close")  # one window of it is enough
        server.open_window(self._map_server.address + query, here / "browser", **how)

    def show_big_map(self):
        """The map in 3D, in a window of its own, at the star pointed out here, or else the one that plays."""
        if not (parts.folder(self.db_path) / "map.json").is_file():
            return self.make_map()
        page = self.pages["map"]
        self._map_window(f"?at={page.songs[page._pointed]['id']}" if page._pointed is not None else "")
        return self.status.set("The map is open in a window of its own. It has music for as long as musiclib runs.")

    def step_inside(self, small=False):
        """Into the world the song playing makes: over the whole screen, or in a small window. The song just plays on."""
        row = self.player.current
        if row is None:
            return self.status.set("Play a song first, then step inside it.")
        if not parts.has_ffmpeg():
            return messagebox.showinfo("Step inside", NO_FFMPEG.replace("The map", "musiclib", 1))
        if "numpy" in parts.packages_wanted(False):
            if self.busy:
                return messagebox.showinfo("Busy", "Another task is still running.")
            if messagebox.askyesno("Step inside", "The song turns into a world that moves with its beats. To "
                                   "find them, musiclib needs one more package, numpy "
                                   f"({_mb(parts.PACKAGES['numpy'])}).\n\nGet it now?"):
                self.run_bg("Installing numpy", lambda lib, job: parts.install_packages(False, ["numpy"]),
                            lambda _: self.step_inside(small))
            return None
        if time.monotonic() - self._stepped_at < 3:  # it is opening: the browser takes a moment
            return None
        self._stepped_at = time.monotonic()
        self.player.resume()
        if small:
            self._map_window(f"?inside={row['id']}&small", small=self._small_place())
            self._pin_inside()
            return self.status.set("Inside the song, in a small window. A double click there fills the screen.")
        self._map_window(f"?inside={row['id']}", whole_screen=True)
        return self.status.set("Stepping inside the song. Esc brings you back.")

    def _small_place(self):
        """Where the small window was the last time, and how large."""
        try:
            x, y, w, h = (int(v) for v in (self.lib.get_setting("inside_window") or "").split(","))
            return x, y, w, h
        except ValueError:
            return 60, 60, 480, 320

    def _inside_menu(self, event):
        """The two ways in, from a right click on the button."""
        m = self._new_menu()
        m.add_command(label="Step inside, over the whole screen", accelerator="Ctrl+I", command=self.step_inside)
        m.add_command(label="Step inside, in a small window", accelerator="Ctrl+Shift+I", command=lambda: self.step_inside(True))
        m.post(event.x_root, event.y_root)

    def _pinned(self):
        return self.lib.get_setting("inside_on_top", "1") == "1"

    def _pin_inside(self):
        """Have the small window stay on top of the others, or not. It may still be opening: that is waited for."""
        from ..songmap import server

        on = self._pinned()
        threading.Thread(target=lambda: server.keep_on_top(on), daemon=True).start()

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

    def _inside_key(self, event):
        """Ctrl+I, in any of the windows; with Shift, in a small one."""
        self.step_inside(small=bool(event.state & 0x1))
        return "break"

    def _map_now(self):
        """What the player does, for the pages, mostly on the server's thread: it only reads. Empty without a player:
        the page plays by itself then."""
        player = self.player
        if not audio.available():
            return {}
        from ..songmap.server import song_of

        row, state = player.current, player.state
        now = {"player": True, "id": None, "at": 0, "playing": False, "volume": round(player.volume, 3),
               "muted": player.muted, "shuffle": player.shuffle, "pin": self._map_pin}
        if row is not None:
            now.update(id=row["id"], at=round(player.position(), 3), playing=state == "playing", song=song_of(row))
        return now

    def _map_says(self, wish):
        """What was done on the page."""
        do, player = wish["do"], self.player
        if do == "toggle":
            self.toggle_play()
        elif do == "next":
            player.next()
        elif do == "previous":
            player.previous()
        elif do == "seek":
            player.seek(wish["to"])
        elif do == "similar":
            self._similar_inside()
        elif do == "shuffle":
            self._set_shuffle(not player.shuffle)
        elif do == "mute":
            self.toggle_mute()
        elif do == "volume":
            self.vol_var.set(wish["to"])
            self._volume_moved(wish["to"])
            if self._volume_kept is not None:
                self.after_cancel(self._volume_kept)
            self._volume_kept = self.after(800, self._save_volume)
        elif do == "front":
            self.show_window()
        elif do == "pin":
            self.lib.set_setting("inside_on_top", "0" if self._pinned() else "1")
            self._map_pin = self._pinned()
            self._pin_inside()
            self._map_follow()
        elif do == "place":
            self.lib.set_setting("inside_window", ",".join(str(v) for v in wish["spot"]))
        elif do == "play":
            self._play_on_map(wish["ids"])

    def _similar_inside(self):
        """"More like this" on the page. What there is to say about it is said there: no question in a window behind it."""
        row = self.player.current
        if row is None:
            return
        if self.pages["map"].similar_to(row["id"]) is None:
            said = "This song is not on the map yet, so musiclib can't tell what sounds like it"
        elif (count := self.play_similar(row)):
            said = f"{count} songs that sound like this follow" + (", mixed" if self.player.shuffle else "")
        else:
            said = "Nothing on the map sounds like this song"
        self._map_server.tell_pages("say", said)

    def _play_on_map(self, ids):
        """A star was clicked in the browser: that song, and then the others in this order."""
        now = self.player.current
        if now is not None and now["id"] == ids[0] and self.player.position() < 1.5:
            return  # the second half of a double-click
        rows = [r for r in (self._song_row(i) for i in ids) if r is not None and r["local_path"]]
        if rows and rows[0]["id"] == ids[0]:
            self._start_queue(rows, 0)
        else:
            self.status.set("This song has no file any more. Update the map to take it off.")

    def _map_follow(self, _state=None):
        """The player does something else: the pages do too, and the Map page shows which star it is."""
        if self._map_server is not None:
            self._map_server.tell_now()
        if self.pages["map"].on_screen():
            self.pages["map"].follow()

    def _stop_map(self):
        if self._map_server is not None:
            self._map_server.stop()
            self._map_server = None
