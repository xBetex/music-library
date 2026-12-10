"""Downloading missing songs with yt-dlp: choosing them, the confirmation, and retrying the ones that failed."""
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .. import download as dl
from .. import smart


class Downloads:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    def _ask_dest(self):
        dest = filedialog.askdirectory(title="Download folder", initialdir=self.lib.get_setting("download_dir") or None)
        if dest:
            self.lib.set_setting("download_dir", dest)
        return dest

    def _missing_rows(self):
        sm = self._smart_name()
        if sm:
            try:
                return [r for r in smart.run_named(self.lib, sm) if not r["local_path"]]
            except ValueError:
                return []
        return self.lib.tracks(playlist=self._playlist_arg(), local=False)

    def choose_tracks(self, rows, preselect=(), title="Choose songs to download", groups=None, header=None):
        """Modal list of `rows` where the user ticks the songs to keep; returns the chosen rows in list order,
        or None when the dialog is cancelled. `preselect` is a set of track ids that start selected (all when empty).
        `groups` ({track id: playlist name}) adds a Playlist column; `header` replaces the instruction line."""
        win = self._toplevel(title, "680x520")
        win.grab_set()
        ttk.Label(win, text=(header + " " if header else "") + "Click songs to select them (Ctrl/Shift for several). "
                  "Only the selected ones are downloaded.", style="Dim.TLabel", wraplength=640).pack(anchor="w", padx=12, pady=(10, 4))
        body = ttk.Frame(win)
        body.pack(fill="both", expand=True, padx=12, pady=4)
        cols = ("artist", "title", "playlist") if groups else ("artist", "title")
        tv = ttk.Treeview(body, columns=cols, show="headings", selectmode="extended")
        tv.heading("artist", text="Artist")
        tv.heading("title", text="Title")
        tv.column("artist", width=170 if groups else 200)
        tv.column("title", width=270 if groups else 360)
        if groups:
            tv.heading("playlist", text="Folder / playlist")
            tv.column("playlist", width=190)
        sb = ttk.Scrollbar(body, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        tv.pack(side="left", fill="both", expand=True)
        for r in rows:
            tv.insert("", "end", iid=str(r["id"]), values=(r["artist"] or "", r["title"]) + ((groups.get(r["id"], ""),) if groups else ()))
        keep = [str(i) for i in preselect if tv.exists(str(i))] or list(tv.get_children())
        tv.selection_set(keep)
        if keep:
            tv.see(keep[0])
        count = tk.StringVar()
        result = {"rows": None}

        def update(_e=None):
            count.set(f"{len(tv.selection())} of {len(rows)} selected")
            go.configure(state="normal" if tv.selection() else "disabled")

        def ok():
            sel = set(tv.selection())
            result["rows"] = [r for r in rows if str(r["id"]) in sel]
            win.destroy()

        bar = ttk.Frame(win)
        bar.pack(fill="x", padx=12, pady=(4, 10))
        ttk.Button(bar, text="Select all", style="Side.TButton",
                   command=lambda: (tv.selection_set(tv.get_children()), update())).pack(side="left")
        ttk.Button(bar, text="Select none", style="Side.TButton",
                   command=lambda: (tv.selection_set(()), update())).pack(side="left", padx=6)
        ttk.Label(bar, textvariable=count, style="Dim.TLabel").pack(side="left", padx=10)
        ttk.Button(bar, text="Cancel", width=9, command=win.destroy).pack(side="right")
        go = ttk.Button(bar, text="Download", width=12, style="Accent.TButton", command=ok)
        go.pack(side="right", padx=6)
        tv.bind("<<TreeviewSelect>>", update)
        win.bind("<Escape>", lambda e: win.destroy())
        update()
        win.choose = dict(tree=tv, ok=ok)   # lets tests drive the dialog
        self._last_chooser = win
        self.wait_window(win)
        return result["rows"]

    def download(self, rows=None):
        """Download missing songs. Without `rows` (menu / button) a chooser lists what is missing in the shown
        playlist; with `rows` (right-click on songs) exactly those are downloaded after a confirmation."""
        if rows is None:
            rows = self._missing_rows()
            if not rows:
                return messagebox.showinfo("Download", "Nothing is missing for this selection.")
            have = {str(r["id"]) for r in rows}
            pre = [i for i in self.tree.selection() if i in have]   # songs highlighted in the main list start ticked
            rows = self.choose_tracks(rows, pre)
        if not rows:
            return
        dest = self._ask_dest()
        if not dest:
            return
        if not self._confirm_download(len(rows), dest):
            return
        self.run_bg("Downloading", lambda lib, job: "ok %d, failed %d%s" % (
            lambda r: (r[0], len(r[1]), "\nFailures are saved - use Retry failed downloads." if r[1] else ""))(
            dl.download_missing(lib, dest, progress=job, failed_log=self.failed_log, rows=rows,
                                on_count=job.count, cancel=job.cancel)), cancellable=True)

    def _confirm_download(self, n, dest, folders=0):
        """Ask before downloading `n` songs; a big batch gets a stronger warning that defaults to No."""
        where = f"into {folders} folders (one per playlist) under\n{dest}" if folders else f"into\n{dest}"
        if n <= dl.LARGE_DOWNLOAD:
            return messagebox.askyesno("Download", f"Download {n} selected track(s) as tagged mp3 {where}?")
        gb = n * 6 / 1024
        return messagebox.askyesno(
            "Large download",
            f"This will download {n} songs {where}.\n\n"
            f"That can take hours and roughly {gb:.0f} GB of disk space (about 6 MB per song). You can Cancel from the "
            f"status bar at any time; what has finished is kept and the rest can be resumed later.\n\nStart it?",
            icon="warning", default="no")

    def download_playlists(self, names):
        """Mass download: the missing songs of several playlists, each playlist in its own folder."""
        names = list(names)
        if not names:
            return messagebox.showinfo("Download playlists", "Highlight playlists in the Playlists tab first "
                                       "(Ctrl/Shift-click for several).")
        plan = dl.plan_playlists(self.lib, names)
        rows = [r for n in names for r in plan[n]]
        if not rows:
            return messagebox.showinfo("Download playlists", "Nothing is missing in these playlists.")
        groups = {r["id"]: n for n in names for r in plan[n]}
        used = len({n for n in names if plan[n]})
        rows = self.choose_tracks(rows, title="Download playlists", groups=groups,
                                  header=f"{len(rows)} missing songs in {used} playlist(s); each playlist gets its own "
                                         "folder (a song that is in two of them is downloaded once, into the first).")
        if not rows:
            return
        dest = self._ask_dest()
        if not dest:
            return
        chosen = {r["id"] for r in rows}
        folders = len({n for n in names if any(r["id"] in chosen for r in plan[n])})
        if not self._confirm_download(len(rows), dest, folders):
            return
        self.run_bg("Downloading playlists", lambda lib, job: "ok %d, failed %d%s" % (
            lambda r: (r[0], len(r[1]), "\nFailures are saved - use Retry failed downloads." if r[1] else ""))(
            dl.download_playlists(lib, dest, names, rows=rows, progress=job, failed_log=self.failed_log,
                                  on_count=job.count, cancel=job.cancel)), cancellable=True)

    def retry_failed(self):
        entries = dl.load_failed(self.failed_log)
        if not entries:
            return messagebox.showinfo("Retry", "No failed downloads are recorded.")
        dest = self._ask_dest()
        if not dest:
            return
        self.run_bg("Retrying downloads", lambda lib, job: "ok %d, still failing %d" % (
            lambda r: (r[0], len(r[1])))(dl.retry_failed(lib, dest, self.failed_log, progress=job,
                                                         on_count=job.count, cancel=job.cancel)), cancellable=True)
