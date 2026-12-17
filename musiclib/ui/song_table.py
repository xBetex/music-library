"""The song list: a ttk.Treeview that draws only the rows on screen, so a list of any length (every song of a library
of 40,000) fills, scrolls, sorts and searches at once. Tk takes seconds to hold that many items, and some of its calls
(index, selection) slow down with each one; here the Treeview holds only the rows that fit in the window, its "slots",
and scrolling puts other songs in them.

The rest of the app talks to it with the Treeview calls it used before, on the row ids of the whole list: selection,
selection_set, focus, see, exists, index, next, get_children, identify_row, bbox, set and yview. Rows come with
set_rows(ids, values_of); a row's values are made when it first comes on screen. The selection is kept here and
drawn with the "sel" tags, so clicks and keys (Up/Down, Page Up/Down, Home/End, with Shift to extend, Ctrl+click,
Ctrl+A) are handled here too. A text wider than its column ends in "\u2026"; set() still gives all of it."""
from tkinter import ttk

from .text_fit import TextFit

NATIVE = ttk.Treeview
CELL_PADDING = 8  # pixels: what the theme leaves free at both sides of a cell's text


class SongTable(ttk.Treeview):
    WHEEL_ROWS = 3

    def __init__(self, master, **kw):
        kw.setdefault("selectmode", "none")  # the selection lives here, drawn with the "sel" tags
        super().__init__(master, **kw)
        self._ids = []          # row ids, in list order
        self._pos = {}          # row id -> its place in the list
        self._values_of = None
        self._cache = {}        # row id -> its values, made when the row first comes on screen
        self._faint = None      # is this row written in the quieter colour (tag "nofile")?
        self._fit_text = TextFit(self)
        self._drawn = {}        # row id -> its values cut to the widths of the columns, and those widths
        self._widths = ()
        self._sel = set()
        self._anchor = None     # where Shift+click / Shift+arrow ranges start
        self._cursor = None     # the row the arrow keys move from
        self._marks = {}        # tag -> the one row that has it ("playing")
        self._top = 0           # the list's row in the first slot
        self._fit = 20          # whole rows the window shows: measured once the table is on screen
        self._row_h = self._head_h = None
        self._see_again = None  # the row see() was asked for before that
        self._tries = 0         # looks for the row height while Tk has not laid the table out yet
        self._slots = []        # the Treeview's own items: "slot0", "slot1"...
        self._on_scroll = None
        self._layout_soon = None
        self._column = {c: i for i, c in enumerate(self["columns"])}
        tag = f"SongTable{id(self)}"
        tags = self.bindtags()
        self.bindtags((tags[0], tag) + tags[1:])  # after the app's own bindings, before the Treeview's

        def bind(seq, fn):
            self.bind_class(tag, seq, fn)

        bind("<ButtonPress-1>", lambda e: self._click(e, "one"))
        bind("<Control-ButtonPress-1>", lambda e: self._click(e, "toggle"))
        bind("<Shift-ButtonPress-1>", lambda e: self._click(e, "range"))
        bind("<Control-Shift-ButtonPress-1>", lambda e: self._click(e, "add range"))
        for key, step in (("Up", -1), ("Down", 1), ("Prior", "page up"), ("Next", "page down"), ("Home", "first"),
                          ("End", "last")):
            bind(f"<Key-{key}>", lambda e, s=step: self._key(s))
            bind(f"<Shift-Key-{key}>", lambda e, s=step: self._key(s, extend=True))
        bind("<Control-Key-a>", lambda e: self._select_all())
        bind("<Control-Key-A>", lambda e: self._select_all())
        bind("<MouseWheel>", self._wheel)
        for seq in ("<Shift-MouseWheel>", "<Shift-Button-4>", "<Shift-Button-5>"):
            bind(seq, lambda e: None)  # sideways: not a matter of rows
        bind("<Button-4>", lambda e: self._scroll(-self.WHEEL_ROWS))
        bind("<Button-5>", lambda e: self._scroll(self.WHEEL_ROWS))
        self.bind_class(tag, "<ButtonRelease-1>", lambda e: self._layout_later())  # a column may have been resized
        bind("<Configure>", lambda e: self._layout_now())
        bind("<Map>", lambda e: self._layout_later())

    # ---- the rows -------------------------------------------------------------------------------------------------
    def set_rows(self, ids, values_of, faint=None):
        """Show these rows: `ids` (strings) in order, and values_of(i) to make the values of row i; faint(i): is it to be
        written in the quieter colour? The list goes back to its top; selected rows that are still there stay selected
        (no <<TreeviewSelect>>)."""
        self._ids = list(ids)
        self._pos = {iid: i for i, iid in enumerate(self._ids)}
        self._values_of, self._faint = values_of, faint
        self._cache, self._drawn = {}, {}
        self._sel = {i for i in self._sel if i in self._pos}
        self._anchor = self._anchor if self._anchor in self._pos else None
        self._cursor = self._cursor if self._cursor in self._pos else None
        self._top = 0
        self._render()

    def set_scroll_command(self, command):
        """What the scrollbar's set is to the Treeview's yscrollcommand, for the whole list."""
        self._on_scroll = command
        command(*self.yview())

    def mark(self, item, tag="playing"):
        """Give `tag` to this one row, or to none (None), drawn over the stripes: the song that is playing."""
        if item is None:
            self._marks.pop(tag, None)
        else:
            self._marks[tag] = item
        self._render()

    def _values(self, iid):
        v = self._cache.get(iid)
        if v is None:
            v = self._cache[iid] = list(self._values_of(self._pos[iid]))
        return v

    def _column_widths(self):
        return tuple((self._column[str(c)], NATIVE.column(self, c, "width")) for c in self["displaycolumns"]
                     if str(c) in self._column)

    def column(self, column, option=None, **kw):
        if "width" in kw:
            self._layout_later()  # its texts may have more room now, or less
        return super().column(column, option, **kw)

    def _texts(self, iid):
        """A row's values as drawn: those wider than their column end in an ellipsis."""
        texts = self._drawn.get(iid)
        if texts is None:
            texts = self._drawn[iid] = list(self._values(iid))
            for n, width in self._widths:
                if n < len(texts) and isinstance(texts[n], str):
                    texts[n] = self._fit_text(texts[n], width - CELL_PADDING)
        return texts

    def _render(self):
        """Put the rows from _top on in the slots, one slot per row that fits and one more for the row cut off at
        the bottom."""
        n = len(self._ids)
        self._top = max(0, min(self._top, n - self._fit))
        want = max(0, min(self._fit + 1, n - self._top))
        while len(self._slots) < want:
            self._slots.append(NATIVE.insert(self, "", "end", iid=f"slot{len(self._slots)}"))
        while len(self._slots) > want:
            NATIVE.delete(self, self._slots.pop())
        widths = self._column_widths()
        if widths != self._widths:
            self._widths, self._drawn = widths, {}
        marked = {iid: tag for tag, iid in self._marks.items()}
        for k, slot in enumerate(self._slots):
            i = self._top + k
            iid = self._ids[i]
            mark = marked.get(iid)
            if iid in self._sel:
                tags = ("sel_" + mark if mark else "sel",)
            elif mark:
                tags = (mark,)
            else:
                tags = ("odd" if i % 2 else "even",) + (("nofile",) if self._faint and self._faint(i) else ())
            NATIVE.item(self, slot, values=self._texts(iid), tags=tags)
        self.tk.call(self._w, "yview", "moveto", 0)  # the slots themselves never scroll
        if self._row_h is None and self._slots:
            self._layout_later()
        if self._on_scroll:
            self._on_scroll(*self.yview())

    def _layout_later(self):
        if self._layout_soon is None:
            self._layout_soon = self.after_idle(self._layout)

    def _layout_now(self):
        """At once, before Tk draws the new size: later, every step of a resize would draw the list twice."""
        if self._layout_soon is not None:
            self.after_cancel(self._layout_soon)
        self._layout()

    def _layout(self):
        """As many slots as the window has room for: on resizing, and once the height of a row is known. Measured on
        the first row, once Tk has laid the table out: before that it puts the first row at the very top, with no
        room for the headings, and one row too many would seem to fit (the last one hidden under the edge)."""
        self._layout_soon = None
        if self._slots:
            box = NATIVE.bbox(self, self._slots[0])
            # laid out: the headings end right where the first row starts
            if box and ("headings" not in str(self["show"]) or [
                    NATIVE.identify_region(self, max(0, box[0]) + 2, box[1] + dy) == "heading" for dy in (-1, 1)] == [True, False]):
                self._head_h, self._row_h = box[1], box[3]
            elif self._row_h is None and self.winfo_viewable() and self._tries < 40:  # not laid out yet: soon
                self._tries += 1
                self._layout_soon = self.after(50, self._layout)
                return
        if self._row_h:
            fit = max(1, (self.winfo_height() - self._head_h) // self._row_h)
            if fit != self._fit or self._column_widths() != self._widths:
                self._fit = fit
                self._render()
            if self._see_again is not None:
                item, self._see_again = self._see_again, None
                self.see(item)

    # ---- the Treeview calls the app makes, on the whole list --------------------------------------------------------
    def get_children(self, item=None):
        return tuple(self._ids)

    def exists(self, item):
        return item in self._pos

    def index(self, item):
        return self._pos[item]

    def next(self, item):
        i = self._pos[item] + 1
        return self._ids[i] if i < len(self._ids) else ""

    def prev(self, item):
        i = self._pos[item] - 1
        return self._ids[i] if i >= 0 else ""

    def set(self, item, column=None, value=None):
        if column is None:
            return dict(zip(self["columns"], self._values(item)))
        if value is None:
            return self._values(item)[self._column[column]]
        self._values(item)[self._column[column]] = value
        self._drawn.pop(item, None)
        self._render()

    def selection(self, *args):
        """The selected rows, in list order."""
        return tuple(sorted(self._sel, key=self._pos.__getitem__))

    def selection_set(self, *items):
        ids = [i for i in self._flat(items) if i in self._pos]
        if len(ids) == 1:
            self._anchor = self._cursor = ids[0]
        self._select(set(ids))

    def selection_add(self, *items):
        self._select(self._sel | {i for i in self._flat(items) if i in self._pos})

    def selection_remove(self, *items):
        self._select(self._sel - set(self._flat(items)))

    @staticmethod
    def _flat(items):
        if len(items) == 1 and isinstance(items[0], (tuple, list)):
            return items[0]
        return items

    def _select(self, new):
        self._sel = new
        self._render()
        self.event_generate("<<TreeviewSelect>>", when="tail")  # as the Treeview's own selection does

    def focus(self, item=None):
        """The row the arrow keys move from ("" if none); given a row, that row."""
        if item is None:
            return self._cursor or ""
        if item in self._pos:
            self._cursor = self._anchor = item
        return None

    def see(self, item):
        i = self._pos.get(item)
        if i is None:
            return
        if self._row_h is None:
            self._see_again = item
        if i < self._top:
            self._top = i
        elif i >= self._top + self._fit:
            self._top = i - self._fit + 1
        else:
            return
        self._render()

    def identify_row(self, y):
        slot = NATIVE.identify_row(self, y)
        return self._ids[self._top + int(slot[4:])] if slot else ""

    def bbox(self, item, column=None):
        i = self._pos.get(item)
        if i is None or not self._top <= i < self._top + len(self._slots):
            return ""
        return NATIVE.bbox(self, self._slots[i - self._top], column)

    def yview(self, *args):
        """The scrollbar's view of the whole list: (first, last) shown as fractions; "moveto" / "scroll" move it."""
        n = len(self._ids)
        if not args:
            return (self._top / n, min(1.0, (self._top + self._fit) / n)) if n else (0.0, 1.0)
        if args[0] == "moveto":
            self._top = round(float(args[1]) * n)
        elif args[0] == "scroll":
            self._top += int(args[1]) * (max(1, self._fit - 1) if str(args[2]).startswith("page") else 1)
        self._render()
        return None

    def yview_moveto(self, fraction):
        self.yview("moveto", fraction)

    def yview_scroll(self, number, what):
        self.yview("scroll", number, what)

    # ---- mouse and keys ---------------------------------------------------------------------------------------------
    def _click(self, e, how):
        """A click on a row: just it ("one"), it added or taken away ("toggle", Ctrl), the rows from the last one
        clicked to it ("range", Shift) or those added ("add range", Ctrl+Shift)."""
        if NATIVE.identify_region(self, e.x, e.y) not in ("cell", "tree"):
            return None  # the headings sort and resize the columns: the Treeview's own
        self.focus_set()
        iid = self.identify_row(e.y)
        if not iid:
            return "break"
        if how in ("range", "add range") and self._anchor in self._pos:
            lo, hi = sorted((self._pos[self._anchor], self._pos[iid]))
            new = set(self._ids[lo:hi + 1]) | (self._sel if how == "add range" else set())
        else:
            new = self._sel ^ {iid} if how == "toggle" else {iid}
            self._anchor = iid
        self._cursor = iid
        self._select(new)
        self.see(iid)  # the row cut off at the bottom comes up whole
        return "break"

    def _key(self, step, extend=False):
        """Arrows, Page Up/Down, Home/End: move to a row and select it, or with Shift the rows from the anchor to it."""
        n = len(self._ids)
        if not n:
            return "break"
        page = max(1, self._fit - 1)
        delta = {"page up": -page, "page down": page, "first": -n, "last": n}.get(step, step)
        cur = self._pos.get(self._cursor)
        if cur is None:  # nothing chosen yet: the arrows start at the first row on screen
            j = self._top + (delta if abs(delta) > 1 else 0)
        else:
            j = cur + delta
        j = max(0, min(n - 1, j))
        iid = self._ids[j]
        if extend and self._anchor in self._pos:
            lo, hi = sorted((self._pos[self._anchor], j))
            new = set(self._ids[lo:hi + 1])
        else:
            new = {iid}
            self._anchor = iid
        self._cursor = iid
        self._select(new)
        self.see(iid)
        return "break"

    def _select_all(self):
        self._select(set(self._ids))
        return "break"

    def _wheel(self, e):
        d = e.delta  # Windows: 120 a notch; macOS: a few units
        self._scroll(-(d // 120) * self.WHEEL_ROWS if abs(d) >= 120 else (-1 if d > 0 else 1))
        return "break"

    def _scroll(self, rows):
        self.yview_scroll(rows, "units")
        return "break"
