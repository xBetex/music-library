# musiclib, described for an LLM

This file explains the whole program to a language model that has not seen its code. It describes version 0.11.2 (January 2027). Where it and the code disagree, the code is right. `README.md` is the user's manual, `docs/GUIA.md` the Portuguese one, `CHANGELOG.md` the history.

## 1. What it is

musiclib is a personal, local music library and player. It joins music that is scattered across Spotify playlists, YouTube playlists and folders of audio files into one library, shows which songs have no file yet, downloads those, and plays everything.

- **Type:** a Python desktop app (Tkinter) plus a command line, over one SQLite file. No server, no account, no telemetry.
- **Platforms:** made for Windows 10/11. The app and the commands also run on Linux (tested in CI); macOS is not tested in CI. The parts that are Windows only are marked below.
- **Scale it is built for:** tens of thousands of songs, hundreds of playlists.
- **Licence and source:** MIT, <https://github.com/xBetex/music-library>. A personal project, not a product.
- **It is not:** a streaming client, a Spotify API client, a tag database like MusicBrainz Picard, or multi-user. It cannot create or change playlists on Spotify or YouTube.

### The central idea
A **track** is a song, not a file. One row holds the song's Spotify link, YouTube link and local file path together, and any of them may be empty. **Playlists** point at tracks. Importing the same song from three playlists gives one track in three playlists.

Two songs are the same track when their **key** is equal: `normalize.track_key(artist, title)`, which is `norm(artist) + "|" + norm(title)`. `norm` lowercases, strips accents and punctuation, and drops bracketed noise such as "(Official Video)" or "[Remastered]". A title of symbols only ("???") keeps them. Keys are unique in the database, so two different songs with the same key cannot both be in the library. "Song" and "Song (feat. Y)" have different keys.

### Words used in the code and the app
| Word | Meaning |
|---|---|
| local | the track has a `local_path` |
| missing | the track has no file, so it can be downloaded |
| orphan | the track is in no playlist |
| manual playlist | one you made in musiclib (`source='manual'`); the only kind whose songs and name can be edited |
| imported playlist | a mirror of a Spotify/YouTube playlist; it can be updated or deleted, not edited |
| smart playlist | a saved query, shown with a ★; it has no stored songs |
| up next / queue | songs lined up by hand; they play before the rest of the list that is playing (the "context") |

## 2. Requirements and how to run it

Python 3.10 or newer with Tkinter.

| Needed for | What |
|---|---|
| always installed by pip | yt-dlp, rapidfuzz, mutagen, requests, pyperclip, pygame, playwright |
| downloads | `ffmpeg` on PATH |
| covers | Pillow (extra `art`) |
| Discord status | pypresence (extra `presence`) |
| Spotify playlists longer than one page | Microsoft Edge, driven hidden by playwright |
| downloads with a YouTube sign-in | Deno; the app offers to install it through pip |
| audio fingerprints | `fpcalc` (Chromaprint) on PATH, or `MUSICLIB_FPCALC` |

```bash
pip install -e ".[art]"
musiclib-gui                 # the app;  also: python -m musiclib.gui, or MusicLibrary.bat on Windows
musiclib <command> --help    # the command line;  also: python -m musiclib <command>
```
`Instalar.bat` does the whole installation on Windows for people who do not program.

**Which library is opened**, the same for the app and the commands: `--db PATH` (before the command), else `$MUSICLIB_DB`, else `library.db` in the current folder, else `library.db` in the project folder (or, without a project folder, `%APPDATA%\musiclib` or `~/.local/share/musiclib`). **Every command opens that library and upgrades its schema**, even one that only reads. When experimenting, always pass `--db` with a scratch file.

Beside the library live `failed_downloads.json`, `musiclib.log` (the error log), and while it is open `library.db-wal` and `library.db-shm`. Backups go to `backups` beside it, or to `musiclib-backups` in the user's folder when the library is on another drive.

