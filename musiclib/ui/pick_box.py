"""A drop-down box for long lists: the Playlist and Owner filters of the song list.

It looks like a readonly ttk.Combobox and is used like one (`values`, the textvariable, <<ComboboxSelected>>), but opens
a list of its own: wide enough for long names, with what each entry is beside it, and a box to type in that narrows the
list as you type. The first of `values` means "no filter"; while another is chosen the box is in the accent colour and
has a × that goes back to it. Typing on the closed box opens the list with what was typed; the mouse wheel does not
change the choice, as it would in ttk's.
"""
import tkinter as tk
from tkinter import ttk

from .. import menus
from ..normalize import fold, has_words, search_words
from .side_scroll import SideScroll

ROWS, WIDTH = 15, 470  # of the list: rows on screen, least width in pixels


def find(items, text):
    """The (value, name, detail, count) items that have every word of `text` in their name or detail, in any order, case
    and accents ignored: first the names that start with it, then the other names, then those only their detail has."""
    words, start = search_words(text), fold(text).strip()
    if not words:
        return list(items)
    found = []
    for item in items:
        name = fold(item[1])
        if has_words(f"{name} {fold(item[2])}", words):
            found.append((0 if name.lstrip("★ ").startswith(start) else 1 if has_words(name, words) else 2, item))
    return [item for _, item in sorted(found, key=lambda f: f[0])]  # in each group, in the list's own order


class PickBox(ttk.Combobox):
    def __init__(self, master, app, describe, **kw):
        """`describe(value)`: (name, detail, count) of an entry, as the list shows it."""
        super().__init__(master, state="readonly", **kw)
        self.app, self.describe = app, describe
        self.open_list = None
        self._var = kw["textvariable"]
        self._clear = tk.Label(self, text="✕", cursor="hand2", borderwidth=0, padx=4)
        self._clear.bind("<Button-1>", lambda e: self.choose(self["values"][0]))
        self.bind("<Button-1>", lambda e: self._do(self.show))
        self.bind("<Double-Button-1>", lambda e: "break")
        self.bind("<MouseWheel>", lambda e: "break")
        self.bind("<Key>", self._key)
        for key in ("Down", "Up", "Return", "space"):
            self.bind(f"<{key}>", lambda e: self._do(self.show))
        for key in ("Delete", "BackSpace"):
            self.bind(f"<{key}>", lambda e: self._do(lambda: self.choose(self["values"][0])))
        self.bind("<<ThemeChanged>>", lambda e: self._restyle())
        self._var.trace_add("write", lambda *a: self._restyle())

    @staticmethod
    def _do(what):
        what()
        return "break"  # not also ttk's own list

    def _key(self, event):
        if event.char and event.char.isprintable() and not event.state & 0x4:  # 0x4: Ctrl
            return self._do(lambda: self.show(event.char))
        return None

    def _restyle(self):
        values, p = self["values"], self.app.p
        on = bool(values) and self._var.get() != values[0]
        self.configure(style="On.TCombobox" if on else "TCombobox")
        self._clear.configure(bg=p["field"], fg=p["fg2"])
        if on:
            self._clear.place(relx=1, x=-16, rely=.5, anchor="e")
        else:
            self._clear.place_forget()

    def choose(self, value):
        if value != self._var.get():
            self._var.set(value)
            self.event_generate("<<ComboboxSelected>>")

    def show(self, text=""):
        if self.open_list is None:
            self.open_list = PickList(self, text)


