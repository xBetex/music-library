"""The window and the desktop around it: its icon, where it opens, the tray icon, the buttons in its taskbar preview and the
global hotkeys."""
import os
import tkinter as tk
from tkinter import messagebox

from .. import hotkeys, player_key, taskbar, tray
from .common import _fmt

NOTICE_AFTER = 900  # ms a song has to stay before a notification tells of it


class Desktop:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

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
        self._front().withdraw()
        if not self._tray_told:
            self._tray_told = True
            self.tray.notify("musiclib is still running", "The music keeps playing. Click the tray icon to open the "
                             "window again, or right-click it to quit.")

    def show_window(self):
        win = self._front()
        win.deiconify()
        if win is self:
            win.state("zoomed" if self._window_zoomed else "normal")
        win.lift()
        win.focus_force()

    def toggle_window(self):
        win = self._front()
        if win.state() in ("withdrawn", "iconic") or not win.winfo_viewable():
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
        elif action == "mute":
            self.toggle_mute()
        else:
            self._hotkey(action)

    def _tray_tooltip(self, row, state):
        if not getattr(self, "tray", None):
            return
        text = "musiclib"
        if row is not None:
            text = ("" if state == "playing" else "(paused) ") + _fmt(row)
        self.tray.set_tooltip(text[:120])

    # ---- notifications when the song changes ----
    def _init_notices(self):
        self.song_notices = tk.BooleanVar(value=self.lib.get_setting("song_notices", "0") == "1")
        self._noticed = None       # the id of the song last told about
        self._notice_after = None

    def _toggle_notices(self):
        on = self.song_notices.get()
        if on and not self.tray.running:
            self.song_notices.set(False)
            return self.status.set("Notifications need musiclib's tray icon, which only Windows has")
        self.lib.set_setting("song_notices", "1" if on else "0")
        if on:
            self.status.set("A notification will say what plays when the song changes, unless you are in musiclib's window")
            if self.player.state == "playing":
                self._tell_song(self.player.current)  # what they look like
            else:
                self.tray.notify("Notifications are on", "musiclib will say here what plays when the song changes.")
        return None

    def _notice_song(self, row, state):
        """The player changed: if another song plays, tell so in a moment. Skipping through songs tells only of the one
        stayed at; pausing, seeking and coming back to a song tell nothing new."""
        if self._notice_after is not None:
            self.after_cancel(self._notice_after)
            self._notice_after = None
        if state == "playing" and row["id"] != self._noticed:
            self._notice_after = self.after(NOTICE_AFTER, lambda: self._tell_song_if_away(row["id"]))

    def _tell_song_if_away(self, track_id):
        self._notice_after = None
        row = self.player.current
        if row is None or row["id"] != track_id:
            return
        self._noticed = track_id
        if self.song_notices.get() and self._away():
            self._tell_song(row)

    def _away(self):
        """Is another program's window in use?"""
        return not self.tk.call("focus")

    def _tell_song(self, row):
        self._noticed = row["id"]
        album = " \u00b7 ".join(str(x) for x in (row["album"], row["year"]) if x)
        self.tray.notify(row["title"], "\n".join(x for x in (row["artist"] or "Unknown artist", album) if x),
                         self._cover_bytes(row["local_path"]) or b"")

    def _init_taskbar(self):
        self.taskbar = taskbar.Buttons(self, lambda action: self.q.put(("tray", action)))
        self._taskbar_follow()
        self.taskbar.start()

    def _taskbar_follow(self):
        if getattr(self, "taskbar", None):
            self.taskbar.show(self.player.current is not None and not self.player.paused, self.player.muted)

    def _init_hotkeys(self):
        self.hotkeys = hotkeys.GlobalHotkeys(lambda action: self.q.put(("hotkey", action)))
        self.hotkeys_on = tk.BooleanVar(value=self.lib.get_setting("global_hotkeys", "1") == "1")
        if self.hotkeys_on.get():
            self._start_hotkeys()
        self.media_keys = hotkeys.GlobalHotkeys(lambda action: self.q.put(("hotkey", action)))
        self.media_keys_on = tk.BooleanVar(value=self.lib.get_setting("media_keys", "1") == "1")
        self.player_key_on = tk.BooleanVar(value=player_key.is_on(self.db_path))  # Windows keeps this one, not the library

    def _media_keys_follow(self, state):
        """The keyboard's own play/pause, next, previous and stop keys are musiclib's from the first song it plays until
        it stops. Windows gives them to one program at a time, so not while there is nothing to control here."""
        want = self.media_keys_on.get() and state in ("playing", "paused")
        if want and not self.media_keys.running:
            self.media_keys.start(arrows=False, media=True)
        elif not want and self.media_keys.running:
            self.media_keys.stop()

    def _toggle_media_keys(self):
        on = self.media_keys_on.get()
        self.lib.set_setting("media_keys", "1" if on else "0")
        playing = self.player.current is not None and (not self.player.paused or self.media_keys.running)
        self._media_keys_follow("playing" if playing else "stopped")
        if on and self.media_keys.failed:
            return self.status.set("Media keys not available (another program uses them): " + ", ".join(self.media_keys.failed))
        self.status.set("The keyboard's media keys control musiclib while it plays" if on else
                        "The keyboard's media keys are left to other programs")

    def _toggle_player_key(self):
        on = self.player_key_on.get()
        other = player_key.other_program() if on else None
        if other and not messagebox.askyesno(
                "Media player key", f"The keyboard's media player key opens {other[0]} now:\n{other[1]}\n\n"
                f"Have it open musiclib instead? Untick this in the Player menu and it opens {other[0]} again.", parent=self):
            self.player_key_on.set(False)
            return self.status.set(f"The keyboard's media player key still opens {other[0]}")
        try:
            (player_key.turn_on if on else player_key.turn_off)(self.db_path)
        except OSError as exc:
            self.player_key_on.set(not on)
            return self.status.set(f"Windows did not let musiclib change what the media player key opens: {exc}")
        self.status.set("The keyboard's media player key opens musiclib now, also when it is closed" if on else
                        "The keyboard's media player key opens what it did before")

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
                    "random": self.random_pick, "stop": self.player.pause}  # so that play goes on from there
        if action in handlers:
            handlers[action]()
            self.status.set(f"Hotkey: {hotkeys.ACTION_LABELS[action]}")

    def _window_changed(self, event):
        """Keep the window's last normal size and place (what a maximized window goes back to) for next time."""
        if event.widget is not self:
            return
        state = self.state()
        if state == "normal":
            self._window_geometry, self._window_zoomed = self.geometry(), False
        elif state == "zoomed":
            self._window_zoomed = True
