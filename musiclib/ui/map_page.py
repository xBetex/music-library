"""The Map page: a box that gets any song, what is done and what is left to do (songs, lyrics, map), and the stars.

A click on a star plays it in musiclib's own player, and the songs closest to it follow. The browser is only needed for the
world inside a song and for the full-screen map. The stars are a picture by songmap/sky.py, drawn again when something
changes: a page that is only looked at costs nothing."""
import json
import math
import time
import tkinter as tk
from tkinter import ttk

from .. import lyrics
from ..normalize import fold, has_words, search_words
from ..songmap import parts
from ..songmap.songs import similar, version_of
from .common import _fmt
from .text_fit import FitLabel
from .tooltip import tooltip

GET_HINT = "Paste a Spotify or YouTube link, or type Artist - Title"
SPACE, QUIET, TEXT, RING = "#07090f", "#8b93a5", "#efefef", "#ffffff"
WELCOME = ("Your songs as stars: the ones that sound alike are close together.\nClick one and it plays, and the songs "
           "around it follow.\n\nmusiclib listens to a little of each song, in the background. "
           "Nothing about\nyour music leaves this computer.")
COMING = "Your music is on its way, and the map appears here by itself.\nYou can go on listening meanwhile."
NAMES = 12  # of regions, at most
GLIDE_S = 0.7  # seconds the map takes to turn to another star
REST_MS = 150  # without moving: the stars are drawn sharply again


def _drawing():
    """What draws the stars, if numpy is there: the map's own parts bring it."""
    try:
        from ..songmap import sky
    except ImportError:
        return None
    return sky


