"""Changing what a song says about itself (title, artist, album, year, genre, track number): in its file's tags, so that every
player sees it, and in the library. No window here; ui/edit_details.py asks for the values.

What is changed can be put back: `edit` returns what `undo` needs."""
import re

from . import files, tags

FIELDS = ("title", "artist", "album", "year", "genre", "track_no")
# a field of the library -> its name in a file's tags; the track number is two there (see _file_values)
_TAG = {"title": "title", "artist": "artist", "album": "album", "year": "date", "genre": "genre"}


def split_number(track_no):
    """(track, disc) of the library's number, which counts the second disc from 1001. (None, None) without one."""
    return (track_no % 1000 or None, track_no // 1000 + 1) if track_no else (None, None)


def parse(field, text):
    """What was typed for `field`, as the library keeps it; None when it was left empty. Raises ValueError, with what
    to say, for a value that cannot be right. The track number may have its disc in front: "2-05"."""
    text = " ".join((text or "").split())
    if not text:
        if field == "title":
            raise ValueError("A song needs a title.")
        return "" if field == "artist" else None
    if field == "year":
        if not re.fullmatch(r"[12]\d{3}", text):
            raise ValueError(f"The year needs four digits, such as 1997 (not '{text}').")
    elif field == "track_no":
        m = re.fullmatch(r"(?:([1-9]\d?)\s*[-./]\s*)?0*([1-9]\d{0,2})", text)
        if not m:
            raise ValueError(f"The track needs a number from 1 to 999, or disc and number such as 2-5 (not '{text}').")
        return (int(m.group(1) or 1) - 1) * 1000 + int(m.group(2))
    return text


def shown(field, value):
    """The other way round: a value of the library as the box shows it."""
    if field == "track_no":
        track, disc = split_number(value)
        return "" if not track else f"{disc}-{track}" if disc > 1 else str(track)
    return str(value or "")


def _file_values(changes, number_now=None):
    """`changes` as file tags: {tag: text, or None to take it out}. `number_now`: the track tag the file has, whose
    "of 12" is kept."""
    out = {_TAG[f]: v or None for f, v in changes.items() if f in _TAG}
    if "track_no" in changes:
        track, disc = split_number(changes["track_no"])
        of = re.search(r"/\s*\d+\s*$", number_now or "")
        out["tracknumber"] = f"{track}{of.group().replace(' ', '') if of else ''}" if track else None
        if not track or disc > 1:
            out["discnumber"] = str(disc) if track else None
    return out


def edit(lib, track_id, changes):
    """Give one song these values, {field: value} as `parse` returns them: first in its file, then in the library. Values
    it has already are left alone. Returns what `undo` needs, or None when there was nothing to change.

    Raises ValueError when another song in the library has that artist and title, OSError (or mutagen's error) when the
    file cannot be written; nothing is changed then. Of a kind of file whose tags cannot be written (wav), only the library
    changes: the "file" of what is returned is None."""
    read = lambda: lib.conn.execute("SELECT * FROM tracks WHERE id=?", (track_id,)).fetchone()  # noqa: E731
    row = read()
    if row is None:
        return None
    path = row["local_path"]
    if path and row["tags_path"] != path:  # not read yet: what its file says now, before that changes
        files.save_details(lib, [(track_id, path, *files.read_details(path))])
        row = read()
    changes = {f: v for f, v in changes.items() if (v or None) != (row[f] or None)}
    if not changes:
        return None
    lib.check_edit(track_id, changes)
    was = None
    if path:
        was = tags.change(path, lambda now: _file_values(changes, now("tracknumber")))
    try:
        before = lib.edit_track(track_id, changes)
    except Exception:
        if was:
            tags.change(path, lambda now: was)
        raise
    if was:
        files.mark_seen(lib, path, track_id)
    return {"id": track_id, "path": path, "file": was, "library": before}


def undo(lib, done):
    """Put back what `edit` changed. The file is skipped if the song has another one by now."""
    row = lib.conn.execute("SELECT local_path FROM tracks WHERE id=?", (done["id"],)).fetchone()
    if row is None:
        return False
    lib.check_edit(done["id"], done["library"])
    if done["file"] and row["local_path"] == done["path"]:
        tags.change(done["path"], lambda now: done["file"])
        files.mark_seen(lib, done["path"], done["id"])
    lib.edit_track(done["id"], done["library"], remember=False)
    return True


def common(rows):
    """{field: the value all the songs share, or None} and the fields in which they differ."""
    values, differ = {}, set()
    for f in FIELDS:
        found = {r[f] or None for r in rows}
        values[f] = found.pop() if len(found) == 1 else None
        if found:
            differ.add(f)
    return values, differ


def known(lib, field, artist=None, limit=400):
    """The values the library has for `field` ("album", "genre", "artist"), the most used first, to choose from; with
    `artist`, only that artist's."""
    assert field in ("album", "genre", "artist")
    where, args = (" AND artist=?", [artist]) if artist else ("", [])
    return [r[0] for r in lib.conn.execute(
        f"SELECT {field} FROM tracks WHERE local_path IS NOT NULL AND {field}<>''{where} GROUP BY {field} "
        f"ORDER BY COUNT(*) DESC, {field} LIMIT ?", (*args, limit))]
