"""Tkinter front end for the music library (pygame for playback; Pillow optional for cover art)."""
import argparse
import io
import os
import queue
import sqlite3
import tempfile
import threading
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from . import dedupe as dd
from . import download as dl
from . import art, export, files, history, hotkeys, importers, menus, pick, playlist_page, presence, share, smart, stats, sync, tags, theme, tray
from . import player as audio
from .db import Library, beside, default_path

MAX_ROWS = 3000
SMART = "★ "          # prefix that marks a smart playlist in the playlist dropdown
FAILED_LOG = "failed_downloads.json"
COVER = 56
PREVIEW = 176      # side-panel cover preview, pixels

PRESETS = [
    ("Added in the last 2 weeks", "added:<14d"),
    ("On disk, never played", "local plays:0"),
    ("Forgotten favourites", "plays:>=3 unplayed:90d"),
    ("In no playlist", "orphan"),
    ("In 3+ playlists, no file yet", "playlists:>=3 missing"),
    ("Short and sweet (under 3 min, on disk)", "local duration:<180"),
]


class _Job:
    """What a background task gets to report back: call it with a message, `.count(done, total)` for
    progress, and watch `.cancel` (an Event the Cancel button sets). Safe to use from the worker thread."""

    def __init__(self, q):
        self._q = q
        self.cancel = threading.Event()
        self._last = 0.0

    def __call__(self, message):
        self._q.put(("log", message))

    def count(self, done, total):
        now = time.monotonic()
        if done >= total or now - self._last >= 0.1:  # a scan of 20,000 files must not flood the UI
            self._last = now
            self._q.put(("count", done, total))


def _import_summary(r, kind):
    """Readable text for the result of an import, with a hint when songs are missing."""
    got, want = r.get("tracks") or 0, r.get("expected") or 0
    text = f"Imported '{r.get('playlist')}': {got} of {want} songs." if want else f"Imported '{r.get('playlist')}': {got} songs."
    if kind == "spotify" and want and got < want:
        text += ("\n\nSpotify only hands over the first ~30 songs of a playlist on a plain page read; the rest is read "
                 "with a hidden Edge window through the 'playwright' package.\nInstall it (pip install playwright) and "
                 "make sure Microsoft Edge is installed, then import this playlist again.")
    return text


def _fmt(r):
    return f"{r['artist']} - {r['title']}" if r["artist"] else r["title"]


def _eta(sec):
    sec = int(sec)
    return f"{sec // 3600}h {sec % 3600 // 60}m" if sec >= 3600 else f"{sec // 60}m {sec % 60:02d}s" if sec >= 60 else f"{sec}s"


def _mmss(sec):
    sec = int(max(0, sec or 0))
    return f"{sec // 60}:{sec % 60:02d}"


