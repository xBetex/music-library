import os
from collections import defaultdict
from pathlib import Path

from rapidfuzz import fuzz

from .normalize import norm, split_filename, track_key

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
    return artist, title, duration


def scan_folder(lib, root, fuzzy=90, add_orphans=True) -> dict:
    """Link audio files under root to library tracks. Unmatched files become local-only tracks."""
    root = Path(root)
    files = [Path(d) / f for d, _, fs in os.walk(root) for f in fs if Path(f).suffix.lower() in AUDIO_EXT]
    pending = defaultdict(list)  # blocks of tracks that still lack a file, for fuzzy matching
    for r in lib.conn.execute("SELECT id,artist,title,key FROM tracks WHERE local_path IS NULL"):
        pending[norm(r["artist"])[:3]].append(r)
    summary = {"files": len(files), "matched": 0, "fuzzy": 0, "orphans": 0}
    with lib.tx():
        for p in files:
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
            name = f"{norm(artist)} {norm(title)}".strip()
            best, best_score = None, 0
            for cand in pending.get(norm(artist)[:3], []):
                s = fuzz.token_sort_ratio(name, f"{norm(cand['artist'])} {norm(cand['title'])}".strip())
                if s > best_score:
                    best, best_score = cand, s
            if best is not None and best_score >= fuzzy:
                lib.conn.execute("UPDATE tracks SET local_path=?, duration=COALESCE(?,duration) WHERE id=?",
                                 (str(p), dur, best["id"]))
                pending[norm(best["artist"])[:3]].remove(best)
                summary["fuzzy"] += 1
            elif add_orphans:
                lib.upsert_track(artist, title, local_path=str(p), duration=dur)
                summary["orphans"] += 1
    return summary


def prune_missing_files(lib) -> int:
    """Forget local_path entries whose file no longer exists."""
    n = 0
    with lib.tx():
        for r in lib.conn.execute("SELECT id,local_path FROM tracks WHERE local_path IS NOT NULL").fetchall():
            if not os.path.exists(r["local_path"]):
                lib.conn.execute("UPDATE tracks SET local_path=NULL WHERE id=?", (r["id"],))
                n += 1
    return n
