"""Lyrics: from a song's file, from lrclib.net (a free site, no account), or typed in; kept in the library.

A text may have times, as .lrc files do ("[01:02.50]a line"): then it can follow the song. Nothing is asked online unless
the caller does; what is sent is the artist and the title, one song at a time."""
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from rapidfuzz import fuzz

from .normalize import fold, norm

SITE = "https://lrclib.net/api/search"
ONLINE = "lyrics_online"   # the setting: "1" once you have said that musiclib may look online
PAUSE = 1.0                # seconds between two songs looked for online
LONG_PAUSE = 60.0          # when the site asks for a break
LOOK_AGAIN = 30 * 86400    # a song not found is looked for again after this long
SAME_LENGTH = 4            # seconds: the times of lyrics fit a recording whose length differs no more than this
SHORTEST = 40              # letters: less than this in a file is a remark or a web address, not lyrics

# where a song's lyrics come from; "" says that its file has none
FILE, LRCLIB, YOURS, INSTRUMENTAL, NONE = "file", "lrclib", "yours", "instrumental", "none"  # NONE: you want none
SETTLED = (YOURS, INSTRUMENTAL, NONE)  # not looked for any more


class SiteBusy(Exception):
    """The site asks for a break."""


# ---- times -----------------------------------------------------------------------------------------------------------
_STAMP = re.compile(r"\[(\d{1,3}):(\d{1,2}(?:[.:]\d{1,3})?)\]")


def parse(text):
    """[(seconds, line)] of lyrics with times, in order; [] when the text has none to speak of."""
    out, late = [], 0.0
    for line in (text or "").splitlines():
        offset = re.match(r"\s*\[offset:\s*([+-]?\d+)\s*\]", line, re.I)
        if offset:
            late = int(offset[1]) / 1000  # above 0: the lines come sooner
        stamps, at = [], 0
        line = line.strip()
        while m := _STAMP.match(line, at):
            stamps.append(int(m[1]) * 60 + float(m[2].replace(":", ".")))
            at = m.end()
        words = re.sub(r"<\d+:\d+(?:[.:]\d+)?>", "", line[at:]).strip()  # some have a time for each word too
        out += [(s, words) for s in stamps]
    out = sorted(((max(0.0, s - late), words) for s, words in out), key=lambda x: x[0])
    return out if sum(bool(words) for _, words in out) >= 2 else []


def plain(text):
    """The text without its times."""
    lines = parse(text)
    return "\n".join(words for _, words in lines) if lines else (text or "")


def with_times(lines):
    return "\n".join(f"[{int(s // 60):02d}:{s % 60:05.2f}]{words}" for s, words in lines)


def edited(text, before):
    """`text` as typed over what plain(before) showed: it keeps the times of `before` if it still has as many lines."""
    old = parse(before)
    lines = text.strip("\n").split("\n")
    if not old or parse(text) or len(lines) != len(plain(before).strip("\n").split("\n")):
        return text
    skip = next(i for i, (_, words) in enumerate(old) if words)  # the empty lines in front, taken off above
    return with_times([*old[:skip], *((s, line.strip()) for (s, _), line in zip(old[skip:], lines))])


def line_at(lines, seconds):
    """Which of parse()'s lines is sung at this time; -1 before the first."""
    return next((i for i in range(len(lines) - 1, -1, -1) if lines[i][0] <= seconds), -1)


def words_of(text):
    """What a search looks in: words only, without accents and case, one space before each."""
    text = re.sub(r"['\u2019\u00b4`]", "", fold(plain(text)))
    return " " + " ".join(re.findall(r"\w+", text))


# ---- in files --------------------------------------------------------------------------------------------------------
def from_file(path):
    """The lyrics in a file's tags or in an .lrc file beside it, the ones with times first; None without any."""
    found = []
    beside = os.path.splitext(path)[0] + ".lrc"
    if os.path.exists(beside):
        try:
            with open(beside, encoding="utf-8-sig", errors="replace") as f:
                found.append(f.read())
        except OSError:
            pass
    try:
        import mutagen

        tags = getattr(mutagen.File(path), "tags", None) or {}
        for key in list(tags.keys()):
            name = str(key).upper()
            if name.startswith("SYLT"):
                if tags[key].format == 2:  # times in ms
                    found.append(with_times([(ms / 1000, words.strip()) for words, ms in tags[key].text]))
            elif name.startswith(("USLT", "LYRICS", "UNSYNCEDLYRICS", "SYNCEDLYRICS", "\xa9LYR")):
                value = getattr(tags[key], "text", tags[key])
                found.append("\n".join(map(str, value)) if isinstance(value, (list, tuple)) else str(value))
    except Exception:  # not an audio file mutagen knows, or a damaged one
        pass
    found = [re.sub(r"\r\n?", "\n", t).replace("\0", "").strip() for t in found]
    found = [t for t in found if len(plain(t).strip()) >= SHORTEST]
    return max(found, key=lambda t: (bool(parse(t)), len(t)), default=None)


