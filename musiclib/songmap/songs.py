"""The songs that can be on the map: those with a file, without skits and whole mixes."""
import heapq
import os
import re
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


def version_of(artist, title):
    """The same for every version of a song: 'Dumb', 'Dumb - 2013 Mix' and 'Dumb (Live)'."""
    plain = lambda text: re.sub(r"\W+", "", text.lower())  # noqa: E731
    return plain(re.split(r"[,/;&]", artist)[0]), plain(re.split(r" [-(\[]|[(\[]", title)[0]) or plain(title)


def similar(near, versions, start, most=50):
    """The songs most like one, the closest first. `near`: of each song its few closest ones, which lead on to theirs, and
    so on outwards: always from `start`, where a walk from each song to the next would end up somewhere else. Of several
    versions of a song only the closest is named."""
    far, edge, done, found, named = {start: 0.0}, [(0.0, start)], set(), [], {versions[start]}
    while edge and len(found) < most:
        steps, i = heapq.heappop(edge)
        if i in done:
            continue
        done.add(i)
        if versions[i] not in named:
            named.add(versions[i])
            found.append(i)
        mine = near[i] or ()
        for place, k in enumerate(mine):
            there = steps + 1 + place / len(mine)  # the last of a list is almost as far as one step more
            if there < far.get(k, float("inf")):
                far[k] = there
                heapq.heappush(edge, (there, k))
    return found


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
