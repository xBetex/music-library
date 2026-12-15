"""The main area: the song list with its Playlist, Owner and Show filters, the search and the sort, and the switch to
the Playlists page (playlist_page.py)."""
import json
import time
import tkinter as tk
from tkinter import messagebox

from .. import smart
from ..normalize import fold, has_words, search_words
from .common import SEARCH_PAUSE_MS, SMART, WARM_BATCH, WARM_EVERY_MS, YOURS, _mmss
from .side_scroll import place_text


# The song list's columns, in the order they have until you drag them: name, menu text, width, alignment, whether it shares the window's
# width with the others like it, and whether it shows until you choose. Title always shows.
COLUMNS = (
    ("order", "# (place in the playlist)", 46, "e", False, True),
    ("artist", "Artist", 190, "w", True, True),
    ("title", "Title", 250, "w", True, True),
    ("album", "Album", 170, "w", True, True),
    ("year", "Year", 54, "center", False, False),
    ("duration", "Duration", 74, "e", False, True),
    ("plays", "Plays", 56, "e", False, True),
    ("local", "Local", 54, "center", False, True),
    ("sources", "Sources", 70, "center", False, True),
    ("playlist", "Playlist", 170, "w", True, True),
    ("owner", "Owner", 110, "w", True, True),
    ("added", "Date added", 94, "center", False, True),
    ("path", "File path", 300, "w", True, False),
)
MIN_SHARED = 60  # pixels: a column that shares the width gets no narrower by itself


