"""A grid of album covers: the Albums page's other face (browse.py).

Like the song list, it draws only what is on screen. The covers are inside the songs' files, so a thread reads them,
those on screen now first, and each shows up when it is ready; the last few hundred are kept."""
import io
import queue
import threading
import tkinter as tk
from collections import OrderedDict
from tkinter import font as tkfont

from .. import tags

SIZE = 160          # pixels: a cover's side
PAD = 10            # around a cover, inside its cell
TEXT = 44           # the two lines under it
CELL_W, CELL_H = SIZE + 2 * PAD, SIZE + 2 * PAD + TEXT
STEP = 40           # pixels a "unit" of scrolling moves
KEEP = 400          # covers kept in memory (77 KB each)
TRIES = 3           # songs of an album looked into for a cover


def available():
    """Pillow makes the pictures; without it there is only the table."""
    try:
        from PIL import Image, ImageTk  # noqa: F401
    except ImportError:
        return False
    return True


def thumbnail(paths, size=SIZE):
    """The cover in the first of these files that has one, cut square, as a Pillow image; None if none has."""
    from PIL import Image, ImageOps

    for path in paths[:TRIES]:
        data = tags.read_cover(path)
        if data:
            try:
                img = Image.open(io.BytesIO(data))
                img.draft("RGB", (size, size))  # a big JPEG is read at a fraction of its size: much quicker
                return ImageOps.fit(img.convert("RGB"), (size, size))
            except Exception:  # damaged: the next song may have a good one
                continue
    return None


