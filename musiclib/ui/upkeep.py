"""Looking after the app itself: the error log, the daily backup of the library and restoring one, updating yt-dlp."""
import os
import sqlite3
import threading
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .. import backup, files, updates
from ..db import Library

BACKUP_AFTER = 20_000      # ms from the start to the first look at whether today's backup is there...
BACKUP_EVERY = 3_600_000   # ...and between looks after that: the app can stay open for days


class Upkeep:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    # ---- errors ----
    def _trouble(self, where, exc):
        """An error nothing expected: into the error log, and said in the status bar. The app goes on."""
        if self._closed:  # what is still running when the window goes finds no window: that is no error
            return
        self._say_trouble(self.errors.write(where, exc))

    def _say_trouble(self, line):
        self.status.set(f"Something went wrong: {line}  (Help > Error log)")

    def report_callback_exception(self, _type, exc, _traceback):
        """tkinter calls this for an error in a click, a key or a timer. By itself it prints to a console, and the app
        has none."""
        self._trouble("window", exc)

    def _thread_failed(self, args):
        """threading.excepthook: the same for a background thread, which must not touch the window."""
        if args.exc_type is not SystemExit:
            self.q.put(("trouble", self.errors.write(f"thread {args.thread.name if args.thread else '?'}", args.exc_value)))

    def show_error_log(self):
        path = self.errors.path
        if not path.exists():
            return messagebox.showinfo("Error log", "Nothing has gone wrong so far: there is no error log.")
        if os.name == "nt":
            os.startfile(path)
        else:
            webbrowser.open(path.as_uri())

    # ---- backups ----
    def _daily_backup(self):
        """See that there is a copy of the library from today, on a thread of its own."""
        self.after(BACKUP_EVERY, self._daily_backup)
        folder = backup.folder_for(self.lib)

        def work():
            try:
                backup.make(self.db_path, folder)
            except Exception as exc:
                self.q.put(("trouble", "today's backup was not made. " + self.errors.write("daily backup", exc)))

        threading.Thread(target=work, daemon=True).start()

    def backups_window(self):
        """The copies there are, with the ways to make one now, put one back and keep them somewhere else."""
        win = self._toplevel("Backups of the library", "760x430")
        where = tk.StringVar()
        ttk.Label(win, text=f"musiclib copies the library (playlists, play counts, history; not the music files) once a "
                  f"day and keeps the last {backup.KEEP} copies.", style="Dim.TLabel", wraplength=730).pack(
                      anchor="w", padx=12, pady=(10, 0))
        ttk.Label(win, textvariable=where, style="Dim.TLabel", wraplength=730).pack(anchor="w", padx=12, pady=(2, 6))
        bar = ttk.Frame(win)
        bar.pack(side="bottom", fill="x", padx=12, pady=(6, 10))
        columns = (("when", "Copy of", 270, "w"), ("songs", "Songs", 90, "e"), ("playlists", "Playlists", 90, "e"),
                   ("plays", "Plays", 90, "e"), ("size", "Size", 90, "e"))
        tv = ttk.Treeview(win, columns=[c for c, *_ in columns], show="headings", selectmode="browse")
        for c, text, width, anchor in columns:
            tv.heading(c, text=text)
            tv.column(c, width=width, anchor=anchor, stretch=c == "when")
        tv.pack(fill="both", expand=True, padx=12)
        paths = {}

        def fill():
            folder = backup.folder_for(self.lib)
            where.set(f"They are in {folder}")
            tv.delete(*tv.get_children())
            paths.clear()
            for p in backup.existing(self.db_path, folder) + backup.before_restores(self.db_path, folder):
                counts = backup.describe(p)
                cells = [f"{n:,}" for n in counts] if counts else ["damaged", "", ""]
                paths[tv.insert("", "end", values=(backup.name_of(p), *cells, f"{p.stat().st_size / 1e6:.1f} MB"))] = p
            chosen()

        def chosen(_e=None):
            put_back.configure(state="normal" if tv.selection() else "disabled")

        def now():
            try:
                backup.make(self.db_path, backup.folder_for(self.lib), again=True)
            except (OSError, sqlite3.Error) as exc:
                return messagebox.showerror("Backups", f"The backup was not made:\n{exc}", parent=win)
            fill()

        def restore():
            path = paths[tv.selection()[0]]
            if self.busy:
                return messagebox.showinfo("Busy", "Another task is still running.", parent=win)
            if messagebox.askyesno(
                    "Restore a backup", f"Put the library back as it was: {backup.name_of(path)}?\n\nPlaylists, plays, "
                    "favourites and songs added since then go. The library as it is now is copied first, and shows up in "
                    "this list, so this can be undone. Your music files are not touched.", icon="warning", default="no",
                    parent=win) and self._restore_backup(path, win):
                fill()

        def elsewhere():
            folder = filedialog.askdirectory(title="Folder for the backups", parent=win)
            if folder:
                self.lib.set_setting("backup_dir", os.path.normpath(folder))
                now()

        put_back = ttk.Button(bar, text="Restore...", style="Accent.TButton", command=restore)
        put_back.pack(side="left")
        ttk.Button(bar, text="Back up now", style="Side.TButton", command=now).pack(side="left", padx=6)
        ttk.Button(bar, text="Keep them elsewhere...", style="Side.TButton", command=elsewhere).pack(side="left")
        ttk.Button(bar, text=f"Show in {files.FILE_MANAGER}", style="Side.TButton", command=lambda: paths and self.show_file(
            str(paths[(tv.selection() or tv.get_children())[0]]))).pack(side="left", padx=6)
        ttk.Button(bar, text="Close", width=9, command=win.destroy).pack(side="right")
        tv.bind("<<TreeviewSelect>>", chosen)
        win.bind("<Escape>", lambda e: win.destroy())
        fill()
        win.backups = dict(tree=tv, paths=paths, restore=restore, now=now)  # lets tests drive the window
        return win

    def _restore_backup(self, path, parent=None):
        """Make this copy the library, and show it. True if it worked."""
        self._save_plays()
        if self._lyrics_all:
            self._lyrics_all["stop"].set()
        self.player.stop()
        try:
            backup.restore(self.lib, path, backup.folder_for(self.lib))
        except (OSError, sqlite3.Error, ValueError) as exc:
            self.errors.write("restoring a backup", exc)
            messagebox.showerror("Restore a backup", f"Nothing was changed:\n{exc}", parent=parent or self)
            return False
        self.lib.close()
        self.lib = Library(self.db_path)  # the copy may be from an older version: this brings it up to date
        self._unsaved_plays.clear()
        self._session_saved.clear()
        self._end_group()
        self.search.set("")
        self._restore_session()  # the queue as it was then: the songs of the one there now may not exist
        self.refresh_playlists()
        self.refresh()
        self._refresh_history()
        self._watch_folders()  # the ones chosen then, and what was added to them since
        self._look_at_folders()
        self.status.set(f"The library is back as it was: {backup.name_of(path)}")
        return True

    # ---- yt-dlp ----
    def update_ytdlp(self):
        """Download > Update yt-dlp."""
        now = updates.version()
        age = updates.age_days(now)
        what = "yt-dlp, which does the downloading, is not installed. Install it" if now is None else \
            f"Downloads use yt-dlp {now}" + (f", which is {age} days old" if age else "") + ". Get the newest version"
        if messagebox.askyesno("Update yt-dlp", f"{what} now? It comes from pypi.org, through pip."):
            self.run_bg("Updating yt-dlp", lambda lib, job: updates.update(), on_done=self._ytdlp_updated)

    def get_deno(self, after=None, parent=None):
        """The helper program that downloads with a sign-in need, if you say so; then `after()`."""
        if self.busy:
            return messagebox.showinfo("Busy", "Another task is still running.", parent=parent or self)
        if not messagebox.askyesno("Get Deno", "To download with your YouTube sign-in, yt-dlp has to run the JavaScript of "
                                   "YouTube's player. It does that with Deno, a free program.\n\nInstall Deno now? It is about 43 MB "
                                   "and comes from pypi.org, through pip.", parent=parent or self):
            return None

        def done(again):
            if again:
                return messagebox.showinfo("Get Deno", "Deno is installed. Quit musiclib and start it again to use it.")
            return after() if after else messagebox.showinfo("Get Deno", "Deno is installed.")

        return self.run_bg("Installing Deno", lambda lib, job: updates.install_deno(), on_done=done)

    def _ytdlp_updated(self, res):
        before, now = res
        if before == now:
            return messagebox.showinfo("Update yt-dlp", f"yt-dlp {now} is already the newest version.")
        messagebox.showinfo("Update yt-dlp", f"yt-dlp is now {now}" + (f" (it was {before})." if before else ".") + (
            "\n\nQuit musiclib and start it again to use it." if updates.loaded() else ""))

    def _offer_ytdlp_update(self):
        """Before a download: an old yt-dlp is why most of them fail, so offer to update it first, once in a while.
        Not when this session has used it already: the new one would only count after a restart."""
        age = updates.age_days(updates.version())
        asked = float(self.lib.get_setting("ytdlp_asked") or 0)
        if age is None or age < updates.OLD_DAYS or updates.loaded() \
                or time.time() - asked < updates.ASK_AGAIN_DAYS * 86400:
            return False
        self.lib.set_setting("ytdlp_asked", str(time.time()))
        return messagebox.askyesno("Download", f"yt-dlp, which does the downloading, is {age} days old. YouTube changes "
                                   "often, and an old version is the usual reason downloads fail.\n\nUpdate it first? "
                                   "It takes about a minute.")


def start_failed(db_path, line):
    """What to tell someone whose app did not start; a library that cannot be opened has its copies."""
    copies = backup.existing(db_path, backup.default_folder(db_path))
    text = f"musiclib could not start with this library:\n{db_path}\n\n{line}"
    if copies:
        text += (f"\n\nIf the library is damaged, its newest backup is\n{copies[0]}\nMove the library (and the -wal and "
                 f"-shm files beside it) somewhere else, copy the backup there and name it {Path(db_path).name}.")
    return text