def unread(lib):
    """[(track id, file)] of the songs whose file has not been read for lyrics."""
    return [tuple(r) for r in lib.conn.execute(
        "SELECT t.id, t.local_path FROM tracks t LEFT JOIN lyrics l ON l.track_id=t.id "
        "WHERE t.local_path IS NOT NULL AND l.path IS NOT t.local_path")]


def save_read(lib, found):
    """Keep what from_file found: [(track id, file, lyrics or None)]. Lyrics from elsewhere stay."""
    with lib.tx():
        for tid, path, text in found:
            lib.conn.execute(
                "INSERT INTO lyrics(track_id, text, timed, source, words, path) SELECT id, ?, ?, ?, ?, local_path FROM tracks "
                "WHERE id=? AND local_path=? ON CONFLICT(track_id) DO UPDATE SET path=excluded.path",
                (text, bool(parse(text)), FILE if text else "", words_of(text) if text else None, tid, path))
            lib.conn.execute("UPDATE lyrics SET text=?, timed=?, source=?, words=? WHERE track_id=? AND source IN ('', ?) "
                             "AND text IS NOT ?", (text, bool(parse(text)), FILE if text else "",
                                                   words_of(text) if text else None, tid, FILE, text))


# ---- in the library --------------------------------------------------------------------------------------------------
def get(lib, track_id):
    """The song's row: text, timed, source, shift (seconds its times are moved), still (they do not follow the song),
    looked_at (online), path. None if there is nothing about it yet."""
    return lib.conn.execute("SELECT * FROM lyrics WHERE track_id=?", (track_id,)).fetchone()


def save(lib, track_id, text, source, looked=False):
    """Keep these as the song's lyrics. `looked`: it was looked for online just now."""
    with lib.tx():
        lib.conn.execute(
            "INSERT INTO lyrics(track_id, text, timed, source, words, looked_at) VALUES(?,?,?,?,?,?) ON CONFLICT(track_id) DO "
            "UPDATE SET text=excluded.text, timed=excluded.timed, source=excluded.source, words=excluded.words, shift=0, still=0, "
            "looked_at=COALESCE(excluded.looked_at, looked_at)",
            (track_id, text or None, bool(parse(text)), source, words_of(text) if text else None, time.time() if looked else None))


def not_found(lib, track_id):
    """Remember that it was looked for online; the lyrics it has stay."""
    with lib.tx():
        lib.conn.execute("INSERT INTO lyrics(track_id, looked_at) VALUES(?,?) ON CONFLICT(track_id) DO UPDATE SET "
                         "looked_at=excluded.looked_at", (track_id, time.time()))


def shift(lib, track_id, seconds):
    with lib.tx():
        lib.conn.execute("UPDATE lyrics SET shift=? WHERE track_id=?", (seconds, track_id))


def keep_still(lib, track_id, still):
    """Whether the lyrics of this song stay where they are instead of following it."""
    with lib.tx():
        lib.conn.execute("UPDATE lyrics SET still=? WHERE track_id=?", (int(still), track_id))


def with_words(lib, phrase):
    """Ids of the songs whose lyrics have these words, one after the other; the last may be only begun."""
    words = words_of(phrase)
    if not words.strip():
        return set()
    return {r[0] for r in lib.conn.execute("SELECT track_id FROM lyrics WHERE instr(words, ?)", (words,))}


def having(lib):
    return {r[0] for r in lib.conn.execute("SELECT track_id FROM lyrics WHERE text IS NOT NULL")}


def worth_looking(row, now=None):
    """Could lrclib.net add something to what get() gave: lyrics, or times for them?"""
    if row is None:
        return True
    return not row["timed"] and row["source"] not in SETTLED and (row["looked_at"] or 0) < (now or time.time()) - LOOK_AGAIN


def wanted(lib):
    """The songs with a file to look for online: the ones without lyrics first, and of those the most played."""
    return lib.conn.execute(
        "SELECT t.* FROM tracks t LEFT JOIN lyrics l ON l.track_id=t.id WHERE t.local_path IS NOT NULL AND (l.track_id IS NULL "
        "OR (NOT l.timed AND l.source NOT IN (?,?,?) AND COALESCE(l.looked_at,0)<?)) "
        "ORDER BY l.text IS NOT NULL, t.play_count DESC, t.artist, t.title", (*SETTLED, time.time() - LOOK_AGAIN)).fetchall()


def counts(lib):
    """Of the songs with a file: {"files", "lyrics", "timed", "left" (to look for online)}."""
    r = lib.conn.execute(
        "SELECT COUNT(*) files, COUNT(l.text) lyrics, COALESCE(SUM(l.timed),0) timed FROM tracks t "
        "LEFT JOIN lyrics l ON l.track_id=t.id WHERE t.local_path IS NOT NULL").fetchone()
    return {**dict(r), "left": len(wanted(lib))}


