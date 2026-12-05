import json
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
            songs = pl.get("songs", []) if isinstance(pl, dict) else []
            n = lib.add_playlist(
                name, songs,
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


def _free_name(lib, name, url):
    """Playlist names are unique in the library. Re-importing the same link updates its playlist, but a
    different playlist that happens to have the same name gets "name (1)", "(2)"... instead of being merged."""
    n, candidate = 0, name
    while True:
        row = lib.conn.execute("SELECT url FROM playlists WHERE name=?", (candidate,)).fetchone()
        if row is None or not url or not row["url"] or row["url"] == url:
            return candidate
        n += 1
        candidate = f"{name} ({n})"


def import_spotify(lib, url) -> dict:
    """Import a public Spotify playlist (no API credentials needed)."""
    from .spotify_scrape import scrape_playlist_tracks

    pl = scrape_playlist_tracks(url)
    name = _free_name(lib, pl["name"], pl["url"])
    n = lib.add_playlist(name, pl["tracks"], url=pl["url"], source="Spotify", owner=pl["owner"])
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


def import_youtube(lib, url) -> dict:
    """Import a public YouTube playlist (yt-dlp flat extraction, no login)."""
    import yt_dlp

    opts = {"extract_flat": "in_playlist", "quiet": True, "skip_download": True, "ignoreerrors": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    entries = [e for e in (info.get("entries") or []) if e and e.get("title")
               and e["title"] not in ("[Deleted video]", "[Private video]")]
    n = lib.add_playlist(
        info.get("title") or "YouTube playlist",
        [_yt_entry_to_track(e) for e in entries],
        url=url, source="YouTube", owner=info.get("uploader") or info.get("channel"),
    )
    return {"playlist": info.get("title"), "tracks": n, "expected": len(info.get("entries") or [])}
