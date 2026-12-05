# Changelog

## Unreleased
- Choose the audio output: *Player > Audio output* lists the sound devices (refreshed each time the menu opens),
  switches without interrupting the track, remembers the choice, and falls back to the system default when a saved
  device is gone. On Windows a device WASAPI refuses by name is retried through DirectSound.
- Fix: downloaded files named `Title [youtube-id].mp3` or `Artist (Symbol) Title [id].mp3` were added as separate,
  artist-less tracks instead of being linked to the library track. `scan` now strips the video id and a repeated
  `Artist - ` prefix, and files without an artist are matched against all tracks that still lack a file (with the same
  Part/Live/remix and length guards as `dedupe`).
- New `musiclib relink` (preview; `--apply` to merge) and *Library > Relink loose files...* repair entries that were
  already added that way.

## 0.3.0
- Discord Rich Presence ("Listening to ..." with title, artist and a progress timer), like the foobar2000 Discord
  plugins: off by default, toggled in View, throttled, cleared on stop/exit. `presence-check` tests the setup.
  Optional extra: `pip install "musiclib[presence]"`.
- Downloads: the cookie fallback now also recovers from HTTP 403 (rejected cookies) and from "could not copy cookie
  database", and tries "no cookies" right after the requested browser, before Firefox/`cookies.txt`.
- Spotify import: understand Spotify's current page layout (`itemV3`). The old parser found no tracks and the importer
  silently fell back to a headless browser; now it is fast again and also reads track lengths.

## 0.2.0
- Built-in player (queue, seek, volume, shuffle, repeat, cover art, play counts) in the desktop app.
- Smart shuffle weighted towards unheard tracks with a repeat cooldown; "Surprise me" / `random --forgotten`.
- Downloads: YouTube match chosen by title, length and channel instead of the first hit; artist/title tags and
  square cover art embedded; automatic cookie fallback; `retry-failed`.
- `tag` command to fill empty artist/title tags of local files.
- Duration-aware duplicate detection; Chromaprint fingerprints (`fingerprint`, `dedupe --audio`).
- Stats dashboard (HTML) and `stats --full`.
- Smart playlists (saved queries) in CLI and app.
- Discord webhook posting of playlists.
- Dark/light theme, sortable columns.
- Packaging: `pyproject.toml`, console scripts, CI.
- Existing databases are migrated automatically (new columns are added in place).

## 0.1.0
- Initial single-database library: legacy JSON, Spotify and YouTube import, folder scan, fuzzy dedupe,
  yt-dlp downloads, random pick, `.m3u` export, playlist update/diff, Tkinter app.
