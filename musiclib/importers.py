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


def import_spotify(lib, url) -> dict:
    """Import a public Spotify playlist (no API credentials needed)."""
    from .spotify_scrape import scrape_playlist_tracks

    pl = scrape_playlist_tracks(url)
    n = lib.add_playlist(pl["name"], pl["tracks"], url=pl["url"], source="Spotify", owner=pl["owner"])
    return {"playlist": pl["name"], "tracks": n, "expected": pl["total_tracks"]}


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