class CoverGrid(tk.Canvas):
    """`palette()` gives the theme's colours. An item is (id, title, second line, files to look for a cover in).
    The page keeps the selection: `on_select(ids)` is called for a new one and set_selected() shows it."""

    def __init__(self, master, palette, on_select, on_open, on_menu):
        super().__init__(master, highlightthickness=0, borderwidth=0, takefocus=1, yscrollincrement=STEP)
        self._palette, self._on_select, self._on_open = palette, on_select, on_open
        self._items, self._index, self._selected = [], {}, set()
        self._anchor = self._cursor = None  # ids: where a Shift selection starts, and where the keys are
        self._across = 1
        self._cells = set()                 # the items drawn (their places in _items)
        self._images = OrderedDict()        # files -> PhotoImage, or None: no cover in them
        self._want, self._lock, self._reader = [], threading.Lock(), None
        self._ready, self._poll = queue.SimpleQueue(), None
        self._bold, self._plain = tkfont.Font(font=("Segoe UI", 10, "bold")), tkfont.Font(font=("Segoe UI", 9))
        self._scrolled = lambda first, last: None
        self.configure(yscrollcommand=self._moved)
        self.bind("<Configure>", lambda e: self._layout())
        self.bind("<Destroy>", lambda e: self._stop())
        self.bind("<Button-1>", self._press)
        self.bind("<Double-Button-1>", lambda e: on_open() if self.at(e.x, e.y) is not None else None)
        self.bind("<Button-3>", on_menu)
        self.bind("<MouseWheel>", lambda e: self.yview_scroll(-3 if e.delta > 0 else 3, "units"))
        self.bind("<Button-4>", lambda e: self.yview_scroll(-3, "units"))
        self.bind("<Button-5>", lambda e: self.yview_scroll(3, "units"))
        self.bind("<Return>", lambda e: on_open())
        self.bind("<Control-a>", lambda e: self._on_select([i[0] for i in self._items]))
        for key, move in {"Left": lambda: -1, "Right": lambda: 1, "Up": lambda: -self._across,
                          "Down": lambda: self._across, "Prior": lambda: -self._across * self._page(),
                          "Next": lambda: self._across * self._page(), "Home": lambda: -len(self._items),
                          "End": lambda: len(self._items)}.items():
            self.bind(f"<{key}>", lambda e, move=move: self._key(move(), False))
            self.bind(f"<Shift-{key}>", lambda e, move=move: self._key(move(), True))

    # ---- what it shows ----
    def set_scroll_command(self, command):
        self._scrolled = command

    def set_items(self, items, selected):
        self._items = items
        self._index = {item[0]: n for n, item in enumerate(items)}
        self._selected = set(selected)
        if self._cursor not in self._index:
            self._anchor = self._cursor = next(iter(selected), None)
        self._layout()

    def set_selected(self, ids):
        ids = set(ids)
        changed, self._selected = ids ^ self._selected, ids
        for n in {self._index[i] for i in changed if i in self._index} & self._cells:
            self.delete(f"c{n}")
            self._draw_cell(n)

    def restyle(self):
        self._layout()

    def _layout(self):
        """Everything anew: other items, another width or other colours."""
        width, first, before = self.winfo_width(), self.first_shown(), self._across
        self._across = max(1, width // CELL_W)
        rows = -(-len(self._items) // self._across)
        total = max(1, rows * CELL_H, self.winfo_height())
        self.delete("all")
        self._cells = set()
        self.configure(bg=self._palette()["surface"], scrollregion=(0, 0, width, total))
        if self._across != before and first:  # the rows hold other items now: stay at the same ones
            self.yview_moveto(-(-self._place(first)[1] // STEP) * STEP / total)  # rounded up: never to the row above
        self._draw()

    def _place(self, n):
        """The top left corner of item n's cell; what is left of the width goes between the cells."""
        step = max(CELL_W, self.winfo_width() // self._across)
        return n % self._across * step + (step - CELL_W) // 2, n // self._across * CELL_H

    def at(self, x, y):
        """The id of the item at a place in the window, or None."""
        y = int(self.canvasy(y))
        for n in self._cells:
            left, top = self._place(n)
            if left <= x < left + CELL_W and top <= y < top + CELL_H:
                return self._items[n][0]
        return None

    def first_shown(self):
        """From the scrolling, not from _cells: those are drawn a moment later."""
        first = max(0, int(self.canvasy(0))) // CELL_H * self._across
        return first if first < len(self._items) else 0

    def _moved(self, first, last):
        self._scrolled(first, last)
        self._draw()

    def _draw(self):
        if self.winfo_width() < CELL_W // 2:
            return  # not on screen yet
        top = int(self.canvasy(0))
        first = max(0, top // CELL_H) * self._across
        last = ((top + self.winfo_height()) // CELL_H + 1) * self._across
        now = set(range(first, min(last, len(self._items))))
        for n in self._cells - now:
            self.delete(f"c{n}")
        new, self._cells = now - self._cells, now
        for n in new:
            self._draw_cell(n)
        self._ask()

    def _draw_cell(self, n):
        iid, title, under, files = self._items[n]
        p, tag, (x, y) = self._palette(), f"c{n}", self._place(n)
        on = iid in self._selected
        if on:
            self.create_rectangle(x + 2, y + 2, x + CELL_W - 2, y + CELL_H - 2, fill=p["select"], width=0, tags=tag)
        image = self._images.get(files)
        if image is not None:
            self._images.move_to_end(files)
            self.create_image(x + PAD, y + PAD, image=image, anchor="nw", tags=tag)
        else:
            self.create_rectangle(x + PAD, y + PAD, x + PAD + SIZE, y + PAD + SIZE, fill=p["surface2"], width=0, tags=tag)
            self.create_text(x + CELL_W // 2, y + PAD + SIZE // 2, text="♪", fill=p["fg2"],
                             font=("Segoe UI Symbol", 36), tags=tag)
        for text, font, color, down in ((title, self._bold, p["fg"], 6),
                                        (under, self._plain, p["fg"] if on else p["fg2"], 26)):
            self.create_text(x + PAD, y + PAD + SIZE + down, text=self._cut(text, font), font=font, fill=color,
                             anchor="nw", tags=tag)

    def _cut(self, text, font):
        """The text, ended with "…" where it would be wider than the cover."""
        if font.measure(text) <= SIZE:
            return text
        fits, too_long = 0, len(text)
        while too_long - fits > 1:
            half = (fits + too_long) // 2
            if font.measure(text[:half].rstrip() + "…") <= SIZE:
                fits = half
            else:
                too_long = half
        return text[:fits].rstrip() + "…"

    # ---- the covers ----
    def _ask(self):
        """Have the covers of what is on screen read. This replaces what was asked before: a cover scrolled past
        is not waited for."""
        want = [self._items[n][3] for n in sorted(self._cells)]
        want = [files for files in dict.fromkeys(want) if files and files not in self._images]
        with self._lock:
            self._want = want
            if want and self._reader is None:
                self._reader = threading.Thread(target=self._read, daemon=True)
                self._reader.start()
        if want and self._poll is None:
            self._poll = self.after(30, self._show_ready)

    def _read(self):
        while True:
            with self._lock:
                if not self._want:
                    self._reader = None
                    return
                files = self._want.pop(0)
            try:
                image = thumbnail(files)
            except Exception:  # never end the thread with covers still wanted
                image = None
            self._ready.put((files, image))

    def _show_ready(self):
        self._poll = None
        got = set()
        while not self._ready.empty():
            from PIL import ImageTk

            files, image = self._ready.get()
            self._images[files] = ImageTk.PhotoImage(image, master=self) if image is not None else None
            got.add(files)
        for n in self._cells:
            if self._items[n][3] in got:
                self.delete(f"c{n}")
                self._draw_cell(n)
        shown = {self._items[n][3] for n in self._cells}
        for files in list(self._images)[:max(0, len(self._images) - KEEP)]:
            if files not in shown:
                del self._images[files]
        if any(files and files not in self._images for files in shown):
            self._ask()

    def _stop(self):
        with self._lock:
            self._want = []
        if self._poll is not None:
            self.after_cancel(self._poll)
            self._poll = None

    # ---- mouse and keys ----
    def _press(self, e):
        self.focus_set()
        iid, shift, ctrl = self.at(e.x, e.y), e.state & 0x1, e.state & 0x4
        if iid is None:
            if not (shift or ctrl):
                self._on_select([])
        elif shift:
            self._reach(iid)
        else:
            self._anchor = self._cursor = iid
            self._on_select(self._selected ^ {iid} if ctrl else [iid])

    def _reach(self, iid):
        """Select from where the selection started to here."""
        if self._anchor not in self._index:
            self._anchor = iid
        a, b = sorted((self._index[self._anchor], self._index[iid]))
        self._cursor = iid
        self._on_select([item[0] for item in self._items[a:b + 1]])

    def _page(self):
        return max(1, self.winfo_height() // CELL_H)

    def _key(self, by, extend):
        if not self._items:
            return "break"
        if self._cursor in self._index:
            n = min(len(self._items) - 1, max(0, self._index[self._cursor] + by))
        else:
            n = self.first_shown()
        iid = self._items[n][0]
        if extend:
            self._reach(iid)
        else:
            self._anchor = self._cursor = iid
            self._on_select([iid])
        self.see(iid)
        return "break"

    def see(self, iid):
        """Scroll as little as it takes to have the whole cell on screen."""
        top, y, height = self._place(self._index[iid])[1], self.canvasy(0), self.winfo_height()
        total = max(1, float(str(self.cget("scrollregion")).split()[3]))
        if top < y or CELL_H > height:
            self.yview_moveto(top / total)
        elif top + CELL_H > y + height:  # rounded up to a step, or the last line would be cut
            self.yview_moveto(-(-(top + CELL_H - height) // STEP) * STEP / total)
