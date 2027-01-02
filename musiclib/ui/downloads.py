"""Downloading missing songs with yt-dlp: choosing them, the confirmation, and retrying the ones that failed."""
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .. import download as dl
from .. import smart, updates, youtube_login
from .side_scroll import SideScroll, place_text


def _summary(res):
    text = f"{res[0]:,} song{'s' if res[0] != 1 else ''} downloaded" + (f", {len(res[1]):,} not." if res[1] else ".")
    return text + (" Those are kept in Download > Retry failed downloads..." if res[1] else "")


class Downloads:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    _failed_window = None  # the last one that show_failed opened

    def _ask_dest(self):
        dest = filedialog.askdirectory(title="Download folder", initialdir=self.lib.get_setting("download_dir") or None)
        if dest:
            self.lib.set_setting("download_dir", dest)
        return dest

    def _missing_rows(self):
        """The songs of the shown list to download: those without a file, and those whose file was deleted or moved
        away since (the check that notices those may not have run yet)."""
        sm = self._smart_name()
        if sm:
            try:
                rows = smart.run_named(self.lib, sm)
            except ValueError:
                return []
        else:
            rows = self.lib.tracks(playlist=self._playlist_arg())
        return [r for r in rows if dl.is_missing(r)]

    def choose_tracks(self, rows, preselect=(), title="Choose songs to download", groups=None, header=None,
                      extra=(), exact=False, sign_in=False):
        """Modal list of `rows` where the user ticks the songs to keep; returns the chosen rows in list order,
        or None when the dialog is cancelled. `preselect` is a set of track ids that start selected (all when empty,
        unless `exact`). `groups` ({track id: playlist name}) adds a Folder / playlist column, and `extra` more
        columns as (heading, {track id: text}, width); `header` replaces the instruction line.
        `sign_in` adds a button for the YouTube sign-in."""
        extra = ([("Folder / playlist", groups, 190)] if groups else []) + list(extra)
        win = self._toplevel(title, "680x520" if len(extra) < 2 else "960x520")
        win.grab_set()
        ttk.Label(win, text=(header + " " if header else "") + "Click songs to select them (Ctrl/Shift for several). "
                  "Only the selected ones are downloaded.", style="Dim.TLabel",
                  wraplength=640 if len(extra) < 2 else 920).pack(anchor="w", padx=12, pady=(10, 4))
        body = ttk.Frame(win)
        body.pack(fill="both", expand=True, padx=12, pady=4)
        cols = ("artist", "title") + tuple(f"extra{n}" for n in range(len(extra)))
        tv = ttk.Treeview(body, columns=cols, show="headings", selectmode="extended")
        tv.heading("artist", text="Artist")
        tv.heading("title", text="Title")
        tv.column("artist", width=170 if extra else 200)
        tv.column("title", width=270 if extra else 360)
        for n, (heading, _, width) in enumerate(extra):
            tv.heading(f"extra{n}", text=heading)
            tv.column(f"extra{n}", width=width)
        sb = SideScroll(body, tv.yview, lambda: self.p, lambda: place_text(
            tv.yview(), len(rows), lambda i: rows[i]["artist"] or rows[i]["title"]))
        tv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        tv.pack(side="left", fill="both", expand=True)
        for r in rows:
            tv.insert("", "end", iid=str(r["id"]), values=(r["artist"] or "", r["title"]) + tuple(
                texts.get(r["id"], "") for _, texts, _ in extra))
        keep = [str(i) for i in preselect if tv.exists(str(i))]
        if not keep and not exact:
            keep = list(tv.get_children())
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
        if sign_in:
            ttk.Button(bar, text="YouTube sign-in...", style="Side.TButton", command=self.youtube_sign_in).pack(side="right", padx=6)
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
        self._run_download("Downloading", rows, lambda rows: lambda lib, job: dl.download_missing(
            lib, dest, progress=job, failed_log=self.failed_log, rows=rows, on_count=job.count, cancel=job.cancel))

    def download_shown(self):
        """The button that counts the songs without a file among those shown: choose which of them to download."""
        rows = [r for r in self._shown if dl.is_missing(r)]
        picked = {str(r["id"]) for r in rows} & set(self.tree.selection())
        rows = self.choose_tracks(rows, picked) if rows else None
        if rows:
            self.download(rows)

    def _run_download(self, label, rows, make, say=_summary, on_done=None, then=None):
        """Download these songs as the background task: make(rows) gives the fn(lib, job) that does it and returns (ok,
        failed list, ...). At the end `on_done` gets that, and what `say` makes of it is shown, with the songs that
        failed and a way to try them again. An old yt-dlp is updated first, if you say so. `then` goes on from there, unless
        it was cancelled: that is no time for a message to click away."""
        fn, update = make(rows), self._offer_ytdlp_update()

        def work(lib, job):
            note = ""
            if update:
                job("Updating yt-dlp first...")
                try:
                    updates.update()
                except Exception as exc:  # no internet, no pip: the old one may do
                    note = f"\n\n{exc}"
            res = fn(lib, job)
            if any("403" in e["error"] for e in res[1]):
                note += ("\n\nYouTube refused some of them (403): a newer yt-dlp usually fixes that "
                         "(Download > Update yt-dlp).")
            return res, note

        def finished(answer):
            res, note = answer
            if on_done:
                on_done(res)
            cancelled = self._job.cancel.is_set()
            text = say(res) + note + ("\n\nCancelled before it finished." if cancelled else "")
            go_on = None if cancelled or not res[0] else then or self._after_download(rows)
            if res[1]:
                names = {(f["artist"], f["title"]) for f in res[1]}
                left = [r for r in rows if (r["artist"], r["title"]) in names]
                self.show_failed(text, res[1], lambda: self._run_download(label, left, make, say, on_done, then))
            elif not go_on:
                return messagebox.showinfo(label, text)
            if go_on:
                go_on()
            return None

        self.run_bg(label, work, on_done=finished, cancellable=True)

    def show_failed(self, text, failed, again):
        """The songs that were not downloaded and why, to copy or to try again; with the YouTube sign-in when it asks for one."""
        asks = sum(youtube_login.asks(f["error"]) for f in failed)
        deno = 0 if updates.deno() else sum(dl.needs_deno(f["error"]) for f in failed)
        win = self._toplevel("Songs not downloaded", "880x440")
        ttk.Label(win, text=text, wraplength=850).pack(anchor="w", padx=12, pady=(12, 6))
        if asks:
            has = youtube_login.ready(youtube_login.attempt(youtube_login.choice(self.lib)))
            ttk.Label(win, style="Dim.TLabel", wraplength=850, text=(
                f"YouTube asks for a sign-in for {asks} of them. " + (
                    "musiclib has your sign-in now, so try them again. If YouTube goes on asking, it wants a pause: try again "
                    "in a few hours." if has else "Sign in to YouTube once, in Firefox, and musiclib uses that when it has "
                    "to. Trying again may do too: YouTube does not refuse the same song every time."))).pack(anchor="w", padx=12, pady=(0, 6))
        if deno:
            ttk.Label(win, style="Dim.TLabel", wraplength=850, text=(
                f"YouTube wants a sign-in for {deno} of them. musiclib has yours, but downloading with it needs a helper program, "
                "Deno. Trying again without it may do too: YouTube does not refuse the same song every time.")).pack(
                    anchor="w", padx=12, pady=(0, 6))
        bar = ttk.Frame(win)
        bar.pack(side="bottom", fill="x", padx=12, pady=(6, 12))
        body = ttk.Frame(win)
        body.pack(fill="both", expand=True, padx=12)
        tv = ttk.Treeview(body, columns=("artist", "title", "why"), show="headings", selectmode="extended")
        for c, heading, width in (("artist", "Artist", 200), ("title", "Title", 250), ("why", "Why", 380)):
            tv.heading(c, text=heading, anchor="w")
            tv.column(c, width=width, stretch=c != "artist")
        sb = SideScroll(body, tv.yview, lambda: self.p, lambda: place_text(
            tv.yview(), len(failed), lambda i: failed[i]["artist"] or failed[i]["title"]))
        tv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        tv.pack(side="left", fill="both", expand=True)
        for n, f in enumerate(failed):
            tv.insert("", "end", iid=str(n), values=(f["artist"] or "", f["title"], dl.failure_reason(f["error"])))

        def copy(_e=None):
            picked = [failed[int(i)] for i in tv.selection() or tv.get_children()]
            self.clipboard_clear()
            self.clipboard_append("\n".join(
                f"{f['artist']} - {f['title']}: {dl.failure_reason(f['error'])}" for f in picked))
            self.status.set(f"Copied {len(picked)} line(s)")

        def try_again():
            if self.busy:
                return messagebox.showinfo("Busy", "Another task is still running.", parent=win)
            win.destroy()
            again()

        def sign_in():
            win.destroy()
            self.youtube_sign_in(again, len(failed))

        def get_deno():
            def after():
                if win.winfo_exists():
                    win.destroy()
                again()

            self.get_deno(after, win)

        if deno:
            ttk.Button(bar, text="Get Deno...", style="Accent.TButton", command=get_deno).pack(side="left", padx=(0, 6))
        if asks and not has:
            ttk.Button(bar, text="Sign in to YouTube...", style="Accent.TButton", command=sign_in).pack(side="left", padx=(0, 6))
        ttk.Button(bar, text="Try them again" if len(failed) > 1 else "Try it again", command=try_again,
                   style="Side.TButton" if deno or asks and not has else "Accent.TButton").pack(side="left")
        ttk.Button(bar, text="Copy the list", style="Side.TButton", command=copy).pack(side="left", padx=6)
        ttk.Button(bar, text="Close", width=9, command=win.destroy).pack(side="right")
        tv.bind("<Control-c>", copy)
        win.bind("<Escape>", lambda e: win.destroy())
        self._failed_window = dict(win=win, tree=tv, copy=copy, again=try_again, sign_in=sign_in if asks and not has else None,
                                   get_deno=get_deno if deno else None)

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
        self._run_download("Downloading playlists", rows, lambda rows: lambda lib, job: dl.download_playlists(
            lib, dest, names, rows=rows, progress=job, failed_log=self.failed_log, on_count=job.count, cancel=job.cancel))

    def retry_failed(self):
        """Choose which of the songs that failed to download to try again. The list says where each one is and why it
        failed; the songs of the list shown (a playlist or smart playlist) start selected, or all of them when every
        song is shown. The failure list is the whole library's, kept until a song gets its file."""
        todo, _ = dl.failed_rows(self.lib, self.failed_log)
        if not todo:
            return messagebox.showinfo("Retry", "No failed downloads are waiting: every song that failed has a file "
                                       "now (or is no longer in the library).")
        rows = [r for r, _ in todo]
        why = {r["id"]: dl.failure_reason(e.get("error")) for r, e in todo}
        where = {r["id"]: ", ".join(n for n, _ in self.membership.get(r["id"], [])) or "-" for r in rows}
        shown = self._smart_name() or self._playlist_arg()
        header = f"{len(rows)} song(s) failed to download before."
        pre = ()
        if shown:
            try:
                ids = {r["id"] for r in (smart.run_named(self.lib, shown) if self._smart_name()
                                         else self.lib.tracks(playlist=shown))}
            except ValueError:
                ids = set()
            pre = [r["id"] for r in rows if r["id"] in ids]
            header += (f" {len(pre)} of them are in '{shown}' and start selected." if pre else
                       f" None of them is in '{shown}'; select the ones to try again.")
        chosen = self.choose_tracks(rows, pre, title="Retry failed downloads", header=header, exact=bool(shown),
                                    sign_in=any(youtube_login.asks(e.get("error")) for _, e in todo),
                                    extra=[("Playlist", where, 180), ("Why it failed", why, 280)])
        if not chosen:
            return
        dest = self._ask_dest()
        if not dest or not self._confirm_download(len(chosen), dest):
            return
        self._run_download("Retrying downloads", chosen, lambda rows: lambda lib, job: dl.retry_failed(
            lib, dest, self.failed_log, progress=job, on_count=job.count, cancel=job.cancel, only={r["id"] for r in rows}))
