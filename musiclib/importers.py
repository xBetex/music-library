import json
import os
import re
from pathlib import Path

from .normalize import split_filename


def import_legacy_json(lib, path) -> dict:
    """Import the JSON formats used by the old tools.

    * dict  name -> {url, source, owner, songs:[{artist,title,url}]}  (playlists.json, playlists_cache.json)
    * list  [{title, artist, filepath, duration}]                     (music_list.json, local files)
    """
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    summary = {"playlists": 0, "tracks": 0}
    if isinstance(data, dict):
        for name, pl in data.items():
            pl = pl if isinstance(pl, dict) else {}
            name = _free_name(lib, name, pl.get("url"))
            n = lib.add_playlist(
                name, pl.get("songs", []),
                url=pl.get("url"), source=pl.get("source"), owner=pl.get("owner"),
            )
            summary["playlists"] += 1
            summary["tracks"] += n
    elif isinstance(data, list):
        with lib.tx():
            for item in data:
                if not item.get("title"):
                    continue
                lib.upsert_track(
                    item.get("artist", ""), item["title"],
                    local_path=item.get("filepath"), duration=item.get("duration"),
                )
                summary["tracks"] += 1
    else:
        raise ValueError(f"Unrecognised JSON layout in {path}")
    return summary


_YT_LIST = re.compile(r"[?&]list=([\w-]+)")


def _source_id(url):
    """What identifies an online playlist: YouTube's list id (the same playlist has links of several shapes,
    e.g. playlist?list=X and watch?v=Y&list=X), otherwise the link itself."""
    m = _YT_LIST.search(url or "")
    return m.group(1) if m else (url or "").strip().rstrip("/")


def _free_name(lib, name, url):
    """Playlist names are unique in the library. Re-importing the same link updates its playlist, but a
    different playlist that happens to have the same name gets "name (1)", "(2)"... instead of being merged:
    another online playlist, one you made (merged, it became read-only and took the other one's songs and owner)
    or a smart playlist."""
    n, candidate = 0, name
    while True:
        row = lib.conn.execute("SELECT url, source FROM playlists WHERE name=?", (candidate,)).fetchone()
        if row is None:
            if lib.smart_query(candidate) is None:
                return candidate
        elif row["source"] != lib.MANUAL and (
                _source_id(row["url"]) == _source_id(url)  # the same online playlist again (or both without a link)
                or (n == 0 and (not url or not row["url"]))):  # the old tools' JSON has no links: matched by name
            return candidate
        n += 1
        candidate = f"{name} ({n})"


def import_spotify(lib, url) -> dict:
    """Import a public Spotify playlist (no API credentials needed)."""
    from .spotify_scrape import scrape_playlist_tracks

    pl = scrape_playlist_tracks(url)
    name = _free_name(lib, pl["name"], pl["url"])
    n = lib.add_playlist(name, pl["tracks"], url=pl["url"], source="Spotify", owner=pl["owner"])
    if pl.get("complete"):
        lib.mark_checked(name, pl["total_tracks"])
    return {"playlist": name, "tracks": n, "expected": pl["total_tracks"]}


def import_spotify_profile(lib, profile_url, on_count=None, cancel=None, log=print) -> dict:
    """Import every public playlist listed on a Spotify profile (open.spotify.com/user/<id>).

    A logged-out profile page lists only about ten playlists even when the profile has more; `listed`
    and `total` in the result show the difference. One playlist failing does not stop the others.
    """
    from .spotify_scrape import scrape_profile

    prof = scrape_profile(profile_url)
    pls = prof["playlists"]
    summary = {"profile": profile_url, "owner": prof["owner"], "total": prof["total"], "listed": len(pls),
               "imported": [], "failed": [], "tracks": 0}
    for n, pl in enumerate(pls, 1):
        if cancel is not None and cancel.is_set():
            break
        try:
            r = import_spotify(lib, pl["url"])
            summary["imported"].append(r)
            summary["tracks"] += r["tracks"]
            log(f"{prof['owner'] or profile_url}: {r['playlist']} ({r['tracks']}/{r['expected']})")
        except Exception as e:  # noqa: BLE001 - keep going with the other playlists
            summary["failed"].append({"name": pl["name"], "url": pl["url"], "error": str(e)})
            log(f"{pl['name']}: FAILED {e}")
        if on_count:
            on_count(n, len(pls))
    return summary


