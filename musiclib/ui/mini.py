"""The mini player: a small window with the cover, the song and the player's buttons, in place of the big one, which hides
meanwhile. It can stay on top of other windows."""
import tkinter as tk
from tkinter import ttk

from .. import theme, tray
from . import placement
from .slider import Slider
from .text_fit import FitLabel
from .tooltip import tooltip

SIZE = (440, 112)
PICTURE = 92
MARGIN = 24         # from the corner of the screen, the first time: the left one, as notifications come up in the right one


class Mini:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    def _init_mini(self):
        self.mini = None  # the MiniPlayer, while it is open
        self.mini_on_top = tk.BooleanVar(value=self.lib.get_setting("mini_on_top", "1") == "1")
        self._mini_geometry = self.lib.get_setting("mini_window") or ""

    def toggle_mini(self):
        self.close_mini() if self.mini else self.open_mini()

    def open_mini(self):
        """Show the mini player and hide the big window."""
        if self.mini is None:
            self.mini = MiniPlayer(self)
            self.withdraw()
            self._mini_follow()

    def close_mini(self):
        """Back to the big window."""
        if self.mini is not None:
            mini, self.mini = self.mini, None
            mini.win.destroy()
            self.show_window()

    def _toggle_mini_on_top(self):
        on = self.mini_on_top.get()
        self.lib.set_setting("mini_on_top", "1" if on else "0")
        if self.mini:
            self.mini.keep_on_top()

    def _mini_follow(self):
        if getattr(self, "mini", None):
            self.mini.follow()

    def _front(self):
        """The window to show, hide and bring forward: the mini player while it is open."""
        return self.mini.win if getattr(self, "mini", None) else self


class MiniPlayer:
    """It shares the big window's variables (song, position, volume) and copies what its buttons say (`follow`)."""

    def __init__(self, app):
        self.app = app
        self._picture_of = None  # the file whose cover shows
        self._blank = tk.PhotoImage(width=PICTURE, height=PICTURE)
        self.win = win = tk.Toplevel(app)  # not App._toplevel: those hide with the window they belong to
        win.withdraw()
        win.title("musiclib mini player")
        body = ttk.Frame(win, style="Card.TFrame", padding=(10, 10))
        body.pack(fill="both", expand=True)
        self.cover = tk.Label(body, borderwidth=0, cursor="hand2")
        self.cover.pack(side="left", anchor="n", padx=(0, 10))
        self.cover.bind("<Button-1>", lambda e: app.close_mini())
        info = ttk.Frame(body, style="Card.TFrame")
        info.pack(side="left", fill="both", expand=True)

        # the buttons first, at the bottom: a long title must not push them out
        row = ttk.Frame(info, style="Card.TFrame")
        row.pack(side="bottom", fill="x")
        button = lambda text, do, side="left": self._button(row, text, do, side)  # noqa: E731
        button("\u23ee", app.player.previous)
        self.play = button("\u25b6", app.toggle_play)
        button("\u23ed", app.player.next)
        self.heart = button("", app._favourite_playing)
        tooltip(button("\u2b1c", app.close_mini, "right"), "Back to the big window (Ctrl+M)", app)
        self.pin = button("", self._pin, "right")
        tooltip(self.pin, "Keep on top of other windows, or not", app)
        tooltip(self.heart, "Add to favourites, or remove", app)
        tooltip(self.cover, "Back to the big window (Ctrl+M)", app)
        self.vol = Slider(row, lambda: app.p, app.vol_var, to=1, length=70, command=app._volume_moved)
        self.vol.pack(side="right", padx=(0, 6))
        self.vol.bind("<ButtonRelease-1>", app._save_volume)
        self.mute = button("", app.toggle_mute, "right")
        seekrow = ttk.Frame(info, style="Card.TFrame")
        seekrow.pack(side="bottom", fill="x")
        ttk.Label(seekrow, textvariable=app.pos_text, style="CardDim.TLabel", width=5).pack(side="left")
        ttk.Label(seekrow, textvariable=app.dur_text, style="CardDim.TLabel", width=5, anchor="e").pack(side="right")
        self.seek = Slider(seekrow, lambda: app.p, app.seek_var)
        self.seek.pack(side="left", fill="x", expand=True, padx=4)
        self.seek.bind("<ButtonPress-1>", lambda e: setattr(app, "_dragging", True))
        self.seek.bind("<ButtonRelease-1>", app._seek_release)
        FitLabel(info, app.now_title, theme.FONT_BOLD, style="Title.TLabel").pack(side="top", fill="x")
        FitLabel(info, app.now_artist, style="CardDim.TLabel").pack(side="top", fill="x")

        win.resizable(False, False)
        win.geometry(self._place())
        self.restyle()
        self.keep_on_top()
        for key in ("<Control-m>", "<Control-M>", "<Escape>"):
            win.bind(key, self._back)
        win.bind("<Configure>", self._moved)
        win.protocol("WM_DELETE_WINDOW", app.close_mini)
        tray.enable_pinning(win, app.db_path)
        app.taskbar.add(win)
        win.deiconify()
        win.focus_force()

    @staticmethod
    def _button(row, text, do, side):
        b = ttk.Button(row, text=text, style="Mini.TButton", width=3, takefocus=False, command=do)
        b.pack(side=side)
        return b

    def _place(self):
        """Where it was last time, if that is still on a screen; else the corner of the screen the big window is on."""
        app = self.app
        area = lambda x, y: placement.work_area_at(app, x, y)  # noqa: E731
        saved = placement.fit_geometry(app._mini_geometry, area, SIZE)
        if saved and "+" in saved:
            return saved
        left, _, _, bottom = area(app.winfo_rootx() + app.winfo_width() // 2, app.winfo_rooty() + 10) or (
            0, 0, app.winfo_screenwidth(), app.winfo_screenheight())
        w, h = SIZE
        return f"{w}x{h}+{left + MARGIN}+{bottom - h - MARGIN - placement.FRAME[1]}"

    def _moved(self, event):
        if event.widget is self.win and self.win.state() == "normal":
            self.app._mini_geometry = self.win.geometry()

    def _back(self, _event):
        self.app.close_mini()
        return "break"

    def _pin(self):
        self.app.mini_on_top.set(not self.app.mini_on_top.get())
        self.app._toggle_mini_on_top()

    def keep_on_top(self):
        on = self.app.mini_on_top.get()
        self.win.attributes("-topmost", on)
        self.pin.configure(text="\U0001F4CC", style="MiniOn.TButton" if on else "Mini.TButton")

    def restyle(self):
        p = self.app.p
        self.win.configure(bg=p["surface"])
        self.cover.configure(bg=p["surface"])
        self._blank.put(p["surface2"], to=(0, 0, PICTURE, PICTURE))
        theme.title_bar(self.win, p)

    def follow(self):
        """Say what the player bar of the big window says."""
        app = self.app
        for mine, its in ((self.play, app.play_btn), (self.mute, app.mute_btn), (self.heart, app.heart_btn)):
            mine.configure(text=its.cget("text"), state=str(its.cget("state")))
        row = app.player.current
        path = row["local_path"] if row is not None else ""
        if path != self._picture_of and app._cover_waits("mini", path):
            self._picture_of = None  # not the last song's: none until it comes, in a moment
            self._picture = None
            self.cover.configure(image=self._blank)
        elif path != self._picture_of:
            self._picture_of = path
            self._picture = app._cover_image(path, PICTURE)[0] if path else None
            self.cover.configure(image=self._picture or self._blank)
        self.seek.configure(to=app.seek.cget("to"))
