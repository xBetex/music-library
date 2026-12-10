"""Making and changing playlists: yours (new, add, remove, rename, delete), updating imported ones from Spotify or
YouTube, and smart playlists."""
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from .. import files, menus, smart, sync
from .common import SMART, PRESETS, _fmt


class Playlists:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    def _new_menu(self, parent=None, postcommand=None):
        """A menu drawn in the theme's colours (menus.Menu): the same add_* calls as tk.Menu, shown with post()."""
        return menus.Menu(self, lambda: self.p, postcommand=postcommand)

    def _add_menu(self, parent, rows):
        m = self._new_menu(parent)
        names = self.lib.manual_playlists()
        for n in names:
            m.add_command(label=n, command=lambda n=n: self.add_to_playlist(n, rows))
        if names:
            m.add_separator()
        m.add_command(label="New playlist...", command=lambda: self.new_playlist(rows))
        return m

    def _fill_add_menu(self):
        dm = self.add_menu
        dm.delete(0, "end")
        rows = self._selected_rows()
        if not rows:
            return dm.add_command(label="(select songs first)", state="disabled")
        for n in self.lib.manual_playlists():
            dm.add_command(label=n, command=lambda n=n: self.add_to_playlist(n, rows))
        dm.add_separator()
        dm.add_command(label="New playlist...", command=lambda: self.new_playlist(rows))

    def _popup_add_menu(self):
        rows = self._selected_rows()
        if not rows:
            return messagebox.showinfo("Add to playlist", "Select one or more songs first.")
        m = self._add_menu(self, rows)
        m.post(self.winfo_pointerx(), self.winfo_pointery())

    def _tree_menu(self, event):
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        if iid not in self.tree.selection():
            self.tree.selection_set(iid)
        rows = self._selected_rows()
        m = self._new_menu()
        m.add_command(label="Play", accelerator="Enter", command=self.play_selected)
        m.add_command(label="Play next", command=lambda: self._queue_add(rows, "next"))
        m.add_command(label="Add to queue", command=lambda: self._queue_add(rows, "last"))
        m.add_separator()
        m.add_cascade(label="Add to playlist", menu=self._add_menu(m, rows))
        pl = self._playlist_arg()
        if pl and self.lib.is_manual(pl):
            m.add_command(label=f"Remove from '{pl}'", command=lambda: self.remove_from_playlist(rows))
            if self._reorder_state()[0]:
                m.add_command(label="Move up one place", accelerator="Alt+Up", command=lambda: self._nudge(-1))
                m.add_command(label="Move down one place", accelerator="Alt+Down", command=lambda: self._nudge(1))
                m.add_command(label="Move to top", command=lambda: self.move_selected("top"))
                m.add_command(label="Move to bottom", command=lambda: self.move_selected("bottom"))
        m.add_separator()
        m.add_command(label="Open in Spotify / YouTube", command=self.open_song_online)
        m.add_command(label="Copy link(s)", command=self.copy_links)
        m.add_separator()
        todo = [r for r in rows if not r["local_path"]]
        m.add_command(label="Download song" if len(todo) == 1 else f"Download {len(todo)} songs",
                      state="normal" if todo else "disabled", command=lambda: self.download(rows=todo))
        m.post(event.x_root, event.y_root)

    def _ask_name(self, title, initial=""):
        name = simpledialog.askstring(title, "Name:", initialvalue=initial, parent=self)
        return None if name is None else " ".join(name.split())

    def _create_playlist(self, rows=None, show=False):
        name = self._ask_name("New playlist")
        if name is None:
            return
        try:
            self.lib.create_playlist(name, [r["id"] for r in rows or []])
        except ValueError as exc:
            return messagebox.showerror("New playlist", str(exc))
        self.refresh_playlists()
        if show:
            self._open_playlist(name)
        else:
            self.refresh()
        self._show_in_playlists_tab(name)
        self.status.set(f"Created '{name}' with {len(rows)} song(s)" if rows else
                        f"Created '{name}' - select songs and press 'Add selected songs', or drag them onto it")
        return name

    def _show_in_playlists_tab(self, name):
        """Bring the Playlists tab forward with `name` highlighted, ready to receive songs."""
        self.pl_filter.set("")
        self._refresh_pl_list()
        if name in self._pl_names:
            self.pl_list.selection_clear(0, "end")
            self.pl_list.selection_set(self._pl_names.index(name))
            self.pl_list.see(self._pl_names.index(name))
        self.nb.select(1)

    def new_playlist(self, rows=None):
        """A new playlist. The song list stays as it is, so you can pick songs for it right away. Returns its name."""
        return self._create_playlist(rows)

    def _pl_tab_add_selected(self):
        sel = self._pl_tab_selected_all()
        name = sel[0] if len(sel) == 1 else None
        if not name or name not in self._pl_manual:
            return messagebox.showinfo("Add selected songs", "Highlight exactly one of your own playlists (white) in the list first.")
        rows = self._selected_rows()
        if not rows:
            return messagebox.showinfo("Add selected songs", "Select songs in the main list first (Ctrl/Shift for several).")
        self.add_to_playlist(name, rows)

    def add_to_playlist(self, name, rows):
        try:
            n = self.lib.add_to_playlist(name, [r["id"] for r in rows])
        except ValueError as exc:
            return messagebox.showerror("Add to playlist", str(exc))
        self.refresh_playlists()
        self.refresh()
        dup = len(rows) - n
        self.status.set(f"Added {n} song(s) to '{name}'" + (f" ({dup} already in it)" if dup else ""))

    def _my_playlist(self, action):
        pl = self._playlist_arg()
        if pl and self.lib.is_manual(pl):
            return pl
        messagebox.showinfo(action, "Pick one of your own playlists in the Playlist box first.\n\nPlaylists imported "
                            "from Spotify or YouTube mirror the online version, so they cannot be edited here.")
        return None

    def remove_from_playlist(self, rows=None):
        pl = self._my_playlist("Remove from playlist")
        rows = rows if rows is not None else self._selected_rows()
        if not pl or not rows:
            return
        n = self.lib.remove_from_playlist(pl, [r["id"] for r in rows])
        self.refresh_playlists()
        self.refresh()
        self.status.set(f"Removed {n} song(s) from '{pl}' (they stay in your library)")

    def rename_playlist(self, name=None):
        """Rename `name`, else the playlist open in the Playlist box. Returns the new name."""
        pl = name or self._my_playlist("Rename playlist")
        if not pl:
            return None
        new = self._ask_name("Rename playlist", pl)
        if not new or new == pl:
            return None
        try:
            self.lib.rename_playlist(pl, new)
        except ValueError as exc:
            return messagebox.showerror("Rename playlist", str(exc))
        was_open = self.playlist.get() == pl
        self.refresh_playlists()
        if was_open:
            self.playlist.set(new)
        self.refresh()
        return new

    def delete_playlist(self, name=None):
        """Delete `name`, else the playlist open in the Playlist box (after asking). Returns True if it went."""
        pl = name or self._my_playlist("Delete playlist")
        if not pl:
            return False
        n = self.pl_info.get(pl, ("", 0))[1]
        if not messagebox.askyesno("Delete playlist", f"Delete the playlist '{pl}'?\n\nIts {n} song(s) stay in your "
                                   "library.", default="no"):
            return False
        try:
            self.lib.delete_playlist(pl)
        except ValueError as exc:
            messagebox.showerror("Delete playlist", str(exc))
            return False
        self.refresh_playlists()
        self.refresh()
        return True

    def save_shown_as_playlist(self):
        if not self._shown:
            return messagebox.showinfo("Save as playlist", "The list is empty.")
        self._create_playlist(list(self._shown))

    def update_playlist(self, name=None):
        row = self._target_playlist(name)
        if not row:
            return
        name, url, source = row["name"], row["url"], row["source"]
        self.run_bg(f"Fetching '{name}' online",
                    lambda lib, log: sync.fetch_remote(url, source),
                    on_done=lambda res: self._update_dialog(name, url, res))

    def _update_dialog(self, name, url, remote):
        r_name, r_owner, tracks = remote
        d = sync.diff_playlist(self.lib, name, tracks)
        win = self._toplevel(f"Update '{name}'", "900x600")
        head = tk.StringVar()
        ttk.Label(win, textvariable=head, padding=6).pack(fill="x")
        boxes = {}
        for key, title in (("new", "New online (not in library)"), ("gone", "No longer in the online playlist"),
                           ("missing", "In library but no local file")):
            f = ttk.LabelFrame(win, text=title)
            f.pack(fill="both", expand=True, padx=6, pady=3)
            lb = self._listbox(f, height=6)
            lb.pack(fill="both", expand=True)
            boxes[key] = lb

        def fill():
            fmt = lambda t: f"{t['artist']} - {t['title']}" if t["artist"] else t["title"]
            for lb in boxes.values():
                lb.delete(0, "end")
            for t in d["new"]:
                boxes["new"].insert("end", fmt({"artist": t.get("artist", ""), "title": t["title"]}))
            for r in d["gone"]:
                boxes["gone"].insert("end", fmt(r))
            missing = self.lib.tracks(playlist=name, local=False)
            for r in missing:
                boxes["missing"].insert("end", fmt(r))
            for t in d["new"]:  # new ones are missing locally by definition
                boxes["missing"].insert("end", fmt({"artist": t.get("artist", ""), "title": t["title"]}) + "   (new)")
            head.set(f"Online: {d['remote_total']} tracks | In library: {d['library_total']} | "
                     f"New: {len(d['new'])} | Gone: {len(d['gone'])} | Missing locally: {len(missing) + len(d['new'])}")

        fill()
        remove = tk.BooleanVar(value=False)
        ttk.Checkbutton(win, text="Also remove songs that are no longer in the online playlist (songs stay in the library)",
                        variable=remove).pack(anchor="w", padx=8)
        bar = ttk.Frame(win, padding=6)
        bar.pack(fill="x")

        def apply():
            res = sync.apply_diff(self.lib, name, d, remove.get(), url=url, owner=r_owner)
            self.status.set(f"'{name}': added {res['added']}, removed {res['removed']}")
            d["new"], d["gone"] = [], ([] if remove.get() else d["gone"])
            self.refresh_playlists()
            self.refresh()
            fill()

        def scan_folder():
            folder = filedialog.askdirectory(title=f"Folder with the files of '{name}'", parent=win)
            if folder:
                res = files.scan_folder(self.lib, folder, add_orphans=False)
                self.status.set(f"Scanned {res['files']} files, matched {res['matched'] + res['fuzzy']}")
                self.refresh()
                fill()

        def dl_missing():
            apply()
            win.destroy()
            self.playlist.set(name)
            self.download()

        ttk.Button(bar, text="Apply (add new)", command=apply, style="Accent.TButton").pack(side="left", padx=3)
        ttk.Button(bar, text="Compare with folder...", command=scan_folder).pack(side="left", padx=3)
        ttk.Button(bar, text="Apply and download missing...", command=dl_missing).pack(side="left", padx=3)
        ttk.Button(bar, text="Close", command=win.destroy).pack(side="right", padx=3)

    def smart_manager(self):
        win = self._toplevel("Smart playlists", "860x560")
        left = ttk.Frame(win, padding=8)
        left.pack(side="left", fill="y")
        ttk.Label(left, text="Saved", style="Dim.TLabel").pack(anchor="w")
        lb = self._listbox(left, width=28, exportselection=False)
        lb.pack(fill="y", expand=True)
        right = ttk.Frame(win, padding=8)
        right.pack(side="left", fill="both", expand=True)
        name_v, query_v = tk.StringVar(), tk.StringVar()
        ttk.Label(right, text="Name", style="Dim.TLabel").pack(anchor="w")
        ttk.Entry(right, textvariable=name_v).pack(fill="x", pady=(0, 8))
        ttk.Label(right, text="Query   (Help menu explains the terms)", style="Dim.TLabel").pack(anchor="w")
        qe = ttk.Entry(right, textvariable=query_v)
        qe.pack(fill="x")
        ttk.Label(right, text="Start from an example:", style="Dim.TLabel").pack(anchor="w", pady=(8, 2))
        preset = ttk.Combobox(right, state="readonly", values=[f"{n}   →   {q}" for n, q in PRESETS])
        preset.pack(fill="x")
        bar = ttk.Frame(right)
        bar.pack(side="bottom", fill="x", pady=(8, 0))
        result = tk.StringVar()
        ttk.Label(right, textvariable=result, style="Dim.TLabel", wraplength=480, justify="left").pack(anchor="w", pady=8)
        preview = self._listbox(right, height=12)
        preview.pack(fill="both", expand=True)

        def reload(select=None):
            lb.delete(0, "end")
            self._saved = [r["name"] for r in self.lib.smart_playlists()]
            for n in self._saved:
                lb.insert("end", n)
            if select in self._saved:
                lb.selection_set(self._saved.index(select))

        def test(*_):
            preview.delete(0, "end")
            q = query_v.get().strip()
            if not q:
                result.set("")
                return None
            try:
                rows = smart.run(self.lib, q)
            except ValueError as exc:
                result.set(f"✗ {exc}")
                return None
            result.set(f"✓ {len(rows)} track(s) match right now" + (" (first 200 shown)" if len(rows) > 200 else ""))
            for r in rows[:200]:
                preview.insert("end", _fmt(r))
            return rows

        def on_pick(_e=None):
            sel = lb.curselection()
            if sel:
                n = self._saved[sel[0]]
                name_v.set(n)
                query_v.set(self.lib.smart_query(n) or "")
                test()

        def on_preset(_e=None):
            i = preset.current()
            if i >= 0:
                name_v.set(name_v.get() or PRESETS[i][0])
                query_v.set(PRESETS[i][1])
                test()

        def save():
            n, q = name_v.get().strip(), query_v.get().strip()
            if not n or not q:
                return messagebox.showinfo("Smart playlists", "Give it a name and a query.", parent=win)
            if self.lib.playlist_id(n) is not None:
                return messagebox.showinfo("Smart playlists", "A regular playlist already has that name.", parent=win)
            if test() is None and result.get().startswith("✗"):
                return
            self.lib.save_smart(n, q)
            reload(n)
            self._update_playlist_values()
            self.status.set(f"Saved smart playlist '{n}'")

        def delete():
            n = name_v.get().strip()
            if n and self.lib.smart_query(n) and messagebox.askyesno("Delete", f"Delete smart playlist '{n}'?", parent=win):
                self.lib.delete_smart(n)
                name_v.set("")
                query_v.set("")
                reload()
                self._update_playlist_values()
                self.refresh()

        def show():
            n = name_v.get().strip()
            if n and self.lib.smart_query(n):
                self._update_playlist_values()
                self.playlist.set(SMART + n)
                self.refresh()
                win.destroy()

        lb.bind("<<ListboxSelect>>", on_pick)
        preset.bind("<<ComboboxSelected>>", on_preset)
        qe.bind("<Return>", test)
        ttk.Button(bar, text="Test", command=test).pack(side="left", padx=2)
        ttk.Button(bar, text="Save", command=save, style="Accent.TButton").pack(side="left", padx=2)
        ttk.Button(bar, text="Delete", command=delete).pack(side="left", padx=2)
        ttk.Button(bar, text="Show in library", command=show).pack(side="right", padx=2)
        reload()
