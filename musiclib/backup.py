"""Copies of the library, one a day, so a dead disk, a bad merge or a mistake does not cost the playlists, the play
counts and the history.

They go in a `backups` folder beside the library or, when the library is not on the drive your user folder is on, in
`musiclib-backups` in your user folder: another drive is often another disk. The setting "backup_dir" overrides it."""
import glob
import hashlib
import os
import re
import sqlite3
import time
from pathlib import Path

KEEP = 7          # daily copies kept
KEEP_BEFORE = 3   # copies made just before a restore that are kept


def default_folder(db_path):
    lib = Path(db_path).resolve()
    home = Path.home()
    try:
        if lib.parent.stat().st_dev != home.stat().st_dev:
            mark = hashlib.sha256(os.path.normcase(str(lib)).encode()).hexdigest()[:6]  # two libraries never mix
            return home / "musiclib-backups" / f"{lib.parent.name or 'library'}-{mark}"
    except OSError:
        pass
    return lib.parent / "backups"


def folder_for(lib):
    return Path(lib.get_setting("backup_dir") or default_folder(lib.path))


def existing(db_path, folder):
    """The daily copies, newest first."""
    daily = re.compile(re.escape(Path(db_path).stem) + r"-\d{4}-\d\d-\d\d\.db")
    try:
        return sorted((p for p in Path(folder).iterdir() if daily.fullmatch(p.name)), reverse=True)
    except OSError:
        return []


def before_restores(db_path, folder):
    """The copies made just before a restore, newest first."""
    return sorted(Path(folder).glob(f"{glob.escape(Path(db_path).stem)}-before-restore-*.db"), reverse=True)


def name_of(path):
    """What a copy is a copy of, for a list: "2026-12-15", or "just before the restore of 2026-12-15 18:02"."""
    m = re.search(r"(-before-restore)?-(\d{4}-\d\d-\d\d)(?:-(\d\d)(\d\d)\d\d)?$", Path(path).stem)
    if not m:
        return Path(path).name
    return f"just before the restore of {m[2]} {m[3]}:{m[4]}" if m[1] else m[2]


def _copy(db_path, target, damaged_too=False):
    """A consistent copy of a library that may be in use. It appears under its name only once whole and checked."""
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(".part")
    src = sqlite3.connect(f"{Path(db_path).resolve().as_uri()}?mode=ro", uri=True)
    try:
        part.unlink(missing_ok=True)
        dst = sqlite3.connect(part)
        try:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")  # one file: no -wal beside it
            verdict = dst.execute("PRAGMA quick_check").fetchone()[0]
        finally:
            dst.close()
    finally:
        src.close()
    if verdict != "ok" and not damaged_too:  # do not let a damaged library push the good copies out
        part.unlink(missing_ok=True)
        raise sqlite3.DatabaseError(f"the library looks damaged, so it was not backed up: {verdict}")
    os.replace(part, target)
    return target


def make(db_path, folder, again=False, keep=KEEP):
    """Today's copy, dropping the oldest beyond `keep`. None if today's is there already (unless `again`)."""
    folder = Path(folder)
    target = folder / f"{Path(db_path).stem}-{time.strftime('%Y-%m-%d')}.db"
    if target.exists() and not again:
        return None
    _copy(db_path, target)
    for old in existing(db_path, folder)[keep:]:
        old.unlink(missing_ok=True)
    return target


def describe(path):
    """(songs, playlists, plays) in a copy; None if it cannot be read."""
    try:
        conn = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)
        try:
            return tuple(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("tracks", "playlists", "plays"))
        finally:
            conn.close()
    except sqlite3.Error:
        return None


def restore(lib, path, folder):
    """Put a copy's contents into the open library, in one step, after copying the library as it is now. Open the
    library again afterwards: the copy may be from an older version. Returns that last copy, or None if the library is
    too damaged even to be copied."""
    if describe(path) is None:
        raise ValueError(f"{Path(path).name} is not a musiclib library, or is damaged")
    folder, stem, when = Path(folder), Path(lib.path).stem, time.time()
    while True:  # never over another copy, which may be the very one to restore
        before = folder / f"{stem}-before-restore-{time.strftime('%Y-%m-%d-%H%M%S', time.localtime(when))}.db"
        if not before.exists():
            break
        when += 1
    try:
        _copy(lib.path, before, damaged_too=True)  # a damaged library is what backups are for
    except sqlite3.DatabaseError as exc:
        if isinstance(exc, sqlite3.OperationalError):  # busy, or no room for it: then nothing is replaced
            raise
        before = None
    src = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)
    try:
        src.backup(lib.conn)
    finally:
        src.close()
    for old in before_restores(lib.path, folder)[KEEP_BEFORE:]:
        old.unlink(missing_ok=True)
    return before
