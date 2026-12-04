"""Compare a playlist in the library with the live Spotify/YouTube playlist and apply the difference."""
from .normalize import track_key


def fetch_remote(url, source=None):
    """Return (name, owner, tracks) from the live playlist. Source is guessed from the URL."""
    if "spotify.com" in url or (source or "").lower() == "spotify":
        from .spotify_scrape import scrape_playlist_tracks

        pl = scrape_playlist_tracks(url)
        return pl["name"], pl["owner"], pl["tracks"]
    import yt_dlp
    from .importers import _yt_entry_to_track

    opts = {"extract_flat": "in_playlist", "quiet": True, "skip_download": True, "ignoreerrors": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    entries = [e for e in (info.get("entries") or []) if e and e.get("title")
               and e["title"] not in ("[Deleted video]", "[Private video]")]
    return info.get("title"), info.get("uploader") or info.get("channel"), [_yt_entry_to_track(e) for e in entries]


def diff_playlist(lib, name, remote_tracks):
    """new: remote tracks not in the library playlist; gone: library rows no longer online;
    missing: rows of the (updated) playlist without a local file."""
    local_rows = lib.tracks(playlist=name)
    local_keys = {r["key"] for r in local_rows}
    remote_keys = {track_key(t.get("artist", ""), t["title"]) for t in remote_tracks if t.get("title")}
    new = [t for t in remote_tracks if t.get("title") and track_key(t.get("artist", ""), t["title"]) not in local_keys]
    gone = [r for r in local_rows if r["key"] not in remote_keys]
    return {"new": new, "gone": gone, "remote_total": len(remote_keys), "library_total": len(local_rows)}


def apply_diff(lib, name, diff, remove_gone=False, url=None, owner=None):
    """Add new tracks to the playlist; optionally unlink tracks that left it (tracks themselves are kept)."""
    added = lib.add_playlist(name, diff["new"], url=url, owner=owner) if diff["new"] else 0
    removed = 0
    if remove_gone and diff["gone"]:
        pid = lib.playlist_id(name)
        with lib.tx():
            for r in diff["gone"]:
                lib.conn.execute("DELETE FROM playlist_tracks WHERE playlist_id=? AND track_id=?", (pid, r["id"]))
                removed += 1
    return {"added": added, "removed": removed}
