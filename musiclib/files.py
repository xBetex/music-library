import os
from collections import defaultdict
from pathlib import Path

from rapidfuzz import fuzz

from .dedupe import _digits, _duration_verdict
from .normalize import clean_title, norm, split_filename, strip_video_id, track_key

AUDIO_EXT = {".mp3", ".m4a", ".flac", ".ogg", ".opus", ".wav", ".wma", ".aac"}


def read_tags(path: Path):
    """(artist, title, duration) from tags, falling back to 'Artist - Title' filenames."""
    artist = title = ""
    duration = None
    try:
        import mutagen

        f = mutagen.File(path, easy=True)
        if f is not None:
            artist = (f.get("artist") or [""])[0]
            title = (f.get("title") or [""])[0]
            duration = getattr(f.info, "length", None)
    except Exception:
        pass
    if not title:
        artist2, title = split_filename(path.stem)
        artist = artist or artist2
    else:
        title = strip_video_id(title)
    return artist, clean_title(artist, title), duration


def _name(artist, title):
    return f"{norm(artist)} {norm(title)}".strip()


class _Pending:
    """Tracks that still lack a file, indexed for fuzzy matching.

    With an artist, only tracks whose artist starts like it are compared. A file without an artist
    (no tags, no 'Artist - ' in the name) is compared against everything, because the artist may be
    hiding inside the title ('alt-J (Delta) Breezeblocks')."""

    def __init__(self, rows):
        self.by_prefix = defaultdict(list)
        self.everything = []
        for r in rows:
            entry = (r, _name(r["artist"], r["title"]))
            self.by_prefix[norm(r["artist"])[:3]].append(entry)
            self.everything.append(entry)

    def best(self, artist, title, duration, cutoff):
        """(row, score) of the best acceptable candidate, else (None, 0)."""
        name = _name(artist, title)
        pool = self.by_prefix.get(norm(artist)[:3], []) if norm(artist) else self.everything
        want = _digits(name)
        best, best_score = None, 0
        for cand, cname in pool:
            s = fuzz.token_sort_ratio(name, cname)
            if s <= best_score or s < cutoff:
                continue
            if _digits(cname) != want:  # Part 1 / Part 2, Live, remix...: different songs
                continue
            if _duration_verdict(duration, cand["duration"]) == "different":
                continue
            best, best_score = cand, s
        return best, best_score

    def remove(self, row):
        for lst in (self.by_prefix.get(norm(row["artist"])[:3], []), self.everything):
            for i, (r, _) in enumerate(lst):
                if r["id"] == row["id"]:
                    del lst[i]
                    break


def scan_folder(lib, root, fuzzy=90, add_orphans=True, on_count=None, cancel=None) -> dict:
    """Link audio files under root to library tracks. Unmatched files become local-only tracks.
    on_count(done, total) reports progress; set `cancel` (an Event) to stop early (what was done is kept)."""
    root = Path(root)
    files = [Path(d) / f for d, _, fs in os.walk(root) for f in fs if Path(f).suffix.lower() in AUDIO_EXT]
    pending = _Pending(lib.conn.execute("SELECT id,artist,title,duration FROM tracks WHERE local_path IS NULL"))
    summary = {"files": len(files), "matched": 0, "fuzzy": 0, "orphans": 0}
    with lib.tx():
        for n, p in enumerate(files, 1):
            if cancel is not None and cancel.is_set():
                summary["cancelled"] = True
                break
            if on_count:
                on_count(n - 1, len(files))
            artist, title, dur = read_tags(p)
            if not title:
                continue
            key = track_key(artist, title)
            row = lib.conn.execute("SELECT id FROM tracks WHERE key=?", (key,)).fetchone()
            if row:
                lib.conn.execute("UPDATE tracks SET local_path=?, duration=COALESCE(?,duration) WHERE id=?",
                                 (str(p), dur, row["id"]))
                summary["matched"] += 1
                continue
            best, _ = pending.best(artist, title, dur, fuzzy)
            if best is not None:
                lib.conn.execute("UPDATE tracks SET local_path=?, duration=COALESCE(?,duration) WHERE id=?",
                                 (str(p), dur, best["id"]))
                pending.remove(best)
                summary["fuzzy"] += 1
            elif add_orphans:
                lib.upsert_track(artist, title, local_path=str(p), duration=dur)
                summary["orphans"] += 1
    return summary


def find_relinks(lib, fuzzy=90):
    """Local-only 'orphan' tracks (a file, but no playlist and no Spotify/YouTube link) that are really
    a library track still missing its file. Returns [(orphan row, library row, score)], each library
    track used at most once. Nothing is changed."""
    orphans = lib.conn.execute(
        "SELECT t.* FROM tracks t WHERE t.local_path IS NOT NULL AND t.spotify_url IS NULL "
        "AND t.youtube_url IS NULL AND NOT EXISTS (SELECT 1 FROM playlist_tracks pt WHERE pt.track_id=t.id) "
        "ORDER BY t.id").fetchall()
    pending = _Pending(lib.conn.execute("SELECT id,artist,title,duration FROM tracks WHERE local_path IS NULL"))
    found = []
    for o in orphans:
        artist, title = o["artist"], strip_video_id(o["title"])
        if not artist:  # the file name may still say who it is by
            artist, title = split_filename(Path(o["local_path"]).stem)
        title = clean_title(artist, title)
        best, score = pending.best(artist, title, o["duration"], fuzzy)
        if best is not None:
            pending.remove(best)
            found.append((o, best, score))
    return found


def apply_relinks(lib, relinks) -> int:
    """Merge each orphan into its library track (the file, play history and length move over)."""
    with lib.tx():
        for orphan, target, _ in relinks:
            lib.merge_tracks(target["id"], orphan["id"])
    return len(relinks)


def prune_missing_files(lib) -> int:
    """Forget local_path entries whose file no longer exists."""
    n = 0
    with lib.tx():
        for r in lib.conn.execute("SELECT id,local_path FROM tracks WHERE local_path IS NOT NULL").fetchall():
            if not os.path.exists(r["local_path"]):
                lib.conn.execute("UPDATE tracks SET local_path=NULL WHERE id=?", (r["id"],))
                n += 1
    return n