def _yt_entry_to_track(entry):
    title = entry.get("title") or ""
    artist = entry.get("artist") or ""
    if not artist:
        artist, title = split_filename(title)
    if not artist:
        artist = (entry.get("uploader") or entry.get("channel") or "").removesuffix(" - Topic")
    url = entry.get("url") or entry.get("webpage_url") or ""
    if url and not url.startswith("http") and entry.get("id"):
        url = f"https://www.youtube.com/watch?v={entry['id']}"
    out = {"artist": artist, "title": title, "url": url}
    if isinstance(entry.get("duration"), (int, float)) and entry["duration"] > 0:
        out["duration"] = float(entry["duration"])
    return out


class _ErrorCollector:
    """yt-dlp logger that keeps the error messages (with ignoreerrors yt-dlp reports a failure instead of raising)."""

    def __init__(self):
        self.errors = []

    def debug(self, msg):
        pass

    info = warning = debug

    def error(self, msg):
        plain = re.sub(r"\x1b\[[0-9;]*m", "", str(msg))  # yt-dlp colours "ERROR:" on a terminal
        self.errors.append(re.sub(r"^\s*ERROR:\s*", "", plain).strip())


def _ask_youtube(url, sign_in, what):
    """What yt-dlp says about a link, without downloading it. Your sign-in, as chosen in `sign_in` (see youtube_login.py),
    is only used if YouTube asks for one. Raises ValueError with a readable reason when the link cannot be read."""
    import yt_dlp

    from . import youtube_login
    from .download import failure_reason

    for cookies in youtube_login.ways(sign_in):
        log = _ErrorCollector()
        opts = {"extract_flat": "in_playlist", "quiet": True, "skip_download": True, "ignoreerrors": True,
                "logger": log, **cookies}
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
        why = log.errors[-1] if log.errors else "no answer from YouTube"
        if info or not youtube_login.asks(why):
            break
    if not info:
        why = failure_reason(why) if youtube_login.asks(why) else why
        raise ValueError(f"Could not read the YouTube {what} {url}: {why}")
    return info


def read_youtube_playlist(url, sign_in="") -> dict:
    """{"name", "owner", "tracks", "expected"} of a YouTube playlist (yt-dlp flat extraction). Raises ValueError with a
    readable reason when the link cannot be read or is not a playlist."""
    info = _ask_youtube(url, sign_in, "playlist")
    if "entries" not in info:
        raise ValueError(f"{url} is a single video, not a playlist (use a link with 'list=' in it)")
    raw = info.get("entries") or []
    entries = [e for e in raw if e and e.get("title") and e["title"] not in ("[Deleted video]", "[Private video]")]
    return {"name": info.get("title") or "YouTube playlist", "owner": info.get("uploader") or info.get("channel"),
            "tracks": [_yt_entry_to_track(e) for e in entries], "expected": len(raw)}


def import_youtube(lib, url) -> dict:
    """Import a YouTube playlist (yt-dlp flat extraction)."""
    from .youtube_login import choice

    pl = read_youtube_playlist(url, choice(lib))
    name = _free_name(lib, pl["name"], url)
    n = lib.add_playlist(name, pl["tracks"], url=url, source="YouTube", owner=pl["owner"])
    lib.mark_checked(name, pl["expected"])
    return {"playlist": name, "tracks": n, "expected": pl["expected"]}


