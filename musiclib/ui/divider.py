"""The divider between the main area and the side panel: drag it to share the window's width between them.

Giving both their new widths draws the whole window again, a tenth of a second or two with a full song list. So a line
follows the mouse, and the window follows the line when the mouse rests or lets go."""
import tkinter as tk

WIDTH, GRIP = 12, 36       # pixels: the room it takes, and the length of the line that shows where to take hold
LEAST_SIDE, LEAST_MAIN = 230, 420  # pixels
REST_MS = 120              # the mouse rests: the window may catch up


class Divider(tk.Canvas):
    """Between `side`, packed at the right of `body`, and the rest of it. `moved(width)` hears the side's new width when a
    drag ends, None when a double click gave it back its own. `width`: the side's width to start with, None for its own."""

    def __init__(self, body, side, palette, moved, width=None):
        super().__init__(body, width=WIDTH, height=1, highlightthickness=0, borderwidth=0, takefocus=0,
                         cursor="sb_h_double_arrow")
        self._side, self._palette, self._moved = side, palette, moved
        self._wanted = width   # what was dragged to; the side gets less while the window is too narrow for it
        self._grab = None      # how far from the side's edge the mouse holds the divider, while dragging
        self._hot = False
        self._soon = None      # the pending catching up
        self._line = None      # a window of its own: over the list, each move would have the list drawn again
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<<ThemeChanged>>", lambda e: self._draw())
        self.bind("<Enter>", lambda e: self._hover(True))
        self.bind("<Leave>", lambda e: self._hover(False))
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Double-Button-1>", lambda e: self._press(e, twice=True))
        body.bind("<Configure>", lambda e: self._place(), add="+")
        if width is not None:
            side.pack_propagate(False)
            side.configure(width=width)

    def _place(self):
        """Give the side the width wanted, or what the window has room for."""
        self._soon = None
        room = self.master.winfo_width()
        if self._wanted is None or room <= 1:  # not on screen yet
            return
        width = max(LEAST_SIDE, min(self._wanted, room - WIDTH - LEAST_MAIN))
        if width != self._side.winfo_width():
            self._side.pack_propagate(False)
            self._side.configure(width=width)

    def _draw(self):
        p = self._palette()
        self.configure(bg=p["bg"])
        self.delete("all")
        busy, middle = self._hot or self._grab is not None, self.winfo_height() / 2
        half = middle if busy else GRIP / 2
        self.create_line(WIDTH / 2, middle - half, WIDTH / 2, middle + half, width=3, capstyle="round",
                         fill=p["accent"] if busy else p["border"])

    def _hover(self, hot):
        self._hot = hot
        self._draw()

    def _press(self, e, twice=False):
        self._grab = self._side.winfo_rootx() - e.x_root
        self._from, self._twice = e.x_root, twice

    def _drag(self, e):
        if self._grab is None or e.x_root == self._from:
            return
        self._from, self._twice = None, False  # it has moved: from here on every place counts
        edge = self.master.winfo_rootx() + self.master.winfo_width()
        room = self.master.winfo_width() - WIDTH - LEAST_MAIN
        self._wanted = max(LEAST_SIDE, min(edge - e.x_root - self._grab, room))
        self._show_line(edge - self._wanted - WIDTH // 2)
        if self._soon is not None:
            self.after_cancel(self._soon)
        self._soon = self.after(REST_MS, self._place)

    def _show_line(self, x):
        if self._line is None:
            self._line = line = tk.Toplevel(self, bg=self._palette()["accent"], cursor="sb_h_double_arrow")
            line.overrideredirect(True)
            line.attributes("-topmost", True)
        self._line.geometry(f"3x{self.winfo_height()}+{x - 1}+{self.winfo_rooty()}")

    def _hide_line(self):
        if self._line is not None:
            self._line.destroy()
            self._line = None

    def _release(self, _e):
        if self._grab is None:
            return
        dragged, self._grab = self._from is None, None
        if dragged:
            if self._soon is not None:
                self.after_cancel(self._soon)
            self._place()
            self._moved(self._wanted)
        elif self._twice:
            self._wanted = None
            self._side.pack_propagate(True)
            self._moved(None)
        self._hide_line()
        self._draw()