class PickList:
    """The open list of a PickBox."""

    def __init__(self, box, text=""):
        self.box, p = box, box.app.p
        self.items = [(v, *box.describe(v)) for v in box["values"]]
        self._before = box.focus_get()
        self._pointer = box.winfo_pointerxy()  # where the mouse was: only one that moves picks rows
        self.win = win = tk.Toplevel(box)
        win.withdraw()
        win.overrideredirect(True)
        try:
            win.attributes("-topmost", True)
            win.transient(box.winfo_toplevel())
        except tk.TclError:
            pass
        win.configure(bg=p["border"])  # shows as a 1px frame around the rest
        body = ttk.Frame(win, padding=6)
        body.pack(fill="both", expand=True, padx=1, pady=1)
        head = ttk.Frame(body)
        head.pack(side="top", fill="x", pady=(0, 6))
        self.text = tk.StringVar(win, value=text)
        self.entry = ttk.Entry(head, textvariable=self.text)
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.icursor("end")
        self.found = tk.StringVar(win)
        ttk.Label(head, textvariable=self.found, style="Dim.TLabel", width=11, anchor="e").pack(side="left")
        self.tree = tree = ttk.Treeview(body, columns=("name", "detail", "count"), show="", selectmode="browse",
                                        height=ROWS, takefocus=False)
        bar = SideScroll(body, tree.yview, lambda: p)
        tree.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)

        left, top, right, bottom = menus._work_area(box, box.winfo_rootx(), box.winfo_rooty())
        win.update_idletasks()
        width, height = min(max(WIDTH, box.winfo_width()), right - left), win.winfo_reqheight()
        room = width - 34
        for col, share, anchor in (("name", .6, "w"), ("detail", .28, "w"), ("count", .12, "e")):
            tree.column(col, width=int(room * share), minwidth=20, anchor=anchor, stretch=col == "name")
        x = max(left, min(box.winfo_rootx(), right - width))
        y = box.winfo_rooty() + box.winfo_height() + 1
        if y + height > bottom:  # no room under the box: above it
            y = max(top, box.winfo_rooty() - height - 1)
        win.geometry(f"{width}x{height}+{x}+{y}")

        self.text.trace_add("write", lambda *a: self.fill())
        for key, by in (("Up", -1), ("Down", 1), ("Prior", 1 - ROWS), ("Next", ROWS - 1)):
            self.entry.bind(f"<{key}>", lambda e, by=by: PickBox._do(lambda: self.move(by)))
        self.entry.bind("<Return>", lambda e: PickBox._do(self.pick))
        self.entry.bind("<KP_Enter>", lambda e: PickBox._do(self.pick))
        self.entry.bind("<Tab>", lambda e: "break")
        win.bind("<Escape>", lambda e: PickBox._do(self.close))
        win.bind("<FocusOut>", lambda e: win.after_idle(self._focus_check))
        win.bind("<ButtonPress>", self._press)
        tree.bind("<Motion>", self._motion)
        tree.bind("<ButtonRelease-1>", self._release)
        self.fill()
        win.deiconify()
        win.lift()
        win.wait_visibility()
        win.grab_set()  # clicks anywhere else in the app come here, and close the list
        self.entry.focus_force()

    def fill(self):
        """List what fits the text typed; with none, everything, at the entry chosen now."""
        found = find(self.items, self.text.get())
        self.tree.delete(*self.tree.get_children())
        for value, *cells in found:
            self.tree.insert("", "end", iid=value, values=cells)
        self.found.set("none found" if not found else
                       f"{len(found)} of {len(self.items) - 1}" if self.text.get().strip() else "type to find")
        now = self.box.get()
        at = now if not self.text.get().strip() and self.tree.exists(now) else found[0][0] if found else None
        if at is not None:
            self.mark(at)

    def mark(self, value):
        self.tree.selection_set(value)
        self.tree.see(value)

    def move(self, by):
        rows, sel = self.tree.get_children(), self.tree.selection()
        if rows:
            self.mark(rows[min(len(rows) - 1, max(0, (rows.index(sel[0]) if sel else 0) + by))])

    def pick(self):
        sel = self.tree.selection()
        if sel:
            self.close()
            self.box.choose(sel[0])

    def close(self):
        if self.box.open_list is self:
            self.box.open_list = None
            # The keyboard goes back first: destroying the window that has it leaves Tk sure the whole app has lost it,
            # and it drops every key from then on (as in menus.OpenMenu.close). A widget out of sight, such as the table
            # of the page Ctrl+P was pressed on, cannot take it.
            back = self._before
            (back if back is not None and back.winfo_exists() and back.winfo_viewable() else self.box).focus_set()
            self.win.grab_release()
            self.win.destroy()

    # ---- the mouse, and other windows ----
    def _motion(self, event):
        at = (event.x_root, event.y_root)
        row = self.tree.identify_row(event.y)
        if self._pointer != at and row:
            self.tree.selection_set(row)
        self._pointer = at

    def _release(self, event):
        row = self.tree.identify_row(event.y)
        if row:
            self.tree.selection_set(row)
            self.pick()

    def _press(self, event):
        w, x, y = self.win, event.x_root, event.y_root
        if not (w.winfo_rootx() <= x < w.winfo_rootx() + w.winfo_width()
                and w.winfo_rooty() <= y < w.winfo_rooty() + w.winfo_height()):
            self.close()

    def _focus_check(self):
        if self.box.open_list is not self:
            return
        try:
            focus = self.win.focus_get()
        except (KeyError, tk.TclError):
            focus = None
        if focus is None or not str(focus).startswith(str(self.win)):
            self.close()  # another window or program took the keyboard
