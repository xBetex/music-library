import os
import re
import shutil
import subprocess
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

from rapidfuzz import fuzz

from .dedupe import _digits, _duration_verdict
from .normalize import artist_names, clean_title, norm, same_artists, split_filename, strip_video_id, track_key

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


def read_details(path):
    """(album, year, track number, genre, duration) from a file's tags, each None if the file does not say."""
    try:
        import mutagen

        f = mutagen.File(path, easy=True)
        tag = lambda name: str((f.get(name) or [""])[0]).strip()  # noqa: E731
        year = re.search(r"[12]\d{3}", tag("date"))  # some files say 0000
        track, disc = (re.match(r"\d+", tag(t)) for t in ("tracknumber", "discnumber"))
        number = track and int(track.group()) + 1000 * (max(1, int(disc.group())) - 1 if disc else 0)
        return (tag("album") or None, year and year.group(), number or None, tag("genre") or None,
                getattr(f.info, "length", None) or None)
    except Exception:  # not an audio file mutagen knows, or a damaged one
        return None, None, None, None, None


def unread_details(lib):
    """[(track id, file)] of the songs whose file has not been read for its album and year: new files, and files
    that replaced another."""
    return [tuple(r) for r in lib.conn.execute(
        "SELECT id,local_path FROM tracks WHERE local_path IS NOT NULL AND local_path IS NOT tags_path")]


def save_details(lib, found):
    """Keep what read_details found: [(track id, file, album, year, track number, genre, duration)]. A file that says
    nothing takes nothing away, and a song whose file changed meanwhile is left for the next time. One read already stays as it
    is: its details may have been edited since (details.edit)."""
    with lib.tx():
        lib.conn.executemany(
            "UPDATE tracks SET album=COALESCE(?,album), year=COALESCE(?,year), "
            "track_no=COALESCE(?,track_no), genre=COALESCE(?,genre), duration=COALESCE(duration,?), "
            "tags_path=local_path WHERE id=? AND local_path=? AND local_path IS NOT tags_path",
            [(album, year, number, genre, length, tid, path) for tid, path, album, year, number, genre, length in found])


def _name(artist, title):
    return f"{norm(artist)} {norm(title)}".strip()


class _Pending:
    """Tracks a file or another track may belong to (for a scan, the ones that still lack a file), indexed for
    matching by name.

    The same title by the same artist, with more or fewer guests named ("A" in Spotify, "A/B" in the file's tags), comes
    first: a guest's name is often longer than the title, so comparing the letters misses it. Then names that look alike.
    With an artist, only tracks whose artist starts like it are compared. A file without an artist
    (no tags, no 'Artist - ' in the name) is compared against everything, because the artist may be
    hiding inside the title ('alt-J (Delta) Breezeblocks')."""

    def __init__(self, rows):
        self.by_prefix = defaultdict(list)
        self.by_title = defaultdict(list)
        self.everything = []
        self.taken = set()  # ids that got a file meanwhile
        for r in rows:
            artist, title = norm(r["artist"]), norm(r["title"])
            entry = (r, f"{artist} {title}".strip())
            self.by_prefix[artist[:3]].append(entry)
            self.by_title[title].append(entry)
            self.everything.append(entry)

    def best(self, artist, title, duration, cutoff):
        """(row, score) of the best acceptable candidate, else (None, 0)."""
        name = _name(artist, title)
        names = artist_names(artist)
        same = [(cand, fuzz.token_sort_ratio(name, cname)) for cand, cname in self.by_title.get(norm(title), [])
                if cand["id"] not in self.taken and same_artists(names, artist_names(cand["artist"]))
                and _duration_verdict(duration, cand["duration"]) != "different"]
        if same:
            return max(same, key=lambda found: found[1])
        pool = self.by_prefix.get(norm(artist)[:3], []) if norm(artist) else self.everything
        want = _digits(name)
        best, best_score = None, 0
        for cand, cname in pool:
            if cand["id"] in self.taken:
                continue
            s = fuzz.token_sort_ratio(name, cname)
            if s <= best_score or s < cutoff:
                continue
            if _digits(cname) != want:  # Part 1 / Part 2, Live, remix...: different songs
                continue
            if _duration_verdict(duration, cand["duration"]) == "different":
                continue
            best, best_score = cand, s
        return best, best_score

    def remove(self, track_id):
        """This track has its file now: it is no longer a candidate."""
        self.taken.add(track_id)


