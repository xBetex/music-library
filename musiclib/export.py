from pathlib import Path


def playlist_rows(lib, name):
    """Tracks of a regular playlist, or of a saved smart playlist with that name."""
    if lib.playlist_id(name) is not None:
        return lib.tracks(playlist=name)
    if lib.smart_query(name):
        from . import smart

        return smart.run_named(lib, name)
    return []


def export_m3u(lib, playlist, out):
    """Write an .m3u of the playlist's local files; returns (written, skipped)."""
    rows = playlist_rows(lib, playlist)
    lines, skipped = ["#EXTM3U"], 0
    for r in rows:
        if not r["local_path"]:
            skipped += 1
            continue
        lines.append(f"#EXTINF:{int(r['duration'] or -1)},{r['artist']} - {r['title']}")
        lines.append(r["local_path"])
    Path(out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(lines) // 2, skipped
