"""The player bar and playback: what plays next, play counts, and putting the queue back as the last session left it."""
import json
import os
import sqlite3
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from .. import pick
from .. import player as audio
from .. import theme
from .common import SESSION_EVERY, COVER, _fmt, _mmss
from .favourites import HOLLOW
from .slider import Slider
from .text_fit import FitLabel
from .tooltip import tooltip

SOUND, MUTED = "\U0001F50A", "\U0001F507"  # speakers


class Playing:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    def _build_player_bar(self):
        """The song's place over the whole width; under it the song, the buttons in the middle of the window, and the
        volume and the other windows on the right."""
        p = self.p
        bar = ttk.Frame(self, style="Card.TFrame", padding=(12, 6, 12, 8))
        bar.pack(side="bottom", fill="x")
        seekrow = ttk.Frame(bar, style="Card.TFrame")
        seekrow.pack(side="top", fill="x", pady=(0, 4))
        self.pos_text = tk.StringVar(value="0:00")
        self.dur_text = tk.StringVar(value="0:00")
        ttk.Label(seekrow, textvariable=self.pos_text, style="CardDim.TLabel", width=6).pack(side="left")
        ttk.Label(seekrow, textvariable=self.dur_text, style="CardDim.TLabel", width=6, anchor="e").pack(side="right")
        self.seek_var = tk.DoubleVar(value=0)
        self.seek = Slider(seekrow, lambda: self.p, self.seek_var)
        self.seek.pack(side="left", fill="x", expand=True)
        self.seek.bind("<ButtonPress-1>", lambda e: setattr(self, "_dragging", True))
        self.seek.bind("<ButtonRelease-1>", self._seek_release)

        row = ttk.Frame(bar, style="Card.TFrame")
        row.pack(side="top", fill="x")
        for column in (0, 2):  # as wide as each other, so that what is between them is in the middle
            row.columnconfigure(column, weight=1, uniform="sides")
        song, ctl, extra = (ttk.Frame(row, style="Card.TFrame") for _ in range(3))
        song.grid(row=0, column=0, sticky="ew")
        ctl.grid(row=0, column=1, padx=10)
        extra.grid(row=0, column=2, sticky="e")
        self._placeholder = tk.PhotoImage(width=COVER, height=COVER)
        self._placeholder.put(p["surface2"], to=(0, 0, COVER, COVER))
        self.cover = tk.Label(song, image=self._placeholder, bg=p["surface"], borderwidth=0)
        self.cover.pack(side="left", padx=(0, 12))
        self._cover_img = self._placeholder

        info = ttk.Frame(song, style="Card.TFrame")
        info.pack(side="left", fill="x", expand=True)
        self.now_title = tk.StringVar(value="Nothing playing")
        self.now_artist = tk.StringVar(value="Double-click a track, or press Random pick")
        FitLabel(info, self.now_title, theme.FONT_BOLD, style="Title.TLabel").pack(fill="x")
        FitLabel(info, self.now_artist, style="CardDim.TLabel").pack(fill="x")

        self.shuffle_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(ctl, text="Shuffle", style="Toggle.TCheckbutton", variable=self.shuffle_var,
                        command=lambda: self._set_shuffle(self.shuffle_var.get())).pack(side="left", padx=(0, 8))
        ttk.Button(ctl, text="⏮", style="Tool.TButton", width=3, command=self.player.previous).pack(side="left")
        self.play_btn = ttk.Button(ctl, text="▶", style="Play.TButton", width=2, command=self.toggle_play)
        self.play_btn.pack(side="left", padx=2)
        ttk.Button(ctl, text="⏭", style="Tool.TButton", width=3, command=self.player.next).pack(side="left")
        self.heart_btn = ttk.Button(ctl, text=HOLLOW, style="Tool.TButton", width=3, state="disabled",
                                    command=self._favourite_playing)
        self.heart_btn.pack(side="left", padx=(2, 0))

        self.repeat_text = tk.StringVar(value="Repeat: off")
        ttk.Button(ctl, textvariable=self.repeat_text, style="Side.TButton", width=11,
                   command=self._cycle_repeat).pack(side="left", padx=(8, 0))
        self.mute_btn = ttk.Button(extra, text=SOUND, style="Tool.TButton", width=3, command=self.toggle_mute)
        self.mute_btn.pack(side="left", padx=(8, 2))
        self.vol_var = tk.DoubleVar(value=self.player.volume)
        self.vol = Slider(extra, lambda: self.p, self.vol_var, to=1, length=100, command=self._volume_moved)
        self.vol.pack(side="left")
        self.vol.bind("<ButtonRelease-1>", self._save_volume)
        words = ttk.Button(extra, text="Lyrics", width=6, style="Side.TButton", command=self.toggle_lyrics)
        words.pack(side="left", padx=(12, 0))
        tooltip(words, "The lyrics of the song playing (Ctrl+L)", self)
        inside = ttk.Button(extra, text="✦ Inside", width=8, style="Side.TButton", command=self.step_inside)
        inside.pack(side="left", padx=(4, 0))
        inside.bind("<Button-3>", self._inside_menu)

        def fit(event):  # in a small window there is only room for the star, and for a shorter volume
            wide = event.width > 1130
            inside.configure(text="✦ Inside" if wide else "✦", width=8 if wide else 2)
            tk.Canvas.configure(self.vol, width=100 if wide else 56)

        row.bind("<Configure>", fit)
        tooltip(inside, "Step inside the song playing: a world that moves with it (Ctrl+I).\nRight-click: in a small window", self)
        mini = ttk.Button(extra, text="Mini", width=5, style="Side.TButton", command=self.open_mini)
        mini.pack(side="left", padx=(4, 0))
        tooltip(mini, "The mini player, in place of this window (Ctrl+M)", self)

    def _save_volume(self, _event=None):
        self.lib.set_setting("volume", f"{self.player.volume:.2f}")

    def toggle_mute(self):
        self._set_muted(not self.player.muted)
        self.status.set("Muted" if self.player.muted else "Sound on")

    def _set_muted(self, on):
        self.player.set_muted(on)
        self.mute_btn.configure(text=MUTED if on else SOUND)
        self._taskbar_follow()
        self._mini_follow()
        if self._map_server is not None:
            self._map_server.tell_now()

    def _set_shuffle(self, on):
        self.player.set_shuffle(on)
        self.shuffle_var.set(on)
        self._refresh_queue()  # another song comes next
        if self._map_server is not None:
            self._map_server.tell_now()

    def _volume_moved(self, value):
        self.player.set_volume(float(value))
        if self.player.muted:
            self._set_muted(False)  # whoever moves the volume wants to hear it
        if self._map_server is not None:
            self._map_server.tell_now()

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

    def _tick(self):
        try:
            self.player.tick()
            if self._unsaved_plays and time.monotonic() >= self._plays_retry_at:
                self._save_plays()
            self._presence_status()
            if time.monotonic() >= self._session_due:
                self._save_session()
            if self.player.current is not None and not self._dragging:
                pos = self.player.position()
                self.seek_var.set(min(pos, float(self.seek.cget("to"))) if self.player.duration else 0)
                self.pos_text.set(_mmss(pos))
            self._lyrics_tick()
        except Exception as exc:  # never let a playback hiccup kill the UI loop
            self._trouble("player", exc)
        if not self._closed:
            self.after(250, self._tick)

    def _seek_release(self, _event):
        self._dragging = False
        if self.player.current is not None and self.player.duration:  # else no one knows where in the song that is
            self.player.seek(self.seek_var.get())

    def _player_changed(self, row, state):
        self._show_playing(row, state)
        self._mini_follow()
        self._lyrics_follow()
        self._map_follow(state)
        self._notice_song(row, state)

    def _show_playing(self, row, state):
        self._tray_tooltip(row, state)
        self._media_keys_follow(state)
        self._taskbar_follow()
        self._show_heart()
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
        if state in ("playing", "cued"):
            self._set_cover(row["local_path"])
            self._mark_playing(row)
        if state != "cued":  # a song put back from last time is not being listened to yet
            self.presence.update(row, state, self.player.position(), self.player.duration)
        self._update_preview()
        self._refresh_queue()

    def _set_cover(self, path):
        if self._cover_waits("bar", path):
            return
        img = self._cover_image(path, COVER)[0] if path else None
        self._cover_img = img or self._placeholder
        self.cover.configure(image=self._cover_img)

    def _mark_playing(self, row):
        iid = str(row["id"]) if row is not None else None
        self._playing_iid = iid if iid and self.tree.exists(iid) else None
        self.tree.mark(self._playing_iid, "playing")
        if self._playing_iid:
            self.tree.see(self._playing_iid)

    def _play_counted(self, row):
        self._unsaved_plays.append((row["id"], time.time()))
        self._save_plays()

    def _save_plays(self):
        """Write the listens counted so far. If a background task is holding the database, they are kept and
        tried again a few seconds later instead of being lost."""
        saved, before = [], self._library_version()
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
            self._listened(saved, before)
            self._refresh_history()
            self._refresh_page()  # its Plays and Last played columns count this listen too

    def _unplayable(self, row, reason):
        self.status.set(f"Skipped '{_fmt(row)}': {reason}")
        if not os.path.exists(row["local_path"] or ""):  # deleted or moved: look for others like it now
            self._files_checked_at = 0.0
            self.after_idle(self._check_files_soon)

    def toggle_play(self):
        if self.player.current is None:
            rows = self._selected_rows()
            if rows:
                return self.play_selected()
            return self.random_pick()
        self.player.toggle()

    def _restore_session_soon(self):
        """_restore_session at the start. pygame takes a while to load, so it does on a thread once the window shows, and
        the queue comes after it."""
        if audio.loaded():
            return self._restore_session()
        self._restoring = True  # until then _save_session must not write the empty queue over the saved one
        self._restore_modes()
        load = threading.Thread(target=lambda: self.q.put(("sound", audio.available())), daemon=True, name="pygame")
        self.after(50, load.start)
        return None

    def _sound_loaded(self):
        if self._restoring:
            self._restoring = False
            if self.player.current is None and not self.player.up_next:  # else you were quicker: yours stays
                self._restore_queue()

    def _restore_session(self):
        """Put back the player as the last session left it: Shuffle, Repeat, the queue and up next, and the song that
        was playing, cued where it was (Play carries on from there). Songs deleted since, or without their file now,
        are left out."""
        self._restoring = False
        self._restore_modes()
        self._restore_queue()

    def _restore_modes(self):
        self.player.shuffle = self.lib.get_setting("shuffle") == "1"
        self.shuffle_var.set(self.player.shuffle)
        repeat = self.lib.get_setting("repeat", "off")
        self.player.repeat = repeat if repeat in ("off", "all", "one") else "off"
        self.repeat_text.set(f"Repeat: {self.player.repeat}")

    def _restore_queue(self):
        if not audio.available():
            return
        try:
            saved = json.loads(self.lib.get_setting("session") or "{}")
            rows = {r["id"]: r for r in self.lib.conn.execute("SELECT * FROM tracks WHERE local_path IS NOT NULL")}
            row = self.player.restore(saved, rows)
        except (ValueError, TypeError, AttributeError, KeyError) as exc:  # a damaged value: start afresh
            self.status.set(f"Could not put back the last queue: {exc}")
            return
        if row is not None:
            self._player_changed(row, "cued")

    def _save_session(self, final=False):
        """Save what the next start puts back: the window, Shuffle and Repeat, the chosen playlist and owner, and the
        queue with the song playing and how far it got. Runs every SESSION_EVERY seconds, so a power cut loses little,
        and on close; only values that changed are written. While a background task is writing to the library it
        waits (unless the app is closing) rather than hold up the window."""
        self._session_due = time.monotonic() + SESSION_EVERY
        if self.busy and not final:
            return
        playlist, owner = self._songs_filters()
        values = {"window": self._window_geometry, "window_zoomed": "1" if self._window_zoomed else "0",
                  "shuffle": "1" if self.player.shuffle else "0", "repeat": self.player.repeat,
                  "playlist": playlist, "owner": owner, "mini_window": self._mini_geometry,
                  "lyrics_window": self._lyrics_geometry,
                  "session": json.dumps(self.player.snapshot(), separators=(",", ":"))}
        if self._restoring:
            del values["session"]
        changed = {k: v for k, v in values.items() if self._session_saved.get(k) != v}
        if not changed:
            return
        try:
            self.lib.set_settings(changed)
        except sqlite3.Error:
            return  # busy or read-only: next time
        self._session_saved.update(changed)

    def _cycle_repeat(self):
        self.player.repeat = {"off": "all", "all": "one", "one": "off"}[self.player.repeat]
        self.repeat_text.set(f"Repeat: {self.player.repeat}")

    def _start_queue(self, rows, start=0, as_given=False):
        if not audio.available():
            return messagebox.showinfo("Player", "pygame is not installed (pip install pygame); using the system player.")
        ok = self.player.set_queue(rows, start, as_given)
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
            self._set_shuffle(False)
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
        self._to_songs()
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