# ---- one box for any link, or a name ---------------------------------------------------------------------------------
_SPOTIFY = re.compile(r"https?://open\.spotify\.com/(?:intl-[a-z]+/)?(track|album|playlist)/(\w+)", re.I)
_YOUTUBE = re.compile(r"https?://(?:[\w-]+\.)?(?:youtube\.com|youtu\.be)/", re.I)
_YT_VIDEO = re.compile(r"(?:[?&]v=|youtu\.be/|/shorts/|/live/)([\w-]{11})")
HOW = ("Paste a Spotify or YouTube link to a song, an album or a playlist, or type a song as Artist - Title "
       "(with spaces around the dash).")


def look_up(lib, text) -> dict:
    """What a link, or "Artist - Title", stands for. Nothing is added to the library yet (add_found does that).
    {"kind": "song", "album" or "playlist", "name", "tracks", "have" (how many of them have a file), ...}"""
    text = text.strip()
    spotify, video = _SPOTIFY.match(text), _YT_VIDEO.search(text)
    if spotify:
        found = _look_up_spotify(spotify[1].lower(), spotify[2])
    elif _YOUTUBE.match(text) and video:  # also when the video was opened from a playlist: a song was meant, not hundreds
        from .youtube_login import choice

        url = f"https://www.youtube.com/watch?v={video[1]}"
        info = _ask_youtube(url, choice(lib), "video")
        found = _one_song(_yt_entry_to_track({**{k: info.get(k) for k in ("title", "artist", "uploader", "channel",
                                                                          "duration")}, "url": url}))
    elif _YOUTUBE.match(text):
        from .youtube_login import choice

        pl = read_youtube_playlist(text, choice(lib))
        found = {"kind": "playlist", "source": "YouTube", "url": text, "online": pl["expected"], **pl}
    elif "://" in text:
        raise ValueError(f"musiclib can't read this link.\n\n{HOW}")
    else:
        artist, title = split_filename(text)
        if not artist or not title:
            raise ValueError(HOW)
        found = _one_song({"artist": artist, "title": title})
    if not found["tracks"]:
        raise ValueError("There are no songs in it that can be read.")
    found["have"] = sum(_has_file(lib, t) for t in found["tracks"])
    return found


def _one_song(track):
    return {"kind": "song", "name": " - ".join(x for x in (track["artist"], track["title"]) if x), "tracks": [track]}


def _look_up_spotify(kind, its_id):
    from . import spotify_scrape as spotify

    if kind == "playlist":
        pl = spotify.scrape_playlist_tracks(f"https://open.spotify.com/playlist/{its_id}")
        return {"kind": "playlist", "source": "Spotify", "online": pl["total_tracks"] if pl.get("complete") else None, **pl}
    name, tracks = spotify.read_embed(kind, its_id)
    # an album can't be updated from its link as a playlist can, so it is kept without one
    return _one_song(tracks[0]) if kind == "track" else {
        "kind": "album", "source": "Spotify", "url": None, "owner": None, "online": None, "name": name, "tracks": tracks}


def _has_file(lib, track):
    its_id = lib.track_id(track["artist"], track["title"])
    row = its_id and lib.conn.execute("SELECT local_path FROM tracks WHERE id=?", (its_id,)).fetchone()
    return bool(row and row["local_path"] and os.path.exists(row["local_path"]))


def add_found(lib, found) -> list:
    """Put what look_up found into the library: a song by itself, several as a playlist. Returns the songs' ids."""
    if found["kind"] == "song":
        track = found["tracks"][0]
        with lib.tx():
            return [lib.upsert_track(track["artist"], track["title"], track.get("url"), duration=track.get("duration"))]
    name = _free_name(lib, found["name"], found["url"])
    lib.add_playlist(name, found["tracks"], url=found["url"], source=found["source"], owner=found["owner"])
    if found["online"] is not None:
        lib.mark_checked(name, found["online"])
    return [r["id"] for r in lib.tracks(playlist=name)]
