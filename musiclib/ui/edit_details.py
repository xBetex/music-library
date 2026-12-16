"""The Edit details window: title, artist, album, year, genre and track number of one song, or of many at once."""
import os
import sqlite3
import tkinter as tk
from tkinter import messagebox, ttk

from .. import browse, details
from .common import _fmt

LABELS = {"title": "Title", "artist": "Artist", "album": "Album", "year": "Year", "genre": "Genre", "track_no": "Track"}
ALONE = ("title", "track_no")  # no two songs of an album share these: only for one song at a time


class EditDetails:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    def edit_details(self, rows=None):
        """Open the window on these songs (those selected in the song list, if none are given)."""
        rows = list(rows) if rows is not None else self._selected_rows()
        if not rows:
            return messagebox.showinfo("Edit details", "Select one or more songs first.")
        DetailsWindow(self, rows)

    def edit_group_details(self, kind, keys):
        """The same on all the songs of these albums or folders."""
        self.edit_details({r["id"]: r for key in keys for r in browse.songs_of(self.lib, kind, key)}.values())

    def _details_changed(self, done):
        """These songs (what details.edit returned for each) were changed: show them as they are now, everywhere."""
        ids = [d["id"] for d in done]
        rows = {}
        for k in range(0, len(ids), 500):
            part = ids[k:k + 500]
            for r in self.lib.conn.execute(f"SELECT * FROM tracks WHERE id IN ({','.join('?' * len(part))})", part):
                rows[r["id"]] = r
        self.player.swap_rows(rows)
        row = self.player.current
        if row is not None and row["id"] in rows:
            self._player_changed(row, self.player.state)
        top = self.tree.yview()[0]
        self._base = None
        self.refresh()
        self.tree.yview_moveto(top)  # the list stays where it was

    def undo_details(self):
        """Library > Undo the last change of details: the songs and their files get back what they said before."""
        done, self._details_undo = self._details_undo, []
        if not done:
            return messagebox.showinfo("Undo", "No details were changed since musiclib started.")
        back, trouble = [], []
        for d in done:
            try:
                with self.player.released([d["path"]]):
                    if details.undo(self.lib, d):
                        back.append(d)
            except Exception as exc:  # a file in use, gone, or on a drive that is not connected
                trouble.append((d["path"] or "", exc))
        self._details_changed(back)
        self.status.set(f"Put back the details of {len(back)} song(s)")
        self._say_not_changed(trouble)

    def _say_not_changed(self, trouble, parent=None):
        if trouble:
            lines = [f"{name}\n    {why}" for name, why in trouble[:8]]
            more = f"\n\n... and {len(trouble) - 8} more" if len(trouble) > 8 else ""
            messagebox.showwarning("Edit details", f"{len(trouble)} song(s) could not be changed:\n\n" + "\n".join(lines)
                                   + more, parent=parent or self)


