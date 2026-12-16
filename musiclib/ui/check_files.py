"""Library > Check files: what checkup.check found, in three lists - second copies, low quality, damaged - each with
what can be done about it. Nothing is done to a file without asking, and the Recycle Bin takes what goes."""
import os
import tkinter as tk
from tkinter import messagebox, ttk

from .. import checkup, files
from .. import download as dl
from .common import _fmt, _mmss
from .side_scroll import SideScroll, place_text

BIN = files.BIN
KINDS = {  # list -> (its name, what it says, columns as (heading, width, anchor))
    "copies": ("Second copies", "Extra files of songs that have another file, which is the better of the two (or the one "
                                "the song plays, when they are alike). Two files count as the same song when their tags do "
                                "and their lengths are within 10 seconds. Some may be there on purpose: a folder "
                                "that holds a whole album or playlist.",
               (("Extra copy", 400, "w"), ("Quality", 90, "center"), ("Size", 74, "e"), ("The one that stays", 400, "w"),
                ("Quality", 90, "center"))),
    "low": ("Low quality", "Compressed to 128 kbps or less, the lowest first. Downloading again gets YouTube's sound, which "
                           "is better than 96 kbps or less; a file of 128 kbps gains little.",
            (("Song", 360, "w"), ("Quality", 90, "center"), ("Length", 70, "e"), ("Size", 74, "e"), ("File", 460, "w"))),
    "damaged": ("Damaged", "Files that will not play, or not to their end: empty, unreadable, or never finished downloading.",
                (("File", 480, "w"), ("What is wrong", 220, "w"), ("Song", 300, "w"))),
}


def _mb(size):
    return f"{size / 1e6:.1f} MB"