# A scan saves its work every this many files or seconds, whichever comes first, so the app (which writes a
# play to the same database when a song has played for 30 s) never waits long on a scan of a big folder.
COMMIT_EVERY_FILES = 200
COMMIT_EVERY_SECONDS = 0.5


# SQL: is track t "loose", only a file: no Spotify/YouTube link and in no playlist?
_LOOSE = ("(t.spotify_url IS NULL AND t.youtube_url IS NULL "
          "AND NOT EXISTS (SELECT 1 FROM playlist_tracks pt WHERE pt.track_id=t.id))")


def listing(root):
    """{file: (size, time of its last change)} of the audio files in a folder and in the folders inside it; None when the
    folder is not there. No file is opened, so thousands take a fraction of a second."""
    root = str(Path(root))
    if not os.path.isdir(root):
        return None
    found, folders = {}, [root]
    while folders:
        try:
            with os.scandir(folders.pop()) as entries:
                for e in entries:
                    if e.is_dir(follow_symlinks=False):
                        if not getattr(e, "is_junction", bool)():  # a junction may lead back to a folder above
                            folders.append(e.path)
                    elif os.path.splitext(e.name)[1].lower() in AUDIO_EXT:
                        try:
                            st = e.stat()
                        except OSError:
                            continue
                        found[e.path] = st.st_size, st.st_mtime_ns
        except OSError:
            continue  # no permission, or it went away just now
    return found


def _seen(lib):
    return {r["path"]: (r["size"], r["changed"], r["track_id"]) for r in lib.conn.execute("SELECT * FROM seen_files")}


def mark_seen(lib, path, track_id):
    """musiclib itself wrote this file, the song's: the folder watch has nothing to read in it."""
    st = os.stat(path)
    with lib.tx():
        lib.conn.execute("INSERT OR REPLACE INTO seen_files VALUES(?,?,?,?)",
                         (os.path.normcase(path), st.st_size, st.st_mtime_ns, track_id))


def news(lib, found, careful=True):
    """What a scan has to do about a listing: ([file to read], {track id: file that is gone}). To read are new files,
    changed ones, and copies of a song that is without its file. `careful`: not the ones that could not be read, until they
    change (a scan asked for by hand tries again)."""
    keys = {os.path.normcase(p): p for p in found}
    have = local_paths(lib)
    gone = gone_files({tid: p for tid, p in have.items() if os.path.normcase(p) not in keys})
    with_file = {tid for tid in have if tid not in gone}
    owners = Counter(os.path.normcase(p) for p in have.values())
    seen = _seen(lib)
    todo = []
    for key, path in keys.items():
        size, changed, tid = seen.get(key, (None, None, None))
        if (size, changed) == found[path] and owners[key] < 2 and (tid in with_file or (careful and tid == 0)):
            continue
        todo.append(path)
    return sorted(todo, key=str.lower), gone


