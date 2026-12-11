"""Keeping the library in order: imports, folder scans, relinking, duplicates, fingerprints, tags and the stats
dashboard."""
import sqlite3
import tempfile
import threading
import time
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from .. import dedupe as dd
from .. import files, importers, stats, tags
from .common import FILE_CHECK_EVERY, _fmt, _import_summary


class LibraryTools:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    def import_url(self, kind):
        url = simpledialog.askstring("Import", f"Paste a public {kind.title()} playlist URL:")
        if url:
            fn = importers.import_spotify if kind == "spotify" else importers.import_youtube
            self.run_bg(f"Importing {kind}", lambda lib, log: _import_summary(fn(lib, url.strip()), kind))

    def import_profile(self):
        text = simpledialog.askstring(
            "Import Spotify profile",
            "Paste one or more Spotify profile links (open.spotify.com/user/...), separated by spaces.\n"
            "Every public playlist the profile page lists is imported (usually about 10 per profile):")
        urls = [u for u in (text or "").replace(",", " ").split() if u]
        if not urls:
            return
        bad = [u for u in urls if "open.spotify.com/user/" not in u]
        if bad:
            return messagebox.showerror("Import Spotify profile", f"Not a Spotify profile link:\n{bad[0]}")

        def work(lib, job):
            lines, cancelled = [], job.cancel.is_set
            for u in urls:
                if cancelled():
                    break
                r = importers.import_spotify_profile(lib, u, on_count=job.count, cancel=job.cancel, log=job)
                note = f", {r['total'] - r['listed']} not shown by Spotify" if r["total"] > r["listed"] else ""
                lines.append(f"{r['owner'] or u}: {len(r['imported'])} playlists, {r['tracks']} tracks"
                             f"{', %d failed' % len(r['failed']) if r['failed'] else ''}{note}")
            return "\n".join(lines)

        self.run_bg("Importing profile", work, cancellable=True)

    def import_json(self):
        paths = filedialog.askopenfilenames(title="Old playlist JSON files", filetypes=[("JSON", "*.json")])
        if paths:
            self.run_bg("Importing JSON", lambda lib, log: [importers.import_legacy_json(lib, p) for p in paths])

    def scan(self):
        folder = filedialog.askdirectory(title="Music folder to scan")
        if folder:
            self.run_bg("Scanning", lambda lib, job: files.scan_folder(lib, folder, on_count=job.count, cancel=job.cancel),
                        cancellable=True)

    # ---- files deleted or moved away outside musiclib --------------------------------------------------------
    def _check_files_soon(self, event=None):
        """Look, on a thread of its own, for songs whose file was deleted or moved away: at start, when the window
        comes back to the front (after deleting files in Explorer, say; at most every FILE_CHECK_EVERY seconds) and
        when a song can't be played for want of its file. Those songs become missing (_files_gone)."""
        now = time.monotonic()
        if now < self._files_checked_at + FILE_CHECK_EVERY:
            return
        if self._files_checking:  # a look began before this was asked for (files may have gone since): look again
            self._files_again = True
            return
        self._files_checking, self._files_checked_at = True, now
        paths = files.local_paths(self.lib)
        threading.Thread(target=lambda: self.q.put(("gone", files.gone_files(paths))), daemon=True).start()

    def _files_gone(self, gone):
        """The check found these {track id: file} gone: forget the files, so the Local column, the Missing filter and
        Download missing see those songs as missing. Songs on a drive that is not connected are never among them."""
        self._files_checking = False
        if self._files_again:
            self._files_again, self._files_checked_at = False, 0.0
            self.after_idle(self._check_files_soon)
        if not gone:
            return
        if self.busy:  # a background task is writing to the library: once it is done
            return self.after(5000, lambda: self._files_gone(gone))
        try:
            n = files.forget_files(self.lib, gone)
        except sqlite3.Error:
            return self.after(5000, lambda: self._files_gone(gone))
        if n:
            self._base = None
            self.refresh_playlists()
            self.refresh()
            if self.view.get() == "playlists":
                self.pl_page.refresh()
            self.status.set(f"{n} song(s) lost their file (deleted or moved): they show as missing now, and "
                            "Download > Download missing can get them again.")

    def prune(self):
        self.run_bg("Pruning", lambda lib, log: f"Forgot {files.prune_missing_files(lib)} deleted file(s).")

    def relink(self):
        found = files.find_relinks(self.lib)
        if not found:
            return messagebox.showinfo("Relink", "No loose files need relinking.")
        shown = [f"{(o['artist'] + ' - ') if o['artist'] else ''}{o['title']}   ->   {t['artist']} - {t['title']}"
                 for o, t, _ in found[:12]]
        more = f"\n...and {len(found) - 12} more" if len(found) > 12 else ""
        if messagebox.askyesno("Relink", f"{len(found)} downloaded/scanned file(s) are really tracks already in "
                               "your library but were added as separate entries. Merge them (the file, play "
                               "count and playlists move onto the library track)?\n\n" + "\n".join(shown) + more):
            n = files.apply_relinks(self.lib, found)
            self.refresh()
            self.status.set(f"Relinked {n} track(s).")

    def dedupe(self):
        groups = dd.find_duplicates(self.lib)
        if not groups:
            return messagebox.showinfo("Duplicates", "No near-duplicates found.")
        self._dedupe_dialog(groups, "by name")

    def dedupe_audio(self):
        from . import fingerprint

        if not fingerprint.fpcalc_path():
            return self._need_fpcalc()
        self.run_bg("Comparing audio fingerprints", lambda lib, log: fingerprint.find_audio_duplicates(lib),
                    on_done=lambda groups: self._dedupe_dialog(groups, "by audio", show_path=True)
                    if groups else messagebox.showinfo("Duplicates", "No audio duplicates among fingerprinted files.\n"
                                                       "(Run Library > Fingerprint local files first.)"))

    def _need_fpcalc(self):
        messagebox.showinfo("Chromaprint needed",
                            "Audio fingerprints need the free 'fpcalc' tool.\n\n1. Download Chromaprint from "
                            "https://acoustid.org/chromaprint\n2. Put fpcalc.exe on your PATH (or set MUSICLIB_FPCALC)\n"
                            "3. Restart the app.")

    def fingerprint_files(self):
        from . import fingerprint

        if not fingerprint.fpcalc_path():
            return self._need_fpcalc()
        self.run_bg("Fingerprinting local files (can take a long time)",
                    lambda lib, job: "Fingerprinted %d, failed %d" % fingerprint.fingerprint_library(
                        lib, progress=job, on_count=job.count, cancel=job.cancel), cancellable=True)

    def _dedupe_dialog(self, groups, how, show_path=False):
        win = self._toplevel(f"{len(groups)} duplicate groups ({how})", "960x520")
        lb = self._listbox(win, selectmode="extended")
        for g in groups:
            lb.insert("end", " | ".join(_fmt(r) + (f" [{r['local_path']}]" if show_path else "") for r in g))
        lb.pack(fill="both", expand=True)
        ttk.Label(win, text="Select groups to merge (none selected = cancel). Review: different songs can look alike.",
                  padding=6).pack()

        def apply():
            chosen = [groups[i] for i in lb.curselection()]
            if chosen:
                n = dd.merge_duplicates(self.lib, chosen)
                messagebox.showinfo("Merged", f"Removed {n} duplicate track(s).", parent=win)
                self.refresh_playlists()
                self.refresh()
            win.destroy()

        ttk.Button(win, text="Merge selected", command=apply, style="Accent.TButton").pack(pady=6)

    def tag_files(self):
        pl = self._playlist_arg()
        self.run_bg("Checking tags", lambda lib, log: len(tags.tag_library(lib, pl)[0]),
                    on_done=lambda n: self._tag_confirm(n, pl))

    def _tag_confirm(self, n, pl):
        if not n:
            return messagebox.showinfo("Tags", "All local files already have artist and title tags.")
        if messagebox.askyesno("Write tags", f"{n} file(s) have an empty artist/title tag.\n"
                                             "Fill them in from the library (existing tags are kept)?"):
            self.run_bg("Writing tags", lambda lib, job: "Tagged %d file(s)." % len(
                tags.tag_library(lib, pl, apply=True, progress=job, on_count=job.count, cancel=job.cancel)[1]),
                cancellable=True)

    def show_stats(self):
        out = Path(tempfile.gettempdir()) / "musiclib_dashboard.html"
        stats.write_html(self.lib, out)
        webbrowser.open(out.as_uri())
        self.status.set(f"Dashboard written to {out}")