Environment variables: `MUSICLIB_DB`, `MUSICLIB_FPCALC`, `MUSICLIB_DISCORD_WEBHOOK`, `MUSICLIB_DISCORD_CLIENT_ID`, `MUSICLIB_DISCORD_IMAGE`; tests only: `MUSICLIB_REQUIRE_DISPLAY`.

## 3. What the user can do

**Get songs in**
- Import public Spotify playlists and profiles (by reading the public web pages, no login or API key) and YouTube playlists (through yt-dlp).
- Scan a folder, or name **watched music folders** whose changes come in by themselves. Files are matched to tracks by tags or by an `Artist - Title` file name: first exactly, then fuzzily; what matches nothing becomes a new track.
- Check one or all imported playlists for new and removed songs, with pauses between requests; nothing changes until the user chooses.

**Get the missing files:** choose missing songs and download them as tagged 192 kbps mp3 with cover art. Failures are listed with a plain reason and can be retried.

**Browse:** five pages, *Songs, Playlists, Albums* (table or grid of covers), *Folders* and *Favourites*; filters by playlist, owner and All/Local/Missing; a search over title, artist, album, playlist and owner that ignores accents and word order and takes the terms of smart playlists; columns the user can choose, move and sort.

**Play:** queue, seek, volume, mute, shuffle, repeat, output device, history, mini player, tray icon, buttons in the taskbar preview, notifications, global hotkeys and media keys (the last five are Windows only). The **random pick** (the dice) favours songs not heard lately. After a restart it carries on with the same queue, song and position.

**Lyrics:** shown in a side tab or a window, following the song when they have times. They come from the file's tags, an `.lrc` file beside it, lrclib.net (only once the user has allowed it) or the user's own text, and are kept in the library.