class MapPage:
    """The page, with the calls the app makes on every page (see browse.BrowsePage)."""

    kind = "map"

    def __init__(self, app, bar_parent, body_parent):
        self.app = app
        self.songs, self.maps, self.index = [], {}, {}  # of map.json; index: track id -> which star
        self._stamp, self._words = None, []
        self.which = tk.StringVar(value="sound")
        self.yaw, self.pitch, self.zoom, self.pan = 0.5, 0.25, 1.0, [0.0, 0.0]
        self._moving = None  # the call for a sharp picture, while the map turns or comes closer
        self._counted = (None, None)  # what show_steps counted, and for which state of the library and the map
        self._seen = self._lit = self._image = self._after = self._drag = self._over = None
        self.bar = bar = ttk.Frame(bar_parent)
        self.filter = tk.StringVar()
        self.filter_entry = ttk.Entry(bar, textvariable=self.filter, width=24)
        self.filter_entry.pack(side="right")
        ttk.Label(bar, text="Find a star", style="Dim.TLabel").pack(side="right", padx=(0, 6))
        self.filter.trace_add("write", lambda *a: self._search())
        self.filter_entry.bind("<Return>", lambda e: self._play_found())

        self.frame = frame = ttk.Frame(body_parent)
        get = ttk.Frame(frame)
        get.pack(side="top", fill="x")
        ttk.Button(get, text="Get it", style="Accent.TButton", command=self._get).pack(side="right", padx=(6, 0))
        self.wish = tk.StringVar()
        self.wish_entry = ttk.Entry(get, textvariable=self.wish)
        self.wish_entry.pack(side="left", fill="x", expand=True)
        self.wish_entry.bind("<Return>", lambda e: self._get())
        for event in ("<FocusIn>", "<FocusOut>"):
            self.wish_entry.bind(event, self._hint)
        row = ttk.Frame(frame, padding=(0, 6, 0, 6))  # the three steps, each a button that does what is left of it
        row.pack(side="top", fill="x")
        self.steps = {}
        for i, (part, do, tip) in enumerate((
                ("songs", lambda: app.download_all_missing(), "Songs with a file. Click to download the ones without."),
                ("lyrics", lambda: app.lyrics_all_window(), "Songs with lyrics. Click to look for the others online."),
                ("map", lambda: app.make_map(), "Songs on the map. Click to put the others there too."))):
            if i:
                ttk.Label(row, text="›", style="Dim.TLabel").pack(side="left", padx=5)
            self.steps[part] = ttk.Button(row, style="Side.TButton", command=do, width=10)
            self.steps[part].pack(side="left", fill="x", expand=True)
            tooltip(self.steps[part], tip, app)

        below = ttk.Frame(frame, padding=(0, 6, 0, 0))
        below.pack(side="bottom", fill="x")
        self.kinds = ttk.Frame(below)
        for text, name in (("By sound", "sound"), ("By lyrics", "lyrics")):
            ttk.Radiobutton(self.kinds, text=text, value=name, variable=self.which, style="Seg.TRadiobutton",
                            takefocus=False, command=self._other_map).pack(side="left")
        self.kinds.pack(side="left")
        whole = ttk.Button(below, text="Full screen", style="Side.TButton", command=app.show_big_map)
        whole.pack(side="right", padx=(6, 0))
        tooltip(whole, "The map in 3D, in a window of its own: fly through your songs", app)
        ttk.Button(below, text="✦ Step inside", style="Side.TButton", command=app.step_inside).pack(side="right")
        self.follows = tk.BooleanVar(value=app.lib.get_setting("map_follow") != "0")
        keep = ttk.Checkbutton(below, text="Follow", variable=self.follows, takefocus=False, command=self._follow_changed)
        keep.pack(side="right", padx=(0, 10))
        tooltip(keep, "Turn to the star of the song that plays, each time another one starts", app)
        self._all = ttk.Button(below, text="Show all stars", style="Side.TButton", command=self.show_all)
        self.says = tk.StringVar()
        self._line = FitLabel(below, self.says, style="Dim.TLabel", anchor="center")
        self._line.pack(side="left", fill="x", expand=True, padx=8)

        self.sky = sky = tk.Canvas(frame, bg=SPACE, highlightthickness=0, width=100, height=100)
        sky.pack(side="top", fill="both", expand=True)
        self._welcome = ttk.Button(sky, text="Make my map", style="Accent.TButton", command=app.make_map)
        sky.bind("<Configure>", lambda e: self.draw_soon())
        sky.bind("<Map>", lambda e: self.draw_soon())  # what changed before the page was on screen was not drawn
        sky.bind("<ButtonPress-1>", self._press)
        sky.bind("<B1-Motion>", self._turn)
        sky.bind("<ButtonRelease-1>", self._release)
        sky.bind("<Motion>", self._hover)
        sky.bind("<Leave>", lambda e: self._point(None))
        sky.bind("<MouseWheel>", lambda e: self._wheel(e, e.delta))
        sky.bind("<Button-4>", lambda e: self._wheel(e, 120))  # Linux
        sky.bind("<Button-5>", lambda e: self._wheel(e, -120))
        self._hint()

    # ---- what the app calls ----
    def focus(self):
        """The page was opened: point out the song that is selected in the song list."""
        self.sky.focus_set()
        chosen = self.app.tree.selection()
        i = self.index.get(int(chosen[0])) if len(chosen) == 1 else None
        if i is not None and self._ready() and self._there[i]:
            self._pointed = i
            if self._followed is None or not self.follows.get():  # else the one that plays has the middle
                self.go_to(i, glide=False)
            self.draw_soon()

    def restyle(self):
        self._hint()

    def selected(self):
        return []

    def refresh(self):
        self.app.detail.set("")
        self.read_map()
        self.show_steps()
        self._turn_to_playing(glide=False)
        self.draw_soon()

    def follow(self):
        """Another song plays, or none."""
        self._say()
        self._turn_to_playing()
        self.draw_soon()

    def _turn_to_playing(self, glide=True):
        row = self.app.player.current
        now = row["id"] if row is not None and row["id"] in self.index else None
        if now == self._followed:
            return
        self._followed = now
        if now is not None and self.follows.get() and self._ready() and self._there[self.index[now]]:
            self._pointed = None
            self.go_to(self.index[now], closer=False, glide=glide)

    def _follow_changed(self):
        self.app.lib.set_setting("map_follow", "1" if self.follows.get() else "0")
        self._followed = None
        self._turn_to_playing()

    def on_screen(self):
        return bool(self.frame.winfo_ismapped())

    # ---- the box ----
    def _hint(self, event=None):
        """The grey words in the empty box."""
        entry, p = self.wish_entry, self.app.p
        typing = event is not None and event.type == tk.EventType.FocusIn
        if typing and self.wish.get() == GET_HINT:
            self.wish.set("")
        elif not typing and not self.wish.get():
            self.wish.set(GET_HINT)
        entry.configure(foreground=p["fg2"] if self.wish.get() == GET_HINT else p["fg"])

    def _get(self):
        text = "" if self.wish.get() == GET_HINT else self.wish.get().strip()
        if not text:
            return self.wish_entry.focus_set()
        return self.app.get_music(text)

    def got_it(self):
        """What was in the box is on its way."""
        self.wish.set("")
        self._hint()

    # ---- the steps ----
    def show_steps(self):
        lib, state = self.app.lib, (self.app._library_version(), self._stamp)
        if state != self._counted[0]:
            self._counted = state, (lyrics.counts(lib), lib.conn.execute(
                "SELECT COUNT(*) FROM tracks WHERE local_path IS NULL OR local_path=''").fetchone()[0], self.new_songs())
        n, missing, new = self._counted[1]
        said = {"songs": f"1 Songs: {n['files']:,}" + (f", {missing:,} to get" if missing else ""),
                "lyrics": f"2 Lyrics: {n['lyrics']:,}" + (f", {n['left']:,} to get" if n["left"] else ""),
                "map": f"3 Map: {len(self.songs):,}" + (f", {new:,} new" if new else "") if self.songs
                else "3 Map: not made yet"}
        now = self.app.path_now()
        for part, button in self.steps.items():
            button.configure(text=f"{said[part].split(':')[0]}: {now[1]}" if now and now[0] == part else said[part],
                             style="Now.TButton" if now and now[0] == part else "Side.TButton")

    def step_goes(self, part, text):
        """Only how far the running one is: this comes many times a second."""
        button = self.steps[part]
        button.configure(text=f"{button.cget('text').split(':')[0]}: {text}")

    def new_songs(self):
        """How many songs with a file have not been offered a place on the map."""
        from ..songmap.songs import LONGEST, SHORTEST

        ids = {r[0] for r in self.app.lib.conn.execute(
            "SELECT id FROM tracks WHERE local_path<>'' AND duration BETWEEN ? AND ?", (SHORTEST, LONGEST))}
        return len(ids - self.index.keys() - self._left_out)

    # ---- the map ----
    _left_out = frozenset()

    def read_map(self):
        """Read it, if it is not the one read last. Returns what kinds of map there are."""
        file = parts.folder(self.app.db_path) / "map.json"
        try:
            stamp = file.stat().st_mtime_ns
            if stamp == self._stamp:
                return self.maps
            made = json.loads(file.read_bytes())
            songs, maps = made["songs"], made["maps"]
        except (OSError, ValueError, KeyError):
            stamp, made, songs, maps = None, {}, [], {}
        self._stamp, self.songs, self.maps, self._over, self._pointed = stamp, songs, maps, None, None
        self._gliding = None
        self._left_out = frozenset(made.get("left_out", ()))
        self.index = {s["id"]: i for i, s in enumerate(songs)}
        self._words = [fold(f"{s['artist']} {s['title']} {s['album']} {' '.join(s['genres'])}") for s in songs]
        sky = _drawing()
        if songs and sky:
            np = sky.np
            self._tint = sky.colours([s["bright"] for s in songs])
            few = min(1.8, max(1.0, (3000 / len(songs)) ** 0.17))  # there is room for larger ones
            self._size = few * np.array([1 + 0.3 * min(4, math.log2(1 + s["plays"])) for s in songs], np.float32)
        if self.which.get() not in maps:
            self.which.set("sound")
        self._other_map()
        return self.maps

    def _other_map(self):
        sky = _drawing()
        if "lyrics" in self.maps:
            self.kinds.pack(side="left", before=self._line)
        else:
            self.kinds.pack_forget()
        if not self.songs or not sky:
            self._at = None
            return self.draw_soon()
        np, at = sky.np, self.maps[self.which.get()]["at"]
        self._there = np.array([p is not None for p in at])
        self._at = np.array([p or (0, 0, 0) for p in at], np.float32)
        far = np.linalg.norm(self._at[self._there], axis=1)
        self._shrink = 1 / max(1e-6, float(np.percentile(far, 97))) if len(far) else 1.0  # the map fills the page
        self._at *= self._shrink
        return self._search()

    def _search(self):
        """The stars that match stay bright."""
        if self._ready():
            np, words = _drawing().np, search_words(self.filter.get())
            found = np.array([has_words(w, words) for w in self._words]) if words else self._there
            if self._only:
                found = found & np.array([s["id"] in self._only[1] for s in self.songs])
            self._found = np.flatnonzero(found & self._there) if words or self._only else None
            self._lit = np.where(self._there, np.where(found, 1.0, 0.1), 0.0).astype(np.float32)
            self.draw_soon()
        self._say()

    _at = _found = _pointed = None
    _only = None      # (what they are, the ids of the songs to light up): light_up
    _followed = None  # the song the map turned to last, because it plays
    _gliding = None   # (since when, from where, to where) while it turns by itself

    def _ready(self):
        return bool(self.songs) and self._at is not None

    def _play_found(self):
        if self._ready() and self._found is not None and len(self._found):
            first = int(self._found[0])
            self.go_to(first)
            self.app.play_from_map(self.songs[first]["id"])

    def walk_from(self, track_id):
        """The ids of the songs to play from here on: always the closest one that was not played yet."""
        self.read_map()
        i, sky = self.index.get(track_id), _drawing()
        if i is None or not self._ready():
            return [track_id]
        one = self.maps[self.which.get()]
        if one["at"][i] is None:
            one = self.maps["sound"]
        return [self.songs[k]["id"] for k in sky.walk(one["near"], one["at"], i)]

    def similar_to(self, track_id):
        """The ids of the songs that sound most like this one, the closest first; None if it is not on the map."""
        self.read_map()
        i = self.index.get(track_id)
        if i is None:
            return None
        versions = [version_of(s["artist"], s["title"]) for s in self.songs]
        return [self.songs[k]["id"] for k in similar(self.maps["sound"]["near"], versions, i)]

    def go_to(self, i, closer=True, glide=True):
        """Turn the map so that a star is in the middle and in front of the others."""
        x, y, z = (float(v) for v in self._at[i])
        yaw, pitch = math.atan2(-x, z), math.atan2(y, math.hypot(x, z))
        turn = math.remainder(yaw - self.yaw, math.tau)  # the short way round
        to = [self.yaw + turn, pitch, max(self.zoom, 2.2) if closer else self.zoom, 0.0, 0.0]
        self._gliding = time.monotonic(), [self.yaw, self.pitch, self.zoom, *self.pan], to
        if glide and self.on_screen():
            return self._glide()
        return self._glide(1.0)

    def _glide(self, done=None):
        if self._gliding is None:  # someone took hold of the map
            return
        since, start, to = self._gliding
        t = min(1.0, (time.monotonic() - since) / GLIDE_S) if done is None else done
        part = t * t * (3 - 2 * t)
        self.yaw, self.pitch, self.zoom, *self.pan = (a + (b - a) * part for a, b in zip(start, to))
        if t < 1:
            self._move()
            self.sky.after(15, self._glide)
        else:
            self._gliding = None
            self._rest()
            self.draw_soon()

    def show_song(self, track_id):
        """Point a song out, until something is clicked."""
        i = self.index.get(track_id)
        if i is None or not self._ready():
            return
        self.show_all()
        if not self._there[i]:  # it has no lyrics, so it is only on the other map
            self.which.set("sound")
            self._other_map()
        self._pointed = i
        self.go_to(i)

    def light_up(self, ids, called):
        """Only these songs stay bright, until you ask for all. `called`: what they are."""
        self._only, self._pointed = (called, frozenset(ids)), None
        self._all.pack(side="right", padx=(0, 10))
        self.filter.set("")
        self._search()
        self._gliding = time.monotonic(), [self.yaw, self.pitch, self.zoom, *self.pan], [self.yaw, self.pitch, 1.0, 0.0, 0.0]
        self._glide()

    def show_all(self):
        if self._only or self.filter.get():
            self._only = None
            self._all.pack_forget()
            self.filter.set("")
            self._search()

    # ---- drawing ----
    def draw_soon(self):
        if self._after is None:
            self._after = self.sky.after_idle(self._draw)

    def _move(self):
        """The map turns or comes closer: coarse pictures, which keep up with the mouse, until it rests."""
        if self._moving is not None:
            self.sky.after_cancel(self._moving)
        self._moving = self.sky.after(REST_MS, self._rest)
        self.draw_soon()

    def _rest(self):
        if self._moving is not None:
            self.sky.after_cancel(self._moving)
            self._moving = None
            self.draw_soon()

    def _draw(self):
        self._after = None
        c, w, h = self.sky, self.sky.winfo_width(), self.sky.winfo_height()
        if w < 50 or h < 50 or not self.on_screen():
            return
        c.delete("all")
        if not self._ready():
            self._seen = None
            if self.app.path_now():
                return c.create_text(w / 2, h / 2, text=COMING, fill=TEXT, justify="center", width=w - 60)
            words = WELCOME if not self.songs else "The stars need a part that is missing here. Make the map again to get it."
            c.create_text(w / 2, h / 2 - 40, text=words, fill=TEXT, justify="center", width=w - 60)
            c.create_window(w / 2, h / 2 + 75, window=self._welcome)
            return
        sky = _drawing()
        self._seen = sky.project(self._at, self.yaw, self.pitch, self.zoom, self.pan, w, h)
        coarse = 1 if self._moving is None else 2
        stars = sky.picture(self._seen, self._tint, self._size * self.zoom ** 0.5, self._lit, w, h, coarse)
        self._image = tk.PhotoImage(data=stars, format="PPM")
        if coarse > 1:
            self._image = self._image.zoom(coarse)
        c.create_image(0, 0, image=self._image, anchor="nw")
        self._name_regions(c, sky, w, h)
        row = self.app.player.current
        playing = self.index.get(row["id"]) if row is not None else None
        if playing is not None and self._there[playing]:
            self._ring(playing, "playing")
        if self._pointed not in (None, playing) and self._there[self._pointed]:
            self._ring(self._pointed, "pointed")
        self._point(self._over)

    def _name_regions(self, c, sky, w, h):
        regions = self.maps[self.which.get()]["regions"]
        if not regions:
            return
        middles = sky.np.array([r["at"] for r in regions], sky.np.float32) * self._shrink
        seen = sky.project(middles, self.yaw, self.pitch, self.zoom, self.pan, w, h)
        taken, shown = [], 0
        for r, (x, y, near) in zip(regions, seen):  # the largest first
            if shown == NAMES or not (40 < x < w - 40 and 12 < y < h - 12) or near < 0.8:
                continue
            item = c.create_text(x, y, text=r["name"], fill=QUIET, font=("Segoe UI", 9))
            x0, y0, x1, y1 = c.bbox(item)
            if x0 < 0 or x1 > w or any(x0 < b[2] and x1 > b[0] and y0 < b[3] and y1 > b[1] for b in taken):
                c.delete(item)
                continue
            taken.append((x0 - 6, y0 - 3, x1 + 6, y1 + 3))
            shown += 1

    def _ring(self, i, tag):
        """A ring around a star, and its name."""
        x, y, near = (float(v) for v in self._seen[i])
        r = 9 * max(0.8, near)
        self.sky.create_oval(x - r, y - r, x + r, y + r, outline=RING, width=2, tags=tag)
        right = x < self.sky.winfo_width() * 0.7
        words = self.sky.create_text(x + (r + 6 if right else -r - 6), y, anchor="w" if right else "e", tags=tag,
                                     text=_fmt(self.songs[i]), fill=TEXT, font=("Segoe UI", 10, "bold"))
        x0, y0, x1, y1 = self.sky.bbox(words)
        behind = self.sky.create_rectangle(x0 - 4, y0 - 2, x1 + 4, y1 + 2, fill=SPACE, outline="", tags=tag)
        self.sky.tag_lower(behind, words)

    def _point(self, i):
        """The star under the mouse."""
        self.sky.delete("over")
        self._over = i
        if i is not None and self._seen is not None:
            self._ring(i, "over")
        self.sky.configure(cursor="hand2" if i is not None else "")

    def _say(self):
        """The line under the stars."""
        if not self._ready():
            return self.says.set("")
        row = self.app.player.current
        if self._only and not self.filter.get():
            n, of = len(self._found), len(self._only[1])
            return self.says.set(f"{self._only[0]}: {n:,} star{'' if n == 1 else 's'}" + (f" of {of:,} songs" if of != n else ""))
        if self._found is not None:
            n = len(self._found)
            return self.says.set(f"{n:,} star{'' if n == 1 else 's'} match" + (": Enter plays the first" if n else ""))
        if row is not None and row["id"] not in self.index:
            return self.says.set("The song playing is not on the map yet")
        return self.says.set("Click a star to play it. Drag to turn, scroll to come closer.")

    # ---- the mouse ----
    def _press(self, e):
        self.sky.focus_set()
        self._gliding = None
        self._drag = [e.x, e.y, 0]

    def _turn(self, e):
        if self._drag is None or not self._ready():
            return
        dx, dy = e.x - self._drag[0], e.y - self._drag[1]
        self._drag = [e.x, e.y, self._drag[2] + abs(dx) + abs(dy)]
        if self._drag[2] > 4:
            self._over = None
            self.yaw += dx * 0.006
            self.pitch = max(-1.5, min(1.5, self.pitch + dy * 0.006))
            self._move()

    def _release(self, e):
        self._rest()
        clicked, self._drag = self._drag is not None and self._drag[2] <= 4, None
        i = self._star(e) if clicked else None
        if i is not None:
            self._pointed = None
            self.app.play_from_map(self.songs[i]["id"])

    def _star(self, e):
        return _drawing().star_at(self._seen, self._lit, e.x, e.y) if self._ready() and self._seen is not None else None

    def _hover(self, e):
        i = self._star(e)
        if i != self._over:
            self._point(i)

    def _wheel(self, e, delta):
        if not self._ready():
            return
        self._gliding = None
        before = self.zoom
        self.zoom = max(0.6, min(14.0, before * 1.2 ** (delta / 120)))
        k, w, h = self.zoom / before, self.sky.winfo_width(), self.sky.winfo_height()
        self.pan = [(e.x - w / 2) * (1 - k) + self.pan[0] * k, (e.y - h / 2) * (1 - k) + self.pan[1] * k]
        if self.zoom <= 1:
            self.pan = [v * 0.5 for v in self.pan]  # back towards the middle
        self._over = None
        self._move()
