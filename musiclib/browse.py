"""The Albums and Folders pages: the library's songs grouped by album and by the folder their files are in.

Each is one sortable table in the main area, like the Playlists page. Double-click (or Enter) shows the album or the
folder in the song list; the right-click menu plays or queues it. The data part needs no window.
"""
import os
import re
import tkinter as tk
from collections import Counter, defaultdict
from tkinter import ttk

from .files import FILE_MANAGER
from .normalize import fold, has_words, search_words
from .playlist_page import fmt_last, fmt_length
from .ui.side_scroll import SideScroll, place_text

VARIOUS = "Various artists"
# (column, heading, width, anchor); the names share the room left over
_COUNTS = (("songs", "Songs", 66, "e"), ("seconds", "Length", 78, "e"), ("plays", "Plays", 62, "e"),
           ("last_played", "Last played", 104, "center"))
COLUMNS = {"album": (("name", "Album", 130, "w"), ("artist", "Artist", 90, "w"), ("year", "Year", 60, "center"),
                     *_COUNTS[:1], ("missing", "Missing", 78, "e"), *_COUNTS[1:]),
           "folder": (("name", "Folder", 220, "w"), *_COUNTS)}
BIG_FIRST = {"songs", "missing", "seconds", "plays", "last_played"}  # on the first click


def _main_artist(artist):
    """The first artist of "Daft Punk, Pharrell Williams", "A feat. B" or "A & B"."""
    return fold(re.split(r"[,;/&]| feat| ft\.", artist or "", maxsplit=1, flags=re.I)[0]).strip()


def album_songs(lib):
    """{album key: [songs]}, each album in track order. Two artists' "Greatest Hits" are two albums; one where nearly
    every song has an artist of its own (a soundtrack, a compilation) is a single one, by various artists."""
    named = defaultdict(list)
    for r in lib.conn.execute("SELECT * FROM tracks WHERE album<>''"):
        named[fold(r["album"])].append(r)
    out = defaultdict(list)
    for name, rows in named.items():
        artists = {_main_artist(r["artist"]) for r in rows}
        various = len(artists) >= 3 and len(artists) > len(rows) / 2
        for r in rows:
            out[name, VARIOUS if various else _main_artist(r["artist"])].append(r)
    for rows in out.values():
        rows.sort(key=lambda r: (r["track_no"] or 10 ** 6, (r["local_path"] or "").lower(), r["title"].lower()))
    return dict(out)


def folder_songs(lib):
    """{folder: [songs in it and in the folders inside it]}, by file name. A folder with nothing but one other folder
    in it is left out: that one says the same."""
    out, direct, inside = defaultdict(list), set(), defaultdict(set)
    rows = lib.conn.execute("SELECT * FROM tracks WHERE local_path<>''").fetchall()
    for r in sorted(rows, key=lambda r: r["local_path"].lower()):
        folder = os.path.dirname(r["local_path"])
        direct.add(folder)
        while folder:
            out[folder].append(r)
            up = os.path.dirname(folder)
            if up == folder:
                break
            inside[up].add(folder)
            folder = up
    return {f: songs for f, songs in out.items() if f in direct or len(inside[f]) > 1}


def songs_of(lib, kind, key):
    return (album_songs if kind == "album" else folder_songs)(lib).get(key, [])


def key_of(lib, kind, row):
    """The album or the folder a song is in; None if it has none."""
    if kind == "folder":
        return os.path.dirname(row["local_path"]) if row["local_path"] else None
    if not row["album"]:
        return None
    return next((k for k, rows in album_songs(lib).items() if any(r["id"] == row["id"] for r in rows)), None)


def label(kind, key, rows):
    """What to call it in the window."""
    return key if kind == "folder" else Counter(r["album"] for r in rows).most_common(1)[0][0] if rows else key[0]


def summaries(lib, kind):
    """A dict per album or folder: kind, key, name, artist, year, songs, missing, seconds, plays, last_played."""
    groups = (album_songs if kind == "album" else folder_songs)(lib)
    root = None
    if kind == "folder" and groups:  # names are short when everything is inside one of the folders listed
        top = min(groups, key=len)
        if all(f == top or f.startswith(top.rstrip(os.sep) + os.sep) for f in groups):
            root = top
    out = []
    for key, rows in groups.items():
        name = label(kind, key, rows)
        if root and key != root:
            name = os.path.relpath(key, root)
        artist = "" if kind == "folder" else VARIOUS if key[1] == VARIOUS else \
            Counter(r["artist"] for r in rows).most_common(1)[0][0]
        years = Counter(r["year"] for r in rows if r["year"])
        out.append(dict(kind=kind, key=key, name=name, artist=artist, year=years.most_common(1)[0][0] if years else "",
                        songs=len(rows), missing=sum(1 for r in rows if not r["local_path"]),
                        seconds=sum(r["duration"] or 0 for r in rows), plays=sum(r["play_count"] or 0 for r in rows),
                        last_played=max((r["last_played"] or 0 for r in rows), default=0)))
    return out