def scan_folder(lib, root, fuzzy=90, add_orphans=True, on_count=None, cancel=None, commit_every=COMMIT_EVERY_FILES,
                again=False, found=None) -> dict:
    """Link audio files under root to library tracks. Unmatched files become local-only tracks.
    on_count(done, total) reports progress; set `cancel` (an Event) to stop early (what was done is kept).

    Files read by an earlier scan and not changed since are left out ("known"), unless `again`. `found`: the folder's
    listing, from the folder watch. Files being written are left for its next turn then, and so are ones that cannot be
    read: a copy or a download may not have finished.

    Two passes: first every file whose tags name a library song exactly is linked to it, then the rest are matched
    loosely to the songs still without a file. In one pass a near miss ("One More Tyme") listed before the exact file
    took the song, and the order of a folder listing differs between systems (by name on Windows, not on Linux).

    A file that has a song already stays with it: its tags may only roughly name that song, and a second scan used to
    add it again as a new one. Songs added that way are merged into the one that has the file ("merged"). A file that was
    moved or renamed is told by its size and time, and stays with its song whatever its tags say ("moved").
    A song that has a file keeps it when the folder is read for the first time. A file that is added later takes its place
    ("replaced"), unless it is clearly worse."""
    from .checkup import worse

    watched, there = found is not None, True
    if not watched:
        found, there = listing(root) or {}, os.path.isdir(root)
    todo, gone = news(lib, found, careful=watched)  # gone: moved, perhaps, and found under their new names
    if again:
        todo = sorted(found, key=str.lower)
    seen = _seen(lib)
    rows = lib.conn.execute("SELECT id,artist,title,duration,local_path FROM tracks").fetchall()
    without = {r["id"] for r in rows if r["local_path"] is None or r["id"] in gone}
    pending = _Pending(r for r in rows if todo and r["id"] in without)
    plays = {r["id"]: r["local_path"] for r in rows if r["id"] not in without}
    owners = defaultdict(list)  # file -> the songs that have it
    for r in lib.conn.execute(f"SELECT id,local_path,{_LOOSE} loose FROM tracks t WHERE local_path IS NOT NULL ORDER BY id"):
        owners[os.path.normcase(r["local_path"])].append((r["id"], r["loose"]))
    listed = {os.path.normcase(p) for p in found}
    left = defaultdict(list)  # (size, time) -> the songs whose file was like that and is not where it was
    for key, (size, changed, tid) in seen.items():
        if tid in without and size and (key not in listed) and not os.path.exists(key):
            left[size, changed].append(tid)
    summary = {"files": len(found), "known": len(found) - len(todo), "matched": 0, "fuzzy": 0, "orphans": 0, "merged": 0,
               "moved": 0, "copies": 0, "replaced": 0, "new": 0}
    top = os.path.normcase(os.path.join(str(Path(root)), ""))
    first_time = not any(key.startswith(top) for key in seen)
    fresh = set()  # songs that got their first file in this scan
    lib.conn.commit()
    batch = {"unsaved": 0, "since": time.monotonic()}

    def link(path, dur, track_id, kind):
        key, stamp = os.path.normcase(path), found[path]
        mine = plays.get(track_id)
        another = mine and os.path.normcase(mine) != key
        if another and not (worse(mine, path) if track_id in fresh else  # two new files: the better one
                            key not in seen and not first_time and not worse(path, mine)):
            summary["copies"] += 1
        else:
            if another and track_id not in fresh:
                summary["replaced"] += 1
            if key in seen and seen[key][:2] != stamp:  # changed: what it says of its album may have too
                lib.conn.execute("UPDATE tracks SET tags_path=NULL WHERE id=? AND tags_path=local_path", (track_id,))
                lib.conn.execute("UPDATE lyrics SET path=NULL WHERE track_id=?", (track_id,))
            lib.conn.execute("UPDATE tracks SET local_path=?, duration=COALESCE(?,duration) WHERE id=?",
                             (path, dur, track_id))
            plays[track_id] = path
            if kind != "moved":
                summary[kind] += 1
            if kind == "moved" or track_id in gone:
                summary["moved"] += 1
            elif track_id in without:
                summary["new"] += 1
                fresh.add(track_id)
            without.discard(track_id)
            gone.pop(track_id, None)
            pending.remove(track_id)  # no other file can take it any more
        remember(path, track_id)

    def remember(path, track_id):
        lib.conn.execute("INSERT OR REPLACE INTO seen_files VALUES(?,?,?,?)",
                         (os.path.normcase(path), *found[path], track_id))
        done_one()

    def owner_of(path, named):
        """The song a file belongs to: the one its tags name (`named`) or else the one that has it already. A loose
        song (only a file: no link, in no playlist) that has the same file as another is merged into that one."""
        have = owners.get(os.path.normcase(path), [])
        real = [tid for tid, is_loose in have if not is_loose]
        if named is not None and named not in [tid for tid, is_loose in have if is_loose]:
            keep = named
        else:
            keep = (real or [tid for tid, _ in have] or [named])[0]
        for tid, is_loose in have:
            if is_loose and tid != keep:
                lib.merge_tracks(keep, tid)
                summary["merged"] += 1
        return keep

    def song_of(path):
        """The song that is without its file and had this very one: here before, or in another place or by another name."""
        size, changed, tid = seen.get(os.path.normcase(path), (None, None, None))
        ids = [tid] if (size, changed) == found[path] else left.get(found[path], [])
        ids = [t for t in ids if t in without]
        return ids[0] if len(ids) == 1 else None

    def done_one():
        batch["unsaved"] += 1
        if batch["unsaved"] >= commit_every or time.monotonic() - batch["since"] >= COMMIT_EVERY_SECONDS:
            lib.conn.commit()
            batch.update(unsaved=0, since=time.monotonic())

    def stopped():
        if cancel is not None and cancel.is_set():
            summary["cancelled"] = True
        return summary.get("cancelled", False)

    def as_listed(path):
        """A file being written is not: Windows lists the size and time it had before."""
        try:
            st = os.stat(path)
        except OSError:
            return False
        return (st.st_size, st.st_mtime_ns) == found[path]

    try:
        loose = []  # (path, artist, title, duration) of files with no exact match, for the second pass
        for n, p in enumerate(todo, 1):  # reading the tags is the slow part: the progress counts this pass
            if stopped():
                break
            if on_count:
                on_count(n - 1, len(todo))
            tid = song_of(p)
            if tid is not None:
                link(p, None, tid, "moved")
                continue
            if watched and not as_listed(p):
                continue
            artist, title, dur = read_tags(Path(p))
            if watched and not dur:  # it cannot be read (yet): not again until it changes
                remember(p, 0)
                continue
            if not title:
                continue
            tid = owner_of(p, lib.track_id_for_key(track_key(artist, title)))
            if tid is None:
                loose.append((p, artist, title, dur))
                continue
            link(p, dur, tid, "matched")
        read_all = not summary.get("cancelled")
        for p, artist, title, dur in loose:  # no disk reads here: a cancel while reading still saves these
            if read_all and stopped():
                break
            tid = lib.track_id_for_key(track_key(artist, title))  # added just now from an earlier file
            if tid is not None:
                link(p, dur, tid, "matched")
                continue
            best, _ = pending.best(artist, title, dur, fuzzy)
            if best is not None:
                link(p, dur, best["id"], "fuzzy")
            elif add_orphans:
                tid = lib.upsert_track(artist, title, local_path=p, duration=dur)
                plays[tid] = p
                fresh.add(tid)
                summary["orphans"] += 1
                summary["new"] += 1
                remember(p, tid)
        if there and not summary.get("cancelled"):  # its drive may just not be connected
            _forget_seen(lib, top, listed, plays)
        lib.conn.commit()
    except BaseException:
        lib.conn.rollback()  # only the batch in progress; earlier batches are kept, like a cancel
        raise
    return summary


