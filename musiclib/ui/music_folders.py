"""The music folders musiclib watches: songs added there come into the library by themselves (watch.py)."""
import json
import os
import time
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .. import files, watch
from ..db import Library

START_AFTER = 2500  # ms after the window opens
TOGETHER = 60       # seconds: what is found within so long of the last time is told as one
RETRY = 60_000      # ms after new files could not be read, say because the library was busy


def within(folder, other):
    """Is `folder` the same as `other`, or inside it?"""
    a, b = (os.path.join(os.path.normcase(os.path.abspath(p)), "") for p in (folder, other))
    return a.startswith(b)


def told(res):
    """What a scan found, in words: "15 new songs, 2 moved or renamed". "" when nothing changed."""
    parts = []
    if res["new"]:
        parts.append(f"{res['new']:,} new song{'s' if res['new'] != 1 else ''}")
    if res["moved"]:
        parts.append(f"{res['moved']:,} moved or renamed")
    if res["merged"]:
        parts.append(f"{res['merged']:,} double{'s' if res['merged'] != 1 else ''} merged")
    if res["replaced"]:
        parts.append(f"{res['replaced']:,} song{'s' if res['replaced'] != 1 else ''} you had, now playing the new file")
    if res["copies"]:
        parts.append(f"{res['copies']:,} second cop{'ies' if res['copies'] != 1 else 'y'} of songs you have")
    return ", ".join(parts)


