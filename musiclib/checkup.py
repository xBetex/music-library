"""Check files: second copies of a song, low quality files and damaged ones.

It looks in the folders that hold the library's files, and reads only. What to do about a file is decided in the app:
copies go to the Recycle Bin (drop_copies), and download.replace_files gets a song again."""
import os
from collections import defaultdict
from pathlib import Path

from . import files
from .dedupe import _duration_verdict
from .normalize import track_key

LOW_BITRATE = 130_000   # bits a second: 128 kbps and less
LOSSLESS = {".flac", ".wav"}


def inspect(path):
    """dict(path, size, length, bitrate, lossless, why): `why` says what is wrong with a damaged file."""
    out = dict(path=str(path), size=0, length=0.0, bitrate=0, lossless=Path(path).suffix.lower() in LOSSLESS, why="")
    try:
        out["size"] = os.path.getsize(path)
        if not out["size"]:
            return dict(out, why="empty file")
        import mutagen

        f = mutagen.File(path)
        if f is None:
            return dict(out, why="not an audio file")
        out["length"] = getattr(f.info, "length", 0) or 0.0
        out["bitrate"] = getattr(f.info, "bitrate", 0) or 0
        if out["length"] < 1:
            # a download that was interrupted often plays up to there, but its length was never written into it
            out["why"] = "looks unfinished (it has no length)" if out["size"] > 100_000 else "no sound in it"
    except Exception as exc:  # whatever a broken file makes mutagen raise
        out["why"] = "cannot be read (" + " ".join(str(exc).split())[:80] + ")"
    return out


def quality(info):
    if info["why"]:
        return ""
    kind = Path(info["path"]).suffix[1:].lower()
    return kind if info["lossless"] or not info["bitrate"] else f"{kind} {round(info['bitrate'] / 1000)} kbps"


def _rank(info, linked):
    """The better of two copies: about the same bitrate is no difference, and the one the song plays stays then."""
    return info["lossless"], round(min(info["bitrate"], 320_000) / 32_000), linked, info["bitrate"]


def worse(path, other):
    """Is `path` clearly the worse of two files of a song? 256 kbps is not clearly worse than 320; 128 is."""
    a, b = inspect(path), inspect(other)
    if a["why"] or b["why"]:
        return bool(a["why"]) and not b["why"]
    if a["lossless"] or b["lossless"]:
        return not a["lossless"]
    return a["bitrate"] < 0.75 * min(b["bitrate"], 320_000)


def check(lib, on_count=None, cancel=None):
    """Returns dict(checked=files read, loose=how many of those are of no song, copies, low, damaged). Each entry is a dict: row (the song, None for a
    damaged file of no song), info (inspect), and for a copy keep (the info of the file to keep: the better one)."""
    rows = defaultdict(list)
    for r in lib.tracks(local=True):
        rows[os.path.normcase(r["local_path"])].append(r)
    todo = {}
    for folder in {os.path.dirname(r[0]["local_path"]) for r in rows.values()}:
        try:
            with os.scandir(folder) as found:
                for e in found:
                    if e.is_file() and os.path.splitext(e.name)[1].lower() in files.AUDIO_EXT:
                        todo[os.path.normcase(e.path)] = e.path
        except OSError:
            continue  # its drive is not connected
    out = dict(checked=0, loose=0, copies=[], low=[], damaged=[])
    infos, loose = {}, []
    for n, (key, path) in enumerate(sorted(todo.items()), 1):
        if cancel is not None and cancel.is_set():
            break
        info = infos[key] = inspect(path)
        out["checked"] = n
        row = rows[key][0] if key in rows else None
        if info["why"]:
            out["damaged"].append(dict(row=row, info=info))
        elif row is None:
            loose.append((key, path))
        elif not info["lossless"] and 0 < info["bitrate"] < LOW_BITRATE:
            out["low"].append(dict(row=row, info=info))
        if on_count:
            on_count(n, len(todo))
    groups = defaultdict(list)  # song -> its files
    for key, path in loose:
        artist, title, _ = files.read_tags(Path(path))
        tid = lib.track_id_for_key(track_key(artist, title)) if title else None
        if tid is not None:
            groups[tid].append(key)
        else:
            out["loose"] += 1
    for tid, keys in groups.items():
        row = lib.conn.execute("SELECT * FROM tracks WHERE id=?", (tid,)).fetchone()
        own = os.path.normcase(row["local_path"] or "")
        if own not in infos or infos[own]["why"]:
            continue
        same = [k for k in keys if _duration_verdict(infos[k]["length"], infos[own]["length"]) != "different"]
        best = max([own, *same], key=lambda k: _rank(infos[k], k == own))
        out["copies"] += [dict(row=row, info=infos[k], keep=infos[best]) for k in [own, *same] if k != best]
    out["low"].sort(key=lambda e: e["info"]["bitrate"])
    out["copies"].sort(key=lambda e: e["info"]["path"].lower())
    return out


def drop_copies(lib, entries):
    """Move these copies to the Recycle Bin. Where the copy is the file the song plays, the song gets the kept one
    first. Returns the files that stayed in place (see files.trash)."""
    entries = [e for e in entries if os.path.exists(e["keep"]["path"])]  # never the last file of a song
    with lib.tx():
        for e in entries:
            lib.conn.execute("UPDATE tracks SET local_path=? WHERE id=? AND local_path=?",
                             (e["keep"]["path"], e["row"]["id"], e["info"]["path"]))
    return files.trash([e["info"]["path"] for e in entries])