def _forget_seen(lib, top, listed, plays):
    """Files of this folder that are no longer there need no remembering, unless their song is without a file: it may be found
    again somewhere else."""
    lib.conn.executemany("DELETE FROM seen_files WHERE path=?", [
        (key,) for key, (_, _, tid) in _seen(lib).items()
        if key.startswith(top) and key not in listed and (tid in plays or tid == 0) and not os.path.exists(key)])


def find_relinks(lib, fuzzy=90):
    """Local-only 'orphan' tracks (a file, but no playlist and no Spotify/YouTube link) that are really
    a library track still missing its file. Returns [(orphan row, library row, score)], each library
    track used at most once. Nothing is changed."""
    orphans = lib.conn.execute(
        f"SELECT t.* FROM tracks t WHERE t.local_path IS NOT NULL AND {_LOOSE} ORDER BY t.id").fetchall()
    pending = _Pending(lib.conn.execute("SELECT id,artist,title,duration FROM tracks WHERE local_path IS NULL"))
    found = []
    for o in orphans:
        artist, title = o["artist"], strip_video_id(o["title"])
        if not artist:  # the file name may still say who it is by
            artist, title = split_filename(Path(o["local_path"]).stem)
        title = clean_title(artist, title)
        best, score = pending.best(artist, title, o["duration"], fuzzy)
        if best is not None:
            pending.remove(best["id"])
            found.append((o, best, score))
    return found


