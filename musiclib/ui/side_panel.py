"""The right-hand side: the selected song's cover, and the Queue, History and Playlists tabs."""
import io
import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from .. import history, tags, theme
from .. import player as audio
from ..normalize import fold, has_words, search_words
from .common import PREVIEW, YOURS, _fmt, _mmss
from .side_scroll import SideScroll, place_text
from .text_fit import FitLabel
from .tooltip import tooltip

LISTS_SHOWN = 25  # playlists named in the bubble under the cover
COVER_LOOK, COVER_PATIENCE = 15, 200  # ms: how often to look for a cover being read; how long the last one stays meanwhile


class SidePanel:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    def _build_preview(self, side):
        p = self.p
        self._cover_cache = {}
        # covers are read on a thread: a disk that has gone to sleep takes seconds to answer
        self._covers_wanted = {}     # place ("preview", "bar", "mini") -> the file whose cover it is to show
        self._covers_read = queue.SimpleQueue()  # (file, picture or None)
        self._covers_lock, self._covers_todo, self._covers_busy = threading.Lock(), {}, False
        self._covers_look = None     # the next look at _covers_read
        box = tk.Frame(side, bg=p["surface"], highlightthickness=1, highlightbackground=p["border"])
        box.pack(side="top", fill="x")
        self._preview_blank = tk.PhotoImage(width=PREVIEW, height=PREVIEW)
        self._preview_blank.put(p["surface2"], to=(0, 0, PREVIEW, PREVIEW))
        self._preview_img = self._preview_blank
        self._preview_row = None
        self.preview = tk.Label(box, image=self._preview_blank, bg=p["surface"], borderwidth=0, cursor="hand2",
                                fg=p["fg2"], compound="center", wraplength=PREVIEW - 16)
        self.preview.pack(padx=8, pady=(8, 4))
        self.preview.bind("<Button-1>", lambda e: self._open_big_cover())
        # one line each, so that the tabs below never jump
        self.preview_title, self.preview_artist, self.preview_facts, self.preview_lists = (tk.StringVar() for _ in range(4))
        FitLabel(box, self.preview_title, theme.FONT_BOLD, style="Title.TLabel", anchor="center").pack(fill="x", padx=8)
        for line in (self.preview_artist, self.preview_facts, self.preview_lists):
            lab = FitLabel(box, line, style="CardDim.TLabel", anchor="center")
            lab.pack(fill="x", padx=8)
        lab.pack_configure(pady=(0, 6))
        tooltip(lab, self._preview_all_lists, self)

    def _cover_bytes(self, path):
        if path not in self._cover_cache:
            self._keep_cover(path, tags.read_cover(path))
        return self._cover_cache[path]

    def _cover_waits(self, place, path):
        """Is the cover of this file, for this place in the window, still to be read? It is asked for then, and the place
        is filled again when it comes (_covers_came). Of several asked for one place only the last is read."""
        if not path or path in self._cover_cache:
            self._covers_wanted.pop(place, None)
            return False
        if self._covers_wanted.get(place) != path:
            self._covers_wanted[place] = path
            self.after(COVER_PATIENCE, lambda: self._cover_late(place, path))
            with self._covers_lock:
                self._covers_todo[place] = path
                start, self._covers_busy = not self._covers_busy, True
            if start:
                threading.Thread(target=self._read_covers, daemon=True, name="covers").start()
            if self._covers_look is None:
                self._covers_look = self.after(COVER_LOOK, self._covers_came)
        return True

    def _read_covers(self):
        """On the thread: read what is asked for until nothing is."""
        while True:
            with self._covers_lock:
                if not self._covers_todo:
                    self._covers_busy = False
                    return
                _, path = self._covers_todo.popitem()
                self._covers_todo = {k: p for k, p in self._covers_todo.items() if p != path}  # one reading for all
            self._covers_read.put((path, tags.read_cover(path)))

    def _covers_came(self):
        self._covers_look = None
        while not self._covers_read.empty():
            path, data = self._covers_read.get()
            self._keep_cover(path, data)
            for place in [k for k, p in self._covers_wanted.items() if p == path]:
                del self._covers_wanted[place]
                if place == "preview":
                    self._show_preview(path)
                elif place == "bar":
                    self._set_cover(path)
                else:
                    self._mini_follow()
        if self._covers_wanted:
            self._covers_look = self.after(COVER_LOOK, self._covers_came)

    def _cover_late(self, place, path):
        """The cover is taking long: rather none than the one of another song."""
        if self._covers_wanted.get(place) == path and not self._closed:
            if place == "preview":
                self._preview_img = self._preview_blank
                self.preview.configure(image=self._preview_blank, text="")
            elif place == "bar":
                self._cover_img = self._placeholder
                self.cover.configure(image=self._placeholder)

    def _keep_cover(self, path, data):
        if len(self._cover_cache) > 64:
            self._cover_cache.clear()
        self._cover_cache[path] = data

    def _cover_image(self, path, size):
        """(PhotoImage or None, why not). The picture is the cover embedded in the local file."""
        if not path:
            return None, "No local file yet, so no cover to show"
        data = self._cover_bytes(path)
        if not data:
            return None, "No cover art in this file"
        try:
            from PIL import Image, ImageOps, ImageTk
        except ImportError:
            return None, "Install Pillow (pip install pillow) to see covers"
        try:
            picture = Image.open(io.BytesIO(data))
            picture.draft("RGB", (size, size))  # a big JPEG is read at a half or a quarter of its size: twice as fast
            return ImageTk.PhotoImage(ImageOps.fit(picture.convert("RGB"), (size, size))), ""
        except Exception:
            return None, "The cover in this file could not be read"

    def _update_preview(self):
        """Shows the selected song's cover; with no single selection, the one that is playing."""
        sel = self._selected_rows() if len(self.tree.selection()) == 1 else []
        row = sel[0] if sel else self.player.current
        self._preview_row = row
        if not self._cover_waits("preview", row["local_path"] if row else None):
            self._show_preview(row["local_path"] if row else None)
        self.preview_title.set(row["title"] if row else "")
        self.preview_artist.set((row["artist"] or "Unknown artist") if row else "")
        self.preview_facts.set(self._song_facts(row["id"]) if row else "")
        names = [n for n, _ in self.membership.get(row["id"], ())] if row else []
        self.preview_lists.set("" if not row else "In no playlist" if not names else
                               f"In {len(names)} playlist{'s' if len(names) != 1 else ''}: {', '.join(names)}")

    def _show_preview(self, path):
        img, why = self._cover_image(path, PREVIEW)
        if self._preview_row is None:
            why = "Select a song to preview its cover"
        self._preview_img = img or self._preview_blank
        self.preview.configure(image=self._preview_img, text="" if img else why)

    def _song_facts(self, tid):
        """Length, plays and genre of a song, as the library has them now."""
        r = self.lib.conn.execute("SELECT play_count,last_played,duration,genre FROM tracks WHERE id=?", (tid,)).fetchone()
        if r is None:
            return ""
        played = "never played" if not r["play_count"] else f"played {r['play_count']}x" + (
            f", last {time.strftime('%Y-%m-%d', time.localtime(r['last_played']))}" if r["last_played"] else "")
        return " · ".join(x for x in (_mmss(r["duration"]) if r["duration"] else "", played, r["genre"]) if x)

    def _preview_all_lists(self):
        """Every playlist the song is in and whose it is, for the bubble on the line that has room for a few."""
        m = self.membership.get(self._preview_row["id"], []) if self._preview_row is not None else []
        lines = [f"{n} {YOURS}" if o == YOURS else f"{n} (owner: {o or 'unknown'})" for n, o in m[:LISTS_SHOWN]]
        return "\n".join(lines + ([f"and {len(m) - LISTS_SHOWN} more"] if len(m) > LISTS_SHOWN else []))

    def _open_big_cover(self):
        row = self._preview_row
        if row is None:
            return
        img, why = self._cover_image(row["local_path"], 520)
        if img is None:
            return messagebox.showinfo("Cover", why)
        win = self._toplevel(_fmt(row), "540x540")
        lab = tk.Label(win, image=img, bg=self.p["bg"], borderwidth=0)
        lab.image = img
        lab.pack(expand=True)
        win.bind("<Escape>", lambda e: win.destroy())
        win.focus_set()

    def _build_queue_tab(self, parent):
        # bottom-up so the buttons keep their space and only the list shrinks in a short window
        ttk.Button(parent, text="Save queue as playlist...", style="Side.TButton",
                   command=self.save_queue_as_playlist).pack(side="bottom", fill="x", pady=(4, 0))
        row = ttk.Frame(parent)
        row.pack(side="bottom", fill="x", pady=(4, 0))
        for text, cmd, w in (("▲", lambda: self._queue_move(-1), 3), ("▼", lambda: self._queue_move(1), 3),
                             ("Remove", self._queue_remove, 7), ("Clear", lambda: self.player.clear_up_next(), 6)):
            ttk.Button(row, text=text, style="Side.TButton", width=w, command=cmd).pack(side="left", fill="x",
                                                                                         expand=True, padx=1)
        self.queue_then = tk.StringVar()
        then = ttk.Label(parent, textvariable=self.queue_then, style="Dim.TLabel", wraplength=PREVIEW + 60)
        then.pack(side="bottom", fill="x")
        then.bind("<Configure>", lambda e: then.configure(wraplength=e.width - 2))
        self.queue_title = tk.StringVar()
        ttk.Label(parent, textvariable=self.queue_title, style="Section.TLabel").pack(side="top", anchor="w")
        wrap = ttk.Frame(parent)
        wrap.pack(side="top", fill="both", expand=True, pady=(4, 4))
        self.queue_list = self._listbox(wrap, width=24, height=4, selectmode="extended", activestyle="none",
                                        exportselection=False)
        sb = SideScroll(wrap, self.queue_list.yview, lambda: self.p)
        self.queue_list.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.queue_list.pack(side="left", fill="both", expand=True)
        self.queue_list.bind("<Double-1>", lambda e: self._queue_play())
        self.queue_list.bind("<Delete>", lambda e: self._queue_remove())
        self._refresh_queue()

    def _refresh_queue(self):
        if not hasattr(self, "queue_list"):
            return
        n = len(self.player.up_next)
        self.queue_title.set(f"UP NEXT · {n} SONG{'S' if n != 1 else ''}" if n else "UP NEXT · EMPTY")
        keep = set(self.queue_list.curselection())
        self.queue_list.delete(0, "end")
        for i, r in enumerate(self.player.up_next, 1):
            self.queue_list.insert("end", f"{i}. {_fmt(r)}")
        for i in keep:
            if i < n:
                self.queue_list.selection_set(i)
        nxt = self.player.peek_context()
        if nxt is not None and self.player.current is not None:
            text = f"{'After queue' if n else 'Next'}: {_fmt(nxt)}"
            self.queue_then.set(text if len(text) <= 34 else text[:33] + "…")
        else:
            self.queue_then.set("" if n else "Right-click a song: Play next / Add to queue")

    def _queue_sel(self):
        return list(self.queue_list.curselection())

    def _queue_play(self):
        sel = self._queue_sel()
        if sel:
            self.player.play_up_next(sel[0])

    def _queue_remove(self):
        self.player.remove_up_next(self._queue_sel())

    def _queue_move(self, delta):
        sel = self._queue_sel()
        if len(sel) == 1:
            j = self.player.move_up_next(sel[0], delta)
            self.queue_list.selection_clear(0, "end")
            self.queue_list.selection_set(j)

    def _queue_add(self, rows, where, at=None):
        if not audio.available():
            return messagebox.showinfo("Player", "pygame is not installed (pip install pygame).")
        rows = list(rows)
        playable = [r for r in rows if r["local_path"] and audio.is_playable(r["local_path"])]
        if not playable:
            return messagebox.showinfo("Queue", "None of the selected songs can be played here: they have no local "
                                       "file (or an m4a/wma/aac file, which the built-in player cannot play).")
        if at is not None:
            self.player.insert_up_next(at, playable)
        else:
            (self.player.add_next if where == "next" else self.player.add_last)(playable)
        skipped = len(rows) - len(playable)
        self.status.set(f"Queued {len(playable)} song(s)" + (f" ({skipped} without a playable file skipped)" if skipped else ""))
        if self.player.current is None:
            self.player.next()  # nothing was playing: start with the queue

    def queue_selected(self, where="last"):
        rows = self._selected_rows()
        if rows:
            self._queue_add(rows, where)

    def save_queue_as_playlist(self):
        rows = list(self.player.up_next)
        if not rows:
            return messagebox.showinfo("Queue", "The queue is empty.")
        self._create_playlist(rows)

    HISTORY_ROWS = 300

    def _build_history_tab(self, parent):
        row = ttk.Frame(parent)
        row.pack(side="bottom", fill="x", pady=(4, 0))
        ttk.Button(row, text="Clear history...", style="Side.TButton", command=self.clear_history).pack(side="left", fill="x", expand=True)
        self.history_title = tk.StringVar()
        ttk.Label(parent, textvariable=self.history_title, style="Section.TLabel").pack(side="top", anchor="w")
        wrap = ttk.Frame(parent)
        wrap.pack(side="top", fill="both", expand=True, pady=(4, 0))
        self.history_list = self._listbox(wrap, width=24, height=4, selectmode="extended", activestyle="none",
                                          exportselection=False)
        sb = SideScroll(wrap, self.history_list.yview, lambda: self.p)
        self.history_list.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.history_list.pack(side="left", fill="both", expand=True)
        self.history_list.bind("<Double-1>", lambda e: self._history_play())
        self.history_list.bind("<Button-3>", self._history_menu)
        self._history_rows = []
        self._refresh_history()

    def _refresh_history(self):
        if not hasattr(self, "history_list"):
            return
        self._history_rows = self.lib.history(limit=self.HISTORY_ROWS)
        total = self.lib.history_count()
        self.history_title.set(f"HISTORY · {total} PLAY{'S' if total != 1 else ''}" if total else "HISTORY · EMPTY")
        self.history_list.delete(0, "end")
        for line in history.lines(self._history_rows):
            self.history_list.insert("end", line)

    def _history_sel(self):
        return [self._history_rows[i] for i in self.history_list.curselection() if i < len(self._history_rows)]

    def _history_play(self):
        rows = self._history_sel()
        if not rows:
            return
        r = rows[0]
        if r["local_path"] and audio.is_playable(r["local_path"]):
            self._start_queue([r], 0)
        else:
            self._open(r, count=True)

    def _history_menu(self, event):
        i = self.history_list.nearest(event.y)
        if i < 0 or i >= len(self._history_rows):
            return
        if i not in self.history_list.curselection():
            self.history_list.selection_clear(0, "end")
            self.history_list.selection_set(i)
        rows = self._history_sel()
        playable = [r for r in rows if r["local_path"] and audio.is_playable(r["local_path"])]
        m = self._new_menu()
        m.add_command(label="Play", command=self._history_play)
        if playable:
            m.add_command(label="Play next", command=lambda: self._queue_add(playable, "next"))
            m.add_command(label="Add to queue", command=lambda: self._queue_add(playable, "last"))
        m.add_command(label="Show in the song list", command=lambda: self._show_song(rows[0]))
        m.add_command(label="Show on the map", command=lambda: self.show_on_map(rows[:1]))
        self._add_show_file(m, self._history_rows[i])
        m.post(event.x_root, event.y_root)

    def _show_song(self, r):
        self._to_songs()
        self.search.set(r["title"])
        self.show.set("all")
        self.playlist.set("(all)")
        self.owner.set("(all)")
        self.refresh()

    def clear_history(self):
        n = self.lib.history_count()
        if not n:
            return messagebox.showinfo("History", "The history is already empty.")
        if messagebox.askyesno("Clear history", f"Delete all {n} entries of the play history?\n\n"
                               "The play count and last-played date of each song stay as they are.",
                               default="no"):
            self.lib.clear_history()
            self._refresh_history()

    def _build_playlists_tab(self, parent):
        row = ttk.Frame(parent)
        row.pack(side="bottom", fill="x", pady=(4, 0))
        ttk.Button(row, text="New...", style="Side.TButton", command=self.new_playlist).pack(side="left", padx=(0, 4))
        ttk.Button(row, text="Add selected songs", style="Accent.TButton",
                   command=self._pl_tab_add_selected).pack(side="left", fill="x", expand=True)
        head = ttk.Frame(parent)
        head.pack(side="top", fill="x")
        ttk.Label(head, text="PLAYLISTS", style="Section.TLabel").pack(side="left")
        self.pl_filter = tk.StringVar()
        ttk.Entry(head, textvariable=self.pl_filter, width=14).pack(side="right")
        ttk.Label(head, text="filter", style="Dim.TLabel").pack(side="right", padx=(0, 4))
        self.pl_filter.trace_add("write", lambda *a: self._refresh_pl_list())
        wrap = ttk.Frame(parent)
        wrap.pack(side="top", fill="both", expand=True, pady=(4, 0))
        self.pl_list = self._listbox(wrap, width=24, height=4, selectmode="extended", activestyle="none",
                                     exportselection=False)
        sb = SideScroll(wrap, self.pl_list.yview, lambda: self.p,
                        lambda: place_text(self.pl_list.yview(), len(self._pl_names), self._pl_names.__getitem__))
        self.pl_list.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.pl_list.pack(side="left", fill="both", expand=True)
        self.pl_list.bind("<Double-1>", lambda e: self._pl_tab_open())
        self.pl_list.bind("<Button-3>", self._pl_menu)
        self.pl_list.bind("<Map>", lambda e: self._pl_unfilled and self._fill_pl_list())  # the tab was opened
        self._pl_unfilled = True
        self._pl_names = []
        self._pl_manual = set()

    def _refresh_pl_list(self):
        if not hasattr(self, "pl_list"):
            return
        mine = self.lib.manual_playlists()
        self._pl_manual = set(mine)
        words = search_words(self.pl_filter.get())
        others = sorted((n for n in self.pl_info if n not in self._pl_manual), key=str.lower)
        self._pl_names = [n for n in list(mine) + others if has_words(self._pl_fold.get(n, fold(n)), words)]
        self.pl_list.delete(0, "end")
        # the emoji in playlist names make Windows load fonts, half a second of them: not before the tab is looked at
        self._pl_unfilled = True
        if self.pl_list.winfo_ismapped():
            self._fill_pl_list()

    def _fill_pl_list(self):
        self._pl_unfilled = False
        for i, n in enumerate(self._pl_names):
            owner, count = self.pl_info.get(n, ("", 0))
            mine_ = n in self._pl_manual
            self.pl_list.insert("end", f"{n}  ·  {count}" + ("" if mine_ or not owner else f"  ·  {owner}"))
            if not mine_:
                self.pl_list.itemconfigure(i, foreground=self.p["fg2"])
        cur = self._playlist_arg()
        if cur in self._pl_names:
            self.pl_list.selection_set(self._pl_names.index(cur))

    def _pl_tab_selected(self):
        sel = self.pl_list.curselection()
        return self._pl_names[sel[0]] if sel else None

    def _pl_tab_selected_all(self):
        return [self._pl_names[i] for i in self.pl_list.curselection() if i < len(self._pl_names)]

    def _pl_tab_open(self):
        name = self._pl_tab_selected()
        if name:
            self._to_songs()
            self._open_playlist(name)

    def _pl_menu(self, event):
        i = self.pl_list.nearest(event.y)
        box = self.pl_list.bbox(i) if self._pl_names else None
        if not box or not (box[1] <= event.y <= box[1] + box[3]):
            return
        if i not in self.pl_list.curselection():
            self.pl_list.selection_clear(0, "end")
            self.pl_list.selection_set(i)
        picked = self._pl_tab_selected_all()
        name = self._pl_names[i]
        m = self._new_menu()
        if len(picked) > 1:
            m.add_command(label=f"Download {len(picked)} playlists (one folder each)...",
                          command=lambda: self.download_playlists(picked))
            m.post(event.x_root, event.y_root)
            return
        m.add_command(label="Open playlist", command=lambda: self._open_playlist(name))
        m.add_command(label="Show on the map", command=lambda: self.show_list_on_map(name, False))
        m.add_command(label="Download playlist...", command=lambda: self.download_playlist(name))
        m.add_separator()
        if name in self._pl_manual:
            m.add_command(label="Rename...", command=lambda: self._pl_tab_action(self.rename_playlist))
        else:
            m.add_command(label="Open in Spotify / YouTube",
                          command=lambda: (self._open_playlist(name), self.open_playlist_online()))
        m.add_command(label="Delete...", command=lambda: self._pl_tab_action(self.delete_playlist))
        m.post(event.x_root, event.y_root)

    def download_playlist(self, name):
        """Open the playlist and offer its missing songs for download."""
        self._open_playlist(name)
        self.download()

    def _pl_tab_action(self, fn):
        name = self._pl_tab_selected()
        if not name:
            return messagebox.showinfo("Playlists", "Select a playlist in the list first.")
        self._open_playlist(name)
        fn()

    def _open_playlist(self, name):
        if self._on_favourites:
            self._to_songs()
        self.owner.set("(all)")
        self._update_playlist_values()
        self.playlist.set(name)
        self.refresh()