**Keep it tidy:** edit details of one or many songs (also written to the files' tags, with undo), find duplicates by name or by fingerprint, find second copies, low quality and damaged files, relink loose files, write tags, delete files to the Recycle Bin, daily backups with restore.

**Share:** export `.m3u`, copy links, post a playlist to a Discord channel through a webhook, show the song playing on Discord (opt-in), a statistics page in HTML.

**Map (optional):** a page with the songs as stars, by sound and by what the lyrics are about; a click plays one and the closest ones follow. A box there takes a link or "Artist - Title" and downloads it, gets its lyrics and puts it on the map. In a browser window: the map in 3D, and a full-screen world made by the song that plays, which follows the player.

### Commands
```
import-json  import-spotify  import-spotify-profile  import-youtube  scan  prune  relink  dedupe  fingerprint
missing  download  retry-failed  tag  update-playlist  links  discord-post  random  presence-check
playlists  playlist-new  playlist-delete  playlist-rename  playlist-add  playlist-remove
stats  history  map  smart-save  smart-list  smart-run  smart-delete  smart-help  export-m3u
```
`relink`, `dedupe`, `tag` and `update-playlist` only show what they would do unless given `--apply`. `prune` forgets deleted files at once, and takes out the songs with nothing left only with `--apply`. Others act at once, for example `download` (which wants `--yes` above 500 songs) and `playlist-delete --files` (moves files to the Recycle Bin). `discord-post` sends at once unless given `--dry-run`.

### Smart playlist queries (`smart.py`)
Terms are separated by spaces and all must match; `-` in front negates; quotes hold spaces together.

| Terms | Meaning |
|---|---|
| `local` `missing` `orphan` `favourite` | see the words above; `favourite` has the heart |
| bare words, `artist:x` `title:x` `album:x` `genre:x` | contains x, accents and case ignored |
| `any:"some words"` | all the words, in any order, where the app's search box looks: artist, title, album, names and owners of playlists |
| `lyrics:"some words"` | these words in a row in the lyrics the library has |
| `playlist:x` `owner:x` `playlists:>=3` | in a playlist whose name or owner contains x; in how many playlists |
| `year:1990..1999` `plays:0` `duration:2:30..4:00` | numbers with `>` `>=` `<` `<=` `=` or a range `a..b` |
| `played:<7d` `unplayed:90d` `added:<30d` | ages in `h d w mo y`; never played counts as infinitely long ago |
| `has:spotify` `has:youtube` `has:file` `has:album` `has:year` `has:genre` `has:lyrics` | what the track has |

Example: `local favourite unplayed:90d -genre:rock`. There is no OR.

## 4. Data model (SQLite, `db.py`)

| Table | Holds |
|---|---|
| `tracks` | `id, artist, title, key (unique), spotify_url, youtube_url, local_path, duration (s), play_count, last_played, added_at, fingerprint, album, year, track_no, genre, favourite, tags_path` |
| `playlists` | `id, name (unique), url, source, owner, checked_at, online_total` |
| `playlist_tracks` | `playlist_id, track_id, position`; a song is at most once in a playlist |
| `plays` | one row per listen: `track_id, played_at` |
| `smart_playlists` | `name, query` |
| `settings` | text `key, value`: theme, volume, window, filters, the queue (`session`, JSON), folders, switches |
| `track_aliases` | `key, track_id`: spellings that were merged or edited away, pointing at the track that stayed |
| `seen_files` | `path, size, changed, track_id` of files a scan has read, so unchanged ones are not read again |
| `lyrics` | per `track_id`: `text` (LRC if it has times), `timed, source, words` (searchable form), `shift, still` (1: do not follow the song), `path, looked_at` |

Facts that are easy to get wrong:
- Times are Unix seconds. `year` is text. `track_no` of the second disc starts at 1001.
- `local_path` set does not prove that the file exists. `files.gone_files` tells a deleted file from one on a drive that is not connected; only the first counts as missing.
- `tags_path` is the file the album, year and genre were read from; a different `local_path` means they are to be read again.
- A playlist and a smart playlist can never have the same name.
- Looking a track up by key must go through `Library.track_id_for_key`, which also knows the aliases. That is why merged songs stay merged when a playlist is updated.
- `lyrics.source` is `file`, `lrclib`, `yours`, `instrumental`, `none` (the user wants none) or empty.
- The schema changes by adding to `SCHEMA` (`CREATE TABLE IF NOT EXISTS`) and to the column lists in `Library._migrate`. There is no version number; old libraries must open without a manual step.
- The database is in WAL mode: the window reads while a background task writes. A second writer waits up to 5 seconds, then gets `sqlite3.OperationalError`.
- Write inside `with lib.tx():`, which saves everything or, after an error, nothing. One inside another is saved with the outer one.
- `track_key` must give old libraries the same keys. If it has to change, raise `KEYS_MADE` in `db.py` and make the old keys again in `_migrate`.

## 5. How the code is put together

```
cli.py ─┐                                 ┌─ db.py (Library: all tables)
        ├─> modules without any window ───┤
gui.py ─┘   (import, files, download, ...)└─ files on disk, Spotify, YouTube, lrclib.net, Discord
  └─ ui/*.py  one mixin class per area of the window
```
Most of the logic is in modules that know nothing about Tkinter and take a `Library` as first argument, so the app, the commands and the tests share it.

### Modules in `musiclib/`
| Module | Job |
|---|---|
| `db.py` | `Library`: schema, upgrades, tracks, playlists, plays, settings; `tx()` is the transaction |
| `normalize.py` | `norm`, `track_key`, `fold` (for searching), splitting and making file names |
| `importers.py`, `spotify_scrape.py` | reading playlists from JSON, Spotify pages and YouTube |
| `sync.py`, `update_all.py` | the difference between a playlist and its online version; the same for all, politely |
| `files.py`, `watch.py` | scanning, what is new or gone, relinking, Recycle Bin; watching folders |
| `tags.py`, `details.py` | reading and writing tags and covers; editing a song's details with undo |
| `dedupe.py`, `fingerprint.py`, `checkup.py` | duplicates by name, by sound; copies, low quality, damage |
| `resolver.py`, `download.py` | choosing YouTube videos; downloading, the failure list, replacing files |
| `youtube_login.py`, `updates.py` | the user's YouTube sign-in; updating yt-dlp, installing Deno |
| `lyrics.py` | LRC times, lyrics in files, the library and lrclib.net, choosing the right ones |
| `player.py` | `Player`: pygame mixer, context and up next, shuffle, repeat, resuming |
| `pick.py`, `smart.py`, `history.py`, `stats.py` | random pick, queries, play log, dashboard |
| `share.py`, `export.py`, `art.py`, `presence.py` | Discord webhook, `.m3u`, cover links, Discord status |
| `backup.py`, `errors.py` | daily copies and restoring; the error log |
| `songmap/` | the map: `parts` (packages and models, fetched after a yes), `work` (the long work, in a process of its own at the lowest priority), `sound`, `words`, `arrange` (what songs sound like, what they are about, where they go), `ahead` (beats and drops), `sky` (the stars as a picture, for the Map page), `store`, `server` and `web/` (the page) |
| `theme.py`, `menus.py` | colours; the app's own drop-down and right-click menus |
| `playlist_page.py`, `browse.py`, `ui/map_page.py` | the Playlists page; the Albums and Folders pages; the Map page |
| `tray.py`, `taskbar.py`, `hotkeys.py`, `player_key.py` | Windows integration through ctypes; one window per library |
| `cli.py`, `gui.py`, `launch.py` | the command line; the `App` class and its start; what a taskbar pin runs |

### The window (`gui.App`)
`App` inherits from 19 mixins in `musiclib/ui/` and from `tk.Tk`. They share state through `self`, so a method or attribute name must be unique over all of them. Main ones: `main_area` (song list, filters, search), `side_panel`, `playing` (player bar, session), `playlists`, `downloads`, `library_tools`, `lyrics_window`, `music_folders`, `edit_details`, `mini`, `desktop` (tray, taskbar, hotkeys), `song_map`, `get_music` (from a link to the map, step by step), `tasks`, `upkeep`.

`ui/song_table.py` is a Treeview that holds only the rows on screen; the app talks to it through `set_rows`, `selection`, `see` and so on. Never fill a plain Treeview with the whole library. It cuts long texts to their column as it draws them (`ui/text_fit.py`); `set()` gives them whole. The widths of its columns are shared out by `_fit_columns` (`ui/main_area.py`) from `_own_widths`; columns made wider by hand than the list (`_wide`) stay so and it scrolls sideways (`scroll_sideways` in `ui/side_scroll.py`). `ui/divider.py` is the line between the main area and the side panel.

The search box reads smart terms with `smart.split_search`, which forgives what `compile_query` refuses: unfinished terms, apostrophes, and titles that look like terms. The search must stay quick with 40,000 songs, so `smart.Context` remembers normalized texts and is kept until the songs are read again.

### Threads
- Tkinter is touched only by the main thread. Other threads put messages on `self.q`, which `_pump` empties every 100 ms.
- `refresh()` reads the songs again only when `Library.version()` has changed (any write but this connection's to the settings) or `_base` was set to None; the other pages do the same.
- pygame is loaded on a thread after the window shows, and then the last queue comes back (`_restore_session_soon`). Covers are read on a thread too (`_cover_waits` in `ui/side_panel.py`).
- `self.run_bg(label, fn, on_done, cancellable)` runs `fn(lib, job)` on a thread **with a database connection of its own**. One such task runs at a time. `job(text)` sets the status line, `job.count(done, total)` the progress bar, `job.cancel` is an Event.
- `_tick` runs every 250 ms: the player, the position, the lyrics. The player goes on to the next song only when `tick()` is called.
- The folder watch, hotkeys, tray icon, Discord status and reading of covers and lyrics have threads of their own.

## 6. Rules the program follows

**Matching a file to a song** (`files.scan_folder`): a moved file is known by its size and time and keeps its song; then exact key; then, among songs still without a file, the same title by the same first artist with more or fewer guests named (`normalize.same_artists`); then fuzzy (90). `relink` matches the same way. Files that a scan has read and that did not change are skipped.

**Leftovers** (`files.find_leftovers`): songs with no file, no link and in no playlist, from files deleted since. Prune shows them and, after a yes, merges each into the same song under another name or removes it with its plays. Favourites without such a song stay.

**Duplicates by name** (`dedupe.py`): `token_sort_ratio` of 95 or more (90 if the lengths are within 2 s). Never if the lengths differ by more than 10 s, or if numbers, Roman numerals or words such as live, remix or acoustic differ. Merging adds up the plays, joins the playlists, fills gaps (file, links, details) from the dropped track, and leaves an alias.

**Choosing a video** (`resolver.py`): 8 search results are scored by title, artist or channel, and length, with a penalty for live, cover, remix and the like unless the song's own title has the word. Below 45 nothing is taken. After the best one, up to 3 others are kept if they surely are the same song and within 10 s of its length.

**Downloading** (`download.py`): 4 at a time. For each song: its own YouTube link if it has one, then the search. A refused video gives way to the next. The user's sign-in is tried last and only for videos that asked for one; it goes first only after 3 songs in a row needed it. It is read from Firefox (or a `cookies.txt`) when needed and never stored. Chrome and Edge cannot be read on Windows.

**A listen counts** after 30 seconds, or half the song if that is shorter.

**Random pick** (`pick.py`): weight `1 / (1 + plays)`, times 3 if never played, otherwise growing with the time since the last listen up to about 13 times; songs of the last 7 days are left out when there are enough others.

**Lyrics online** (`lyrics.py`): one song at a time, with a second's pause between songs when getting them for the whole library. Artist and title must match (85), and times are only taken from a recording within 4 s of the same length. What is found is kept for good. A song without any, or with lyrics that have no times, is looked for again after 30 days.

**Being polite to sites:** pauses between requests, and a break when the site answers 429.

### What leaves the computer
| To | What | When |
|---|---|---|
| Spotify, YouTube | links to songs, albums and playlists; artist and title as a search | imports, updates, downloads, the box on the Map page |
| lrclib.net | artist and title | only once lyrics online are allowed |
| Discord app | title, artist, cover link | only if switched on |
| Spotify oEmbed, Apple iTunes Search | a track link, or artist and title | covers for the Discord status |
| a Discord webhook | playlist and song links | only when the user posts |
| pypi.org | pip installs | updating yt-dlp, getting Deno or what the map needs, after a yes |
| essentia.upf.edu, huggingface.co | downloads of the map's models | making the map for the first time, after a yes |
| cdn.jsdelivr.net, storage.googleapis.com | downloads of the hand tracking | the first `H` inside a song, after a yes |

`library.db` is private: it has the listening history, and a saved webhook in plain text.

### The map (`songmap/`)
- Nothing of it is imported when musiclib starts but `parts` and `work`, which need no package. numpy, onnxruntime and sentencepiece are the extra `map`.
- All of it is in the folder `map` beside the library: `heard.db` (what the models made of each song and text), `map.json`, `models`, and `browser` (the settings of its window). `MUSICLIB_MAP_MODELS` names another folder for the models.
- Arranging the whole map (t-SNE, `arrange.place`) takes over a minute of several cores. So the stage `place` puts new songs beside the ones they are most like (`arrange.beside`) until they are more than `MANY` of all; the stage `afresh` always does it whole.
- *Play similar songs* (`songs.similar`) spreads out from the lists of closest songs in `map.json`, so it stays close to the song chosen. A click on a star walks from each song to the next (`sky.walk`) and ends up elsewhere, on purpose.
- While the map on its page is turned, it is drawn at half the width and height (`_move`, `_rest`).
- The models are checked by SHA256. The sound model is CC BY-NC-SA 4.0: never put it into the repository or a release.
- Several background tasks in a row go through `_go_through` in `ui/get_music.py`. A step that returns None was cancelled, and nothing follows. Everything a path will do online is named in its one question (`_ask_path`).
- **One player**: with the app open, the browser pages make no sound. They play the same file through a gain of 0, because they draw from it, and keep in step with the app's player (`follow` in `index.html`, usually within 20 ms): `GET /now` says where it is, the event `now` comes when it changes (`tell_now`), and what is done on a page goes to `POST /do` -> `wish_of` -> `_map_says`. Only `musiclib map` on the command line has no player: `now()` is empty there, and the page plays and counts by itself.
- *Inside* opens at `/?inside=<id>`, in a small window with `&small` (`keep_on_top` finds that window by `SIGN`, the end of its title). `/map.json?with=<id>` has the song also if it has no place on the map.
- The server listens on 127.0.0.1 only and refuses other websites.
- The pages may connect to musiclib's server only (`RULES` in `server.py`, a Content-Security-Policy). That also stops MediaPipe, which would report its use to Google. Keep it.
- Hands: `web/hands.js` opens a camera (only after `H`, and off when you leave), `web/handworker.js` finds the hands in a worker. No picture leaves the page.
- Transparent videos in `map/visitors` beside the library drift by; musiclib itself brings none. Never add the author's cat to the repository or a release: it is made from a 3D model under a "Personal Use License".
- In `web/trip.js`, beats move shapes and never flash the screen, and the brightness of each part of the picture can only change slowly: fast flashing can cause seizures. Keep it so.

## 7. Known limits
- The player plays mp3, ogg, opus, flac and wav. m4a, wma and aac open in the system's player.
- Spotify is read from its public pages, so a change there can break imports. YouTube changes often; an old yt-dlp is the usual reason downloads fail.
- Downloads are converted to mp3, so they are never better than YouTube's own sound.
- Deno is asked for because of how yt-dlp's code handles signed-in downloads; that path has not been tested with a real account.
- Duplicate detection by name makes mistakes (*Purple Pills* and *Purple Hills*): the result is meant to be reviewed.
- `library.db` belongs on a local disk, not on a network share.

## 8. If you change the code

```bash
pip install -e ".[dev,art]"
ruff check .
python -m pytest -q -m "not window"  # the quick tests, about 20 s
python -m pytest -q -k name          # those of what you changed, window tests too
python -m pytest -q                  # all, about 200 in a minute and a half; CI runs them on every push
```
CI runs both on Windows and Linux with Python 3.10, 3.12 and 3.13. Keep to these rules:

1. **Tests use no internet, sound card or real music.** Use `Library(":memory:")` or `tmp_path`, generated audio and stand-ins. The fixture `make_app(db_path)` starts the real window without tray, hotkeys or Discord, and fails the test if the error log got anything. `tests/conftest.py` blocks YouTube, Firefox, Deno and lrclib.net.
2. **Never test on the user's own library or music folders.** Use copies and `--db`.
3. **Nothing destructive without asking.** Files go to the Recycle Bin, never deleted outright. Commands that change many things preview first.
4. **Nothing new goes online without the user switching it on.**
5. **Keep the window quick.** Slow work goes to a thread, and long lists draw only what is on screen.
6. **Old libraries must keep opening.** Only add columns and tables.
7. **Windows-only code** sits behind a `supported()` check, so that Linux keeps working.
8. **Never commit** databases, music, cookies, logs or webhook links.
9. Comments say why, not what; lines are at most 120 characters; no new dependency without a good reason.
10. Changes that users notice get a line in `CHANGELOG.md`, and the README and `docs/GUIA.md` if they describe it. The version is in `musiclib/__init__.py`. The app's texts are in English.

### Where to start for common changes
| To change | Look at |
|---|---|
| a column or a filter of the song list | `ui/main_area.py` |
| a menu entry | `gui.App._build_menu` |
| a query term | `smart.compile_query`, its module docstring, the README table |
| a command | `cli.build_parser` and the branch for it further down |
| a setting | `Library.get_setting` / `set_setting`; there is no list to register it in |
| a stored field of a song | `SCHEMA`, `_TRACK_MIGRATIONS`, `merge_tracks`, and `details.py` if it can be edited |
| why a download failed | `download.py` (`_REASONS`, `download_track`), `resolver.py` |
| a new window area | a mixin in `ui/`, added to the bases of `gui.App` |