class DetailsWindow:
    def __init__(self, app, rows):
        self.app, self.rows = app, rows
        self.around = [r["id"] for r in app._shown]  # the list as it is now: a saved song may drop out of it
        self.stopped = False
        self.win = win = app._toplevel("Edit details", "620x390", resizable=(True, False))
        win.columnconfigure(0, weight=1)
        self.head = tk.StringVar()
        ttk.Label(win, textvariable=self.head, padding=(14, 12, 14, 0)).grid(sticky="ew")
        self.where = tk.StringVar()
        ttk.Label(win, textvariable=self.where, style="Dim.TLabel", padding=(14, 2, 14, 8)).grid(sticky="ew")
        self.form = form = ttk.Frame(win, padding=(14, 0))
        form.grid(sticky="ew")
        form.columnconfigure(2, weight=1)
        self.vars, self.boxes, self.ticks, self.hints = {}, {}, {}, {}
        many = len(rows) > 1
        for i, f in enumerate(f for f in details.FIELDS if not (many and f in ALONE)):
            self.vars[f] = var = tk.StringVar()
            self.ticks[f] = tick = tk.BooleanVar()
            if many:
                ttk.Checkbutton(form, variable=tick, takefocus=False).grid(row=i, column=0, sticky="w")
            ttk.Label(form, text=LABELS[f]).grid(row=i, column=1, sticky="w", padx=(0, 12), pady=4)
            short = f in ("year", "track_no")
            box = ttk.Entry(form, textvariable=var, width=12) if short or f == "title" else ttk.Combobox(form, textvariable=var)
            box.grid(row=i, column=2, sticky="w" if short else "ew", pady=4)
            self.boxes[f], self.hints[f] = box, tk.StringVar()
            ttk.Label(form, textvariable=self.hints[f], style="Dim.TLabel").grid(
                row=i, column=2 if short else 3, sticky="w", padx=(120 if short else 8, 0))
            # typing or choosing ticks the box; a ticked box left empty takes the value out
            for event in ("<KeyRelease>", "<<ComboboxSelected>>"):
                box.bind(event, lambda e, f=f: self._touched(f), add="+")
        self.boxes["genre"].configure(values=details.known(app.lib, "genre"))
        self.boxes["artist"].configure(values=details.known(app.lib, "artist"))
        self.boxes["album"].configure(postcommand=self._albums)
        self.note = tk.StringVar()
        ttk.Label(win, textvariable=self.note, style="Dim.TLabel", padding=(14, 8, 14, 0), wraplength=590).grid(sticky="ew")
        bar = ttk.Frame(win, padding=(14, 10, 14, 12))
        bar.grid(sticky="ew")
        self.save_btn = ttk.Button(bar, text=f"Save {len(rows):,} songs" if many else "Save", style="Accent.TButton",
                                   command=self.save)
        self.save_btn.pack(side="left")
        self.next_btn = None
        if not many:
            self.next_btn = ttk.Button(bar, text="Save and next song (Ctrl+Enter)", command=self.save_and_next)
            self.next_btn.pack(side="left", padx=8)
            win.bind("<Control-Return>", lambda e: self.save_and_next())
        self.close_btn = ttk.Button(bar, text="Cancel", command=self.close)
        self.close_btn.pack(side="right")
        win.bind("<Return>", lambda e: self.save())
        win.bind("<Escape>", lambda e: self.close())
        win.protocol("WM_DELETE_WINDOW", self.close)
        self.fill()

    # ---- what it shows ----
    def fill(self):
        rows, one = self.rows, len(self.rows) == 1
        self.was, differ = details.common(rows)
        for f, var in self.vars.items():
            var.set(details.shown(f, self.was[f]))
            self.ticks[f].set(False)
            self.hints[f].set("several" if f in differ else "")
        self.hints["year"].set(self.hints["year"].get() or ("" if not one else "four digits"))
        if one:
            self.hints["track_no"].set("5, or 2-5 on a second disc")
        files_ = [r["local_path"] for r in rows if r["local_path"]]
        if one:
            self.head.set(_fmt(rows[0]))
            self.where.set(_clip(files_[0]) if files_ else "No file yet")
        else:
            self.head.set(f"{len(rows):,} songs")
            self.where.set("What you type is ticked, and goes into every one of them. Ticked and empty takes the value out.")
        no_file = len(rows) - len(files_)
        self.note.set(f"Saved in the {'file' if one else 'files'} too, for other players to see. Library > Undo the last "
                      "change of details puts it back." if not no_file else
                      "It has no file yet: only musiclib's library changes." if one else
                      f"Saved in the songs' files too. {no_file:,} have no file yet: for those only musiclib's library changes.")
        if self.next_btn:
            self.next_btn.configure(state="normal" if self._next_id() else "disabled")
        self.win.update_idletasks()
        self.win.geometry(f"{max(self.win.winfo_width(), 620)}x{self.win.winfo_reqheight()}")
        empty = next((f for f in ("album", "year", "genre") if not self.vars[f].get() and f not in differ), None)
        box = self.boxes[empty or next(iter(self.boxes))]
        box.focus_set()
        box.selection_range(0, "end")

    def _albums(self):
        """The artist's albums to choose from; without an artist's, everyone's."""
        lib, artist = self.app.lib, self.vars["artist"].get().strip()
        self.boxes["album"].configure(values=details.known(lib, "album", artist) or details.known(lib, "album"))

    def _touched(self, field):
        if self.vars[field].get().strip() != details.shown(field, self.was[field]):
            self.ticks[field].set(True)

    def _next_id(self):
        """The song after this one in the list, as the list was when the window opened."""
        here = self.rows[0]["id"]
        at = self.around.index(here) if here in self.around else len(self.around)
        return self.around[at + 1] if at + 1 < len(self.around) else None

    # ---- saving ----
    def changes(self):
        """{field: value} to save, or None after saying what is wrong."""
        out, one = {}, len(self.rows) == 1
        for f, var in self.vars.items():
            if var.get().strip() == details.shown(f, self.was[f]) if one else not self.ticks[f].get():
                continue
            try:
                out[f] = details.parse(f, var.get())
            except ValueError as exc:
                messagebox.showwarning("Edit details", str(exc), parent=self.win)
                self.boxes[f].focus_set()
                return None
        return out

    def save(self):
        self._save(self.win.destroy)

    def save_and_next(self):
        def go():
            row = self.app.lib.conn.execute("SELECT * FROM tracks WHERE id=?", (self._next_id(),)).fetchone()
            if row is None:
                return self.win.destroy()
            self.rows = [row]
            iid = str(row["id"])
            if self.app.tree.exists(iid):
                self.app.tree.selection_set(iid)
                self.app.tree.see(iid)
            self.fill()

        if self._next_id():
            self._save(go)

    def _save(self, after):
        if str(self.save_btn.cget("state")) == "disabled":
            return None
        changes = self.changes()
        if changes is None:
            return None
        if not changes:
            return after()
        if len(self.rows) > 1:
            for b in (self.save_btn, *self.boxes.values()):
                b.configure(state="disabled")
            self.close_btn.configure(text="Stop")
        self.stopped = False
        self._step(iter(enumerate(self.rows)), changes, [], [], after)

    def _step(self, rows, changes, done, trouble, after):
        """Save some songs, then let the window breathe."""
        app = self.app
        n, until = None, _STEP
        for n, r in rows:
            try:
                with app.player.released([r["local_path"]] if r["local_path"] else []):
                    made = details.edit(app.lib, r["id"], changes)
                if made:
                    done.append(made)
            except sqlite3.OperationalError:
                trouble.append((_fmt(r), "a background task is writing to the library; try again in a moment"))
            except PermissionError:
                trouble.append((_fmt(r), f"another program is using the file, or it is read-only: {os.path.basename(r['local_path'])}"))
            except Exception as exc:
                trouble.append((_fmt(r), exc))
            until -= 1
            if not until:
                break
        else:
            n = None
        if n is not None and not self.stopped:
            self.head.set(f"Saving... {n + 1:,} of {len(self.rows):,}")
            return self.win.after(1, lambda: self._step(rows, changes, done, trouble, after))
        if done:
            app._details_undo = done
            app._details_changed(done)
            app.status.set(f"Changed the details of {len(done):,} song(s)" + (" (stopped)" if self.stopped else "")
                           + ". Library > Undo the last change of details puts them back.")
        if trouble:
            app._say_not_changed(trouble, self.win)
            if len(self.rows) == 1:
                return None  # what was typed stays, to try again
        return after()

    def close(self):
        if str(self.close_btn.cget("text")) == "Stop":
            self.stopped = True  # _step ends after the songs it is at
        else:
            self.win.destroy()


_STEP = 5  # songs saved before the window is drawn again


def _clip(path, n=92):
    return path if len(path) <= n else "..." + path[-(n - 3):]
