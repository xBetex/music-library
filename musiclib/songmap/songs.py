"""The songs that can be on the map: those with a file, without skits and whole mixes."""
import os
from dataclasses import dataclass

SHORTEST, LONGEST = 45, 15 * 60  # seconds


@dataclass(frozen=True)
class Song:
    id: int
    artist: str
    title: str
    album: str
    genre: str
    year: "int | None"
    duration: float
    path: str
    favourite: bool
    plays: int


def on_disk(lib):
    """Favourites first, then the most played, then the rest: if it is stopped half-way, the best known songs are
    done."""
    found = []
    for r in lib.conn.execute(
            "SELECT * FROM tracks WHERE local_path<>'' AND duration BETWEEN ? AND ? "
            "ORDER BY favourite DESC, play_count DESC, id", (SHORTEST, LONGEST)):
        if os.path.exists(r["local_path"]):
            year = str(r["year"] or "")[:4]
            found.append(Song(r["id"], r["artist"] or "", r["title"] or "", r["album"] or "", r["genre"] or "",
                              int(year) if year.isdigit() else None, r["duration"], r["local_path"],
                              bool(r["favourite"]), r["play_count"] or 0))
    return found