class CheckWindow:
    def __init__(self, app, found):
        self.app, self.found = app, found
        self.shown = {}  # iid -> entry of checkup.check
        self.win = win = app._toplevel("Check files", "1060x600")
        self.kind = tk.StringVar(win, value=next((k for k in KINDS if found[k]), "copies"))
        top = ttk.Frame(win, padding=(12, 10, 12, 4))
        top.pack(fill="x")
        self._tabs = {}
        for kind in KINDS:
            self._tabs[kind] = ttk.Radiobutton(top, value=kind, variable=self.kind, style="Seg.TRadiobutton", takefocus=0,
                                               command=self.fill)
            self._tabs[kind].pack(side="left")
        ttk.Label(top, text=f"{found['checked']:,} files checked" + (
            f"; {found['loose']} belong to no song (File > Scan folder... adds them)" if found["loose"] else ""),
            style="Dim.TLabel").pack(side="right")
        self._about = tk.StringVar(win)
        ttk.Label(win, textvariable=self._about, style="Dim.TLabel", wraplength=1030).pack(anchor="w", padx=12, pady=(2, 6))
        bar = ttk.Frame(win, padding=(12, 6, 12, 10))
        bar.pack(side="bottom", fill="x")
        self.again_btn = ttk.Button(bar, text="Download again...", command=self.again)
        self.bin_btn = ttk.Button(bar, text=f"Move to the {BIN}...", command=self.to_bin)
        ttk.Button(bar, text="Close", width=9, command=win.destroy).pack(side="right")
        ttk.Button(bar, text="Select all", style="Side.TButton",
                   command=lambda: self.tree.selection_set(self.tree.get_children())).pack(side="right", padx=6)
        self._count = tk.StringVar(win)
        ttk.Label(bar, textvariable=self._count, style="Dim.TLabel").pack(side="right", padx=10)
        self._bar = bar
        self._body = body = ttk.Frame(win)
        body.pack(fill="both", expand=True, padx=12)
        self.tree = tree = ttk.Treeview(body, show="headings", selectmode="extended")
        sb = SideScroll(body, tree.yview, lambda: app.p, lambda: place_text(
            tree.yview(), len(self.shown), lambda i: os.path.basename(list(self.shown.values())[i]["info"]["path"])))
        tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        tree.bind("<<TreeviewSelect>>", lambda e: self._chosen())
        tree.bind("<Double-1>", self._double)
        tree.bind("<Button-3>", self._menu)
        win.bind("<Escape>", lambda e: win.destroy())
        self.fill()

    def alive(self):
        return bool(self.win.winfo_exists())

    def fill(self):
        for kind, (name, *_) in KINDS.items():
            self._tabs[kind].configure(text=f"{name} ({len(self.found[kind])})")
        kind = self.kind.get()
        _, about, columns = KINDS[kind]
        entries = self.found[kind]
        size = sum(e["info"]["size"] for e in entries)
        self._about.set(about + (f" All of them: {size / 1e9:.2f} GB." if kind == "copies" and entries else ""))
        tree = self.tree
        tree.delete(*tree.get_children())
        tree.configure(columns=[f"c{n}" for n in range(len(columns))])
        for n, (text, width, anchor) in enumerate(columns):
            tree.heading(f"c{n}", text=text)
            tree.column(f"c{n}", width=width, anchor=anchor, stretch=width > 200)
        self.shown = {tree.insert("", "end", values=self._cells(kind, e)): e for e in entries}
        self.again_btn.pack_forget()
        self.bin_btn.pack_forget()
        first, *rest = {"copies": [self.bin_btn], "low": [self.again_btn], "damaged": [self.again_btn, self.bin_btn]}[kind]
        first.configure(style="Accent.TButton")
        first.pack(side="left")
        for b in rest:
            b.configure(style="Side.TButton")
            b.pack(side="left", padx=6)
        self._chosen()

    @staticmethod
    def _cells(kind, e):
        info = e["info"]
        song = _fmt(e["row"]) if e["row"] is not None else "(none)"
        if kind == "copies":
            return info["path"], checkup.quality(info), _mb(info["size"]), e["keep"]["path"], checkup.quality(e["keep"])
        if kind == "low":
            return song, checkup.quality(info), _mmss(info["length"]), _mb(info["size"]), info["path"]
        return info["path"], info["why"], song

    def selected(self):
        return [self.shown[i] for i in self.tree.selection() if i in self.shown]

    def _chosen(self):
        sel = self.selected()
        self._count.set(f"{len(sel)} of {len(self.shown)} selected" + (
            f" ({_mb(sum(e['info']['size'] for e in sel))})" if sel else ""))
        self.bin_btn.configure(state="normal" if sel else "disabled")
        self.again_btn.configure(state="normal" if any(e["row"] is not None for e in sel) else "disabled")

    def _double(self, event):
        iid = self.tree.identify_row(event.y)
        if iid:
            self.app.show_file(self.shown[iid]["info"]["path"])

    def _menu(self, event):
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        if iid not in self.tree.selection():
            self.tree.selection_set(iid)
        e = self.shown[iid]
        m = self.app._new_menu()
        m.add_command(label=f"Show in {files.FILE_MANAGER}", command=lambda: self.app.show_file(e["info"]["path"]))
        if "keep" in e:
            m.add_command(label=f"Show the one that stays in {files.FILE_MANAGER}",
                          command=lambda: self.app.show_file(e["keep"]["path"]))
        m.post(event.x_root, event.y_root)

    # ---- doing something about them ----
    def _ready(self):
        if self.app.busy:
            messagebox.showinfo("Busy", "Another task is still running.", parent=self.win)
        return not self.app.busy

    def to_bin(self):
        sel = self.selected()
        if not sel or not self._ready():
            return
        what = f"{len(sel)} file(s), {_mb(sum(e['info']['size'] for e in sel))},"
        copies = self.kind.get() == "copies"
        after = "Each song keeps its other file, and plays that one from now on." if copies else \
            "Songs they belong to stay in your library, as missing."
        if not messagebox.askyesno("Check files", f"Move {what} to the {BIN}?\n\n{after}", icon="warning", default="no",
                                   parent=self.win):
            return
        paths = [e["info"]["path"] for e in sel]
        self.app.player.let_go(set(paths))

        def work(lib, job):
            if copies:
                return checkup.drop_copies(lib, sel)
            left = files.trash(paths)
            files.forget_files(lib, {e["row"]["id"]: e["info"]["path"] for e in sel
                                     if e["row"] is not None and e["info"]["path"] not in left})
            return left

        self.app.run_bg(f"Moving {len(sel)} file(s) to the {BIN}", work, on_done=lambda left: self._binned(sel, left))

    def _binned(self, entries, left):
        done = [e for e in entries if not os.path.exists(e["info"]["path"])]
        self._drop(done)
        self.app.status.set(f"Moved {len(done)} file(s) to the {BIN}")
        if left:
            messagebox.showwarning("Check files", f"{len(left)} file(s) stayed where they were: another program has them "
                                   "open, or you said no when Windows asked to delete them for good.\n\n" +
                                   "\n".join(left[:10]), parent=self.win if self.alive() else self.app)

    def again(self):
        sel = [e for e in self.selected() if e["row"] is not None]
        if not sel or not self._ready():
            return
        n = len(sel)
        if not messagebox.askyesno(
                "Download again", f"Download {n} song(s) again, as mp3 from YouTube?\n\nEach new file goes in the old one's "
                f"folder and takes over its album, year and cover; the old one then goes to the {BIN}. A song keeps its "
                "file when the download fails, is no better, or is another version (its length differs)." + (
                    f"\n\nThat can take hours, and about {n * 6 / 1024:.0f} GB." if n > dl.LARGE_DOWNLOAD else ""),
                icon="warning" if n > dl.LARGE_DOWNLOAD else "question", default="no" if n > dl.LARGE_DOWNLOAD else "yes",
                parent=self.win):
            return
        rows, done = [e["row"] for e in sel], set()
        self.app.player.let_go({r["local_path"] for r in rows})

        def work(lib, job):
            res = dl.replace_files(lib, rows, progress=job, on_count=job.count, cancel=job.cancel)
            done.update(res[0])
            return res

        self.app._run_download("Downloading again", work, say=_replaced, on_done=lambda text: self._downloaded(
            [e for e in sel if e["row"]["id"] in done], text))

    def _downloaded(self, entries, text):
        self._drop(entries)
        messagebox.showinfo("Download again", text, parent=self.win if self.alive() else self.app)

    def _drop(self, entries):
        """Take these, which are dealt with, off the list on screen."""
        gone = {id(e) for e in entries}
        for kind in KINDS:
            self.found[kind] = [e for e in self.found[kind] if id(e) not in gone]
        if self.alive():
            top = self.tree.yview()[0]
            self.fill()
            self.tree.yview_moveto(top)


def _replaced(res):
    done, failed, left = res
    text = f"{len(done)} song(s) have a new file."
    if failed:
        text += f"\n\n{len(failed)} kept the one they had:\n" + "\n".join(
            f"{f['artist']} - {f['title']}: {dl.failure_reason(f['error'])}" for f in failed[:8])
        text += f"\n...and {len(failed) - 8} more" if len(failed) > 8 else ""
    if left:
        text += f"\n\n{len(left)} old file(s) could not be moved to the {BIN}, and are still there:\n" + "\n".join(left[:8])
    return text
