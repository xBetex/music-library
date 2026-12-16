"""Favourites: songs marked with a heart, from the song menu, the player bar or Ctrl+D. The heart shows before the title
in the song list, and the smart playlist "Favourites" (made with the first one) lists them."""
import tkinter as tk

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
        if self._smart_name():
            self.refresh()
        else:
            self._refresh_page()
        n = f"{len(ids)} songs" if len(ids) > 1 else f"'{rows[0]['title']}'"
        self.status.set(f"{HEART} {n} added to your favourites" + (
            f": the smart playlist '{LIST}' has them all" if listed else "") if on else f"{n} removed from your favourites")

    def _make_favourites_list(self):
        """The smart playlist that lists them, with the first favourite. Once: it stays deleted if you delete it. True
        if it was made now."""
        if self.lib.get_setting("favourites_list") or self.lib.smart_query(LIST) or self.lib.playlist_id(LIST) is not None:
            return False
        self.lib.save_smart(LIST, "favourite")
        self.lib.set_setting("favourites_list", "1")
        self._update_playlist_values()
        return True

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

    def _favourite_key(self, event):
        """Ctrl+D: the songs selected in the song list, or else the one playing."""
        if isinstance(event.widget, tk.Text):
            return None
        rows = self._selected_rows() if self.view.get() == "songs" else []
        self.toggle_favourite(rows or [r for r in [self.player.current] if r is not None])
        return "break"