class App(tk.Tk):
    def __init__(self, db_path=None):
        tray.set_app_id()
        super().__init__()
        self.withdraw()  # shown once built, with its title bar already in the theme's colours
        self.title("Music Library")
        self._set_icon()
        self.geometry("1280x780")
        self.minsize(1000, 640)
        self.db_path = db_path = db_path or default_path()
        self.failed_log = beside(db_path, FAILED_LOG)  # with the library, not wherever the app was started
        self.lib = Library(db_path)
        self.q = queue.Queue()
        self.busy = False
        self.theme_name = self.lib.get_setting("theme", "dark")
        self.p = theme.apply(self, self.theme_name)
        self._shown = []
        self._row_tag = {}
        self._playing_iid = None
        self._dragging = False
        self._sort = ("artist", False)
        self._cover_img = None
        self._unsaved_plays = []     # (track id, time) of listens the database was too busy to take yet
        self._plays_retry_at = 0.0
        self.player = audio.Player(on_change=self._player_changed, on_play_counted=self._play_counted,
                                   on_unplayable=self._unplayable, on_queue=self._refresh_queue)
        try:
            self.player.volume = float(self.lib.get_setting("volume", "0.8"))
        except ValueError:
            pass
        self.player.device = self.lib.get_setting("audio_device") or None
        self.device_var = tk.StringVar(value=self.player.device or "")
        self._build()
        self._init_presence()
        self._init_hotkeys()
        self._init_tray()
        self._build_menu()
        self._bind_keys()
        self.refresh_playlists()
        self.refresh()
        self._show_view(save=False, fill=False)  # the page used last time
        self._update_preview()
        self.protocol("WM_DELETE_WINDOW", self._on_window_close)
        theme.title_bar(self, self.p)
        tray.enable_pinning(self, self.db_path)  # before the taskbar button exists, which reads it
        self.deiconify()
        self.after(100, self._pump)
        self.after(250, self._tick)

    # ---- UI ---------------------------------------------------------------
    def _build(self):
        # bottom first so it keeps its space when the window shrinks
        self._build_player_bar()
        self.status = tk.StringVar()
        statusbar = ttk.Frame(self, style="Status.TFrame")
        statusbar.pack(side="bottom", fill="x")
        ttk.Label(statusbar, textvariable=self.status, style="Status.TLabel", anchor="w").pack(
            side="left", fill="x", expand=True)
        # progress of the running background task; only packed while one is running
        self.progress_box = ttk.Frame(statusbar, style="Status.TFrame")
        self.progress_text = tk.StringVar()
        ttk.Label(self.progress_box, textvariable=self.progress_text, style="Status.TLabel").pack(side="left", padx=(0, 6))
        self.progress = ttk.Progressbar(self.progress_box, length=180, mode="determinate")
        self.progress.pack(side="left", padx=(0, 8))
        self.cancel_btn = ttk.Button(self.progress_box, text="Cancel", style="Side.TButton", width=8,
                                     command=self._cancel_job)
        self.cancel_btn.pack(side="left", padx=(0, 6), pady=1)
        self._job = None
        self.detail = tk.StringVar()
        ttk.Label(self, textvariable=self.detail, style="Dim.TLabel", anchor="w", wraplength=1100,
                  padding=(10, 4)).pack(side="bottom", fill="x")

        self._top_row = row = ttk.Frame(self, padding=(10, 10, 10, 4))
        row.pack(side="top", fill="x")
        # Songs | Playlists: which page fills the main area; each brings its own bar of filters
        self.view = tk.StringVar(value="playlists" if self.lib.get_setting("view") == "playlists" else "songs")
        switch = ttk.Frame(row)
        switch.pack(side="left", padx=(0, 14))
        for text, val in (("Songs", "songs"), ("Playlists", "playlists")):
            ttk.Radiobutton(switch, text=text, value=val, variable=self.view, style="Seg.TRadiobutton",
                            takefocus=False, command=self._show_view).pack(side="left")
        self._songs_bar = top = ttk.Frame(row)
        ttk.Label(top, text="Playlist", style="Dim.TLabel").pack(side="left")
        self.playlist = tk.StringVar(value="(all)")
        self.pl_box = ttk.Combobox(top, textvariable=self.playlist, state="readonly", width=34)
        self.pl_box.pack(side="left", padx=(4, 10))
        self.pl_box.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        ttk.Label(top, text="Owner", style="Dim.TLabel").pack(side="left")
        self.owner = tk.StringVar(value="(all)")
        self.owner_box = ttk.Combobox(top, textvariable=self.owner, state="readonly", width=24)
        self.owner_box.pack(side="left", padx=(4, 10))
        self.owner_box.bind("<<ComboboxSelected>>", lambda e: self._owner_changed())
        self.show = tk.StringVar(value="all")
        for text, val in (("All", "all"), ("Local", "local"), ("Missing", "missing")):
            ttk.Radiobutton(top, text=text, value=val, variable=self.show, command=self.refresh).pack(side="left", padx=3)
        self.search = tk.StringVar()
        self.search_entry = ttk.Entry(top, textvariable=self.search, width=30)
        self.search_entry.pack(side="right")
        self.search_entry.bind("<KeyRelease>", lambda ev: self.refresh())
        ttk.Label(top, text="Search", style="Dim.TLabel").pack(side="right", padx=(0, 6))

        body = ttk.Frame(self)
        body.pack(side="top", fill="both", expand=True, padx=10, pady=(4, 6))
        side = ttk.Frame(body, padding=(10, 0, 0, 0))
        side.pack(side="right", fill="y")
        main = ttk.Frame(body)
        main.pack(side="left", fill="both", expand=True)
        self._songs_view = center = ttk.Frame(main)
        self._build_preview(side)
        self.nb = notebook = ttk.Notebook(side)
        notebook.pack(side="top", fill="both", expand=True, pady=(8, 0))
        queue_tab = ttk.Frame(notebook, padding=(8, 6))
        playlists_tab = ttk.Frame(notebook, padding=(8, 6))
        history_tab = ttk.Frame(notebook, padding=(8, 6))
        actions_page = ttk.Frame(notebook)
        notebook.add(queue_tab, text="Queue")
        notebook.add(playlists_tab, text="Playlists")
        notebook.add(history_tab, text="History")
        notebook.add(actions_page, text="Actions")
        actions = self._scrolled(actions_page)
        self._build_queue_tab(queue_tab)
        self._build_playlists_tab(playlists_tab)
        self._build_history_tab(history_tab)

        cols = ("order", "artist", "title", "plays", "local", "sources", "playlist", "owner")
        self.tree = ttk.Treeview(center, columns=cols, show="headings", selectmode="extended")
        widths = (("order", 46, "e"), ("artist", 200, "w"), ("title", 280, "w"), ("plays", 62, "e"), ("local", 60, "center"),
                  ("sources", 76, "center"), ("playlist", 200, "w"), ("owner", 140, "w"))
        for c, w, anchor in widths:
            self.tree.heading(c, text="#" if c == "order" else c.capitalize(), command=lambda c=c: self._sort_by(c))
            self.tree.column(c, width=w, anchor=anchor)
        sb = ttk.Scrollbar(center, command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        self.tree.bind("<Double-1>", lambda e: self.play_selected())
        self.tree.bind("<Return>", lambda e: self.play_selected())
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.show_detail())
        self.tree.bind("<Button-3>", self._tree_menu)
        self._tree_tags()
        self.pl_page = playlist_page.PlaylistsPage(self, row, main)

        def section(text):
            ttk.Label(actions, text=text.upper(), style="Section.TLabel").pack(anchor="w", pady=(8, 2))

        def button(*items, accent=False):
            """One full-width button, or several side by side."""
            row = ttk.Frame(actions)
            row.pack(fill="x", pady=1)
            for i, (text, cmd) in enumerate(items):
                ttk.Button(row, text=text, command=cmd, style="Accent.TButton" if accent else "Side.TButton"
                           ).pack(side="left", fill="x", expand=True, padx=(0 if i == 0 else 3, 0))

        section("Listen")
        button(("Random pick", self.random_pick), accent=True)
        button(("Surprise me (forgotten playlist)", self.surprise))
        button(("Play selected", self.play_selected), ("Play all shown", self.play_all))
        section("Share")
        button(("Open in Spotify", self.open_song_online), ("Copy link(s)", self.copy_links))
        button(("Post playlist to Discord...", self.discord))
        section("Playlists")
        button(("New playlist...", self.new_playlist), ("Add to playlist ▾", self._popup_add_menu))
        button(("Update playlist...", self.update_playlist), ("Smart playlists...", self.smart_manager))
        section("Files")
        button(("Download missing", self.download), ("Retry failed", self.retry_failed))
        button(("Stats dashboard", self.show_stats))
        self._init_drag()

    def _build_player_bar(self):
        p = self.p
        bar = ttk.Frame(self, style="Card.TFrame", padding=(12, 8))
        bar.pack(side="bottom", fill="x")
        self._placeholder = tk.PhotoImage(width=COVER, height=COVER)
        self._placeholder.put(p["surface2"], to=(0, 0, COVER, COVER))
        self.cover = tk.Label(bar, image=self._placeholder, bg=p["surface"], borderwidth=0)
        self.cover.pack(side="left", padx=(0, 12))
        self._cover_img = self._placeholder

        info = ttk.Frame(bar, style="Card.TFrame")
        info.pack(side="left", fill="x", expand=True)
        self.now_title = tk.StringVar(value="Nothing playing")
        self.now_artist = tk.StringVar(value="Double-click a track, or press Random pick")
        ttk.Label(info, textvariable=self.now_title, style="Title.TLabel").pack(anchor="w")
        ttk.Label(info, textvariable=self.now_artist, style="CardDim.TLabel").pack(anchor="w")
        seekrow = ttk.Frame(info, style="Card.TFrame")
        seekrow.pack(fill="x", pady=(4, 0))
        self.pos_text = tk.StringVar(value="0:00")
        self.dur_text = tk.StringVar(value="0:00")
        ttk.Label(seekrow, textvariable=self.pos_text, style="CardDim.TLabel", width=5).pack(side="left")
        self.seek_var = tk.DoubleVar(value=0)
        self.seek = ttk.Scale(seekrow, from_=0, to=100, variable=self.seek_var, orient="horizontal")
        self.seek.pack(side="left", fill="x", expand=True, padx=4)
        self.seek.bind("<ButtonPress-1>", lambda e: setattr(self, "_dragging", True))
        self.seek.bind("<ButtonRelease-1>", self._seek_release)
        ttk.Label(seekrow, textvariable=self.dur_text, style="CardDim.TLabel", width=5).pack(side="left")

        ctl = ttk.Frame(bar, style="Card.TFrame")
        ctl.pack(side="left", padx=14)
        ttk.Button(ctl, text="⏮", style="Tool.TButton", width=3, command=self.player.previous).pack(side="left")
        self.play_btn = ttk.Button(ctl, text="▶", style="Tool.TButton", width=3, command=self.toggle_play)
        self.play_btn.pack(side="left", padx=2)
        ttk.Button(ctl, text="⏭", style="Tool.TButton", width=3, command=self.player.next).pack(side="left")

        extra = ttk.Frame(bar, style="Card.TFrame")
        extra.pack(side="left")
        self.shuffle_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(extra, text="Shuffle", style="Toggle.TCheckbutton", variable=self.shuffle_var,
                        command=lambda: self.player.set_shuffle(self.shuffle_var.get())).pack(side="left")
        self.repeat_text = tk.StringVar(value="Repeat: off")
        ttk.Button(extra, textvariable=self.repeat_text, style="Side.TButton", width=11,
                   command=self._cycle_repeat).pack(side="left", padx=4)
        ttk.Label(extra, text="Vol", style="CardDim.TLabel").pack(side="left", padx=(8, 2))
        self.vol = ttk.Scale(extra, from_=0, to=1, orient="horizontal", length=90,
                             command=lambda v: self.player.set_volume(float(v)))
        self.vol.set(self.player.volume)
        self.vol.pack(side="left")
        self.vol.bind("<ButtonRelease-1>", lambda e: self.lib.set_setting("volume", f"{self.player.volume:.2f}"))

    def _build_menu(self):
        """The menus, in a bar of the theme's colours under the title bar. A native menu bar can't take colours on
        Windows (it stayed white over the dark theme), so these are flat menu buttons with the app's own menus
        (menus.py). As in a native bar, Alt + a letter opens a menu and the letters show underlined while Alt is
        held."""
        bar = ttk.Frame(self, style="Menubar.TFrame", padding=(4, 0))
        bar.pack(side="top", fill="x", before=self._top_row)
        ttk.Frame(self, style="Rule.TFrame", height=1).pack(side="top", fill="x", before=self._top_row)
        self.menubar = menus.MenuBar()
        self._menu_keys = {}  # letter -> (menu button, index of the letter in its label)

        def menu(label, key=None):
            key = (key or label[0]).lower()
            btn = ttk.Menubutton(bar, text=label, style="Menubar.TMenubutton", takefocus=False)
            btn.pack(side="left")
            m = self._new_menu()
            self.menubar.add(btn, m)
            self._menu_keys[key] = (btn, label.lower().index(key))
            return m

        m = menu("File")
        m.add_command(label="Import Spotify URL...", command=lambda: self.import_url("spotify"))
        m.add_command(label="Import YouTube URL...", command=lambda: self.import_url("youtube"))
        m.add_command(label="Import Spotify profile URL...", command=self.import_profile)
        m.add_command(label="Import old JSON...", command=self.import_json)
        m.add_separator()
        m.add_command(label="Scan folder...", command=self.scan)
        m.add_command(label="Export .m3u...", command=self.export_m3u)
        m.add_separator()
        m.add_command(label="Quit", command=self._close)
        m = menu("Playlists")
        m.add_command(label="New playlist...", command=self.new_playlist)
        self.add_menu = self._new_menu(postcommand=self._fill_add_menu)
        m.add_cascade(label="Add selected songs to", menu=self.add_menu)
        m.add_command(label="Remove selected songs from this playlist", command=self.remove_from_playlist)
        m.add_separator()
        m.add_command(label="Rename this playlist...", command=self.rename_playlist)
        m.add_command(label="Delete this playlist...", command=self.delete_playlist)
        m.add_command(label="Download the playlists highlighted in the Playlists tab...",
                      command=lambda: self.download_playlists(self._pl_tab_selected_all()))
        m.add_separator()
        m.add_command(label="Save the shown list as a playlist...", command=self.save_shown_as_playlist)
        m.add_command(label="Save the queue as a playlist...", command=self.save_queue_as_playlist)
        m = menu("Library")
        m.add_command(label="Relink loose files to library tracks...", command=self.relink)
        m.add_command(label="Find duplicates (by name)", command=self.dedupe)
        m.add_command(label="Find duplicates (by audio fingerprint)", command=self.dedupe_audio)
        m.add_command(label="Fingerprint local files", command=self.fingerprint_files)
        m.add_separator()
        m.add_command(label="Write artist/title tags to files...", command=self.tag_files)
        m.add_command(label="Forget deleted files (prune)", command=self.prune)
        m = menu("Online")
        m.add_command(label="Open song in Spotify", command=self.open_song_online)
        m.add_command(label="Open playlist in Spotify", command=self.open_playlist_online)
        m.add_command(label="Copy song link(s)", command=self.copy_links)
        m.add_command(label="Copy playlist link", command=self.copy_playlist_link)
        m.add_separator()
        m.add_command(label="Update playlist from Spotify/YouTube...", command=self.update_playlist)
        m.add_command(label="Post playlist to Discord...", command=self.discord)
        m = menu("Download")
        m.add_command(label="Download missing...", command=self.download)
        m.add_command(label="Retry failed downloads...", command=self.retry_failed)
        m = menu("Player", "y")  # P is Playlists
        m.add_command(label="Play / pause", accelerator="Space", command=self.toggle_play)
        m.add_command(label="Next", accelerator="Ctrl+Right", command=self.player.next)
        m.add_command(label="Previous", accelerator="Ctrl+Left", command=self.player.previous)
        m.add_separator()
        m.add_checkbutton(label="Global hotkeys: Ctrl+Alt + Up play/pause, Left/Right previous/next, Down random",
                          variable=self.hotkeys_on, command=self._toggle_hotkeys)
        m.add_separator()
        m.add_command(label="Play selected next", command=lambda: self.queue_selected("next"))
        m.add_command(label="Add selected to queue", command=lambda: self.queue_selected("last"))
        m.add_command(label="Clear queue", command=self.player.clear_up_next)
        m.add_separator()
        self.device_menu = self._new_menu(postcommand=self._fill_device_menu)
        m.add_cascade(label="Audio output", menu=self.device_menu)
        m = menu("View")
        m.add_radiobutton(label="Songs", variable=self.view, value="songs", accelerator="Ctrl+1",
                          command=self._show_view)
        m.add_radiobutton(label="Playlists", variable=self.view, value="playlists", accelerator="Ctrl+2",
                          command=self._show_view)
        m.add_separator()
        m.add_command(label="Switch dark / light theme", command=self.toggle_theme)
        m.add_separator()
        m.add_checkbutton(label="Show what I'm playing on Discord", variable=self.presence_on,
                          command=self._toggle_presence)
        m.add_checkbutton(label="Show album art on Discord (looks the cover up online)", variable=self.presence_art,
                          command=self._toggle_presence_art)
        m.add_command(label="Discord Application ID...", command=self._ask_client_id)
        m.add_command(label="Stats dashboard (opens in browser)", command=self.show_stats)
        m.add_separator()
        m.add_checkbutton(label="Close button hides the window to the tray (music keeps playing)",
                          variable=self.close_to_tray, command=self._toggle_close_to_tray)
        m = menu("Help")
        m.add_command(label="Smart playlist query help", command=lambda: messagebox.showinfo("Smart playlists", smart.help_text()))

        self._mnemonics_shown = False
        self.bind_all("<Alt-KeyPress>", self._menu_key, add="+")
        self.bind_all("<KeyPress-Alt_L>", lambda e: self._show_mnemonics(True), add="+")
        self.bind_all("<KeyRelease-Alt_L>", lambda e: self._show_mnemonics(False), add="+")
        self.bind("<FocusOut>", lambda e: None if self.menubar.is_open() else self._show_mnemonics(False), add="+")

    def _show_mnemonics(self, on):
        if on != self._mnemonics_shown:
            self._mnemonics_shown = on
            for btn, i in self._menu_keys.values():
                btn.configure(underline=i if on else -1)

    def _menu_key(self, event):
        """Alt + a menu's letter opens that menu."""
        if event.state & 0x4:  # Ctrl+Alt is AltGr on many keyboards: it types a character, it is no shortcut
            return None
        hit = self._menu_keys.get(event.keysym.lower())
        if hit is None:
            return None
        self._show_mnemonics(True)
        self.menubar.open(hit[0], keyboard=True, on_close=lambda: self._show_mnemonics(False))
        return "break"

    def _fill_device_menu(self):
        """Rebuilt each time it opens, so a device plugged in meanwhile shows up."""
        dm = self.device_menu
        dm.delete(0, "end")
        dm.add_radiobutton(label="System default", variable=self.device_var, value="",
                           command=lambda: self._choose_device(None))
        names = self.player.devices() if audio.available() else []
        if self.player.device and self.player.device not in names:
            names.append(self.player.device)
        for name in names:
            dm.add_radiobutton(label=name, variable=self.device_var, value=name,
                               command=lambda n=name: self._choose_device(n))
        if not names:
            dm.add_command(label="(no output devices found)", state="disabled")

    def _choose_device(self, name):
        try:
            self.player.set_device(name)
        except Exception as exc:
            self.device_var.set(self.player.device or "")
            return messagebox.showerror("Audio output", f"Could not use that output device:\n{exc}")
        self.device_var.set(self.player.device or "")
        self.lib.set_setting("audio_device", self.player.device or "")
        self.status.set(f"Audio output: {self.player.device or 'system default'}")

    def _bind_keys(self):
        self.bind_all("<space>", self._space)
        self.bind_all("<Control-Key-1>", lambda e: self.set_view("songs"))
        self.bind_all("<Control-Key-2>", lambda e: self.set_view("playlists"))
        self.bind_all("<Control-Right>", lambda e: self.player.next())
        self.bind_all("<Control-Left>", lambda e: self.player.previous())
        # the same Ctrl+Alt+arrows as the global hotkeys, for when those are off or unavailable
        for key, action in (("Up", "play_pause"), ("Right", "next"), ("Left", "previous"), ("Down", "random")):
            self.bind_all(f"<Control-Alt-{key}>", lambda e, a=action: self._hotkey(a))

    # ---- window icon and system tray (the close button hides the window; the tray icon brings it back) ----
    def _set_icon(self):
        try:
            if os.name == "nt":
                self.iconbitmap(default=str(tray.ICON_PATH))
            else:
                self._icon_img = tk.PhotoImage(file=str(tray.ICON_PATH.with_suffix(".png")))
                self.iconphoto(True, self._icon_img)
        except tk.TclError:
            pass

    def _init_tray(self):
        self.tray = tray.Tray(lambda action: self.q.put(("tray", action)), key=tray.instance_key(self.db_path))
        self.close_to_tray = tk.BooleanVar(value=self.lib.get_setting("close_to_tray", "1") == "1")
        self._tray_told = False
        self.tray.start()

    def _toggle_close_to_tray(self):
        self.lib.set_setting("close_to_tray", "1" if self.close_to_tray.get() else "0")

    def _on_window_close(self):
        if self.close_to_tray.get() and self.tray.running:
            self.hide_window()
        else:
            self._close()

    def hide_window(self):
        self.withdraw()
        if not self._tray_told:
            self._tray_told = True
            self.tray.notify("musiclib is still running", "The music keeps playing. Click the tray icon to open the "
                             "window again, or right-click it to quit.")

    def show_window(self):
        self.deiconify()
        self.state("normal")
        self.lift()
        self.focus_force()

    def toggle_window(self):
        if self.state() == "withdrawn" or self.state() == "iconic" or not self.winfo_viewable():
            self.show_window()
        else:
            self.hide_window()

    def _tray_action(self, action):
        if action == "toggle_window":
            self.toggle_window()
        elif action == "show_window":  # musiclib was started again on this library
            self.show_window()
        elif action == "quit":
            self._close()
        else:
            self._hotkey(action)

    def _tray_tooltip(self, row, state):
        if not getattr(self, "tray", None):
            return
        text = "musiclib"
        if row is not None:
            text = ("" if state == "playing" else "(paused) ") + _fmt(row)
        self.tray.set_tooltip(text[:120])

    # ---- global hotkeys (Ctrl+Alt + arrows, work while another window has focus) ----------
    def _init_hotkeys(self):
        self.hotkeys = hotkeys.GlobalHotkeys(lambda action: self.q.put(("hotkey", action)))
        self.hotkeys_on = tk.BooleanVar(value=self.lib.get_setting("global_hotkeys", "1") == "1")
        if self.hotkeys_on.get():
            self._start_hotkeys()

    def _start_hotkeys(self):
        if not hotkeys.supported():
            return self.status.set("Global hotkeys need Windows; Ctrl+Alt+arrows still work while this window has focus")
        self.hotkeys.start()
        if self.hotkeys.failed:
            self.status.set("Hotkeys not available (another program uses them): " + ", ".join(self.hotkeys.failed))

    def _toggle_hotkeys(self):
        on = self.hotkeys_on.get()
        self.lib.set_setting("global_hotkeys", "1" if on else "0")
        if on:
            self._start_hotkeys()
            if not self.hotkeys.failed and hotkeys.supported():
                self.status.set("Global hotkeys on: Ctrl+Alt+Up play/pause, Right next, Left previous, Down random")
        else:
            self.hotkeys.stop()
            self.status.set("Global hotkeys off (the same keys still work while this window has focus)")

    def _hotkey(self, action):
        handlers = {"play_pause": self.toggle_play, "next": self.player.next, "previous": self.player.previous,
                    "random": self.random_pick}
        if action in handlers:
            handlers[action]()
            self.status.set(f"Hotkey: {hotkeys.ACTION_LABELS[action]}")

    def _space(self, event):
        if isinstance(event.widget, (tk.Entry, ttk.Entry, ttk.Combobox, tk.Text)):
            return None
        self.toggle_play()
        return "break"

    def _tree_tags(self):
        p = self.p
        self.tree.tag_configure("even", background=p["surface"])
        self.tree.tag_configure("odd", background=p["stripe"])
        self.tree.tag_configure("playing", background=p["playing"], foreground=p["accent"])

    def _toplevel(self, title, geometry):
        win = tk.Toplevel(self)
        win.withdraw()  # shown with its title bar already in the theme's colours
        win.title(title)
        win.geometry(geometry)
        win.configure(bg=self.p["bg"])
        win.transient(self)
        theme.title_bar(win, self.p)
        win.deiconify()
        return win

    def _listbox(self, parent, **kw):
        lb = tk.Listbox(parent, **kw)
        theme.style_listbox(lb, self.p)
        return lb

    def toggle_theme(self):
        self.theme_name = "light" if self.theme_name == "dark" else "dark"
        self.lib.set_setting("theme", self.theme_name)
        self.p = theme.apply(self, self.theme_name)
        self._tree_tags()
        self.pl_page.restyle()
        theme.title_bar(self, self.p)
        for w in self.winfo_children():  # open windows such as the song details (not the drag ghost: it has no bar)
            if isinstance(w, tk.Toplevel) and not w.overrideredirect():
                theme.title_bar(w, self.p)
        self._placeholder.put(self.p["surface2"], to=(0, 0, COVER, COVER))
        self.cover.configure(bg=self.p["surface"])
        self._preview_blank.put(self.p["surface2"], to=(0, 0, PREVIEW, PREVIEW))
        self.preview.master.configure(bg=self.p["surface"], highlightbackground=self.p["border"])
        self.preview.configure(bg=self.p["surface"])
        theme.style_listbox(self.queue_list, self.p)
        self._actions_canvas.configure(bg=self.p["bg"])
        self.status.set(f"{self.theme_name.capitalize()} theme")

    def _scrolled(self, parent):
        """A frame inside `parent` that scrolls vertically when it is taller than the window allows."""
        canvas = tk.Canvas(parent, highlightthickness=0, borderwidth=0, bg=self.p["bg"], width=250)
        bar = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas, padding=(8, 0, 8, 6))
        window = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=bar.set)
        canvas.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width))

        def wheel(event):
            if inner.winfo_reqheight() > canvas.winfo_height():
                canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

        canvas.bind("<Enter>", lambda e: canvas.bind_all("<MouseWheel>", wheel))
        canvas.bind("<Leave>", lambda e: canvas.unbind_all("<MouseWheel>"))
        self._actions_canvas = canvas
        return inner

    # ---- cover preview (selected song) -------------------------------------------
    def _build_preview(self, side):
        p = self.p
        self._cover_cache = {}
        box = tk.Frame(side, bg=p["surface"], highlightthickness=1, highlightbackground=p["border"])
        box.pack(side="top", fill="x")
        self._preview_blank = tk.PhotoImage(width=PREVIEW, height=PREVIEW)
        self._preview_blank.put(p["surface2"], to=(0, 0, PREVIEW, PREVIEW))
        self._preview_img = self._preview_blank
        self._preview_row = None
        self.preview = tk.Label(box, image=self._preview_blank, bg=p["surface"], borderwidth=0, cursor="hand2")
        self.preview.pack(padx=8, pady=(8, 4))
        self.preview.bind("<Button-1>", lambda e: self._open_big_cover())
        self.preview_text = tk.StringVar()
        self._preview_caption = ttk.Label(box, textvariable=self.preview_text, style="CardDim.TLabel",
                                          anchor="center", justify="center", wraplength=PREVIEW)
        self._preview_caption.pack(fill="x", padx=8, pady=(0, 8))

    def _cover_bytes(self, path):
        if path not in self._cover_cache:
            if len(self._cover_cache) > 64:
                self._cover_cache.clear()
            self._cover_cache[path] = tags.read_cover(path)
        return self._cover_cache[path]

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
            return ImageTk.PhotoImage(ImageOps.fit(Image.open(io.BytesIO(data)).convert("RGB"), (size, size))), ""
        except Exception:
            return None, "The cover in this file could not be read"

    def _update_preview(self):
        """Shows the selected song's cover; with no single selection, the one that is playing."""
        sel = self._selected_rows() if len(self.tree.selection()) == 1 else []
        row = sel[0] if sel else self.player.current
        self._preview_row = row
        if row is None:
            img, text = None, "Select a song to preview its cover"
        else:
            img, why = self._cover_image(row["local_path"], PREVIEW)
            def clip(t):  # one line each keeps the layout still
                return t if len(t) <= 26 else t[:25] + "…"

            text = f"{clip(row['title'])}\n{clip(row['artist'] or 'Unknown artist')}\n" + ("" if img else clip(why))
        text += "\n" * max(0, 2 - text.count("\n"))  # always three lines tall, so the tabs below never jump
        self._preview_img = img or self._preview_blank
        self.preview.configure(image=self._preview_img)
        self.preview_text.set(text)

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

    # ---- queue ("up next", can mix songs from any playlist) ---------------------------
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
        ttk.Label(parent, textvariable=self.queue_then, style="Dim.TLabel", wraplength=PREVIEW + 60).pack(side="bottom", fill="x")
        self.queue_title = tk.StringVar()
        ttk.Label(parent, textvariable=self.queue_title, style="Section.TLabel").pack(side="top", anchor="w")
        wrap = ttk.Frame(parent)
        wrap.pack(side="top", fill="both", expand=True, pady=(4, 4))
        self.queue_list = self._listbox(wrap, width=24, height=4, selectmode="extended", activestyle="none",
                                        exportselection=False)
        sb = ttk.Scrollbar(wrap, command=self.queue_list.yview)
        self.queue_list.configure(yscrollcommand=sb.set)
        self.queue_list.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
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

    # ---- history tab (what was played, newest first) -----------------------------------------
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
        sb = ttk.Scrollbar(wrap, command=self.history_list.yview)
        self.history_list.configure(yscrollcommand=sb.set)
        self.history_list.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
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
        m.post(event.x_root, event.y_root)

    def _show_song(self, r):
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

    # ---- playlists tab (drop target for songs) ---------------------------------------------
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
        sb = ttk.Scrollbar(wrap, command=self.pl_list.yview)
        self.pl_list.configure(yscrollcommand=sb.set)
        self.pl_list.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        self.pl_list.bind("<Double-1>", lambda e: self._pl_tab_open())
        self.pl_list.bind("<Button-3>", self._pl_menu)
        self._pl_names = []
        self._pl_manual = set()

    def _refresh_pl_list(self):
        if not hasattr(self, "pl_list"):
            return
        mine = self.lib.manual_playlists()
        self._pl_manual = set(mine)
        want = " ".join(self.pl_filter.get().lower().split())
        others = sorted((n for n in self.pl_info if n not in self._pl_manual), key=str.lower)
        self._pl_names = [n for n in list(mine) + others if want in n.lower() or want in self.pl_info.get(n, ("",))[0].lower()]
        self.pl_list.delete(0, "end")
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
        m.add_command(label="Download playlist...", command=lambda: self.download_playlist(name))
        if name in self._pl_manual:
            m.add_separator()
            m.add_command(label="Rename...", command=lambda: self._pl_tab_action(self.rename_playlist))
            m.add_command(label="Delete...", command=lambda: self._pl_tab_action(self.delete_playlist))
        else:
            m.add_separator()
            m.add_command(label="Open in Spotify / YouTube",
                          command=lambda: (self._open_playlist(name), self.open_playlist_online()))
        m.post(event.x_root, event.y_root)

    def download_playlist(self, name):
        """Open the playlist and offer its missing songs for download."""
        self._open_playlist(name)
        self.download()

    def _pl_tab_action(self, fn):
        name = self._pl_tab_selected()
        if not name:
            return messagebox.showinfo("Playlists", "Select one of your playlists in the list first.")
        self._open_playlist(name)
        fn()

    def _open_playlist(self, name):
        self.owner.set("(all)")
        self._update_playlist_values()
        self.playlist.set(name)
        self.refresh()

    # ---- the two pages of the main area: Songs and Playlists (playlist_page.py) ------------------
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

    # ---- drag and drop: plain mouse events and a floating label, no extra package ---------------
    def _init_drag(self):
        self._press = None        # (row id, x_root, y_root) of the mouse-down on the song list
        self._press_keep = None   # row id when the press must keep a multi-selection alive
        self._qpress = None       # index of the queue entry under the mouse-down
        self._drag = None         # {"rows": [...], "src": "tree"|"queue", "index": int} while dragging
        self._ghost = None
        self._ghost_label = None
        self._drop_line = tk.Frame(self.tree, height=2, bg=self.p["accent"])
        self._queue_line = tk.Frame(self.queue_list, height=2, bg=self.p["accent"])
        self.tree.bind("<ButtonPress-1>", self._tree_press)
        self.tree.bind("<B1-Motion>", self._tree_motion)
        self.tree.bind("<ButtonRelease-1>", self._tree_release)
        self.tree.bind("<Alt-Up>", lambda e: self._nudge(-1))
        self.tree.bind("<Alt-Down>", lambda e: self._nudge(1))
        self.queue_list.bind("<ButtonPress-1>", self._queue_press, add="+")
        self.queue_list.bind("<B1-Motion>", self._queue_motion)
        self.queue_list.bind("<ButtonRelease-1>", self._queue_release, add="+")
        self.bind_all("<Escape>", lambda e: self._drag_end() if self._drag else None, add="+")

    def _reorder_state(self):
        """(allowed, why not). Rows can be dragged into a new order in a playlist you made, sorted by #,
        with nothing filtered out (otherwise the places between rows would be ambiguous)."""
        pl = self._playlist_arg()
        if not pl or not self.lib.is_manual(pl):
            return False, "Only playlists you made can be reordered"
        if self._sort != ("order", False):
            return False, "Sort by # to reorder"
        if (self.show.get() != "all" or self.search.get().strip() or self.owner.get() != "(all)"
                or len(self.tree.get_children()) != len(self._rank)):
            return False, "Clear the filters to reorder"
        return True, ""

    def _tree_press(self, e):
        self._press = self._press_keep = None
        iid = self.tree.identify_row(e.y)
        if not iid or self.tree.identify_region(e.x, e.y) not in ("cell", "tree"):
            return None
        self._press = (iid, e.x_root, e.y_root)
        sel = self.tree.selection()
        if not (e.state & 0x0005) and iid in sel and len(sel) > 1:
            self._press_keep = iid
            return "break"  # a plain click would collapse the selection; keep it in case this becomes a drag
        return None

    def _tree_motion(self, e):
        if self._press is None:
            return None
        iid, x0, y0 = self._press
        if self._drag is None:
            if abs(e.x_root - x0) + abs(e.y_root - y0) < 8:
                return "break"
            if iid not in self.tree.selection():
                self.tree.selection_set(iid)
            rows = self._selected_rows()
            if not rows:
                return "break"
            self._drag = {"rows": rows, "src": "tree"}
        self._drag_move(e.x_root, e.y_root)
        return "break"

    def _tree_release(self, e):
        keep, self._press_keep = self._press_keep, None
        self._press = None
        if self._drag is not None and self._drag["src"] == "tree":
            rows = self._drag["rows"]
            target = self._drop_target(e.x_root, e.y_root)
            self._drag_end()
            self._drop(rows, target)
            return "break"
        if keep and self.tree.exists(keep):
            self.tree.selection_set(keep)  # it was a plain click on one of several selected rows
            self.tree.focus(keep)
            return "break"
        return None

    def _queue_press(self, e):
        i = self.queue_list.nearest(e.y)
        box = self.queue_list.bbox(i) if i >= 0 and self.queue_list.size() else None
        self._qpress = (i, e.y_root) if box and box[1] <= e.y <= box[1] + box[3] else None

    def _queue_motion(self, e):
        if self._qpress is not None:
            i, y0 = self._qpress
            if self._drag is None and abs(e.y_root - y0) >= 6 and i < len(self.player.up_next):
                self._drag = {"rows": [self.player.up_next[i]], "src": "queue", "index": i}
            if self._drag is not None:
                self._drag_move(e.x_root, e.y_root)
        return "break"  # also stops the list from extending its selection while the mouse moves

    def _queue_release(self, e):
        drag, self._qpress = self._drag, None
        if drag is None or drag["src"] != "queue":
            return
        target = self._drop_target(e.x_root, e.y_root)
        self._drag_end()
        if target and target[0] == "queue":
            new = self.player.move_up_next_to(drag["index"], target[1])
            self.queue_list.selection_clear(0, "end")
            self.queue_list.selection_set(new)
        else:
            self._drop(drag["rows"], target)

    def _over(self, widget, x_root, y_root):
        """Pointer position relative to `widget`, or None when the pointer is not over it."""
        if not widget.winfo_viewable():  # on a tab that is not showing
            return None
        x, y = x_root - widget.winfo_rootx(), y_root - widget.winfo_rooty()
        return (x, y) if 0 <= x < widget.winfo_width() and 0 <= y < widget.winfo_height() else None

    def _drop_target(self, x_root, y_root):
        """What a drop here would do: ("queue", index), ("playlist", name), ("reorder", before_id|None),
        ("noreorder", why) or None."""
        pos = self._over(self.queue_list, x_root, y_root)
        if pos is not None:
            n = self.queue_list.size()
            i = self.queue_list.nearest(pos[1]) if n else 0
            box = self.queue_list.bbox(i) if n else None
            if box and pos[1] > box[1] + box[3]:
                i = n
            elif box and pos[1] > box[1] + box[3] / 2:
                i += 1
            return ("queue", i)
        pos = self._over(self.pl_list, x_root, y_root)
        if pos is not None and self.pl_list.size():
            i = self.pl_list.nearest(pos[1])
            box = self.pl_list.bbox(i)
            if box and box[1] <= pos[1] <= box[1] + box[3]:
                return ("playlist", self._pl_names[i]) if self._pl_names[i] in self._pl_manual else None
            return None
        pos = self._over(self.tree, x_root, y_root)
        if pos is not None and self._drag and self._drag["src"] == "tree":
            ok, why = self._reorder_state()
            if not ok:
                return ("noreorder", why)
            row = self.tree.identify_row(pos[1])
            if not row:
                return ("reorder", None)
            x, y, w, h = self.tree.bbox(row)
            if pos[1] > y + h / 2:
                nxt = self.tree.next(row)
                return ("reorder", int(nxt) if nxt else None)
            return ("reorder", int(row))
        return None

    def _drag_move(self, x_root, y_root):
        rows = self._drag["rows"]
        target = self._drop_target(x_root, y_root)
        n = len(rows)
        what = f"{n} songs" if n != 1 else _fmt(rows[0])
        hint = ""
        if target:
            kind = target[0]
            hint = {"queue": "  →  add to queue", "reorder": "  →  move here",
                    "playlist": f"  →  add to '{target[1]}'" if kind == "playlist" else "",
                    "noreorder": f"  ({target[1]})"}[kind]
        self._ghost_show(what + hint, x_root, y_root)
        self._drop_marks(target)
        if self._over(self.tree, x_root, y_root) is not None and self._drag["src"] == "tree":  # scroll near the edges
            y = y_root - self.tree.winfo_rooty()
            if y < 24:
                self.tree.yview_scroll(-1, "units")
            elif y > self.tree.winfo_height() - 24:
                self.tree.yview_scroll(1, "units")

    def _drop_marks(self, target):
        """The insertion line in the song list / queue, and the highlighted playlist."""
        self._drop_line.place_forget()
        self._queue_line.place_forget()
        for i in range(self.pl_list.size()):
            self.pl_list.itemconfigure(i, background=self.p["field"], foreground=self.p["fg"])
        if not target:
            return
        kind, arg = target
        if kind == "reorder":
            kids = self.tree.get_children()
            if arg is None:
                box = self.tree.bbox(kids[-1]) if kids else None
                y = box[1] + box[3] if box else 0
            else:
                box = self.tree.bbox(str(arg))
                y = box[1] if box else 0
            self._drop_line.place(x=0, y=y, relwidth=1)
            self._drop_line.lift()
        elif kind == "queue":
            n = self.queue_list.size()
            box = self.queue_list.bbox(min(arg, n - 1)) if n else None
            y = (box[1] + (box[3] if arg >= n else 0)) if box else 0
            self._queue_line.place(x=0, y=y, relwidth=1)
            self._queue_line.lift()
        elif kind == "playlist":
            i = self._pl_names.index(arg)
            self.pl_list.itemconfigure(i, background=self.p["accent"], foreground=self.p["accent_fg"])

    def _ghost_show(self, text, x_root, y_root):
        if self._ghost is None:
            g = tk.Toplevel(self)
            g.overrideredirect(True)
            try:
                g.attributes("-topmost", True)
                g.attributes("-alpha", 0.92)
            except tk.TclError:
                pass
            self._ghost_label = tk.Label(g, bg=self.p["accent"], fg=self.p["accent_fg"], padx=10, pady=4)
            self._ghost_label.pack()
            self._ghost = g
        self._ghost_label.configure(text=text)
        self._ghost.geometry(f"+{x_root + 16}+{y_root + 12}")

    def _drag_end(self):
        self._drag = None
        if self._ghost is not None:
            self._ghost.destroy()
            self._ghost = self._ghost_label = None
        self._drop_marks(None)

    def _drop(self, rows, target):
        if not target:
            return
        kind, arg = target
        if kind == "queue":
            self._queue_add(rows, "last", at=arg)
        elif kind == "playlist":
            self.add_to_playlist(arg, rows)
        elif kind == "reorder":
            self._move_rows([r["id"] for r in rows], arg)
        elif kind == "noreorder":
            self.status.set(arg + " (playlist you made, sorted by #, nothing filtered)")

    def _move_rows(self, ids, before_id):
        pl = self._playlist_arg()
        ok, why = self._reorder_state()
        if not ok:
            return self.status.set(why)
        top = self.tree.yview()[0]
        if self.lib.move_in_playlist(pl, ids, before_id):
            self.refresh()
            self.tree.yview_moveto(top)
            self.status.set(f"Moved {len(ids)} song(s) in '{pl}'")

    def _nudge(self, delta):
        """Alt+Up / Alt+Down: move the selected songs one place."""
        ok, why = self._reorder_state()
        if not ok:
            self.status.set(why)
            return "break"
        kids = list(self.tree.get_children())
        chosen = set(self.tree.selection())
        idx = [i for i, k in enumerate(kids) if k in chosen]
        if not idx:
            return "break"
        if delta < 0:
            if idx[0] == 0:
                return "break"
            before = kids[idx[0] - 1]
        else:
            if idx[-1] >= len(kids) - 1:
                return "break"
            before = kids[idx[-1] + 2] if idx[-1] + 2 < len(kids) else None
        self._move_rows([int(kids[i]) for i in idx], int(before) if before else None)
        return "break"

    def move_selected(self, where):
        """Context menu: "top" or "bottom"."""
        kids = list(self.tree.get_children())
        if kids:
            self._move_rows([r["id"] for r in self._selected_rows()], int(kids[0]) if where == "top" else None)

    # ---- playlists you make yourself ----------------------------------------------------
    def _new_menu(self, parent=None, postcommand=None):
        """A menu drawn in the theme's colours (menus.Menu): the same add_* calls as tk.Menu, shown with post()."""
        return menus.Menu(self, lambda: self.p, postcommand=postcommand)

    def _add_menu(self, parent, rows):
        m = self._new_menu(parent)
        names = self.lib.manual_playlists()
        for n in names:
            m.add_command(label=n, command=lambda n=n: self.add_to_playlist(n, rows))
        if names:
            m.add_separator()
        m.add_command(label="New playlist...", command=lambda: self.new_playlist(rows))
        return m

    def _fill_add_menu(self):
        dm = self.add_menu
        dm.delete(0, "end")
        rows = self._selected_rows()
        if not rows:
            return dm.add_command(label="(select songs first)", state="disabled")
        for n in self.lib.manual_playlists():
            dm.add_command(label=n, command=lambda n=n: self.add_to_playlist(n, rows))
        dm.add_separator()
        dm.add_command(label="New playlist...", command=lambda: self.new_playlist(rows))

    def _popup_add_menu(self):
        rows = self._selected_rows()
        if not rows:
            return messagebox.showinfo("Add to playlist", "Select one or more songs first.")
        m = self._add_menu(self, rows)
        m.post(self.winfo_pointerx(), self.winfo_pointery())

    def _tree_menu(self, event):
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        if iid not in self.tree.selection():
            self.tree.selection_set(iid)
        rows = self._selected_rows()
        m = self._new_menu()
        m.add_command(label="Play", accelerator="Enter", command=self.play_selected)
        m.add_command(label="Play next", command=lambda: self._queue_add(rows, "next"))
        m.add_command(label="Add to queue", command=lambda: self._queue_add(rows, "last"))
        m.add_separator()
        m.add_cascade(label="Add to playlist", menu=self._add_menu(m, rows))
        pl = self._playlist_arg()
        if pl and self.lib.is_manual(pl):
            m.add_command(label=f"Remove from '{pl}'", command=lambda: self.remove_from_playlist(rows))
            if self._reorder_state()[0]:
                m.add_command(label="Move up one place", accelerator="Alt+Up", command=lambda: self._nudge(-1))
                m.add_command(label="Move down one place", accelerator="Alt+Down", command=lambda: self._nudge(1))
                m.add_command(label="Move to top", command=lambda: self.move_selected("top"))
                m.add_command(label="Move to bottom", command=lambda: self.move_selected("bottom"))
        m.add_separator()
        m.add_command(label="Open in Spotify / YouTube", command=self.open_song_online)
        m.add_command(label="Copy link(s)", command=self.copy_links)
        m.add_separator()
        todo = [r for r in rows if not r["local_path"]]
        m.add_command(label="Download song" if len(todo) == 1 else f"Download {len(todo)} songs",
                      state="normal" if todo else "disabled", command=lambda: self.download(rows=todo))
        m.post(event.x_root, event.y_root)

    def _ask_name(self, title, initial=""):
        name = simpledialog.askstring(title, "Name:", initialvalue=initial, parent=self)
        return None if name is None else " ".join(name.split())

    def _create_playlist(self, rows=None, show=False):
        name = self._ask_name("New playlist")
        if name is None:
            return
        try:
            self.lib.create_playlist(name, [r["id"] for r in rows or []])
        except ValueError as exc:
            return messagebox.showerror("New playlist", str(exc))
        self.refresh_playlists()
        if show:
            self._open_playlist(name)
        else:
            self.refresh()
        self._show_in_playlists_tab(name)
        self.status.set(f"Created '{name}' with {len(rows)} song(s)" if rows else
                        f"Created '{name}' - select songs and press 'Add selected songs', or drag them onto it")
        return name

    def _show_in_playlists_tab(self, name):
        """Bring the Playlists tab forward with `name` highlighted, ready to receive songs."""
        self.pl_filter.set("")
        self._refresh_pl_list()
        if name in self._pl_names:
            self.pl_list.selection_clear(0, "end")
            self.pl_list.selection_set(self._pl_names.index(name))
            self.pl_list.see(self._pl_names.index(name))
        self.nb.select(1)

    def new_playlist(self, rows=None):
        """A new playlist. The song list stays as it is, so you can pick songs for it right away. Returns its name."""
        return self._create_playlist(rows)

    def _pl_tab_add_selected(self):
        sel = self._pl_tab_selected_all()
        name = sel[0] if len(sel) == 1 else None
        if not name or name not in self._pl_manual:
            return messagebox.showinfo("Add selected songs", "Highlight exactly one of your own playlists (white) in the list first.")
        rows = self._selected_rows()
        if not rows:
            return messagebox.showinfo("Add selected songs", "Select songs in the main list first (Ctrl/Shift for several).")
        self.add_to_playlist(name, rows)

    def add_to_playlist(self, name, rows):
        try:
            n = self.lib.add_to_playlist(name, [r["id"] for r in rows])
        except ValueError as exc:
            return messagebox.showerror("Add to playlist", str(exc))
        self.refresh_playlists()
        self.refresh()
        dup = len(rows) - n
        self.status.set(f"Added {n} song(s) to '{name}'" + (f" ({dup} already in it)" if dup else ""))

    def _my_playlist(self, action):
        pl = self._playlist_arg()
        if pl and self.lib.is_manual(pl):
            return pl
        messagebox.showinfo(action, "Pick one of your own playlists in the Playlist box first.\n\nPlaylists imported "
                            "from Spotify or YouTube mirror the online version, so they cannot be edited here.")
        return None

    def remove_from_playlist(self, rows=None):
        pl = self._my_playlist("Remove from playlist")
        rows = rows if rows is not None else self._selected_rows()
        if not pl or not rows:
            return
        n = self.lib.remove_from_playlist(pl, [r["id"] for r in rows])
        self.refresh_playlists()
        self.refresh()
        self.status.set(f"Removed {n} song(s) from '{pl}' (they stay in your library)")

    def rename_playlist(self, name=None):
        """Rename `name`, else the playlist open in the Playlist box. Returns the new name."""
        pl = name or self._my_playlist("Rename playlist")
        if not pl:
            return None
        new = self._ask_name("Rename playlist", pl)
        if not new or new == pl:
            return None
        try:
            self.lib.rename_playlist(pl, new)
        except ValueError as exc:
            return messagebox.showerror("Rename playlist", str(exc))
        was_open = self.playlist.get() == pl
        self.refresh_playlists()
        if was_open:
            self.playlist.set(new)
        self.refresh()
        return new

    def delete_playlist(self, name=None):
        """Delete `name`, else the playlist open in the Playlist box (after asking). Returns True if it went."""
        pl = name or self._my_playlist("Delete playlist")
        if not pl:
            return False
        n = self.pl_info.get(pl, ("", 0))[1]
        if not messagebox.askyesno("Delete playlist", f"Delete the playlist '{pl}'?\n\nIts {n} song(s) stay in your "
                                   "library.", default="no"):
            return False
        try:
            self.lib.delete_playlist(pl)
        except ValueError as exc:
            messagebox.showerror("Delete playlist", str(exc))
            return False
        self.refresh_playlists()
        self.refresh()
        return True

    def save_shown_as_playlist(self):
        if not self._shown:
            return messagebox.showinfo("Save as playlist", "The list is empty.")
        self._create_playlist(list(self._shown))

    # ---- data -------------------------------------------------------------
    def _smart_name(self):
        v = self.playlist.get()
        return v[len(SMART):] if v.startswith(SMART) else None

    def _playlist_arg(self):
        v = self.playlist.get()
        return None if v == "(all)" or v.startswith(SMART) else v

    def refresh_playlists(self):
        cur = self.lib.conn
        pls = cur.execute("SELECT p.id,p.name,COALESCE(p.owner,'') owner,COUNT(pt.track_id) n "
                          "FROM playlists p LEFT JOIN playlist_tracks pt ON pt.playlist_id=p.id GROUP BY p.id").fetchall()
        self.pl_info = {r["name"]: (r["owner"], r["n"]) for r in pls}
        owners = {}
        for r in pls:
            owners[r["owner"] or "(unknown)"] = owners.get(r["owner"] or "(unknown)", 0) + 1
        self.owner_box["values"] = ["(all)"] + [f"{o}" for o in sorted(owners, key=str.lower)]
        self._update_playlist_values()
        # track -> [(playlist, owner)]
        self.membership = {}
        for r in cur.execute("SELECT pt.track_id tid,p.name,COALESCE(p.owner,'') owner "
                             "FROM playlist_tracks pt JOIN playlists p ON p.id=pt.playlist_id ORDER BY p.name"):
            self.membership.setdefault(r["tid"], []).append((r["name"], r["owner"]))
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
        q = self.search.get().strip().lower()
        if q:
            def hay(r):
                m = self.membership.get(r["id"], [])
                return f"{r['artist']} {r['title']} " + " ".join(f"{n} {o}" for n, o in m)
            rows = [r for r in rows if q in hay(r).lower()]
        return rows

    def _sort_by(self, col):
        self._sort = (col, not self._sort[1] if self._sort[0] == col else False)
        self.refresh()

    def _sorted(self, rows):
        col, rev = self._sort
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

    def refresh(self):
        selected = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        cur = self.playlist.get()
        if cur != getattr(self, "_sort_for", None):  # a playlist opens in its own order, the rest by artist
            self._sort_for = cur
            self._sort = ("order", False) if self._playlist_arg() else ("artist", False)
        pl = self._playlist_arg()
        self._rank = {tid: n for n, tid in enumerate(self.lib.playlist_order(pl), 1)} if pl else {}
        rows = self._sorted(self._rows())
        self._shown = rows[:MAX_ROWS]
        self._row_tag = {}
        for i, r in enumerate(self._shown):
            src = "/".join(n for n, v in (("S", r["spotify_url"]), ("Y", r["youtube_url"])) if v)
            m = self._relevant(r["id"])
            first = m[0] if m else ("", "")
            more = f" (+{len(m) - 1})" if len(m) > 1 else ""
            iid = str(r["id"])
            tag = "odd" if i % 2 else "even"
            self._row_tag[iid] = tag
            self.tree.insert("", "end", iid=iid, tags=(tag,),
                             values=(self._rank.get(r["id"], ""), r["artist"], r["title"], r["play_count"] or "", "yes" if r["local_path"] else "",
                                     src, first[0] + more, first[1]))
        self._mark_playing(self.player.current)
        keep = [i for i in selected if self.tree.exists(i)]
        if keep:
            self.tree.selection_set(keep)
        s = self.lib.stats()
        extra = f" (showing first {MAX_ROWS})" if len(rows) > MAX_ROWS else ""
        self.status.set(f"{len(rows)} shown{extra} | {s['tracks']} tracks, {s['playlists']} playlists, "
                        f"{s['local']} local, {s['missing']} missing")
        if self.view.get() == "playlists":
            self.pl_page.refresh()  # its counts follow plays, downloads and edits too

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
                import time
                bits.append(f"played {r['play_count']}x, last {time.strftime('%Y-%m-%d', time.localtime(r['last_played']))}")
            else:
                bits.append("never played")
        mine = {r[0] for r in self.lib.conn.execute("SELECT name FROM playlists WHERE source=?", (self.lib.MANUAL,))}
        self.detail.set(" · ".join(bits) + (" — " if bits else "") + f"In {len(m)} playlist(s): " + "; ".join(
            f"{n} (yours)" if n in mine else f"{n} (owner: {o or 'unknown'})" for n, o in m))

    def _selected_rows(self):
        out = []
        for iid in sorted(self.tree.selection(), key=self.tree.index):
            r = self.lib.conn.execute("SELECT * FROM tracks WHERE id=?", (int(iid),)).fetchone()
            if r:
                out.append(r)
        return out

    # ---- background work --------------------------------------------------
    def run_bg(self, label, fn, on_done=None, cancellable=False):
        """Run fn(lib, job) in a thread with its own DB connection; result shown when done.
        `job(message)` updates the status line, `job.count(done, total)` the progress bar (without it the
        bar just shows activity) and `job.cancel` is set when the user presses Cancel (if `cancellable`)."""
        if self.busy:
            messagebox.showinfo("Busy", "Another task is still running.")
            return
        self.busy = True
        self.status.set(label + " ...")
        job = self._job = _Job(self.q)
        self._progress_start(label, cancellable)

        def work():
            lib = Library(self.db_path)
            try:
                self.q.put(("done", label, fn(lib, job), on_done))
            except Exception as exc:
                self.q.put(("error", label, str(exc), None))
            finally:
                lib.close()

        threading.Thread(target=work, daemon=True).start()

    # ---- progress bar in the status bar -----------------------------------------
    def _progress_start(self, label, cancellable):
        self._progress_label = label
        self._progress_t0 = time.monotonic()
        self.progress_text.set(label)
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)
        self.cancel_btn.configure(state="normal")
        if cancellable:
            self.cancel_btn.pack(side="left", padx=(0, 6), pady=1)
        else:
            self.cancel_btn.pack_forget()
        self.progress_box.pack(side="right")

    def _progress_count(self, done, total):
        if total <= 0:
            return
        if str(self.progress.cget("mode")) != "determinate":
            self.progress.stop()
            self.progress.configure(mode="determinate")
        self.progress.configure(maximum=total, value=done)
        eta = ""
        elapsed = time.monotonic() - self._progress_t0
        if done >= 3 and elapsed > 3 and done < total:
            eta = f" · about {_eta(elapsed / done * (total - done))} left"
        cancelling = self._job is not None and self._job.cancel.is_set()
        self.progress_text.set(f"{'Cancelling... ' if cancelling else ''}{self._progress_label}: {done}/{total}{eta}")

    def _progress_end(self):
        self.progress.stop()
        self.progress_box.pack_forget()
        self.progress_text.set("")

    def _cancel_job(self):
        if self._job is not None and not self._job.cancel.is_set():
            self._job.cancel.set()
            self.cancel_btn.configure(state="disabled")
            self.progress_text.set("Cancelling... (tracks already in progress finish first)")

    def _pump(self):
        try:
            while True:
                kind, *rest = self.q.get_nowait()
                if kind == "log":
                    self.status.set(rest[0][:200])
                elif kind == "count":
                    self._progress_count(*rest)
                elif kind == "hotkey":
                    self._hotkey(rest[0])
                elif kind == "tray":
                    self._tray_action(rest[0])
                else:
                    cancelled = self._job is not None and self._job.cancel.is_set()
                    self.busy = False
                    self._progress_end()
                    self.refresh_playlists()
                    self.refresh()
                    if kind == "done" and rest[2]:
                        rest[2](rest[1])
                    else:
                        text = str(rest[1]) + ("\n\n(Cancelled before it finished.)" if cancelled and kind == "done" else "")
                        (messagebox.showerror if kind == "error" else messagebox.showinfo)(rest[0], text)
        except queue.Empty:
            pass
        self.after(100, self._pump)

    # ---- player -------------------------------------------------------------
    def _tick(self):
        try:
            self.player.tick()
            if self._unsaved_plays and time.monotonic() >= self._plays_retry_at:
                self._save_plays()
            self._presence_status()
            if self.player.current is not None and not self._dragging:
                pos = self.player.position()
                self.seek_var.set(min(pos, float(self.seek.cget("to"))))
                self.pos_text.set(_mmss(pos))
        except Exception as exc:  # never let a playback hiccup kill the UI loop
            self.status.set(f"Player: {exc}")
        self.after(250, self._tick)

    def _seek_release(self, _event):
        self._dragging = False
        if self.player.current is not None:
            self.player.seek(self.seek_var.get())

    def _player_changed(self, row, state):
        self._tray_tooltip(row, state)
        if row is None:
            self.now_title.set("Nothing playing")
            self.now_artist.set("Double-click a track, or press Random pick")
            self.play_btn.configure(text="▶")
            self.seek_var.set(0)
            self.pos_text.set("0:00")
            self.dur_text.set("0:00")
            self._set_cover(None)
            self._mark_playing(None)
            self.presence.clear()
            self._update_preview()
            self._refresh_queue()
            return
        self.now_title.set(row["title"])
        self.now_artist.set(row["artist"] or "Unknown artist")
        self.play_btn.configure(text="⏸" if state == "playing" else "▶")
        dur = self.player.duration or 0
        self.seek.configure(to=max(dur, 1))
        self.dur_text.set(_mmss(dur))
        if state == "playing":
            self._set_cover(row["local_path"])
            self._mark_playing(row)
        self.presence.update(row, state, self.player.position(), self.player.duration)
        self._update_preview()
        self._refresh_queue()

    def _set_cover(self, path):
        img = self._cover_image(path, COVER)[0] if path else None
        self._cover_img = img or self._placeholder
        self.cover.configure(image=self._cover_img)

    def _mark_playing(self, row):
        if self._playing_iid and self.tree.exists(self._playing_iid):
            self.tree.item(self._playing_iid, tags=(self._row_tag.get(self._playing_iid, "even"),))
        self._playing_iid = None
        if row is not None:
            iid = str(row["id"])
            if self.tree.exists(iid):
                self.tree.item(iid, tags=("playing",))
                self.tree.see(iid)
                self._playing_iid = iid

    def _play_counted(self, row):
        self._unsaved_plays.append((row["id"], time.time()))
        self._save_plays()

    def _save_plays(self):
        """Write the listens counted so far. If a background task is holding the database, they are kept and
        tried again a few seconds later instead of being lost."""
        saved = []
        while self._unsaved_plays:
            tid, when = self._unsaved_plays[0]
            try:
                self.lib.record_play(tid, when)
            except sqlite3.OperationalError:  # "database is locked"
                self._plays_retry_at = time.monotonic() + 5.0
                break
            saved.append(self._unsaved_plays.pop(0)[0])
        for tid in saved:
            iid = str(tid)
            if self.tree.exists(iid):
                n = self.lib.conn.execute("SELECT play_count FROM tracks WHERE id=?", (tid,)).fetchone()[0]
                self.tree.set(iid, "plays", n)
        if saved:
            self._refresh_history()
            if self.view.get() == "playlists":
                self.pl_page.refresh()  # its Plays and Last played columns count this listen too

    def _unplayable(self, row, reason):
        self.status.set(f"Skipped '{_fmt(row)}': {reason}")

    def toggle_play(self):
        if self.player.current is None:
            rows = self._selected_rows()
            if rows:
                return self.play_selected()
            return self.random_pick()
        self.player.toggle()

    def _cycle_repeat(self):
        self.player.repeat = {"off": "all", "all": "one", "one": "off"}[self.player.repeat]
        self.repeat_text.set(f"Repeat: {self.player.repeat}")

    def _start_queue(self, rows, start=0):
        if not audio.available():
            return messagebox.showinfo("Player", "pygame is not installed (pip install pygame); using the system player.")
        ok = self.player.set_queue(rows, start)
        if ok:
            self.status.set(f"Playing {len(self.player.queue)} track(s) - {_fmt(self.player.current)}")
        return ok

    def play_selected(self):
        rows = self._selected_rows()
        if not rows:
            return
        r = rows[0]
        if r["local_path"] and audio.is_playable(r["local_path"]):
            local = [x for x in self._shown if x["local_path"]]
            start = next((i for i, x in enumerate(local) if x["id"] == r["id"]), 0)
            self._start_queue(local, start)
        else:
            self._open(r, count=True)

    def play_all(self):
        local = [r for r in self._shown if r["local_path"]]
        if not local:
            return messagebox.showinfo("Play", "No local files in the current list.")
        self._start_queue(local, 0)

    def _pick_and_play(self, rows, label):
        if not rows:
            return messagebox.showinfo("Random", "No tracks match the current filter.")
        local = [r for r in rows if r["local_path"] and audio.is_playable(r["local_path"])]
        pool = local or rows
        picks = pick.random_track(self.lib, rows=pool, n=25)  # weighted: unheard first, recent plays rested
        first = picks[0]
        if self.tree.exists(str(first["id"])):
            self.tree.selection_set(str(first["id"]))
            self.tree.see(str(first["id"]))
        if local:
            self.player.set_shuffle(False)
            self.shuffle_var.set(False)
            self._start_queue(picks, 0)
            self.status.set(f"{label}: {_fmt(first)} (+{len(picks) - 1} queued, from {len(local)} local tracks)")
        elif messagebox.askyesno("Random pick", f"{_fmt(first)}\n\nNo local file; open its link?"):
            self._open(first, count=True)

    def random_pick(self):
        self._pick_and_play(self._rows(), "Random")

    def surprise(self):
        f = pick.forgotten_playlist(self.lib, local_only=True) or pick.forgotten_playlist(self.lib)
        if not f:
            return messagebox.showinfo("Surprise me", "No playlists yet.")
        name, days, n = f
        self.owner.set("(all)")
        self.search.set("")
        self.show.set("all")
        self._update_playlist_values()
        self.playlist.set(name)
        self.refresh()
        when = "never played" if days is None else f"last played {days:.0f} days ago"
        self._pick_and_play(self._rows(), f"Forgotten '{name}' ({n} tracks, {when})")

    def _open(self, r, count=False):
        try:
            pick.open_track(r)
            if count:
                self.lib.record_play(r["id"])
                self.refresh()
        except Exception as exc:
            messagebox.showerror("Open", str(exc))

    # ---- Discord "now playing" ----------------------------------------------------
    def _init_presence(self):
        self.presence = presence.Presence(
            client_id=presence.default_client_id(self.lib),
            large_image=presence.default_image(self.lib))
        self._presence_shown = None
        on = self.lib.get_setting("presence_enabled") == "1" and bool(self.presence.client_id)
        self.presence_on = tk.BooleanVar(value=on)
        self.presence_art = tk.BooleanVar(value=self.lib.get_setting("presence_art", "1") == "1")
        self.presence.art_lookup = art.lookup if self.presence_art.get() else None
        if on:
            self.presence.start()

    def _toggle_presence_art(self):
        on = self.presence_art.get()
        self.lib.set_setting("presence_art", "1" if on else "0")
        self.presence.art_lookup = art.lookup if on else None
        cur = self.player.current
        if cur is not None and self.presence_on.get():  # show/hide the picture on the current track right away
            self.presence.update(cur, "paused" if self.player.paused else "playing",
                                 self.player.position(), self.player.duration)
        self.status.set("Discord: the cover of the playing song is looked up by artist and title (Spotify/Apple, "
                        "public)" if on else "Discord: no album art, nothing is looked up")

    def _toggle_presence(self):
        if self.presence_on.get():
            if not self.presence.client_id and not self._ask_client_id(ask_only=True):
                self.presence_on.set(False)
                return
            self.lib.set_setting("presence_enabled", "1")
            self.presence.start()
            cur = self.player.current
            if cur is not None:
                self.presence.update(cur, "paused" if self.player.paused else "playing",
                                     self.player.position(), self.player.duration)
            self.status.set("Discord: showing the title and artist of what you play (View menu turns it off)")
        else:
            self.lib.set_setting("presence_enabled", "0")
            threading.Thread(target=self.presence.stop, daemon=True).start()  # may wait on a dead pipe
            self._presence_shown = None
            self.status.set("Discord: no longer showing what you play")

    def _ask_client_id(self, ask_only=False):
        """Ask for the Discord Application ID. Returns True when one is saved."""
        current = self.presence.client_id or ""
        value = simpledialog.askstring(
            "Discord Application ID",
            "To show what you play on your Discord profile you need a free Discord application:\n"
            "1. Open https://discord.com/developers/applications and click New Application.\n"
            "   Its name is what friends see: 'Listening to <name>'.\n"
            "2. On General Information, copy the Application ID (a long number; it is not a secret).\n"
            "\n"
            "Only the title and artist are shared, and only while this is switched on.\n"
            "Discord's desktop app must be running.", initialvalue=current, parent=self)
        value = (value or "").strip()
        if not value:
            return False
        if not (value.isdigit() and 15 <= len(value) <= 21):
            messagebox.showerror("Discord Application ID", "That does not look like an Application ID "
                                 "(it is only digits, about 18 of them).")
            return False
        self.lib.set_setting("presence_client_id", value)
        self.presence.set_client_id(value)
        return True

    def _presence_status(self):
        """Tell the user when the connection state changes (Discord closed, bad ID...)."""
        if not self.presence_on.get():
            return
        st = self.presence.status
        if st != self._presence_shown:
            self._presence_shown = st
            if st != presence.OFF:
                self.status.set(f"Discord: {st}")

    def _close(self):
        try:
            if self._unsaved_plays:
                self._save_plays()  # last chance for listens that were waiting on a busy database
            self.hotkeys.stop()
            self.tray.stop()
            self.player.close()
            self.presence.stop()
        finally:
            self.lib.close()
            self.destroy()

    # ---- sharing ------------------------------------------------------------
    def copy_links(self):
        rows = self._selected_rows()
        links = [pick.song_link(r) for r in rows if pick.song_link(r)]
        if links:
            self.clipboard_clear()
            self.clipboard_append("\n".join(links))
            self.status.set(f"Copied {len(links)} song link(s)" + (f" ({len(rows) - len(links)} had no link)" if len(links) < len(rows) else ""))
        else:
            self.status.set("No link for the selected song(s)")

    def _target_playlist(self, name=None):
        """Playlist row to act on: `name`, else the dropdown choice, else the selected song's playlist."""
        name = name or self._playlist_arg()
        if not name:
            sel = self.tree.selection()
            if sel:
                m = self._relevant(int(sel[0]))
                name = m[0][0] if m else None
        if not name:
            messagebox.showinfo("Playlist", "Choose a playlist in the dropdown, or select a song first.")
            return None
        row = self.lib.conn.execute("SELECT * FROM playlists WHERE name=?", (name,)).fetchone()
        if not row or not row["url"]:
            messagebox.showinfo("Playlist", f"'{name}' has no saved URL.")
            return None
        return row

    def open_song_online(self):
        rows = self._selected_rows()
        links = [pick.song_link(r) for r in rows if pick.song_link(r)]
        if not links:
            return messagebox.showinfo("Open", "No Spotify/YouTube link for the selected song.")
        for u in links[:5]:
            webbrowser.open(u)

    def open_playlist_online(self, name=None):
        row = self._target_playlist(name)
        if row:
            webbrowser.open(row["url"])

    def copy_playlist_link(self, name=None):
        row = self._target_playlist(name)
        if row:
            self.clipboard_clear()
            self.clipboard_append(row["url"])
            self.status.set(f"Copied playlist link: {row['name']}")

    def _chosen_list(self):
        """(name, smart) of the playlist in the Playlist box: a smart one shows with a star."""
        return (self._smart_name(), True) if self._smart_name() else (self._playlist_arg(), False)

    def discord(self, name=None, smart=None):
        """Post playlist `name` (a smart playlist if `smart`), else the one in the Playlist box, else the selected
        song's playlist."""
        if name is None:
            name, smart = self._chosen_list()
        if not name:
            sel = self.tree.selection()
            m = self._relevant(int(sel[0])) if sel else []
            name, smart = (m[0][0] if m else None), False
        if not name:
            return messagebox.showinfo("Discord", "Choose a playlist (or smart playlist) in the dropdown first.")
        rows = export.playlist_rows(self.lib, name, smart)
        if not rows:
            return messagebox.showinfo("Discord", f"'{name}' has no songs.")
        hook = share.get_webhook(self.lib)
        if not hook:
            hook = simpledialog.askstring(
                "Discord webhook", "Paste the channel's webhook URL\n(Channel settings > Integrations > Webhooks):",
                parent=self, show="*")
            if not hook:
                return
            hook = hook.strip()
            if not share.valid_webhook(hook):
                return messagebox.showerror("Discord", "That does not look like a Discord webhook URL.")
            if messagebox.askyesno("Discord", "Remember this webhook in the library database for next time?"):
                self.lib.set_setting("discord_webhook", hook)
        prow = None if smart else self.lib.conn.execute("SELECT url FROM playlists WHERE name=?", (name,)).fetchone()
        messages = share.format_messages(name, prow["url"] if prow else None, rows)
        if not messagebox.askyesno(
                "Post to Discord",
                f"Post '{name}' ({len(rows)} songs, {len(messages)} message(s)) to\n{share.mask(hook)} ?\n\n"
                "This sends the song list publicly to that channel."):
            return
        self.run_bg("Posting to Discord", lambda lib, log: f"Sent {share.post(hook, messages)} message(s).")

    # ---- playlists ------------------------------------------------------------
    def update_playlist(self, name=None):
        row = self._target_playlist(name)
        if not row:
            return
        name, url, source = row["name"], row["url"], row["source"]
        self.run_bg(f"Fetching '{name}' online",
                    lambda lib, log: sync.fetch_remote(url, source),
                    on_done=lambda res: self._update_dialog(name, url, res))

    def _update_dialog(self, name, url, remote):
        r_name, r_owner, tracks = remote
        d = sync.diff_playlist(self.lib, name, tracks)
        win = self._toplevel(f"Update '{name}'", "900x600")
        head = tk.StringVar()
        ttk.Label(win, textvariable=head, padding=6).pack(fill="x")
        boxes = {}
        for key, title in (("new", "New online (not in library)"), ("gone", "No longer in the online playlist"),
                           ("missing", "In library but no local file")):
            f = ttk.LabelFrame(win, text=title)
            f.pack(fill="both", expand=True, padx=6, pady=3)
            lb = self._listbox(f, height=6)
            lb.pack(fill="both", expand=True)
            boxes[key] = lb

        def fill():
            fmt = lambda t: f"{t['artist']} - {t['title']}" if t["artist"] else t["title"]
            for lb in boxes.values():
                lb.delete(0, "end")
            for t in d["new"]:
                boxes["new"].insert("end", fmt({"artist": t.get("artist", ""), "title": t["title"]}))
            for r in d["gone"]:
                boxes["gone"].insert("end", fmt(r))
            missing = self.lib.tracks(playlist=name, local=False)
            for r in missing:
                boxes["missing"].insert("end", fmt(r))
            for t in d["new"]:  # new ones are missing locally by definition
                boxes["missing"].insert("end", fmt({"artist": t.get("artist", ""), "title": t["title"]}) + "   (new)")
            head.set(f"Online: {d['remote_total']} tracks | In library: {d['library_total']} | "
                     f"New: {len(d['new'])} | Gone: {len(d['gone'])} | Missing locally: {len(missing) + len(d['new'])}")

        fill()
        remove = tk.BooleanVar(value=False)
        ttk.Checkbutton(win, text="Also remove songs that are no longer in the online playlist (songs stay in the library)",
                        variable=remove).pack(anchor="w", padx=8)
        bar = ttk.Frame(win, padding=6)
        bar.pack(fill="x")

        def apply():
            res = sync.apply_diff(self.lib, name, d, remove.get(), url=url, owner=r_owner)
            self.status.set(f"'{name}': added {res['added']}, removed {res['removed']}")
            d["new"], d["gone"] = [], ([] if remove.get() else d["gone"])
            self.refresh_playlists()
            self.refresh()
            fill()

        def scan_folder():
            folder = filedialog.askdirectory(title=f"Folder with the files of '{name}'", parent=win)
            if folder:
                res = files.scan_folder(self.lib, folder, add_orphans=False)
                self.status.set(f"Scanned {res['files']} files, matched {res['matched'] + res['fuzzy']}")
                self.refresh()
                fill()

        def dl_missing():
            apply()
            win.destroy()
            self.playlist.set(name)
            self.download()

        ttk.Button(bar, text="Apply (add new)", command=apply, style="Accent.TButton").pack(side="left", padx=3)
        ttk.Button(bar, text="Compare with folder...", command=scan_folder).pack(side="left", padx=3)
        ttk.Button(bar, text="Apply and download missing...", command=dl_missing).pack(side="left", padx=3)
        ttk.Button(bar, text="Close", command=win.destroy).pack(side="right", padx=3)

    def smart_manager(self):
        win = self._toplevel("Smart playlists", "860x560")
        left = ttk.Frame(win, padding=8)
        left.pack(side="left", fill="y")
        ttk.Label(left, text="Saved", style="Dim.TLabel").pack(anchor="w")
        lb = self._listbox(left, width=28, exportselection=False)
        lb.pack(fill="y", expand=True)
        right = ttk.Frame(win, padding=8)
        right.pack(side="left", fill="both", expand=True)
        name_v, query_v = tk.StringVar(), tk.StringVar()
        ttk.Label(right, text="Name", style="Dim.TLabel").pack(anchor="w")
        ttk.Entry(right, textvariable=name_v).pack(fill="x", pady=(0, 8))
        ttk.Label(right, text="Query   (Help menu explains the terms)", style="Dim.TLabel").pack(anchor="w")
        qe = ttk.Entry(right, textvariable=query_v)
        qe.pack(fill="x")
        ttk.Label(right, text="Start from an example:", style="Dim.TLabel").pack(anchor="w", pady=(8, 2))
        preset = ttk.Combobox(right, state="readonly", values=[f"{n}   →   {q}" for n, q in PRESETS])
        preset.pack(fill="x")
        bar = ttk.Frame(right)
        bar.pack(side="bottom", fill="x", pady=(8, 0))
        result = tk.StringVar()
        ttk.Label(right, textvariable=result, style="Dim.TLabel", wraplength=480, justify="left").pack(anchor="w", pady=8)
        preview = self._listbox(right, height=12)
        preview.pack(fill="both", expand=True)

        def reload(select=None):
            lb.delete(0, "end")
            self._saved = [r["name"] for r in self.lib.smart_playlists()]
            for n in self._saved:
                lb.insert("end", n)
            if select in self._saved:
                lb.selection_set(self._saved.index(select))

        def test(*_):
            preview.delete(0, "end")
            q = query_v.get().strip()
            if not q:
                result.set("")
                return None
            try:
                rows = smart.run(self.lib, q)
            except ValueError as exc:
                result.set(f"✗ {exc}")
                return None
            result.set(f"✓ {len(rows)} track(s) match right now" + (" (first 200 shown)" if len(rows) > 200 else ""))
            for r in rows[:200]:
                preview.insert("end", _fmt(r))
            return rows

        def on_pick(_e=None):
            sel = lb.curselection()
            if sel:
                n = self._saved[sel[0]]
                name_v.set(n)
                query_v.set(self.lib.smart_query(n) or "")
                test()

        def on_preset(_e=None):
            i = preset.current()
            if i >= 0:
                name_v.set(name_v.get() or PRESETS[i][0])
                query_v.set(PRESETS[i][1])
                test()

        def save():
            n, q = name_v.get().strip(), query_v.get().strip()
            if not n or not q:
                return messagebox.showinfo("Smart playlists", "Give it a name and a query.", parent=win)
            if self.lib.playlist_id(n) is not None:
                return messagebox.showinfo("Smart playlists", "A regular playlist already has that name.", parent=win)
            if test() is None and result.get().startswith("✗"):
                return
            self.lib.save_smart(n, q)
            reload(n)
            self._update_playlist_values()
            self.status.set(f"Saved smart playlist '{n}'")

        def delete():
            n = name_v.get().strip()
            if n and self.lib.smart_query(n) and messagebox.askyesno("Delete", f"Delete smart playlist '{n}'?", parent=win):
                self.lib.delete_smart(n)
                name_v.set("")
                query_v.set("")
                reload()
                self._update_playlist_values()
                self.refresh()

        def show():
            n = name_v.get().strip()
            if n and self.lib.smart_query(n):
                self._update_playlist_values()
                self.playlist.set(SMART + n)
                self.refresh()
                win.destroy()

        lb.bind("<<ListboxSelect>>", on_pick)
        preset.bind("<<ComboboxSelected>>", on_preset)
        qe.bind("<Return>", test)
        ttk.Button(bar, text="Test", command=test).pack(side="left", padx=2)
        ttk.Button(bar, text="Save", command=save, style="Accent.TButton").pack(side="left", padx=2)
        ttk.Button(bar, text="Delete", command=delete).pack(side="left", padx=2)
        ttk.Button(bar, text="Show in library", command=show).pack(side="right", padx=2)
        reload()

    # ---- imports, scanning ----------------------------------------------------
    def import_url(self, kind):
        url = simpledialog.askstring("Import", f"Paste a public {kind.title()} playlist URL:")
        if url:
            fn = importers.import_spotify if kind == "spotify" else importers.import_youtube
            self.run_bg(f"Importing {kind}", lambda lib, log: _import_summary(fn(lib, url.strip()), kind))

    def import_profile(self):
        text = simpledialog.askstring(
            "Import Spotify profile",
            "Paste one or more Spotify profile links (open.spotify.com/user/...), separated by spaces.\n"
            "Every public playlist the profile page lists is imported (usually about 10 per profile):")
        urls = [u for u in (text or "").replace(",", " ").split() if u]
        if not urls:
            return
        bad = [u for u in urls if "open.spotify.com/user/" not in u]
        if bad:
            return messagebox.showerror("Import Spotify profile", f"Not a Spotify profile link:\n{bad[0]}")

        def work(lib, job):
            lines, cancelled = [], job.cancel.is_set
            for u in urls:
                if cancelled():
                    break
                r = importers.import_spotify_profile(lib, u, on_count=job.count, cancel=job.cancel, log=job)
                note = f", {r['total'] - r['listed']} not shown by Spotify" if r["total"] > r["listed"] else ""
                lines.append(f"{r['owner'] or u}: {len(r['imported'])} playlists, {r['tracks']} tracks"
                             f"{', %d failed' % len(r['failed']) if r['failed'] else ''}{note}")
            return "\n".join(lines)

        self.run_bg("Importing profile", work, cancellable=True)

    def import_json(self):
        paths = filedialog.askopenfilenames(title="Old playlist JSON files", filetypes=[("JSON", "*.json")])
        if paths:
            self.run_bg("Importing JSON", lambda lib, log: [importers.import_legacy_json(lib, p) for p in paths])

    def scan(self):
        folder = filedialog.askdirectory(title="Music folder to scan")
        if folder:
            self.run_bg("Scanning", lambda lib, job: files.scan_folder(lib, folder, on_count=job.count, cancel=job.cancel),
                        cancellable=True)

    def prune(self):
        self.run_bg("Pruning", lambda lib, log: f"Forgot {files.prune_missing_files(lib)} deleted file(s).")

    # ---- duplicates, fingerprints, tags ---------------------------------------
    def relink(self):
        found = files.find_relinks(self.lib)
        if not found:
            return messagebox.showinfo("Relink", "No loose files need relinking.")
        shown = [f"{(o['artist'] + ' - ') if o['artist'] else ''}{o['title']}   ->   {t['artist']} - {t['title']}"
                 for o, t, _ in found[:12]]
        more = f"\n...and {len(found) - 12} more" if len(found) > 12 else ""
        if messagebox.askyesno("Relink", f"{len(found)} downloaded/scanned file(s) are really tracks already in "
                               "your library but were added as separate entries. Merge them (the file, play "
                               "count and playlists move onto the library track)?\n\n" + "\n".join(shown) + more):
            n = files.apply_relinks(self.lib, found)
            self.refresh()
            self.status.set(f"Relinked {n} track(s).")

    def dedupe(self):
        groups = dd.find_duplicates(self.lib)
        if not groups:
            return messagebox.showinfo("Duplicates", "No near-duplicates found.")
        self._dedupe_dialog(groups, "by name")

    def dedupe_audio(self):
        from . import fingerprint

        if not fingerprint.fpcalc_path():
            return self._need_fpcalc()
        self.run_bg("Comparing audio fingerprints", lambda lib, log: fingerprint.find_audio_duplicates(lib),
                    on_done=lambda groups: self._dedupe_dialog(groups, "by audio", show_path=True)
                    if groups else messagebox.showinfo("Duplicates", "No audio duplicates among fingerprinted files.\n"
                                                       "(Run Library > Fingerprint local files first.)"))

    def _need_fpcalc(self):
        messagebox.showinfo("Chromaprint needed",
                            "Audio fingerprints need the free 'fpcalc' tool.\n\n1. Download Chromaprint from "
                            "https://acoustid.org/chromaprint\n2. Put fpcalc.exe on your PATH (or set MUSICLIB_FPCALC)\n"
                            "3. Restart the app.")

    def fingerprint_files(self):
        from . import fingerprint

        if not fingerprint.fpcalc_path():
            return self._need_fpcalc()
        self.run_bg("Fingerprinting local files (can take a long time)",
                    lambda lib, job: "Fingerprinted %d, failed %d" % fingerprint.fingerprint_library(
                        lib, progress=job, on_count=job.count, cancel=job.cancel), cancellable=True)

    def _dedupe_dialog(self, groups, how, show_path=False):
        win = self._toplevel(f"{len(groups)} duplicate groups ({how})", "960x520")
        lb = self._listbox(win, selectmode="extended")
        for g in groups:
            lb.insert("end", " | ".join(_fmt(r) + (f" [{r['local_path']}]" if show_path else "") for r in g))
        lb.pack(fill="both", expand=True)
        ttk.Label(win, text="Select groups to merge (none selected = cancel). Review: different songs can look alike.",
                  padding=6).pack()

        def apply():
            chosen = [groups[i] for i in lb.curselection()]
            if chosen:
                n = dd.merge_duplicates(self.lib, chosen)
                messagebox.showinfo("Merged", f"Removed {n} duplicate track(s).", parent=win)
                self.refresh_playlists()
                self.refresh()
            win.destroy()

        ttk.Button(win, text="Merge selected", command=apply, style="Accent.TButton").pack(pady=6)

    def tag_files(self):
        pl = self._playlist_arg()
        self.run_bg("Checking tags", lambda lib, log: len(tags.tag_library(lib, pl)[0]),
                    on_done=lambda n: self._tag_confirm(n, pl))

    def _tag_confirm(self, n, pl):
        if not n:
            return messagebox.showinfo("Tags", "All local files already have artist and title tags.")
        if messagebox.askyesno("Write tags", f"{n} file(s) have an empty artist/title tag.\n"
                                             "Fill them in from the library (existing tags are kept)?"):
            self.run_bg("Writing tags", lambda lib, job: "Tagged %d file(s)." % len(
                tags.tag_library(lib, pl, apply=True, progress=job, on_count=job.count, cancel=job.cancel)[1]),
                cancellable=True)

    # ---- downloads --------------------------------------------------------------
    def _ask_dest(self):
        dest = filedialog.askdirectory(title="Download folder", initialdir=self.lib.get_setting("download_dir") or None)
        if dest:
            self.lib.set_setting("download_dir", dest)
        return dest

    def _missing_rows(self):
        sm = self._smart_name()
        if sm:
            try:
                return [r for r in smart.run_named(self.lib, sm) if not r["local_path"]]
            except ValueError:
                return []
        return self.lib.tracks(playlist=self._playlist_arg(), local=False)

    def choose_tracks(self, rows, preselect=(), title="Choose songs to download", groups=None, header=None):
        """Modal list of `rows` where the user ticks the songs to keep; returns the chosen rows in list order,
        or None when the dialog is cancelled. `preselect` is a set of track ids that start selected (all when empty).
        `groups` ({track id: playlist name}) adds a Playlist column; `header` replaces the instruction line."""
        win = self._toplevel(title, "680x520")
        win.grab_set()
        ttk.Label(win, text=(header + " " if header else "") + "Click songs to select them (Ctrl/Shift for several). "
                  "Only the selected ones are downloaded.", style="Dim.TLabel", wraplength=640).pack(anchor="w", padx=12, pady=(10, 4))
        body = ttk.Frame(win)
        body.pack(fill="both", expand=True, padx=12, pady=4)
        cols = ("artist", "title", "playlist") if groups else ("artist", "title")
        tv = ttk.Treeview(body, columns=cols, show="headings", selectmode="extended")
        tv.heading("artist", text="Artist")
        tv.heading("title", text="Title")
        tv.column("artist", width=170 if groups else 200)
        tv.column("title", width=270 if groups else 360)
        if groups:
            tv.heading("playlist", text="Folder / playlist")
            tv.column("playlist", width=190)
        sb = ttk.Scrollbar(body, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        tv.pack(side="left", fill="both", expand=True)
        for r in rows:
            tv.insert("", "end", iid=str(r["id"]), values=(r["artist"] or "", r["title"]) + ((groups.get(r["id"], ""),) if groups else ()))
        keep = [str(i) for i in preselect if tv.exists(str(i))] or list(tv.get_children())
        tv.selection_set(keep)
        if keep:
            tv.see(keep[0])
        count = tk.StringVar()
        result = {"rows": None}

        def update(_e=None):
            count.set(f"{len(tv.selection())} of {len(rows)} selected")
            go.configure(state="normal" if tv.selection() else "disabled")

        def ok():
            sel = set(tv.selection())
            result["rows"] = [r for r in rows if str(r["id"]) in sel]
            win.destroy()

        bar = ttk.Frame(win)
        bar.pack(fill="x", padx=12, pady=(4, 10))
        ttk.Button(bar, text="Select all", style="Side.TButton",
                   command=lambda: (tv.selection_set(tv.get_children()), update())).pack(side="left")
        ttk.Button(bar, text="Select none", style="Side.TButton",
                   command=lambda: (tv.selection_set(()), update())).pack(side="left", padx=6)
        ttk.Label(bar, textvariable=count, style="Dim.TLabel").pack(side="left", padx=10)
        ttk.Button(bar, text="Cancel", width=9, command=win.destroy).pack(side="right")
        go = ttk.Button(bar, text="Download", width=12, style="Accent.TButton", command=ok)
        go.pack(side="right", padx=6)
        tv.bind("<<TreeviewSelect>>", update)
        win.bind("<Escape>", lambda e: win.destroy())
        update()
        win.choose = dict(tree=tv, ok=ok)   # lets tests drive the dialog
        self._last_chooser = win
        self.wait_window(win)
        return result["rows"]

    def download(self, rows=None):
        """Download missing songs. Without `rows` (menu / button) a chooser lists what is missing in the shown
        playlist; with `rows` (right-click on songs) exactly those are downloaded after a confirmation."""
        if rows is None:
            rows = self._missing_rows()
            if not rows:
                return messagebox.showinfo("Download", "Nothing is missing for this selection.")
            have = {str(r["id"]) for r in rows}
            pre = [i for i in self.tree.selection() if i in have]   # songs highlighted in the main list start ticked
            rows = self.choose_tracks(rows, pre)
        if not rows:
            return
        dest = self._ask_dest()
        if not dest:
            return
        if not self._confirm_download(len(rows), dest):
            return
        self.run_bg("Downloading", lambda lib, job: "ok %d, failed %d%s" % (
            lambda r: (r[0], len(r[1]), "\nFailures are saved - use Retry failed downloads." if r[1] else ""))(
            dl.download_missing(lib, dest, progress=job, failed_log=self.failed_log, rows=rows,
                                on_count=job.count, cancel=job.cancel)), cancellable=True)

    def _confirm_download(self, n, dest, folders=0):
        """Ask before downloading `n` songs; a big batch gets a stronger warning that defaults to No."""
        where = f"into {folders} folders (one per playlist) under\n{dest}" if folders else f"into\n{dest}"
        if n <= dl.LARGE_DOWNLOAD:
            return messagebox.askyesno("Download", f"Download {n} selected track(s) as tagged mp3 {where}?")
        gb = n * 6 / 1024
        return messagebox.askyesno(
            "Large download",
            f"This will download {n} songs {where}.\n\n"
            f"That can take hours and roughly {gb:.0f} GB of disk space (about 6 MB per song). You can Cancel from the "
            f"status bar at any time; what has finished is kept and the rest can be resumed later.\n\nStart it?",
            icon="warning", default="no")

    def download_playlists(self, names):
        """Mass download: the missing songs of several playlists, each playlist in its own folder."""
        names = list(names)
        if not names:
            return messagebox.showinfo("Download playlists", "Highlight playlists in the Playlists tab first "
                                       "(Ctrl/Shift-click for several).")
        plan = dl.plan_playlists(self.lib, names)
        rows = [r for n in names for r in plan[n]]
        if not rows:
            return messagebox.showinfo("Download playlists", "Nothing is missing in these playlists.")
        groups = {r["id"]: n for n in names for r in plan[n]}
        used = len({n for n in names if plan[n]})
        rows = self.choose_tracks(rows, title="Download playlists", groups=groups,
                                  header=f"{len(rows)} missing songs in {used} playlist(s); each playlist gets its own "
                                         "folder (a song that is in two of them is downloaded once, into the first).")
        if not rows:
            return
        dest = self._ask_dest()
        if not dest:
            return
        chosen = {r["id"] for r in rows}
        folders = len({n for n in names if any(r["id"] in chosen for r in plan[n])})
        if not self._confirm_download(len(rows), dest, folders):
            return
        self.run_bg("Downloading playlists", lambda lib, job: "ok %d, failed %d%s" % (
            lambda r: (r[0], len(r[1]), "\nFailures are saved - use Retry failed downloads." if r[1] else ""))(
            dl.download_playlists(lib, dest, names, rows=rows, progress=job, failed_log=self.failed_log,
                                  on_count=job.count, cancel=job.cancel)), cancellable=True)

    def retry_failed(self):
        entries = dl.load_failed(self.failed_log)
        if not entries:
            return messagebox.showinfo("Retry", "No failed downloads are recorded.")
        dest = self._ask_dest()
        if not dest:
            return
        self.run_bg("Retrying downloads", lambda lib, job: "ok %d, still failing %d" % (
            lambda r: (r[0], len(r[1])))(dl.retry_failed(lib, dest, self.failed_log, progress=job,
                                                         on_count=job.count, cancel=job.cancel)), cancellable=True)

    def export_m3u(self, name=None, smart=None):
        """Export playlist `name` (a smart playlist if `smart`), else the one in the Playlist box."""
        if name is None:
            name, smart = self._chosen_list()
        if not name:
            return messagebox.showinfo("Export", "Choose a playlist first.")
        out = filedialog.asksaveasfilename(defaultextension=".m3u", initialfile=f"{name}.m3u")
        if out:
            w, s = export.export_m3u(self.lib, name, out, smart)
            messagebox.showinfo("Export", f"Wrote {w} tracks ({s} skipped without files).")

    def show_stats(self):
        out = Path(tempfile.gettempdir()) / "musiclib_dashboard.html"
        stats.write_html(self.lib, out)
        webbrowser.open(out.as_uri())
        self.status.set(f"Dashboard written to {out}")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="musiclib-gui", description="musiclib desktop app")
    parser.add_argument("--db", help="library file (default: $MUSICLIB_DB, else library.db in the current folder if "
                                     "there is one, else the one in the musiclib folder)")
    db_path = os.path.abspath(parser.parse_args(argv).db or default_path())
    if not tray.first_instance(db_path):
        # this library is open in another musiclib, perhaps hidden in the tray: bring that one up rather than start
        # a second player (two tray icons, both playing, both writing to the library)
        if not tray.show_running(db_path):
            tray.message_box(f"musiclib is already open with this library:\n{db_path}\n\nIts window did not answer; "
                             "quit it from its tray icon (right-click > Quit) and start musiclib again.")
        return
    App(db_path).mainloop()


if __name__ == "__main__":
    main()