class MusicFolders:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    def _init_music_folders(self):
        self._watches = {}       # folder -> its FolderWatch
        self._folder_news = {}   # folder -> its listing, with files still to read
        self._folder_looks = {}  # folder -> (when it was last looked at, songs in it, what was found the last time)
        self._folder_sums = {}   # folder -> (when, what was found in it lately)
        self._folder_reading = None  # the folder whose new files are being read
        self._news_after = None
        self._folders_window = None
        self.after(START_AFTER, self._watch_folders)

    def music_folders(self):
        try:
            return [f for f in json.loads(self.lib.get_setting("music_folders") or "[]") if isinstance(f, str)]
        except ValueError:
            return []

    def watch_folder(self, folder):
        """Watch this folder from now on. One inside a folder that is watched already needs no watch of its own."""
        folder = str(Path(os.path.abspath(folder)))
        now = self.music_folders()
        if not any(within(folder, f) for f in now):
            self._save_folders([f for f in now if not within(f, folder)] + [folder])

    def unwatch_folder(self, folder):
        self._save_folders([f for f in self.music_folders() if f != folder])

    def _save_folders(self, folders):
        self.lib.set_setting("music_folders", json.dumps(folders, ensure_ascii=False))
        self._watch_folders()

    def _watch_folders(self):
        """Start and stop watches, to match the folders chosen."""
        if self._closed:
            return
        want = self.music_folders()
        for folder in [f for f in self._watches if f not in want]:
            self._watches.pop(folder).stop()
            self._folder_news.pop(folder, None)
            self._folder_looks.pop(folder, None)
        for folder in want:
            if folder not in self._watches:
                self._watches[folder] = watch.FolderWatch(folder, self._folder_looked_at, self._folder_failed).start()
        self._fill_folders_window()

    def _look_at_folders(self):
        for w in self._watches.values():
            w.look_now()

    def _stop_watching(self):
        for w in self._watches.values():
            w.stop()

    # ---- what a watch tells, on its own thread ------------------------------------------------------------------
    def _folder_looked_at(self, folder, found):
        lib = Library(self.db_path)
        try:
            todo, gone = files.news(lib, found)
        finally:
            lib.close()
        self.q.put(("folder", folder, found, len(todo), bool(gone)))

    def _folder_failed(self, exc):
        self.q.put(("trouble", self.errors.write("watching a folder", exc)))

    # ---- and what the window does with it -----------------------------------------------------------------------
    def _folder_changed(self, folder, found, todo, gone):
        if folder not in self._watches:
            return  # no longer watched
        self._folder_looks[folder] = (time.time(), len(found), self._folder_looks.get(folder, (0, 0, ""))[2])
        if todo:
            self._folder_news[folder] = found
            self._read_folder_news()  # what is gone is forgotten after it: those files may have been moved
        elif gone:
            self._look_for_gone_files()
        self._fill_folders_window()

    def _look_for_gone_files(self):
        self._files_checked_at = 0.0
        self._check_files_soon()

    def _read_folder_news(self):
        """Read the new files, once no other task is writing to the library."""
        if self._news_after is not None:
            self.after_cancel(self._news_after)
            self._news_after = None
        if self._closed or not self._folder_news:
            return
        if self.busy:
            self._news_after = self.after(2000, self._read_folder_news)
            return
        folder, found = self._folder_news.popitem()
        self._folder_reading = folder

        def read(lib, job):
            try:
                return files.scan_folder(lib, folder, on_count=job.count, cancel=job.cancel, found=found)
            except Exception as exc:  # nobody asked for this just now: no message box
                return self.errors.write("reading new songs", exc)

        self.run_bg("Reading new songs", read, on_done=lambda res: self._folder_read(folder, res), cancellable=True)

    def _folder_read(self, folder, res):
        self._folder_reading = None
        if folder not in self._folder_looks:
            pass  # it is no longer watched
        elif isinstance(res, str):
            self._say_trouble(res)
            self.after(RETRY, self._look_at_folders)
        elif res.get("cancelled"):
            self.status.set("Stopped. The rest is read the next time musiclib starts, or with Look now in File > Music folders...")
        else:
            if told(res):  # an album being copied may come in parts: they count as one
                when, before = self._folder_sums.get(folder, (0, {}))
                if time.time() - when < TOGETHER:
                    res = {k: res[k] + before.get(k, 0) for k in ("new", "moved", "merged", "replaced", "copies")}
                self._folder_sums[folder] = (time.time(), res)
                text = told(res)
                when, songs, _ = self._folder_looks[folder]
                self._folder_looks[folder] = (when, songs, f"{time.strftime('%H:%M')}: {text}")
                self.status.set(f"{folder}: {text}")
        self._look_for_gone_files()
        self._fill_folders_window()
        self._read_folder_news()  # of another folder

    # ---- scanning by hand ---------------------------------------------------------------------------------------
    def scan(self, folder=None, again=False, parent=None):
        """Scan a folder once; then offer to watch it."""
        folder = folder or filedialog.askdirectory(title="Music folder to scan", parent=parent or self)
        if folder:
            folder = str(Path(os.path.abspath(folder)))
            self.run_bg("Scanning", lambda lib, job: files.scan_folder(lib, folder, on_count=job.count, cancel=job.cancel,
                                                                       again=again),
                        on_done=lambda res: self._scanned(folder, res), cancellable=True)

    def _scanned(self, folder, res):
        self._look_for_gone_files()
        text = told(res)
        said = (f"{res['files']:,} audio file{'s' if res['files'] != 1 else ''} in {folder}\n\n"
                + (text[0].upper() + text[1:] if text else "Nothing new") + "."
                + ("\n\nCancelled before it finished: what was read is kept." if res.get("cancelled") else ""))
        declined = json.loads(self.lib.get_setting("folders_not_watched") or "[]")
        if (res.get("cancelled") or not res["files"] or folder in declined
                or any(within(folder, f) for f in self.music_folders())):
            return messagebox.showinfo("Scan folder", said)
        if messagebox.askyesno("Scan folder", said + "\n\nWatch this folder from now on? Songs you add to it then show up by "
                               "themselves, with no need to scan again. (File > Music folders... has the folders watched.)"):
            self.watch_folder(folder)
            self.status.set(f"Watching {folder}: new songs show up by themselves")
        else:
            self.lib.set_setting("folders_not_watched", json.dumps([*declined, folder], ensure_ascii=False))

    # ---- the window ---------------------------------------------------------------------------------------------
    def music_folders_window(self):
        if self._folders_window is not None:
            return self._folders_window["win"].lift()
        win = self._toplevel("Music folders", "900x360")
        ttk.Label(win, text="musiclib watches these folders while it is open, also from the tray. Songs you add to them show "
                  "up a few seconds after they are copied, and the ones you move or rename keep their plays and playlists. "
                  "It only reads your files, it does not change them.", style="Dim.TLabel", wraplength=870).pack(
                      anchor="w", padx=12, pady=(10, 8))
        bar = ttk.Frame(win)
        bar.pack(side="bottom", fill="x", padx=12, pady=(8, 10))
        columns = (("folder", "Folder", 330, "w"), ("songs", "Files", 70, "e"), ("state", "Now", 150, "w"),
                   ("last", "Last found", 310, "w"))
        tv = ttk.Treeview(win, columns=[c for c, *_ in columns], show="headings", selectmode="browse")
        for c, text, width, anchor in columns:
            tv.heading(c, text=text, anchor=anchor)
            tv.column(c, width=width, anchor=anchor, stretch=c in ("folder", "last"))
        tv.pack(fill="both", expand=True, padx=12)

        def chosen():
            return (tv.selection() or tv.get_children() or (None,))[0]

        def add():
            folder = filedialog.askdirectory(title="Music folder to watch", parent=win)
            if folder:
                self.watch_folder(folder)

        def remove():
            folder = chosen()
            if folder and messagebox.askyesno("Music folders", f"Stop watching {folder}?\n\nIts songs stay in the library, and "
                                              "File > Scan folder... still works.", parent=win):
                self.unwatch_folder(folder)

        def again():
            folder = chosen()
            if folder and not self.busy:
                self.scan(folder, again=True)
            elif folder:
                messagebox.showinfo("Busy", "Another task is still running.", parent=win)

        ttk.Button(bar, text="Add folder...", style="Accent.TButton", command=add).pack(side="left")
        buttons = [ttk.Button(bar, text=text, style="Side.TButton", command=do) for text, do in (
            ("Stop watching", remove), ("Look now", self._look_at_folders), ("Read every file again", again))]
        for b in buttons:
            b.pack(side="left", padx=(6, 0))
        ttk.Button(bar, text="Close", width=9, command=win.destroy).pack(side="right")
        self._folders_window = dict(win=win, tree=tv, buttons=buttons, add=add, remove=remove, again=again)

        def closed(event):
            if event.widget is win:
                self._folders_window = None

        def keep_current():
            if self._folders_window is not None:
                self._fill_folders_window()
                win.after(2000, keep_current)

        win.bind("<Destroy>", closed)
        win.bind("<Escape>", lambda e: win.destroy())
        keep_current()

    def _fill_folders_window(self):
        if self._folders_window is None:
            return
        tv = self._folders_window["tree"]
        rows = {}
        for folder, w in self._watches.items():
            when, songs, last = self._folder_looks.get(folder, (0, 0, ""))
            state = ("not connected" if w.connected is False else "looking..." if not when else
                     "reading new songs..." if folder == self._folder_reading or folder in self._folder_news else "watching")
            rows[folder] = (folder, f"{songs:,}" if when else "", state, last or ("nothing new so far" if when else ""))
        for gone in set(tv.get_children()) - set(rows):
            tv.delete(gone)
        for folder, values in rows.items():
            if not tv.exists(folder):
                tv.insert("", "end", iid=folder, values=values)
            elif tuple(str(v) for v in tv.item(folder, "values")) != values:
                tv.item(folder, values=values)
        for b in self._folders_window["buttons"]:
            b.configure(state="normal" if rows else "disabled")
