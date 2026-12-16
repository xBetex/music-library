"""Write artist/title tags (and read cover art) so files look right in any player."""
from pathlib import Path

from .normalize import norm


def write_tags(path, artist, title, overwrite=False):
    """Set artist/title tags. Existing values are kept unless overwrite=True.
    Returns the list of fields written (empty = nothing to do)."""
    import mutagen
    from mutagen.easyid3 import EasyID3
    from mutagen.id3 import ID3NoHeaderError

    path = Path(path)
    written = []
    if path.suffix.lower() == ".mp3":
        try:
            f = EasyID3(str(path))
        except ID3NoHeaderError:
            f = EasyID3()  # file has no ID3 header yet: start a fresh tag and save it onto the file
    else:
        f = mutagen.File(str(path), easy=True)
        if f is None:
            return []
        if f.tags is None:
            try:
                f.add_tags()
            except Exception:
                return []
    for field, value in (("artist", artist), ("title", title)):
        if not value:
            continue
        cur = (f.get(field) or [""])[0]
        if overwrite or not cur.strip():
            if cur != value:
                f[field] = value
                written.append(field)
    if written:
        f.save(str(path)) if isinstance(f, EasyID3) else f.save()
    return written


def change(path, values):
    """Change tags of one file and leave its others alone. `values(now)` gives {tag: text, a list of texts, or None to
    take it out}; `now(tag)` is the first text that tag has in the file ("" without one). The names are mutagen's easy
    ones: title, artist, album, date, genre, tracknumber, discnumber.

    Returns what those tags were, {tag: list or None}, which given back to this function undoes it; None when this kind
    of file has no tags that can be written (wav). Raises OSError or mutagen's error when the file cannot be read or written."""
    import mutagen
    from mutagen.easyid3 import EasyID3
    from mutagen.id3 import ID3, ID3NoHeaderError

    path, mp3 = str(path), Path(path).suffix.lower() == ".mp3"
    if mp3:
        try:
            f = EasyID3(path)
        except ID3NoHeaderError:
            f = EasyID3()
    else:
        f = mutagen.File(path, easy=True)
        if f is None or isinstance(f.tags, ID3):
            return None
        if f.tags is None:
            try:
                f.add_tags()
            except Exception:
                return None
            if isinstance(f.tags, ID3):
                return None
    read = lambda tag: [str(v) for v in f.get(tag) or []] or None  # noqa: E731
    was = {}
    for tag, value in values(lambda tag: (read(tag) or [""])[0]).items():
        value = [value] if isinstance(value, str) else value or None
        was[tag] = read(tag)
        if value == was[tag]:
            continue
        if value:
            f[tag] = value
        elif was[tag] is not None:
            del f[tag]
    if any(read(tag) != old for tag, old in was.items()):
        f.save(path) if mp3 else f.save()
    return was


def tag_library(lib, playlist=None, overwrite=False, apply=False, progress=None, on_count=None, cancel=None):
    """Compare each local file's tags with the library. Returns (to_change, changed) lists of
    (track row, fields). With apply=False nothing is written (preview)."""
    import mutagen

    todo = []
    for r in lib.tracks(playlist=playlist, local=True):
        p = Path(r["local_path"])
        if not p.exists():
            continue
        try:
            f = mutagen.File(str(p), easy=True)
        except Exception:
            continue
        if f is None:
            continue
        cur_a = (f.get("artist") or [""])[0].strip() if f.tags is not None else ""
        cur_t = (f.get("title") or [""])[0].strip() if f.tags is not None else ""
        fields = []
        if r["artist"] and (not cur_a or (overwrite and norm(cur_a) != norm(r["artist"]))):
            fields.append("artist")
        if r["title"] and (not cur_t or (overwrite and norm(cur_t) != norm(r["title"]))):
            fields.append("title")
        if fields:
            todo.append((r, fields))
    changed = []
    if apply:
        for n, (r, fields) in enumerate(todo):
            if cancel is not None and cancel.is_set():
                break
            if on_count:
                on_count(n, len(todo))
            try:
                done = write_tags(r["local_path"], r["artist"], r["title"], overwrite=overwrite)
            except Exception as exc:  # unreadable/locked file: report and carry on
                if progress:
                    progress(f"[tag fail] {r['local_path']}: {exc}")
                continue
            if done:
                changed.append((r, done))
                if progress:
                    progress(f"[tagged] {r['artist']} - {r['title']}")
    return todo, changed


def copy_extra_tags(old, new):
    """Give mp3 `new` what the tags of mp3 `old` say besides artist and title: album, year, genre, track, cover..."""
    from mutagen.id3 import ID3

    src, dst = ID3(str(old)), ID3(str(new))
    if src.getall("APIC"):  # an album's own cover beats a video's picture
        dst.delall("APIC")
    for frame in src.values():
        if frame.FrameID not in ("TPE1", "TIT2", "TLEN", "TSSE", "TENC") and frame.HashKey not in dst:
            dst.add(frame)
    dst.save(str(new))


def read_cover(path):
    """Embedded cover art bytes, or None."""
    try:
        import mutagen

        f = mutagen.File(str(path))
        if f is None:
            return None
        tags = f.tags
        if tags is None:
            return None
        if hasattr(tags, "getall"):  # ID3
            pics = tags.getall("APIC")
            if pics:
                return pics[0].data
        if hasattr(f, "pictures") and f.pictures:  # FLAC / Vorbis
            return f.pictures[0].data
        if "covr" in tags and tags["covr"]:  # MP4/M4A
            return bytes(tags["covr"][0])
    except Exception:
        pass
    return None


def has_cover(path):
    return read_cover(path) is not None
