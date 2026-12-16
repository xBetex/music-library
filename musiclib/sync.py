"""Compare a playlist in the library with the live Spotify/YouTube playlist and apply the difference."""
from .normalize import track_key


def is_spotify(url, source=None):
    return "spotify.com" in url or (source or "").lower() == "spotify"


def fetch_remote(url, source=None, sign_in=""):
    """The live playlist: {"name", "owner", "tracks", "total" (songs it says it has), "complete" (whether "tracks" are all
    of them)}. Source is guessed from the URL; `sign_in` is for YouTube (see youtube_login.py)."""
    if is_spotify(url, source):
        from .spotify_scrape import scrape_playlist_tracks

        pl = scrape_playlist_tracks(url)
        return {"name": pl["name"], "owner": pl["owner"], "tracks": pl["tracks"], "total": pl["total_tracks"],
                "complete": pl.get("complete", True)}
    from .importers import read_youtube_playlist

    pl = read_youtube_playlist(url, sign_in)
    return {"name": pl["name"], "owner": pl["owner"], "tracks": pl["tracks"], "total": pl["expected"], "complete": True}


def diff_playlist(lib, name, remote_tracks, complete=True):
    """new: remote tracks not in the library playlist; gone: library rows no longer online (unknown, so none, unless the
    online playlist was read to its end); remote_total and library_total.

    Songs are compared as library tracks, so a song whose online spelling was merged into another track
    (dedupe, relink) still counts as the same song instead of showing up as new + gone."""
    local_rows = lib.tracks(playlist=name)
    local_ids = {r["id"] for r in local_rows}
    remote_ids, unknown, new = set(), set(), []
    for t in remote_tracks:
        if not t.get("title"):
            continue
        key = track_key(t.get("artist", ""), t["title"])
        tid = lib.track_id_for_key(key)
        if tid is None:
            unknown.add(key)
        else:
            remote_ids.add(tid)
        if tid not in local_ids:
            new.append(t)
    gone = [r for r in local_rows if r["id"] not in remote_ids] if complete else []
    return {"new": new, "gone": gone, "remote_total": len(remote_ids) + len(unknown), "library_total": len(local_rows),
            "read": len(remote_tracks)}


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