# ---- online ----------------------------------------------------------------------------------------------------------
_ADDED = (r"(?:(?:feat|ft|with|com|participa\w*|prod\w*|remaster\w*|live|ao vivo|ac[uú]stico|acoustic|from|radio|single|album|"
          r"mono|stereo|version|vers[aã]o|official|bonus|deluxe|explicit|original|\d{4})\b|part\.?\s+(?!\d|[ivx]+\b))")


def query_of(row):
    """(artist, title) to look for: the first artist, and the title without "(feat. ...)" or "- Remastered 2011"."""
    artist = re.split(r"\s*[,;]\s*|\s+(?:feat|ft|part)\b\.?", row["artist"] or "", flags=re.I)[0].strip()
    title = row["title"]
    short = re.sub(rf"\s*[(\[]\s*{_ADDED}[^)\]]*[)\]]", "", title, flags=re.I)
    short = re.sub(rf"\s+-\s+{_ADDED}.*$", "", short, flags=re.I)
    short = re.sub(r"\s+(?:feat|ft)\b\.?.*$", "", short, flags=re.I).strip()
    return artist, short or title


def search(artist, title, timeout=20):
    """What lrclib.net has for them, at most 20: dicts with artist, title, album, duration, text (with times if it has
    them), words (the text without) and instrumental. Raises SiteBusy, or OSError without internet."""
    asked = {k: v for k, v in (("artist_name", artist.strip()), ("track_name", title.strip())) if v}
    if not title.strip():
        return []
    request = urllib.request.Request(f"{SITE}?{urllib.parse.urlencode(asked)}", headers={"User-Agent": "desktop-music-player"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            found = json.load(answer)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return []
        if exc.code == 429 or exc.code >= 500:
            raise SiteBusy(f"lrclib.net asks for a break ({exc.code})") from exc
        raise
    except ValueError as exc:
        raise SiteBusy("lrclib.net gave no proper answer") from exc
    return [{"artist": r.get("artistName") or "", "title": r.get("trackName") or "", "album": r.get("albumName") or "",
             "duration": r.get("duration"), "text": r.get("syncedLyrics") or r.get("plainLyrics") or "",
             "words": r.get("plainLyrics") or plain(r.get("syncedLyrics")), "instrumental": bool(r.get("instrumental"))}
            for r in found if isinstance(r, dict)]


def best(row, results):
    """(text, source) of the result that is surely this song; None without one. Times are only taken from a recording of
    the same length: others would be off."""
    artists = [a for a in (norm(x) for x in re.split(r"\s*[,;&]\s*", row["artist"] or "")) if a]
    title = norm(query_of(row)[1])
    ranked = []
    for r in results:
        off = abs(r["duration"] - row["duration"]) if r["duration"] and row["duration"] else None
        its = norm(r["artist"])
        if artists and not any(fuzz.token_set_ratio(a, its) >= 85 for a in artists):
            continue
        if not artists and (off is None or off > SAME_LENGTH):
            continue
        if fuzz.ratio(title, norm(query_of(r)[1])) < 85:
            continue
        fits = off is None or off <= SAME_LENGTH
        if r["instrumental"]:
            if off is not None and fits:
                ranked.append((1, -off, "", INSTRUMENTAL))
            continue
        text = r["text"] if fits and parse(r["text"]) else r["words"]
        if text.strip():
            ranked.append((2 if parse(text) else 1, -(off if off is not None else 30), text, LRCLIB))
    return max(ranked, key=lambda x: x[:2])[2:] if ranked else None


def look(lib, row):
    """Look for a song's lyrics online and keep what is found. True if there is something new."""
    found = best(row, search(*query_of(row)))
    have = get(lib, row["id"])
    if found is None or (have is not None and have["text"] and not parse(found[0])):  # no better than what it has
        not_found(lib, row["id"])
        return False
    save(lib, row["id"], *found, looked=True)
    return True


def look_for_all(lib, stop, tell, pause=None, only=None):
    """Look for every song of `wanted`, one at a time with a pause after each, until `stop` (an Event) is set.
    `tell(done, total, found, row)` hears of each. `only`: of these track ids. Returns why it ended early: "stopped", the
    trouble, or None."""
    pause = PAUSE if pause is None else pause
    rows, found, failed = [r for r in wanted(lib) if only is None or r["id"] in only], 0, 0
    for n, row in enumerate(rows):
        tell(n, len(rows), found, row)
        while True:
            if stop.is_set():
                return "stopped"
            try:
                found += look(lib, row)
                failed = 0
                break
            except SiteBusy as exc:
                failed += 1
                if failed > 3:
                    return str(exc)
                stop.wait(LONG_PAUSE * failed)
            except OSError as exc:  # no internet, or not for a while
                failed += 1
                if failed > 3:
                    return f"lrclib.net cannot be reached: {exc}"
                stop.wait(5 * failed)
        stop.wait(pause)
    tell(len(rows), len(rows), found, None)
    return None
