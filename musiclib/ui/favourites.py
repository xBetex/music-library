"""Favourites: songs marked with a heart, from the song menu, the player bar or Ctrl+D. The heart shows before the title
in the song list. The Favourites page is the song list with only them, and the smart playlist "Favourites" (made with the
first one) is for what works on playlists: exporting, sending to Discord, the Playlists page."""
import tkinter as tk
from tkinter import ttk

HEART, HOLLOW = "♥", "♡"
LIST = "Favourites"


class Favourites:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    def toggle_favourite(self, rows):
        """Mark these songs, or unmark them if every one of them is marked already."""
        ids = [r["id"] for r in rows]
        if not ids:
            return self.status.set("Select songs, or play one, to mark them as favourites")
        on = not self._favourites.issuperset(ids)
        self.lib.set_favourite(ids, on)
        self._favourites = self.lib.favourites()
        for r in rows:
            if self.tree.exists(str(r["id"])):
                self.tree.set(str(r["id"]), "title", self._title(r))
        self._show_heart()
        listed = on and self._make_favourites_list()
        self._base = None  # a smart playlist may choose by favourite
        if self._smart_name() or self._on_favourites:
            self.refresh()
        else:
            self._refresh_page()
        n = f"{len(ids)} songs" if len(ids) > 1 else f"'{rows[0]['title']}'"
        self.status.set(f"{HEART} {n} added to your favourites" + (
            f": the {LIST} page has them all" if listed else "") if on else f"{n} removed from your favourites")

    def _make_favourites_list(self):
        """The smart playlist that lists them, with the first favourite. Once: it stays deleted if you delete it. True
        if it was made now."""
        if self.lib.get_setting("favourites_list") or self.lib.smart_query(LIST) or self.lib.playlist_id(LIST) is not None:
            return False
        self.lib.save_smart(LIST, "favourite")
        self.lib.set_setting("favourites_list", "1")
        self._update_playlist_values()
        return True

    # ---- the Favourites page ----
    def _swap_filters(self, to_favourites):
        """Songs and Favourites show the same list but each has its own filters, search and sort: put away those of the
        page left and bring back those of the page opened. False if it is the same page."""
        if to_favourites == self._on_favourites:
            return False
        left = {"owner": self.owner.get(), "playlist": self.playlist.get(), "show": self.show.get(),
                "search": self.search.get(), "group": self._group, "sort": (self._sort, getattr(self, "_sort_for", None))}
        new = self._other_filters or {"owner": "(all)", "playlist": "(all)", "show": "all", "search": "", "group": None,
                                      "sort": (("artist", False), ("(all)", None))}
        self._on_favourites, self._other_filters = to_favourites, left
        self.owner.set(new["owner"] if new["owner"] in self.owner_box["values"] else "(all)")
        self.playlist.set(new["playlist"])
        self._update_playlist_values()  # back to (all) if that playlist is gone
        self.show.set(new["show"])
        self.search.set(new["search"])
        self._group = new["group"]
        self._sort, self._sort_for = new["sort"]
        return True

    def _songs_filters(self):
        """(playlist, owner) chosen on the Songs page, whichever page is showing: kept for the next start."""
        f = self._other_filters if self._on_favourites else None
        return (f["playlist"], f["owner"]) if f else (self.playlist.get(), self.owner.get())

    def _favourites_hint(self):
        """How to add favourites, on the page of them while there are none."""
        if not hasattr(self, "_no_favourites"):
            self._no_favourites = ttk.Label(self.tree, style="CardDim.TLabel", justify="center", text=(
                f"{HOLLOW}  No favourites yet\n\nSelect songs and press Ctrl+D, or click the heart in the player bar"))
        if self._on_favourites and not self._favourites:
            self._no_favourites.place(relx=.5, rely=.4, anchor="center")
        else:
            self._no_favourites.place_forget()

    def _title(self, row):
        return f"{HEART} {row['title']}" if row["id"] in self._favourites else row["title"]

    def _favourite_playing(self):
        if self.player.current is not None:
            self.toggle_favourite([self.player.current])

    def _show_heart(self):
        """The heart in the player bar: full when the song playing is a favourite."""
        row = self.player.current
        self.heart_btn.configure(text=HEART if row is not None and row["id"] in self._favourites else HOLLOW,
                                 state="disabled" if row is None else "normal")
        self._mini_follow()

    def _favourite_key(self, event):
        """Ctrl+D: the songs selected in the song list, or else the one playing."""
        if isinstance(event.widget, tk.Text):
            return None
        rows = self._selected_rows() if self.view.get() in ("songs", "favourites") and not self.mini else []
        self.toggle_favourite(rows or [r for r in [self.player.current] if r is not None])
        return "break"