def apply_relinks(lib, relinks) -> int:
    """Merge each orphan into its library track (the file, play history and length move over)."""
    with lib.tx():
        for orphan, target, _ in relinks:
            lib.merge_tracks(target["id"], orphan["id"])
    return len(relinks)


# ---- songs with nothing left -----------------------------------------------------------------------------------
_NOTHING = f"(t.local_path IS NULL AND {_LOOSE})"  # no file, no link, in no playlist


def find_leftovers(lib, fuzzy=90):
    """Songs with nothing left: no file, no Spotify/YouTube link, and in no playlist. They came from a file that was
    deleted since. Returns [(row, the row of the same song under another name, or None)]. A favourite with no such
    other song is left out: somebody wants it. Nothing is changed."""
    left = lib.conn.execute(f"SELECT t.* FROM tracks t WHERE {_NOTHING} ORDER BY t.id").fetchall()
    if not left:
        return []
    others = _Pending(lib.conn.execute(f"SELECT t.* FROM tracks t WHERE NOT {_NOTHING}"))
    found = [(r, others.best(r["artist"], r["title"], r["duration"], fuzzy)[0]) for r in left]
    return [(r, same) for r, same in found if same is not None or not r["favourite"]]


def clear_leftovers(lib, leftovers):
    """Take what find_leftovers found out of the library: merged into the same song (its plays move over), or removed
    with its plays when there is none. One that got a file, a link or a playlist meanwhile stays. Returns (merged, removed)."""
    merged = removed = 0
    there = lambda sql, tid: lib.conn.execute(f"SELECT 1 FROM tracks t WHERE t.id=? AND {sql}", (tid,)).fetchone()  # noqa: E731
    with lib.tx():
        for r, same in leftovers:
            if not there(_NOTHING, r["id"]):
                continue
            if same is None:
                lib.remove_track(r["id"])
                removed += 1
            elif there(f"NOT {_NOTHING}", same["id"]):
                lib.merge_tracks(same["id"], r["id"])
                merged += 1
    return merged, removed


# ---- files deleted or moved away outside musiclib --------------------------------------------------------------
def _volume(path):
    """The drive, share or plugged-in disk a file lives on: "F:\\" or "\\\\server\\share\\" on Windows; elsewhere
    the mount point of a disk under /media, /run/media, /mnt or /Volumes, else "/"."""
    p = Path(path)
    if p.drive:
        return p.anchor
    parts = p.parts
    depth = {"media": 3, "mnt": 2, "Volumes": 2}.get(parts[1] if len(parts) > 2 else "", 0)
    if parts[1:3] == ("run", "media"):
        depth = 4
    return str(Path(*parts[:depth + 1])) if depth and len(parts) > depth + 1 else (p.anchor or ".")


def gone_files(paths):
    """Of {track id: file}, the ones whose file was deleted or moved away: it is not there, but the drive (or disk)
    it was on is. A file on a drive that is not connected, say an external disk that was unplugged, is not gone.
    Reads the disk only, not the library, so it can run on a thread of its own."""
    there = {}

    def volume_there(path):
        v = _volume(path)
        if v not in there:
            there[v] = os.path.isdir(v)
        return there[v]

    return {tid: p for tid, p in paths.items() if p and not os.path.exists(p) and volume_there(p)}


def file_gone(path):
    """True when `path` was deleted or moved away (see gone_files)."""
    return bool(gone_files({0: path}))


def local_paths(lib):
    """{track id: file} of every song that has a file."""
    return {r["id"]: r["local_path"] for r in
            lib.conn.execute("SELECT id,local_path FROM tracks WHERE local_path IS NOT NULL")}


