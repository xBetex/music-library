"""Tkinter front end for the music library (pygame for playback; Pillow optional for cover art).

App puts the window together from its parts in musiclib/ui/, one module per area of the window."""
import argparse
import os
import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from . import browse, errors, menus, player_key, playlist_page, smart, theme, tray
from . import player as audio
from .db import Library, beside, default_path
from .ui import placement
from .ui.common import COVER, FAILED_LOG, PREVIEW, SESSION_EVERY
from .ui.desktop import Desktop
from .ui.divider import Divider
from .ui.side_panel import SidePanel
from .ui.drag_drop import DragDrop
from .ui.main_area import COLUMNS, MainArea
from .ui.lyrics_window import Lyrics
from .ui.map_page import MapPage
from .ui.mini import Mini
from .ui.music_folders import MusicFolders
from .ui.playlists import Playlists
from .ui.playing import Playing
from .ui.sharing import Sharing
from .ui.tasks import Tasks
from .ui.library_tools import LibraryTools
from .ui.downloads import Downloads
from .ui.edit_details import EditDetails
from .ui.favourites import HEART, Favourites
from .ui.get_music import GetMusic
from .ui.pick_box import PickBox
from .ui.side_scroll import SideScroll, scroll_sideways
from .ui.song_map import SongMap
from .ui.song_table import SongTable
from .ui.text_fit import FitLabel
from .ui.tooltip import tooltip
from .ui.upkeep import BACKUP_AFTER, Upkeep, start_failed
from .ui.youtube_sign_in import YouTubeSignIn


