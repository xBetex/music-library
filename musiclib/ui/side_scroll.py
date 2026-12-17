"""The scrollbar at the side of the app's lists, and under the song list: made for lists of any length.

The theme's own scrollbar shrinks its handle with the list until, at thousands of rows, there is hardly anything to
grab, and a click beside it moves one page. This one keeps a handle big enough to grab, goes straight to where it is
clicked, and can say in a bubble which row a drag has reached."""
import tkinter as tk

WIDTH, GAP, MIN_HANDLE = 16, 3, 44  # pixels
STEP_ACROSS = 24  # pixels: a table's own step sideways is a single one


def handle(height, first, last):
    """(top, length) in pixels of the handle in a bar `height` high, for the part first..last (fractions) on screen."""
    span = last - first
    length = min(height, max(MIN_HANDLE, round(span * height)))
    return round((height - length) * first / (1 - span)) if span < 1 else 0, length


def _between(a, b):
    """The colour halfway between two "#rrggbb" ones."""
    return "#" + "".join(f"{(int(a[i:i + 2], 16) + int(b[i:i + 2], 16)) // 2:02x}" for i in (1, 3, 5))


def fraction(height, top, first, last):
    """The `first` that puts the handle's top at `top`: what handle() does, backwards."""
    span = last - first
    room = height - handle(height, first, last)[1]
    return min(1.0, max(0.0, top / room)) * (1 - span) if room > 0 else 0.0


class SideScroll(tk.Canvas):
    """Used like ttk.Scrollbar: `command` is the list's yview and the list's yscrollcommand is set().
    `palette()` gives the theme's colours; `describe()`, if given, the text of the bubble shown while dragging.
    `across`: it lies under the list and moves it sideways (`command` is its xview)."""

    def __init__(self, master, command, palette, describe=None, across=False):
        super().__init__(master, width=1 if across else WIDTH, height=WIDTH if across else 1, highlightthickness=0,
                         borderwidth=0, takefocus=0)
        self._across = across
        self.command, self._palette, self._describe = command, palette, describe
        self._view = (0.0, 1.0)
        self._grab = None    # where in the handle the mouse holds it, while dragging
        self._hot = False    # the mouse is over the bar
        self._to = self._soon = None  # the place a drag has reached, and the pending move to it
        self._bubble = None
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<<ThemeChanged>>", lambda e: self._draw())
        self.bind("<Enter>", lambda e: self._hover(True))
        self.bind("<Leave>", lambda e: self._hover(False))
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<MouseWheel>", lambda e: self.command("scroll", -3 if e.delta > 0 else 3, "units"))
        self.bind("<Button-4>", lambda e: self.command("scroll", -3, "units"))
        self.bind("<Button-5>", lambda e: self.command("scroll", 3, "units"))
        self.bind("<Destroy>", lambda e: self._hide_bubble())

    def set(self, first, last):
        view = (float(first), float(last))
        if view != self._view:
            self._view = view
            self._draw()

    def get(self):
        return self._view

    def _size(self):
        return self.winfo_width() if self._across else self.winfo_height()

    def _draw(self):
        p = self._palette()
        self.configure(bg=p["bg"])
        self.delete("all")
        first, last = self._view
        if last - first >= 1:
            return  # everything is on screen
        top, length = handle(self._size(), first, last)
        color = p["accent"] if self._grab is not None else p["fg2"] if self._hot else _between(p["fg2"], p["bg"])
        r = (WIDTH - 2 * GAP) / 2  # a line with round ends
        ends = (WIDTH / 2, top + r, WIDTH / 2, top + length - r)
        if self._across:
            ends = (ends[1], ends[0], ends[3], ends[2])
        self.create_line(*ends, width=2 * r, capstyle="round", fill=color)

    def _hover(self, hot):
        self._hot = hot
        self._draw()

    def _press(self, e):
        if self._view[1] - self._view[0] >= 1:
            return
        top, length = handle(self._size(), *self._view)
        at = e.x if self._across else e.y
        if top <= at <= top + length:
            self._grab = at - top
            self._draw()
            self._show_bubble()
        else:  # beside the handle: it comes to the mouse, and can be dragged on from there
            self._grab = length // 2
            self._drag(e)

    def _drag(self, e):
        if self._grab is None:
            return
        self._to = (e.x if self._across else e.y) - self._grab
        if self._soon is None:  # a list slower than the mouse skips places instead of lagging behind
            self._soon = self.after_idle(self._move)

    def _move(self):
        self._soon = None
        self.command("moveto", fraction(self._size(), self._to, *self._view))
        self._draw()
        if self._grab is not None:
            self._show_bubble()

    def _release(self, _e):
        if self._soon is not None:
            self.after_cancel(self._soon)
            self._move()
        self._grab = None
        self._hide_bubble()
        self._draw()

    def _show_bubble(self):
        text = self._describe() if self._describe else ""
        if not text:
            return self._hide_bubble()
        p, win = self._palette(), self.winfo_toplevel()
        if self._bubble is None:
            self._bubble = tk.Label(win, padx=10, pady=5, justify="right", anchor="e", font=("Segoe UI", 10, "bold"))
        self._bubble.configure(text=text, bg=p["accent"], fg=p["accent_fg"])
        top, length = handle(self.winfo_height(), *self._view)
        self._bubble.place(x=self.winfo_rootx() - win.winfo_rootx() - 8, anchor="e",
                           y=self.winfo_rooty() - win.winfo_rooty() + top + length // 2)
        self._bubble.lift()
        return None

    def _hide_bubble(self):
        if self._bubble is not None:
            bubble, self._bubble = self._bubble, None
            try:
                bubble.destroy()
            except tk.TclError:  # the window is closing
                pass


def scroll_sideways(tree, palette):
    """A scrollbar under a table, there only while the table is and its columns are wider than it. Shift and the mouse
    wheel move it too. Returns it, with `follow(first, last)` for when the table is packed again."""
    def move(how, by, *unit):
        if how == "scroll":
            by = int(by) * STEP_ACROSS
        tree.xview(how, by, *unit)

    def step(by):
        move("scroll", by, "units")
        return "break"

    def moved(first, last):
        if tree.winfo_manager() and float(last) - float(first) < 1:
            if not bar.winfo_manager():
                bar.pack(side="bottom", fill="x", before=tree)
        elif bar.winfo_manager():
            bar.pack_forget()
        bar.set(first, last)

    bar = SideScroll(tree.master, move, palette, across=True)
    bar.follow = moved
    tree.configure(xscrollcommand=moved)
    tree.bind("<Shift-MouseWheel>", lambda e: step(-3 if e.delta > 0 else 3))
    tree.bind("<Shift-Button-4>", lambda e: step(-3))
    tree.bind("<Shift-Button-5>", lambda e: step(3))
    return bar


def place_text(view, count, name):
    """The bubble's text: the name of the first row on screen and its place. `name(i)` names row i."""
    if not count:
        return ""
    i = min(count - 1, round(view[0] * count))
    text = " ".join(str(name(i) or "").split())
    if len(text) > 40:
        text = text[:39] + "…"
    return (text + "\n" if text else "") + f"{i + 1:,} of {count:,}"