def forget_files(lib, gone):
    """Forget the files of {track id: file} (from gone_files), so those songs count as missing again: the Missing
    filter shows them and downloads get them. A song whose file changed meanwhile is left alone. Returns how many."""
    n = 0
    with lib.tx():
        for tid, path in gone.items():
            n += lib.conn.execute("UPDATE tracks SET local_path=NULL WHERE id=? AND local_path=?", (tid, path)).rowcount
    return n


def prune_missing_files(lib) -> int:
    """Forget the files that were deleted or moved away; songs on a drive that is not connected keep theirs."""
    return forget_files(lib, gone_files(local_paths(lib)))


# ---- deleting files: to the Recycle Bin, never outright -------------------------------------------------------
BIN = "Recycle Bin" if os.name == "nt" else "Trash"


FILE_MANAGER = "Explorer" if os.name == "nt" else "Finder" if sys.platform == "darwin" else "the file manager"


def reveal(path):
    """Show a file in Explorer (Finder, the file manager), selected in its folder. False if it is not there."""
    path = os.path.abspath(path)
    if not os.path.exists(path):
        return False
    if os.name == "nt":  # one string: Explorer wants the quotes around the path only, not around "/select,..."
        subprocess.Popen(f'explorer.exe /select,"{path}"')
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", path])
    else:
        subprocess.Popen(["xdg-open", os.path.dirname(path)])
    return True


def trash(paths):
    """Move files to the Recycle Bin (Windows) or the desktop's Trash (Finder on macOS, gio elsewhere), so a
    mistake can be undone there. Returns the ones that are still in place: in use, or Windows asked whether to
    delete one for good (a drive with no Recycle Bin, a file too big for it) and the answer was no. Files that
    are not there are skipped. Raises OSError where there is no trash to move them to."""
    todo = {p: os.path.abspath(p) for p in dict.fromkeys(paths) if p and os.path.exists(p)}
    if todo:
        _to_bin(list(todo.values()))
    return [p for p, full in todo.items() if os.path.exists(full)]


def _to_bin(paths, chunk=200):
    if os.name == "nt":
        return _recycle(paths)
    for i in range(0, len(paths), chunk):  # keeps each command line short
        part = paths[i:i + chunk]
        if sys.platform == "darwin":
            quoted = ", ".join('POSIX file "%s"' % p.replace("\\", "\\\\").replace('"', '\\"') for p in part)
            cmd = ["osascript", "-e", f'tell application "Finder" to delete {{{quoted}}}']
        elif shutil.which("gio"):
            cmd = ["gio", "trash", "--", *part]
        else:
            raise OSError("there is no Trash to move files to here (the gio command was not found)")
        subprocess.run(cmd, capture_output=True, check=False)


def _recycle(paths):
    """SHFileOperationW with FOF_ALLOWUNDO: the Recycle Bin. FOF_WANTNUKEWARNING lets Windows ask before deleting
    for good a file that cannot go there; no other window shows."""
    import ctypes
    from ctypes import wintypes

    class Op(ctypes.Structure):
        if ctypes.sizeof(ctypes.c_void_p) == 4:
            _pack_ = 1  # shellapi.h packs it to one byte on 32-bit Windows
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", ctypes.c_void_p),
                    ("pTo", ctypes.c_void_p), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", ctypes.c_void_p)]

    fo_delete, silent, no_confirmation, allow_undo, no_error_ui, want_nuke_warning = 3, 0x4, 0x10, 0x40, 0x400, 0x4000
    # pFrom is the names one after the other, each ending in a NUL, and one NUL more at the end
    names = ctypes.create_string_buffer(("\0".join(paths) + "\0\0").encode("utf-16-le", "surrogatepass"))
    op = Op(None, fo_delete, ctypes.cast(names, ctypes.c_void_p), None,
            silent | no_confirmation | allow_undo | no_error_ui | want_nuke_warning, False, None, None)
    shell32 = ctypes.WinDLL("shell32")  # its own handle: setting argtypes does not touch ctypes.windll's
    shell32.SHFileOperationW.argtypes = [ctypes.POINTER(Op)]
    shell32.SHFileOperationW.restype = ctypes.c_int
    shell32.SHFileOperationW(ctypes.byref(op))  # what is still there afterwards is what did not go