class App(Desktop, SidePanel, DragDrop, MainArea, Playlists, Playing, Sharing, Tasks, LibraryTools, Downloads, Favourites,
          EditDetails, Lyrics, Mini, MusicFolders, YouTubeSignIn, SongMap, GetMusic, Upkeep,
          tk.Tk):
    """The desktop app's window. Its parts live in musiclib/ui/, one module per area; what stays here builds the
    window, its menus and keys, and closes it."""

    def __init__(self, db_path=None):
        tray.set_app_id()
        self._closed = False
        self.db_path = db_path = db_path or default_path()
        self.errors = errors.ErrorLog(beside(db_path, errors.LOG_FILE))
        super().__init__()
        self.withdraw()  # shown once built, with its title bar already in the theme's colours
        self.title("Music Library")
        self._set_icon()
        self.minsize(1000, 640)
        self.failed_log = beside(db_path, FAILED_LOG)  # with the library, not wherever the app was started
        self.lib = Library(db_path)
        # the size and place of last time, kept on a screen that is still there
        self._window_geometry = placement.fit_geometry(
            self.lib.get_setting("window"), lambda x, y: placement.work_area_at(self, x, y)) or "1280x780"
        self._window_zoomed = self.lib.get_setting("window_zoomed") == "1"
        self.geometry(self._window_geometry)
        self._restoring = False      # last session's queue is still to come (_restore_session_soon)
        self._session_saved = {}     # what _save_session last wrote, so an unchanged value is not written again
        self._files_checking, self._files_checked_at, self._files_again = False, 0.0, False  # see _check_files_soon
        self._details_reading = False  # the files' album and year are being read (_read_details)
        self._details_undo = []        # what the last save in the Edit details window changed (undo_details)
        self._session_due = time.monotonic() + SESSION_EVERY
        self.q = queue.Queue()
        self.busy = False
        self.theme_name = self.lib.get_setting("theme", "dark")
        self.p = theme.apply(self, self.theme_name)
        self._shown = []             # the songs the list has, all of them, in its order
        self._favourites = set()     # the ids of the songs with a heart
        self._on_favourites = False  # the song list shows the Favourites page, not the Songs page
        self._other_filters = None   # the filters of the one of those two pages that is not showing (_swap_filters)
        self._playing_iid = None
        self._dragging = False
        self._sort = ("artist", False)
        self._cover_img = None
        self._unsaved_plays = []     # (track id, time) of listens the database was too busy to take yet
        self._base = None            # ((playlist, owner, show), rows read, sort, those rows sorted): searched
        self._base_version = None    # the library's (_library_version) when those rows were read
        self._stats = None           # the library's counts for the status line, read with those rows
        self._group = None           # ("album" or "folder", key) the song list is narrowed to (open_group)
        self._hay = {}               # track id -> (artist, title, album, folded text the search looks in)
        self._warm_after = None      # the next batch of search texts made while idle (_warm_search)
        self._pl_fold = {}           # playlist -> its folded "name owner", for the searches and filters
        self._searched = ""          # the search text the song list shows
        self._search_after = None
        self._plays_retry_at = 0.0
        self.player = audio.Player(on_change=self._player_changed, on_play_counted=self._play_counted,
                                   on_unplayable=self._unplayable, on_queue=self._refresh_queue)
        try:
            self.player.volume = float(self.lib.get_setting("volume", "0.8"))
        except ValueError:
            pass
        self.player.device = self.lib.get_setting("audio_device") or None
        self.device_var = tk.StringVar(value=self.player.device or "")
        self._init_mini()
        self._init_lyrics()
        self._init_notices()
        self._build()
        self._init_presence()
        self._init_hotkeys()
        self._init_tray()
        self._build_menu()
        self._bind_keys()
        self.owner.set(self.lib.get_setting("owner") or "(all)")  # the list chosen last time (if it still exists)
        self.playlist.set(self.lib.get_setting("playlist") or "(all)")
        self.refresh_playlists()
        self.refresh()
        self._show_view(save=False, fill=False)  # the page used last time
        self._restore_session_soon()
        self._update_preview()
        self.protocol("WM_DELETE_WINDOW", self._on_window_close)
        self.bind("<Configure>", self._window_changed, add="+")
        self.bind("<FocusIn>", self._check_files_soon, add="+")  # back from Explorer: were files deleted?
        self.after(1500, self._check_files_soon)
        theme.title_bar(self, self.p)
        tray.enable_pinning(self, self.db_path)  # before the taskbar button exists, which reads it
        self._init_taskbar()
        self.deiconify()
        if self._window_zoomed:
            try:
                self.state("zoomed")
            except tk.TclError:  # not every window manager has it
                pass
        self.after(BACKUP_AFTER, self._daily_backup)
        self._init_music_folders()
        self.after(100, self._pump)
        self.after(250, self._tick)

    # ---- UI ---------------------------------------------------------------
    def _build(self):
        # bottom first so it keeps its space when the window shrinks
        self._build_player_bar()
        self.status = tk.StringVar()
        statusbar = ttk.Frame(self, style="Status.TFrame")
        statusbar.pack(side="bottom", fill="x")
        self._status_label = ttk.Label(statusbar, textvariable=self.status, style="Status.TLabel", anchor="w")
        self._status_label.pack(side="left")
        self.detail = tk.StringVar()  # what is highlighted on the Playlists, Albums and Folders pages
        FitLabel(statusbar, self.detail, style="Status.TLabel", anchor="e").pack(side="left", fill="x", expand=True)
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

        self._top_row = row = ttk.Frame(self, padding=(10, 10, 10, 4))
        row.pack(side="top", fill="x")
        # Songs | Playlists | Albums | Folders | Favourites | Map: which page fills the main area; each brings its own bar of filters
        self.view = tk.StringVar(value=self.lib.get_setting("view") or "songs")
        switch = ttk.Frame(row)
        switch.pack(side="left", padx=(0, 14))
        for text, val in (("Songs", "songs"), ("Playlists", "playlists"), ("Albums", "albums"), ("Folders", "folders"),
                          (f"{HEART} Favourites", "favourites"), ("✦ Map", "map")):
            ttk.Radiobutton(switch, text=text, value=val, variable=self.view, style="Seg.TRadiobutton",
                            takefocus=False, command=self._show_view).pack(side="left")
        self._songs_bar = top = ttk.Frame(row)
        self.search = tk.StringVar()
        self.search_entry = ttk.Entry(top, textvariable=self.search, width=38)
        self.search_entry.pack(side="right")
        self.search_entry.bind("<KeyRelease>", self._search_soon)
        self.search_entry.bind("<Return>", lambda ev: self._search_now())
        self._build_search_extras(top)

        body = ttk.Frame(self)
        body.pack(side="top", fill="both", expand=True, padx=10, pady=(4, 6))
        side = ttk.Frame(body)
        side.pack(side="right", fill="y")
        self._divider = Divider(body, side, lambda: self.p, self._side_dragged, self._side_width())
        self._divider.pack(side="right", fill="y")
        tooltip(self._divider, "Drag to share the width; double-click for the usual one", self)
        main = ttk.Frame(body)
        main.pack(side="left", fill="both", expand=True)
        self._songs_view = center = ttk.Frame(main)
        # the filters have a row of their own, above the list, where the names chosen can be read in a small window too
        top = ttk.Frame(center, padding=(0, 0, 0, 6))
        top.pack(side="top", fill="x")
        ttk.Label(top, text="Playlist", style="Dim.TLabel").pack(side="left")
        self.playlist = tk.StringVar(value="(all)")
        self.pl_box = PickBox(top, self, self._playlist_entry, textvariable=self.playlist, width=8)
        self.pl_box.pack(side="left", padx=(4, 10), fill="x", expand=True)
        self.pl_box.bind("<<ComboboxSelected>>", lambda e: self._filter_chosen(self.refresh))
        ttk.Label(top, text="Owner", style="Dim.TLabel").pack(side="left")
        self.owner = tk.StringVar(value="(all)")
        self.owner_box = PickBox(top, self, self._owner_entry, textvariable=self.owner, width=8)
        self.owner_box.pack(side="left", padx=(4, 10), fill="x", expand=True)
        self.owner_box.bind("<<ComboboxSelected>>", lambda e: self._filter_chosen(self._owner_changed))
        show = self.lib.get_setting("show")
        self.show = tk.StringVar(value=show if show in ("local", "missing") else "all")
        for text, val in (("All", "all"), ("Local", "local"), ("Missing", "missing")):
            ttk.Radiobutton(top, text=text, value=val, variable=self.show, command=self._show_changed).pack(side="left", padx=3)
        self.missing_btn = ttk.Button(top, style="Warn.TButton", width=16, command=self.download_shown)
        self.missing_btn.pack(side="left", padx=(8, 0))
        tooltip(self.missing_btn, "Songs in this list without a file: choose which to download", self)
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
        lyrics_tab = ttk.Frame(notebook, padding=(8, 6))
        notebook.add(lyrics_tab, text="Lyrics")
        self._build_lyrics_tab(lyrics_tab)
        actions = self._scrolled(actions_page)
        self._build_queue_tab(queue_tab)
        self._build_playlists_tab(playlists_tab)
        self._build_history_tab(history_tab)

        self.tree = SongTable(center, columns=[c for c, *_ in COLUMNS], show="headings")  # draws only the rows on screen
        self._init_columns()
        sb = SideScroll(center, self.tree.yview, lambda: self.p, self._scrolled_to)
        self.tree.set_scroll_command(sb.set)
        self._songs_scroll = sb
        self._group_bar = ttk.Frame(center)  # shown while the list is narrowed to an album or a folder
        self._group_text = tk.StringVar()
        ttk.Button(self._group_bar, text="Show all songs", style="Side.TButton", command=self._close_group).pack(side="right")
        ttk.Label(self._group_bar, textvariable=self._group_text).pack(side="left")
        for choice in (self.playlist, self.owner):
            choice.trace_add("write", self._end_group)
        sb.pack(side="right", fill="y")  # before the table, whose columns may ask for more room than there is
        self.tree.pack(side="left", fill="both", expand=True)
        self._songs_across = scroll_sideways(self.tree, lambda: self.p)
        self.tree.bind("<Double-1>", lambda e: self.play_selected())
        self.tree.bind("<Return>", lambda e: self.play_selected())
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.show_detail())
        self.tree.bind("<Button-3>", self._tree_menu)
        self._tree_tags()
        self.pl_page = playlist_page.PlaylistsPage(self, row, main)
        self.pages = {"playlists": self.pl_page, "albums": browse.BrowsePage(self, "album", row, main),
                      "folders": browse.BrowsePage(self, "folder", row, main), "map": MapPage(self, row, main)}
        if self.view.get() not in (*self.pages, "favourites"):
            self.view.set("songs")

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
        button(("Open in Spotify / YouTube", self.open_song_online), ("Copy link(s)", self.copy_links))
        button(("Post playlist to Discord...", self.discord))
        section("Playlists")
        button(("New playlist...", self.new_playlist), ("Add to playlist ▾", self._popup_add_menu))
        button(("Update playlist...", self.update_playlist), ("Smart playlists...", self.smart_manager))
        button(("Check all playlists for new songs...", self.update_all_playlists))
        section("Files")
        button(("Download missing", self.download), ("Retry failed", self.retry_failed))
        button(("Stats dashboard", self.show_stats))
        self._init_drag()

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
        m.add_command(label="Music folders...", command=self.music_folders_window)
        m.add_command(label="Scan folder...", command=self.scan)
        m.add_command(label="Export .m3u...", command=self.export_m3u)
        m.add_command(label="Backups...", command=self.backups_window)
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
        m.add_command(label="Edit details of the selected songs...", accelerator="Ctrl+E", command=self.edit_details)
        m.add_command(label="Undo the last change of details", command=self.undo_details)
        m.add_separator()
        m.add_command(label="Find songs by words of their lyrics...", command=self.search_by_lyrics)
        m.add_command(label="Get lyrics for all songs...", command=self.lyrics_all_window)
        m.add_separator()
        m.add_command(label="Map of your songs", accelerator="Ctrl+6", command=self.open_map)
        m.add_command(label="Make or update the map...", command=self.make_map)
        m.add_command(label="Your own cats inside a song (opens the folder)", command=self.open_visitors)
        m.add_separator()
        m.add_command(label="Relink loose files to library tracks...", command=self.relink)
        m.add_command(label="Check files: second copies, low quality, damaged...", command=self.check_files)
        m.add_command(label="Find duplicates (by name)", command=self.dedupe)
        m.add_command(label="Find duplicates (by audio fingerprint)", command=self.dedupe_audio)
        m.add_command(label="Fingerprint local files", command=self.fingerprint_files)
        m.add_separator()
        m.add_command(label="Write artist/title tags to files...", command=self.tag_files)
        m.add_command(label="Forget deleted files (prune)...", command=self.prune)
        m.add_command(label="Delete selected songs' files...", command=self.delete_song_files)
        m = menu("Online")
        m.add_command(label="Open song in Spotify / YouTube", command=self.open_song_online)
        m.add_command(label="Open playlist in Spotify / YouTube", command=self.open_playlist_online)
        m.add_command(label="Copy song link(s)", command=self.copy_links)
        m.add_command(label="Copy playlist link", command=self.copy_playlist_link)
        m.add_separator()
        m.add_command(label="Update playlist from Spotify/YouTube...", command=self.update_playlist)
        m.add_command(label="Check all playlists for new songs...", command=self.update_all_playlists)
        m.add_command(label="Post playlist to Discord...", command=self.discord)
        m = menu("Download")
        m.add_command(label="Download missing...", command=self.download)
        m.add_command(label="Retry failed downloads...", command=self.retry_failed)
        m.add_separator()
        m.add_command(label="YouTube sign-in (when YouTube asks for one)...", command=self.youtube_sign_in)
        m.add_command(label="Update yt-dlp (does the downloading)...", command=self.update_ytdlp)
        m = menu("Player", "y")  # P is Playlists
        m.add_command(label="Play / pause", accelerator="Space", command=self.toggle_play)
        m.add_command(label="Next", accelerator="Ctrl+Right", command=self.player.next)
        m.add_command(label="Previous", accelerator="Ctrl+Left", command=self.player.previous)
        m.add_separator()
        m.add_checkbutton(label="Global hotkeys: Ctrl+Alt + Up play/pause, Left/Right previous/next, Down random",
                          variable=self.hotkeys_on, command=self._toggle_hotkeys)
        m.add_checkbutton(label="The keyboard's media keys, while musiclib plays", variable=self.media_keys_on,
                          command=self._toggle_media_keys)
        if player_key.supported():
            m.add_checkbutton(label="The keyboard's media player key opens musiclib", variable=self.player_key_on,
                              command=self._toggle_player_key)
        m.add_separator()
        m.add_command(label="Add the song playing to favourites, or remove it", command=self._favourite_playing)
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
        m.add_radiobutton(label="Albums", variable=self.view, value="albums", accelerator="Ctrl+3",
                          command=self._show_view)
        m.add_radiobutton(label="Folders", variable=self.view, value="folders", accelerator="Ctrl+4",
                          command=self._show_view)
        m.add_radiobutton(label="Favourites", variable=self.view, value="favourites", accelerator="Ctrl+5",
                          command=self._show_view)
        m.add_radiobutton(label="Map", variable=self.view, value="map", accelerator="Ctrl+6",
                          command=self._show_view)
        m.add_separator()
        m.add_command(label="Lyrics of the song playing", accelerator="Ctrl+L", command=self.toggle_lyrics)
        m.add_command(label="Step inside the song playing", accelerator="Ctrl+I", command=self.step_inside)
        m.add_command(label="Step inside, in a small window", accelerator="Ctrl+Shift+I", command=lambda: self.step_inside(True))
        m.add_command(label="Mini player", accelerator="Ctrl+M", command=self.open_mini)
        m.add_checkbutton(label="Keep the mini player on top of other windows", variable=self.mini_on_top,
                          command=self._toggle_mini_on_top)
        m.add_checkbutton(label="Notify me when the song changes, outside musiclib's window", variable=self.song_notices,
                          command=self._toggle_notices)
        m.add_separator()
        columns = self._new_menu()
        columns.postcommand = lambda: self._fill_columns_menu(columns)
        m.add_cascade(label="Columns in the song list", menu=columns)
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
        m.add_command(label="Error log", command=self.show_error_log)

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
        if hit is None or self.mini:  # the menus are in the big window
            return None
        self._show_mnemonics(True)
        self.menubar.open(hit[0], keyboard=True, on_close=lambda: self._show_mnemonics(False))
        return "break"

    def _bind_keys(self):
        self.bind_all("<space>", self._space)
        self.bind_all("<Control-Key-1>", lambda e: self.set_view("songs"))
        self.bind_all("<Control-Key-2>", lambda e: self.set_view("playlists"))
        self.bind_all("<Control-Key-3>", lambda e: self.set_view("albums"))
        self.bind_all("<Control-Key-4>", lambda e: self.set_view("folders"))
        self.bind_all("<Control-Key-5>", lambda e: self.set_view("favourites"))
        self.bind_all("<Control-Key-6>", lambda e: self.set_view("map"))
        for key, do in (("f", self._find_key), ("d", self._favourite_key), ("e", self._details_key),
                        ("m", self._mini_key), ("l", self._lyrics_key), ("i", self._inside_key),
                        ("p", lambda e: self._pick_key(e, self.pl_box)),
                        ("o", lambda e: self._pick_key(e, self.owner_box))):
            self.bind_all(f"<Control-{key}>", do)
            self.bind_all(f"<Control-{key.upper()}>", do)  # with Caps Lock on
        self.bind_all("<Control-Right>", lambda e: self.player.next())
        self.bind_all("<Control-Left>", lambda e: self.player.previous())
        # the same Ctrl+Alt+arrows as the global hotkeys, for when those are off or unavailable
        for key, action in (("Up", "play_pause"), ("Right", "next"), ("Left", "previous"), ("Down", "random")):
            self.bind_all(f"<Control-Alt-{key}>", lambda e, a=action: self._hotkey(a))

    def _find_key(self, event):
        """Ctrl+F: the search box of the song list, or the filter of the page on screen."""
        if event.widget.winfo_toplevel() is not self:
            return None  # typed in another window, such as a chooser
        page = self.pages.get(self.view.get())
        box = page.filter_entry if page else self.search_entry
        box.focus_set()
        box.selection_range(0, "end")
        box.icursor("end")
        return "break"

    def _mini_key(self, event):
        """Ctrl+M: the mini player (in which the same key comes back)."""
        if event.widget.winfo_toplevel() is self:
            self.open_mini()
        return "break"

    def _details_key(self, event):
        """Ctrl+E: edit the details of the songs selected, or of the albums or folder on the page."""
        if event.widget.winfo_toplevel() is not self:
            return None
        page = self.pages.get(self.view.get())
        if page is None:
            self.edit_details()
        elif page is not self.pl_page and page.selected():
            self.edit_group_details(page.kind, [r["key"] for r in page.selected()])
        return "break"

    def _pick_key(self, event, box):
        """Ctrl+P, Ctrl+O: open the Playlist or the Owner list of the song list, ready to type in."""
        if event.widget.winfo_toplevel() is not self:
            return None
        if self.view.get() in self.pages:
            self.set_view("songs")
            self.update_idletasks()  # on screen before the list opens over it
        box.show()
        return "break"

    def _space(self, event):
        if isinstance(event.widget, (tk.Entry, ttk.Entry, ttk.Combobox, tk.Text)):
            return None
        self.toggle_play()
        return "break"

    def _tree_tags(self):
        p = self.p
        self.tree.tag_configure("even", background=p["surface"])
        self.tree.tag_configure("odd", background=p["stripe"])
        self.tree.tag_configure("nofile", foreground=p["nofile"])
        self.tree.tag_configure("playing", background=p["playing"], foreground=p["accent"])
        self.tree.tag_configure("sel", background=p["select"], foreground=p["fg"])
        self.tree.tag_configure("sel_playing", background=p["select"], foreground=p["accent"])

    def _toplevel(self, title, geometry, resizable=(True, True)):
        win = tk.Toplevel(self)
        win.withdraw()  # shown with its title bar already in the theme's colours
        win.title(title)
        win.resizable(*resizable)  # now: it takes the title bar's colours away again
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
        for page in self.pages.values():
            page.restyle()
        theme.title_bar(self, self.p)
        if self.mini:
            self.mini.restyle()
        self.lyrics_tab.restyle()
        if self.lyrics:
            self.lyrics.restyle()
        self._search_hint.configure(bg=self.p["field"], fg=self.p["fg2"])
        for w in self.winfo_children():  # open windows such as the song details (not the drag ghost: it has no bar)
            if isinstance(w, tk.Toplevel) and not w.overrideredirect():
                theme.title_bar(w, self.p)
        self._placeholder.put(self.p["surface2"], to=(0, 0, COVER, COVER))
        self.cover.configure(bg=self.p["surface"])
        self._preview_blank.put(self.p["surface2"], to=(0, 0, PREVIEW, PREVIEW))
        self.preview.master.configure(bg=self.p["surface"], highlightbackground=self.p["border"])
        self.preview.configure(bg=self.p["surface"], fg=self.p["fg2"])
        theme.style_listbox(self.queue_list, self.p)
        self._actions_canvas.configure(bg=self.p["bg"])
        self.status.set(f"{self.theme_name.capitalize()} theme")

    def _scrolled(self, parent):
        """A frame inside `parent` that scrolls vertically when it is taller than the window allows."""
        canvas = tk.Canvas(parent, highlightthickness=0, borderwidth=0, bg=self.p["bg"], width=250)
        bar = SideScroll(parent, canvas.yview, lambda: self.p)
        inner = ttk.Frame(canvas, padding=(8, 0, 8, 6))
        window = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width))

        def wheel(event):
            if inner.winfo_reqheight() > canvas.winfo_height():
                canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

        canvas.bind("<Enter>", lambda e: canvas.bind_all("<MouseWheel>", wheel))
        canvas.bind("<Leave>", lambda e: canvas.unbind_all("<MouseWheel>"))
        self._actions_canvas = canvas
        return inner

    def _close(self):
        self._closed = True
        try:
            self._stop_watching()
            self._stop_lyrics()
            self._stop_map()
            if self._unsaved_plays:
                self._save_plays()  # last chance for listens that were waiting on a busy database
            self._save_session(final=True)
            self.hotkeys.stop()
            self.media_keys.stop()
            self.tray.stop()
            self.taskbar.stop()
            self.player.close()
            self.presence.stop()
        finally:
            self.lib.close()
            self.destroy()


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
    try:
        app = App(db_path)
    except Exception as exc:
        if not tray.supported():
            raise
        # there is no window and no console to say it in
        line = errors.ErrorLog(beside(db_path, errors.LOG_FILE)).write("start", exc)
        return tray.message_box(start_failed(db_path, line))
    threading.excepthook = app._thread_failed
    app.mainloop()


if __name__ == "__main__":
    main()