class BrowsePage:
    """One of the two pages: its bar (a filter) and its table, with the calls the app makes on PlaylistsPage."""

    def __init__(self, app, kind, bar_parent, body_parent):
        self.app, self.kind, self.columns = app, kind, COLUMNS[kind]
        self._sort = ("name", False)
        self._all, self.rows = [], {}
        self.bar = bar = ttk.Frame(bar_parent)
        self.filter = tk.StringVar()
        ttk.Entry(bar, textvariable=self.filter, width=30).pack(side="right")
        ttk.Label(bar, text="Filter", style="Dim.TLabel").pack(side="right", padx=(0, 6))
        self.filter.trace_add("write", lambda *a: self.redraw())
        self.frame = frame = ttk.Frame(body_parent)
        self.tree = tree = ttk.Treeview(frame, columns=[c for c, *_ in self.columns], show="headings",
                                        selectmode="extended")
        for c, text, width, anchor in self.columns:
            tree.heading(c, text=text, command=lambda c=c: self.sort_by(c))
            tree.column(c, width=width, anchor=anchor, stretch=c in ("name", "artist"))
        sb = SideScroll(frame, tree.yview, lambda: app.p, self._scrolled_to)
        tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        tree.bind("<Double-1>", self._double)
        tree.bind("<Return>", lambda e: self.open_selected())
        tree.bind("<Button-3>", self._menu)
        tree.bind("<<TreeviewSelect>>", lambda e: self.show_detail())
        self.restyle()

    def restyle(self):
        self.tree.tag_configure("even", background=self.app.p["surface"])
        self.tree.tag_configure("odd", background=self.app.p["stripe"])

    def _scrolled_to(self):
        shown = list(self.rows.values())
        return place_text(self.tree.yview(), len(shown), lambda i: shown[i]["name"])

    def sort_by(self, col):
        self._sort = (col, not self._sort[1] if self._sort[0] == col else col in BIG_FIRST)
        self.redraw()

    def refresh(self):
        """Read the library again and redraw."""
        self._all = summaries(self.app.lib, self.kind)
        self.redraw()

    def redraw(self):
        chosen = {str(self.rows[i]["key"]) for i in self.tree.selection() if i in self.rows}
        top = self.tree.yview()[0]
        words = search_words(self.filter.get())
        shown = [r for r in self._all if has_words(fold(f"{r['name']} {r['artist']} {r['year']}"), words)]
        col, rev = self._sort
        shown.sort(key=lambda r: r["name"].lower())
        have = [r for r in shown if r[col]]  # those with nothing in the column go last
        have.sort(key=lambda r: r[col].lower() if isinstance(r[col], str) else r[col], reverse=rev)
        shown = have + [r for r in shown if not r[col]]
        for c, text, *_ in self.columns:
            self.tree.heading(c, text=text + (("  ▼" if rev else "  ▲") if c == col else ""))
        self.tree.delete(*self.tree.get_children())
        self.rows = {}
        texts = {"seconds": fmt_length, "last_played": fmt_last}
        for i, r in enumerate(shown):
            cells = [texts[c](r[c]) if c in texts else r[c] or "" for c, *_ in self.columns]
            self.rows[self.tree.insert("", "end", values=cells, tags="odd" if i % 2 else "even")] = r
        keep = [i for i, r in self.rows.items() if str(r["key"]) in chosen]
        if keep:
            self.tree.selection_set(keep)
            self.tree.focus(keep[0])
        self.tree.yview_moveto(top)
        self.app.status.set(f"{len(shown)} {self.kind}(s) shown" if self._all else
                            f"No {self.kind}s yet: they come from the songs' files (Library > Scan folder...)")
        self.show_detail()

    def selected(self):
        return [self.rows[i] for i in self.tree.selection() if i in self.rows]

    def show_detail(self):
        sel = self.selected()
        self.app.detail.set("" if not sel else f"{len(sel)} {self.kind}s highlighted" if len(sel) > 1 else
                            " · ".join(str(x) for x in (
                                sel[0]["key"] if self.kind == "folder" else sel[0]["name"], sel[0]["artist"],
                                sel[0]["year"], f"{sel[0]['songs']} song(s)", fmt_length(sel[0]["seconds"])) if x))

    def _double(self, event):
        if self.tree.identify_region(event.x, event.y) == "heading":
            return None
        self.open_selected()
        return "break"

    def open_selected(self):
        sel = self.selected()
        if sel:
            self.app.open_group(self.kind, sel[0]["key"])

    def _menu(self, event):
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        if iid not in self.tree.selection():
            self.tree.selection_set(iid)
        app, keys = self.app, [r["key"] for r in self.selected()]
        m = app._new_menu()
        if len(keys) == 1:
            m.add_command(label="Open in the song list", accelerator="Enter", command=self.open_selected)
        m.add_command(label="Play", command=lambda: app.play_groups(self.kind, keys))
        m.add_command(label="Play next", command=lambda: app.play_groups(self.kind, keys, "next"))
        m.add_command(label="Add to queue", command=lambda: app.play_groups(self.kind, keys, "last"))
        if self.kind == "folder" and len(keys) == 1:
            m.add_separator()
            m.add_command(label=f"Show in {FILE_MANAGER}", command=lambda: app.show_file(keys[0]))
        m.post(event.x_root, event.y_root)