class MainArea:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    def set_view(self, name):
        self.view.set(name)
        self._show_view()
        return "break"

    def _show_view(self, save=True, fill=True):
        """Fill the main area with the Songs or the Playlists page, each with its own bar of filters. `fill`: read the
        songs again (not needed right after a refresh)."""
        page = self.pl_page
        for w in (self._songs_bar, page.bar, self._songs_view, page.frame):
            w.pack_forget()
        if self.view.get() == "playlists":
            page.bar.pack(side="left", fill="x", expand=True)
            page.frame.pack(fill="both", expand=True)
            page.refresh()
            page.tree.focus_set()
        else:
            self._songs_bar.pack(side="left", fill="x", expand=True)
            self._songs_view.pack(fill="both", expand=True)
            if fill:
                self.refresh()
            self.show_detail()
            self.tree.focus_set()
        if save:
            self.lib.set_setting("view", self.view.get())

    def _focus_playlist(self, r):
        """Make playlist `r` of the Playlists page the one the Playlist box (and the song list) has."""
        self.owner.set("(all)")
        self._update_playlist_values()
        self.playlist.set(SMART + r["name"] if r["kind"] == "smart" else r["name"])
        self.refresh()

    def open_playlist_page_item(self, r):
        """Show a playlist of the Playlists page in the song list, all of it: no search, no Local/Missing filter."""
        self.search.set("")
        self.show.set("all")
        self.view.set("songs")
        self._focus_playlist(r)
        self._show_view()

    def _page_tracks(self, r):
        if r["kind"] == "smart":
            return smart.run_named(self.lib, r["name"])
        return self.lib.tracks(playlist=r["name"])  # in the playlist's order

    def play_playlist(self, r, where=None):
        """Play a playlist of the Playlists page from its first song, or add it to the queue (where="last")."""
        try:
            rows = self._page_tracks(r)
        except ValueError as exc:
            return messagebox.showerror("Play", f"Smart playlist '{r['name']}': {exc}")
        if where:
            return self._queue_add(rows, where)
        local = [t for t in rows if t["local_path"]]
        if not local:
            return messagebox.showinfo("Play", f"'{r['name']}' has no downloaded songs yet.")
        self._start_queue(local, 0)

    def download_page_item(self, r):
        """The missing songs of a playlist of the Playlists page, through the usual chooser."""
        self._focus_playlist(r)
        self.download()

    def _smart_name(self):
        v = self.playlist.get()
        return v[len(SMART):] if v.startswith(SMART) else None

    def _playlist_arg(self):
        v = self.playlist.get()
        return None if v == "(all)" or v.startswith(SMART) else v

    def refresh_playlists(self):
        cur = self.lib.conn
        # the owner of a playlist you made is YOURS (in the database it has none)
        owner = "CASE WHEN p.source=? THEN ? ELSE COALESCE(p.owner,'') END owner"
        mine = (self.lib.MANUAL, YOURS)
        pls = cur.execute(f"SELECT p.id,p.name,{owner},COUNT(pt.track_id) n "
                          "FROM playlists p LEFT JOIN playlist_tracks pt ON pt.playlist_id=p.id GROUP BY p.id",
                          mine).fetchall()
        self.pl_info = {r["name"]: (r["owner"], r["n"]) for r in pls}
        owners = {r["owner"] or "(unknown)" for r in pls}
        self.owner_box["values"] = ["(all)"] + ([YOURS] if YOURS in owners else []) + sorted(
            owners - {YOURS}, key=str.lower)
        if self.owner.get() not in self.owner_box["values"]:  # its last playlist is gone
            self.owner.set("(all)")
        self._update_playlist_values()
        # track -> [(playlist, owner)]
        self.membership = {}
        for r in cur.execute(f"SELECT pt.track_id tid,p.name,{owner} "
                             "FROM playlist_tracks pt JOIN playlists p ON p.id=pt.playlist_id ORDER BY p.name", mine):
            self.membership.setdefault(r["tid"], []).append((r["name"], r["owner"]))
        self._pl_fold = {n: fold(f"{n} {o}") for n, (o, _) in self.pl_info.items()}
        self._hay = {}
        self._base = None
        self._refresh_pl_list()

    def _update_playlist_values(self):
        names = sorted((n for n, (o, _) in self.pl_info.items() if self._owner_match(o)), key=str.lower)
        smarts = [SMART + r["name"] for r in self.lib.smart_playlists()]
        self.pl_box["values"] = ["(all)"] + names + smarts
        if self.playlist.get() not in self.pl_box["values"]:
            self.playlist.set("(all)")

    def _owner_match(self, owner):
        v = self.owner.get()
        return v == "(all)" or (owner or "(unknown)") == v

    def _owner_changed(self):
        self._update_playlist_values()
        self.refresh()

    def _rows(self):
        """The songs the filters and the search choose (unsorted)."""
        return self._search_filter(self._base_rows())

    def _base_rows(self):
        """The songs the Playlist, Owner and All/Local/Missing choices give, before the search narrows them."""
        local = {"all": None, "local": True, "missing": False}[self.show.get()]
        sm = self._smart_name()
        if sm:
            try:
                rows = smart.run_named(self.lib, sm)
            except ValueError as exc:
                self.status.set(f"Smart playlist '{sm}': {exc}")
                rows = []
            if local is not None:
                rows = [r for r in rows if bool(r["local_path"]) == local]
        else:
            rows = self.lib.tracks(playlist=self._playlist_arg(), local=local)
        if self.owner.get() != "(all)":
            rows = [r for r in rows if any(self._owner_match(o) for _, o in self.membership.get(r["id"], []))]
        return rows

    def _search_filter(self, rows):
        """The rows whose artist, title, playlists or owners hold every word of the search, in any order, case and
        accents ignored ("legiao tempo" finds Legião Urbana - Tempo Perdido)."""
        words = search_words(self.search.get())
        return [r for r in rows if has_words(self._hay_of(r), words)] if words else rows

    def _hay_of(self, r):
        h = self._hay.get(r["id"])
        if h is None or h[0] != r["artist"] or h[1] != r["title"]:
            text = fold(f"{r['artist']} {r['title']}") + "".join(
                " " + self._pl_fold.get(n, "") for n, _ in self.membership.get(r["id"], ()))
            h = self._hay[r["id"]] = (r["artist"], r["title"], text)
        return h[2]

    def _warm_search(self, start=0):
        """Make the search text of the songs listed while the app is idle, a few thousand at a time, so the first key
        typed in Search does not have to make it for every song of a big library."""
        self._warm_after = None
        rows = self._base[1] if self._base else []
        for r in rows[start:start + WARM_BATCH]:
            self._hay_of(r)
        if start + WARM_BATCH < len(rows):
            self._warm_after = self.after(WARM_EVERY_MS, lambda: self._warm_search(start + WARM_BATCH))

    def _search_soon(self, event=None):
        """A key in the search box: search once typing pauses (keys that change nothing, like arrows, are ignored)."""
        if self.search.get() == self._searched:
            return
        if self._search_after:
            self.after_cancel(self._search_after)
        self._search_after = self.after(SEARCH_PAUSE_MS, self._search_now)

    def _search_now(self):
        if self._search_after:
            self.after_cancel(self._search_after)
        self._search_after = None
        self.refresh(typed=True)

    # ---- the columns ----
    def _init_columns(self):
        """The columns chosen last time (setting "columns": a JSON list of names), and their switches."""
        try:
            chosen = set(json.loads(self.lib.get_setting("columns") or ""))
        except (ValueError, TypeError):
            chosen = {name for name, *_, on in COLUMNS if on}
        self._column_on = {name: tk.BooleanVar(self, value=name in chosen) for name, *_ in COLUMNS if name != "title"}
        self._column_order = [name for name, *_ in COLUMNS]
        try:
            saved = [n for n in json.loads(self.lib.get_setting("column_order") or "") if n in self._column_order]
        except (ValueError, TypeError):
            saved = []
        if len(saved) == len(set(saved)) == len(COLUMNS):  # else another version's columns: the usual order
            self._column_order = saved
        self._heading_drag = None  # [column, x of the press, where it would go or None] (_heading_press)
        for name, text, width, anchor, *_ in COLUMNS:
            heading = {"order": "#", "added": "Added"}.get(name, text)
            self.tree.heading(name, text=heading, command=lambda c=name: self._sort_by(c))
            self.tree.column(name, width=width, minwidth=20, anchor=anchor, stretch=False)
        self._fitted = None
        self._apply_columns()
        self.tree.bind("<Configure>", self._fit_columns, add="+")

    def _columns_changed(self):
        self.lib.set_setting("columns", json.dumps([n for n, v in self._column_on.items() if v.get()]))
        self._apply_columns()

    def _apply_columns(self):
        self.tree.configure(displaycolumns=[n for n in self._column_order if n == "title" or self._column_on[n].get()])
        self._fitted = None
        self._fit_columns()

    def _fit_columns(self, _event=None):
        """Share the window's width among the text columns, in proportion to what each has (so widths set by hand
        keep their proportions), leaving the narrow ones alone. Only when the width or the columns changed."""
        room = self.tree.winfo_width()
        if room < 200 or room == self._fitted:  # not on screen yet, or nothing changed
            return
        self._fitted = room
        shown = set(self.tree["displaycolumns"])
        width = {n: self.tree.column(n, "width") for n in shown}
        sharing = [n for n, _, _, _, shares, _ in COLUMNS if shares and n in shown]
        left = room - 4 - sum(w for n, w in width.items() if n not in sharing)
        least = max(20, min(MIN_SHARED, left // max(1, len(sharing))))  # less in a window too narrow for that
        while sharing:
            total = sum(width[n] for n in sharing)
            small = [n for n in sharing if width[n] * left / total < least]
            for n in small or sharing:
                self.tree.column(n, width=least if small else int(width[n] * left / total))
            if not small:
                break
            left -= least * len(small)
            sharing = [n for n in sharing if n not in small]

    def _fill_columns_menu(self, m):
        m.delete(0, "end")
        texts = {name: text for name, text, *_ in COLUMNS}
        for name in self._column_order:
            if name != "title":
                m.add_checkbutton(label=texts[name], variable=self._column_on[name], command=self._columns_changed)
        m.add_separator()
        m.add_command(label="(drag a heading to move its column)", state="disabled")
        m.add_command(label="Reset columns", command=self._reset_columns)

    def _reset_columns(self):
        """The columns, their order and their widths as they come."""
        self._column_order = [name for name, *_ in COLUMNS]
        for name, _, width, _, _, on in COLUMNS:
            self.tree.column(name, width=width)
            if name != "title":
                self._column_on[name].set(on)
        self.lib.set_setting("column_order", "")
        self._columns_changed()

    # ---- dragging a heading to move its column ----
    def _init_heading_drag(self):
        self._column_line = tk.Frame(self.tree, width=3)
        self.tree.bind("<ButtonPress-1>", self._heading_press, add="+")
        self.tree.bind("<B1-Motion>", self._heading_motion, add="+")
        self.tree.bind("<ButtonRelease-1>", self._heading_release, add="+")

    def _heading_press(self, e):
        self._heading_drag = None
        if self.tree.identify_region(e.x, e.y) == "heading":  # between two headings ("separator") it resizes
            shown = [str(c) for c in self.tree["displaycolumns"]]
            n = int(self.tree.identify_column(e.x)[1:]) - 1
            if 0 <= n < len(shown):
                self._heading_drag = [shown[n], e.x, None]

    def _heading_motion(self, e):
        if self._heading_drag is None:
            return None
        name, x0, at = self._heading_drag
        if at is None and abs(e.x - x0) < 8:
            return None  # still a click
        edges = self._column_edges()
        at = min(range(len(edges)), key=lambda i: abs(edges[i] - e.x))
        self._heading_drag[2] = at
        self.tree.tk.call(self.tree, "heading", name, "state", "!pressed")  # so that letting go does not also sort
        self._column_line.configure(bg=self.p["accent"])
        self._column_line.place(x=min(max(0, edges[at] - 1), self.tree.winfo_width() - 3), y=0, relheight=1)
        self._column_line.lift()
        self.tree.configure(cursor="sb_h_double_arrow")
        return "break"

    def _heading_release(self, _e):
        drag, self._heading_drag = self._heading_drag, None
        if drag is not None and drag[2] is not None:
            self._column_line.place_forget()
            self.tree.configure(cursor="")
            self._move_column(drag[0], drag[2])

    def _column_edges(self):
        """Where each column shown starts, and where the last one ends (x in the table)."""
        edges = [0]
        for c in self.tree["displaycolumns"]:
            edges.append(edges[-1] + self.tree.column(c, "width"))
        scrolled = self.tree.xview()[0] * edges[-1]
        return [x - scrolled for x in edges]

    def _move_column(self, name, at):
        """Put a column before the `at`th of those shown (after the last one if `at` is their number). The hidden
        columns keep their places, so one switched on again comes back where it was."""
        shown = [str(c) for c in self.tree["displaycolumns"]]
        if at in (shown.index(name), shown.index(name) + 1):
            return  # where it is already
        order = [n for n in self._column_order if n != name]
        order.insert(order.index(shown[at]) if at < len(shown) else order.index(shown[-1]) + 1, name)
        self._column_order = order
        self.lib.set_setting("column_order", json.dumps(order))
        self._apply_columns()

    def _columns_menu(self, event):
        m = self._new_menu()
        self._fill_columns_menu(m)
        m.post(event.x_root, event.y_root)

    def _show_changed(self):
        """All / Local / Missing was clicked: remembered for the next start."""
        self.lib.set_setting("show", self.show.get())
        self.refresh()

    def _sort_by(self, col):
        self._sort = (col, not self._sort[1] if self._sort[0] == col else col == "added")  # the newest first
        self.refresh(typed=True)  # the same songs in another order: no need to read them again

    def _sorted(self, rows):
        col, rev = self._sort
        field = {"album": "album", "year": "year", "duration": "duration", "added": "added_at",
                 "path": "local_path"}.get(col)
        if field:  # the songs that have none come last, whichever way it is sorted
            have = [r for r in rows if r[field]]
            text = col in ("album", "path")
            have.sort(key=lambda r: (r[field].lower() if text else r[field]), reverse=rev)
            return have + [r for r in rows if not r[field]]
        key = {
            "order": lambda r: self._rank.get(r["id"], 0),
            "artist": lambda r: (r["artist"].lower(), r["title"].lower()),
            "title": lambda r: (r["title"].lower(), r["artist"].lower()),
            "plays": lambda r: (r["play_count"] or 0),
            "local": lambda r: (r["local_path"] is not None),
            "sources": lambda r: ((r["spotify_url"] is not None) + (r["youtube_url"] is not None)),
            "playlist": lambda r: (self.membership.get(r["id"], [("", "")])[0][0].lower()),
            "owner": lambda r: (self.membership.get(r["id"], [("", "")])[0][1].lower()),
        }[col]
        return sorted(rows, key=key, reverse=rev)

    def refresh(self, typed=False):
        """Fill the song list, all of it: the table draws only the rows on screen (song_table.py), so its length
        costs nothing. `typed`: only the search or the sort changed since the last time, so the rows read then are
        searched and sorted again instead of being read anew (a key in Search or a click on a column heading stays
        quick in a big library)."""
        selected = self.tree.selection()
        cur = self.playlist.get()
        if cur != getattr(self, "_sort_for", None):  # a playlist opens in its own order, the rest by artist
            self._sort_for = cur
            self._sort = ("order", False) if self._playlist_arg() else ("artist", False)
        key = (cur, self.owner.get(), self.show.get())
        if not (typed and self._base is not None and self._base[0] == key):
            pl = self._playlist_arg()
            self._rank = {tid: n for n, tid in enumerate(self.lib.playlist_order(pl), 1)} if pl else {}
            self._base = (key, self._base_rows(), None, None)
            self._stats = self.lib.stats()
            self._read_details_soon()
            if self._warm_after is None:
                self._warm_after = self.after(WARM_EVERY_MS, self._warm_search)
        if self._base[2] != self._sort:
            self._base = (*self._base[:2], self._sort, self._sorted(self._base[1]))
        rows = self._search_filter(self._base[3])
        self._searched = self.search.get()
        self._shown = rows
        self.tree.set_rows([str(r["id"]) for r in rows], lambda i: self._row_values(rows[i]))
        self._mark_playing(self.player.current)
        keep = [i for i in selected if self.tree.exists(i)]
        if keep:
            self.tree.selection_set(keep)
        s = self._stats
        self.status.set(f"{len(rows)} shown | {s['tracks']} tracks, {s['playlists']} playlists, "
                        f"{s['local']} local, {s['missing']} missing")
        if self.view.get() == "playlists":
            self.pl_page.refresh()  # its counts follow plays, downloads and edits too

    def _scrolled_to(self):
        """What the song list's scrollbar says while dragged: the first song on screen, by the column the list is
        sorted by (its artist, when that column says little by itself), and its place."""
        col = self._sort[0] if self._sort[0] in ("title", "playlist", "owner", "album", "year", "added") else "artist"
        return place_text(self.tree.yview(), len(self._shown),
                          lambda i: self.tree.set(str(self._shown[i]["id"]), col) or self._shown[i]["title"])

    def _row_values(self, r):
        """The columns of a song's row, made when it first comes on screen."""
        src = "/".join(n for n, v in (("S", r["spotify_url"]), ("Y", r["youtube_url"])) if v)
        m = self._relevant(r["id"])
        first = m[0] if m else ("", "")
        more = f" (+{len(m) - 1})" if len(m) > 1 else ""
        added = time.strftime("%Y-%m-%d", time.localtime(r["added_at"])) if r["added_at"] else ""
        return (self._rank.get(r["id"], ""), r["artist"], r["title"], r["album"] or "", r["year"] or "",
                _mmss(r["duration"]) if r["duration"] else "", r["play_count"] or "",
                "yes" if r["local_path"] else "", src, first[0] + more, first[1], added, r["local_path"] or "")

    def _relevant(self, tid):
        """Playlists of this track, narrowed to the active playlist/owner filter."""
        m = self.membership.get(tid, [])
        pl = self._playlist_arg()
        if pl:
            m = [x for x in m if x[0] == pl] or m
        elif self.owner.get() != "(all)":
            m = [x for x in m if self._owner_match(x[1])] or m
        return m

    def show_detail(self):
        self._update_preview()
        sel = self.tree.selection()
        if len(sel) != 1:
            self.detail.set("")
            return
        tid = int(sel[0])
        m = self.membership.get(tid, [])
        r = self.lib.conn.execute("SELECT play_count,last_played,duration FROM tracks WHERE id=?", (tid,)).fetchone()
        bits = []
        if r:
            if r["duration"]:
                bits.append(_mmss(r["duration"]))
            if r["play_count"]:
                bits.append(f"played {r['play_count']}x, last {time.strftime('%Y-%m-%d', time.localtime(r['last_played']))}")
            else:
                bits.append("never played")
        mine = {r[0] for r in self.lib.conn.execute("SELECT name FROM playlists WHERE source=?", (self.lib.MANUAL,))}
        self.detail.set(" · ".join(bits) + (" — " if bits else "") + f"In {len(m)} playlist(s): " + "; ".join(
            f"{n} (yours)" if n in mine else f"{n} (owner: {o or 'unknown'})" for n, o in m))

    def _selected_rows(self):
        """The selected songs as the library has them now, in list order (read a few hundred at a time: all of a
        big library can be selected)."""
        ids = [int(i) for i in self.tree.selection()]
        found = {}
        for k in range(0, len(ids), 500):
            part = ids[k:k + 500]
            for r in self.lib.conn.execute(f"SELECT * FROM tracks WHERE id IN ({','.join('?' * len(part))})", part):
                found[r["id"]] = r
        return [found[i] for i in ids if i in found]
