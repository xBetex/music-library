# musiclib

One local music library for people whose music is scattered across Spotify playlists, YouTube playlists and folders of mp3s.

Everything lives in a single SQLite file (`library.db`): tracks, deduplicated by normalised artist + title, hold their Spotify URL, YouTube URL and local file path together; playlists point at tracks. On top of that you get a command line and a desktop app with a built-in player.

🇧🇷 **Em português:** [guia de instalação e uso passo a passo](docs/GUIA.md) (para compartilhar com amigos).

![Desktop app, dark theme](docs/screenshot-dark.png)

<details><summary>Light theme</summary>

![Desktop app, light theme](docs/screenshot-light.png)

</details>

## Features
- **Import** public Spotify playlists (no login, no API key) and YouTube playlists (yt-dlp); look for new songs in all of them at once, or in one.
- **Scan** folders: files are matched to tracks by tags or `Artist - Title` filenames (a trailing yt-dlp `[video id]` is ignored), exact first, then the same title with more or fewer guest artists named, then fuzzy; `relink` merges loose files that were added as separate tracks, and `prune` forgets deleted files and offers to take out songs with nothing left.
- **Watched music folders**: songs you add to them show up by themselves, and moved or renamed files keep their plays.
- **Dedupe** near-duplicates (RapidFuzz) with guards for *Part 1/Part 2*, *Live*, remixes, and track length; optional audio fingerprints (Chromaprint).
- **Progress you can see**: scans, downloads, fingerprinting and tagging show a progress bar with time left in the app, and can be cancelled.
- **Download** what you are missing as tagged mp3 with cover art (yt-dlp + ffmpeg); the YouTube match is scored by title, length and channel instead of taking the first hit, and when YouTube refuses that video another good one is taken; failures are logged and can be retried (the app lists them with their playlist and why they failed, so you choose which). A song whose file you delete or move away counts as missing again on its own, unless it is on a drive that is not connected.
- **Built-in player** (mp3, ogg, flac, wav): queue, seek, volume and mute, shuffle, repeat, cover art, play counts, a **play history** (every listen is logged, newest first), and a choice of audio output device. It carries on where you left off after a restart.
- **Global hotkeys** (Windows): `Ctrl+Alt` + arrows play/pause, skip and pick a random song while another window has focus.
- **Queue and your own playlists**: right-click songs to *Play next* / *Add to queue* across playlists, build playlists by hand, keep them in any order, drag and drop songs between the list, the queue and your playlists, and preview the cover of the selected song.
- **Albums and Folders pages**: browse the library by album (in track order) or by the folder the files are in, and play
  or queue a whole one; the albums can show as a grid of covers.
- **A song list for big libraries**: every song in one list that stays quick with tens of thousands, with columns you
  choose, reorder and sort, and a search that ignores accents and word order.
- **Playlists page**: every playlist in one sortable table with its songs, how many still have no file, its length,
  plays, last listen, source and owner, and what you can do with it a right-click away.
- **Smart shuffle** that favours what you have not heard lately, and *Surprise me* for neglected playlists.
- **Smart playlists**: saved queries such as `local plays:0 added:<30d` or `favourite year:1970..1979` that stay up to date.
- **Edit details**: title, artist, album, year, genre and track number of one song or many at once, in the library and in
  the files' tags, with undo.
- **Lyrics** that follow the song, from its file or from lrclib.net if you allow it, and songs found by words you remember
  from them.
- **Mini player**, on top of other windows if you like, and **notifications** when the song changes.
- **Favourites**: a heart on the songs you like best, and a playlist of them.
- **Check files**: finds second copies of a song, low quality files and damaged ones, and downloads songs again without losing the file you have.
- **Daily backups** of the library, restored from a menu.
- **Stats dashboard**: a self-contained HTML page with charts.
- **Map of your songs** (optional): songs that sound alike, or are about similar things, as stars close together. Click one to
  play it, or step inside the song playing. A link is all it takes to download a song, get its lyrics and put it there. See [below](#the-map-of-your-songs).
- **Share**: print links for a playlist, post it to a Discord channel through a webhook, or show what you are playing, with the album cover, on your Discord profile (Rich Presence, opt-in).
- **Export** `.m3u`, including smart playlists.

## Install
*Instalação e uso em português, passo a passo, para quem não programa: [docs/GUIA.md](docs/GUIA.md).*

Requires Python 3.10+ (with Tkinter for the desktop app) and [ffmpeg](https://ffmpeg.org/) on `PATH` for downloads.

```bash
git clone https://github.com/xBetex/music-library.git
cd music-library
pip install -e ".[art]"     # "art" adds Pillow for cover art in the player bar
```

On Windows you can skip all of this: download the project and double-click **`Instalar.bat`**. It finds (or installs, through winget) Python, installs the dependencies and ffmpeg, and offers a desktop shortcut; then start the app with `MusicLibrary.bat`.

This installs two commands, `musiclib` (CLI) and `musiclib-gui` (desktop app). Without installing, `python -m musiclib <command>` and `python -m musiclib.gui` work from the project folder; on Windows `MusicLibrary.bat` starts the app.

Playwright is installed with the program: Spotify gives a plain page only the first ~30 songs of a playlist, so the rest is read with a hidden Microsoft Edge window (Edge ships with Windows; without it, or without `playwright`, big playlists import incomplete, e.g. 30 of 33 songs). Optional extras: `".[dev]"` (pytest, ruff). Audio fingerprints need the `fpcalc` tool from [Chromaprint](https://acoustid.org/chromaprint) on `PATH`.

The database is `library.db`, found the same way by the app and the commands, from whatever folder they start in: `--db path` or the `MUSICLIB_DB` environment variable if given; else `library.db` in the current folder, if there is one; else the one in the project folder (installed without the project folder: `%APPDATA%\musiclib` on Windows, `~/.local/share/musiclib` elsewhere). `failed_downloads.json` and the error log, `musiclib.log`, sit next to it.

**Taskbar (Windows):** right-click the running app's taskbar button > *Pin to taskbar* keeps a musiclib icon there, with its own name and icon, that opens the same library. Starting musiclib while it is already open on that library (from the pin, a shortcut or `musiclib-gui`) brings the open window back, even from the tray, instead of starting a second player. The pin remembers the Python and the folder it was made with: after moving the project folder or upgrading Python, unpin it and pin it again.

## Quick start
```bash
# 1. import playlists (public, no login)
musiclib import-spotify https://open.spotify.com/playlist/<id>
musiclib import-spotify-profile https://open.spotify.com/user/<id>   # every playlist listed on a profile (about 10 max)
musiclib import-youtube "https://www.youtube.com/playlist?list=<id>"

# 2. link the files you already have to the tracks
musiclib scan "D:\Music\Songs"

# 3. clean up near-duplicates (preview first, then --apply)
musiclib dedupe
musiclib dedupe --apply

# 4. see what is missing and fetch it
musiclib missing --playlist "My playlist"
musiclib download "D:\Music\Songs\new" --playlist "My playlist" --limit 20
musiclib download "D:\Music\Songs\new" --playlist "Rock" --playlist "Jazz"   # one folder per playlist (--yes above 500 songs)
musiclib retry-failed "D:\Music\Songs\new"          # re-run whatever failed

# 5. later: what is new in the playlists?
musiclib update-playlist "My playlist" --apply   # one of them
musiclib update-playlist --all --apply           # every one: slowly, one page at a time (without --apply it only lists)

# 6. listen
musiclib random --local --open            # weighted towards what you have not heard lately
musiclib random --forgotten -n 5          # from the playlist you neglected longest
musiclib random --smart "local plays:0"   # from a smart playlist or an ad-hoc query
musiclib history                          # what you listened to, newest first (-n, --days 7)
musiclib history --days 30 --top          # most played songs of the last 30 days
```
Run `musiclib <command> --help` for every option. Other commands: `playlists`, `playlist-new`, `playlist-rename`, `playlist-add`, `playlist-remove`, `playlist-delete` (any playlist; `--files` also moves the files only it has to the Recycle Bin), `smart-delete`, `fingerprint`, `stats`, `history` (`--clear --yes` empties the log), `prune` (forget deleted files), `relink` (merge loose files that duplicate a library track), `export-m3u`, `links`, `update-playlist`, `tag`.

If YouTube answers "confirm you're not a bot", sign in to YouTube in Firefox and try again: musiclib uses that sign-in when a download is refused without it (see [YouTube sign-in](#youtube-sign-in)). `--cookies cookies.txt` takes a file instead, `--cookies-from-browser` another browser (on Windows, Chrome and Edge fail with a DPAPI decrypt error, [yt-dlp issue 10927](https://github.com/yt-dlp/yt-dlp/issues/10927)), and `--no-auto-cookies` tries nothing else.

Playlists you make yourself can be built from the command line too. Songs are written `"Artist - Title"`, as
`missing` and `history` print them (accents and case do not matter), or picked with a smart-playlist query:
```bash
musiclib playlist-new "Road trip"
musiclib playlist-add "Road trip" "Cazuza - Exagerado" "Lulu Santos - Como uma Onda"
musiclib playlist-add "Road trip" --from "local plays:0 artist:cazuza"
musiclib playlist-remove "Road trip" "Cazuza - Exagerado"
musiclib playlist-rename "Road trip" "Road trip 2026"
```

## Desktop app
Start it with `musiclib-gui`, or double-click `MusicLibrary.bat`. The switch at the top left (or `Ctrl+1` to `Ctrl+6`) goes between six pages: **Songs**, **Playlists**, **Albums**, **Folders**, **♥ Favourites** and **✦ Map**. The app opens on the page you used last.

### The song list
- **Filter** by playlist (or ★ smart playlist), owner and *All / Local / Missing*. The *Playlist* and *Owner* boxes (`Ctrl+P`, `Ctrl+O`) open a list to type in: it finds playlists by name or by owner, and shows how many songs each has. The × in a box clears it.
- **Search** by artist, title, album, playlist or owner: every word you type, in any order, accents and case ignored (*legiao tempo* finds *Legião Urbana - Tempo Perdido*). The terms of the [smart playlists](#smart-playlists) work here too, alone or with words: `local unplayed:90d`, `blue year:1990..1999`. *★ Save* keeps the search, with the filters in use, as a smart playlist. One of the words `local`, `missing`, `orphan` and `favourite` by itself is looked for in the names. `lyrics:` before words you remember from a song looks in the lyrics instead ([more](#lyrics)).
- **Columns**: click a heading to sort (an arrow shows which column and which way), drag it to move the column, and right-click it to choose the columns (album, year, duration, date added, file path...). *Reset columns* in that menu brings back the usual ones. Drag the edge of a heading to make a column wider: when the columns no longer fit, the list scrolls sideways (the bar under it, or `Shift` and the mouse wheel), and *Fit the columns to the window* undoes that. Album, year and track number come from the files' tags, read in the background.
- **Play**: double-click a song. One with no local file opens its Spotify/YouTube link instead.
- **Favourites**: `Ctrl+D`, the right-click menu or the heart in the player bar marks songs with a ♥. The **♥ Favourites** page (`Ctrl+5`) lists them, with a search and filters of its own; the smart playlist *Favourites*, made with the first one, is there for exporting or sharing them.
- **Edit details** (right-click, or `Ctrl+E`): the title, artist, album, year, genre and track number, saved in the file's tags too, so other players see them. *Save and next song* (`Ctrl+Enter`) goes on to the next one in the list. With several songs selected, or from the menu of an album or a folder, what you type goes into all of them and the rest stays. *Library > Undo the last change of details* puts everything back, until musiclib closes. The examples in *Smart playlists...* find the songs on disk without an album, a year or a genre.
- **Right-click** songs for *Play next*, *Add to queue*, *Play similar songs* (the 50 that sound most like it, from [the map](#the-map-of-your-songs)), *Add to playlist*, *Add to favourites*, *Edit details*, *Download song*, *Show in Explorer* (opens the folder with the file selected), and *Album* / *Folder*, which show, play or queue the album or folder the song is in.
- **The panel on the right**: drag the line between it and the list to share the width; a double click there gives the panel its usual width back.
- **Big libraries**: the list shows every song but draws only the rows on screen, so 40,000 songs scroll as quickly as 40. The scrollbar keeps a handle you can grab, goes where you click it, and says where you are while you drag it.

![Editing the details of a song](docs/screenshot-details.png)

### YouTube sign-in
YouTube now and then refuses a song until somebody signs in: "confirm you're not a bot", or an age check. When that happens, the window with the songs that were not downloaded has a **Sign in to YouTube...** button (also in *Download > YouTube sign-in...*):
1. *Sign in with Firefox...* opens YouTube's own sign-in page in Firefox. Sign in there.
2. musiclib notices it by itself, also with Firefox still open, and *Try the songs again* gets them.

Downloading with a sign-in also needs [Deno](https://deno.com), a free helper program that yt-dlp runs the JavaScript of YouTube's player with. When it is missing, the same windows have a **Get Deno...** button, which installs it through pip (about 43 MB).

That is needed once. A refused video is first looked for elsewhere: other videos of the same song, with the same title and length (no concerts or remixes). The sign-in is used only when YouTube refuses those too, and first only after several songs in a row needed it; trying again without one often works too, as YouTube does not refuse the same song every time. musiclib does not see your password and keeps no copy of the sign-in: it reads YouTube's cookies from Firefox when it needs them, and gives them to yt-dlp and nothing else. It has to be Firefox because Chrome and Edge lock their cookies on Windows; from those, export a `cookies.txt` file and choose it in the same window. For hundreds of downloads a second Google account is safer, as YouTube may limit an account that downloads a lot. *Never use a sign-in* turns all this off.

### Music folders
*File > Music folders...* has the folders musiclib watches while it is open, also from the tray. Choose the one your music is in, and there is nothing to scan any more:
- **Songs you add** show up a few seconds after they are copied. Files still being copied or downloaded wait until they are whole. What you added while musiclib was closed is found when it starts.
- **Files you move or rename** inside these folders stay with their song: its plays, playlists and edited details are kept. **Files you delete** show as missing.
- **Another copy of a song you have**: the song plays the new file, unless that is clearly worse. Copies that were there before are left alone (*Library > Check files* lists them).
- **A drive that is not connected** is waited for, and its songs are not taken for deleted.

On a disk inside the computer Windows says when something changed. USB disks, network folders and other systems are looked at every half minute, so that a USB disk can still be removed. *File > Scan folder...* reads a folder once, without watching it; either way only new and changed files are read. *Read every file again* is there for when you want everything read anew.

### Albums and Folders
![The Albums page, as a grid of covers](docs/screenshot-albums.png)

Each page is a sortable table with a filter box. Double-click a row (or press `Enter`) to see its songs in the song list, where *Show all songs* goes back; right-click to play it, play it next or add it to the queue, several at once if you like.
- **Covers**: *Table | Covers* above the albums switches to a grid of their covers, read from the songs' files as you scroll; the *Sort* box orders it.
- **One-song albums** are left out until you tick that box or type in the filter: in most libraries they are stray songs, and far more than the rest.
- An **album** plays in track order. Two artists' *Greatest Hits* stay apart, and a soundtrack or compilation with many artists is one album.
- A **folder** includes the folders inside it. Only songs with a file are in one.

### Playlists
![The Playlists page, with a playlist's right-click menu](docs/screenshot-playlists.png)

- The **Playlists page** lists every playlist: its songs, how many have no file yet, its length, how often its songs were played and when one last was, where it comes from and whose it is, with *Show All / Mine / Imported / Smart* and a filter box. Double-click one (or press `Enter`) to open it in the song list.
- **Right-click** a playlist to play it, add it to the queue, download what is missing, export it, post it to Discord, update it from Spotify/YouTube, rename it (`F2`, yours) or delete it (`Del`).
- **Your own playlists**: create one from the **Playlists** menu or the side panel's **Playlists** tab, which stays as the quick list to drop songs on. Creating one leaves the song list as it is, so you can select songs and press **Add selected songs**, or drag them onto the playlist. Imported playlists can't be edited.
- **Order**: the **#** column shows a playlist's order, and a playlist opens sorted by it. In one you made, drag songs to a new place (a line shows where they land), use `Alt+Up` / `Alt+Down`, or right-click > *Move...*.
- **Deleting** a playlist keeps its songs in the library; a tick box also moves to the Recycle Bin the files of its songs that are in no other playlist. Importing a Spotify/YouTube playlist again brings it back.
- **Update all...** looks online for new songs in all the playlists that came from Spotify or YouTube (highlight some and right-click to look at only those), then lists what is new and what is gone, to add all at once or only some playlists. Nothing changes before you choose. So that Spotify does not block your computer it opens one page at a time, with a pause after each, and reads a playlist whole only when it seems to have changed: about 6 minutes for 100 playlists. If Spotify asks for a break it waits, or stops if the break is a long one; the next check starts with the playlists not looked at yet. A song swapped for another further down than the 30th, with the total unchanged, goes unnoticed: right-click the playlist > *Update from Spotify / YouTube...* always reads all of it.
- **File > Import Spotify profile URL...** imports every playlist a profile lists.

### Playing
- **Queue** tab: drag songs onto it to line them up, and drag its entries into a new order. *Save queue as playlist...* keeps it.
- **History** tab: what you played, newest first. Double-click to play it again, right-click for *Play next*, *Add to queue* or *Show in the song list*; *Clear history...* empties the log and keeps the play counts.
- **Cover**: the side panel previews the selected song's; click it to enlarge.
- **Mini player**: the *Mini* button in the player bar (or `Ctrl+M`) puts a small window in place of the big one, with the cover, the song and the player's buttons. Its pin keeps it on top of other windows, or not; the square (or the cover, or `Ctrl+M`) brings the big window back.

![The mini player](docs/screenshot-mini.png)

- **Notifications** (Windows): *View > Notify me when the song changes* shows the song and its cover in a notification, without a sound, while another program is in use.
- *Player > Audio output* picks the speakers or headphones.
- **Tray**: the close button hides the window and the music keeps playing. Click the tray icon to bring it back, or right-click it for play/pause, next, previous, random pick and Quit. *View > Close button hides the window to the tray* turns this off.
- **Taskbar buttons** (Windows): rest the mouse on musiclib's taskbar button and the preview of the window has previous, play/pause, next, a random pick (the dice) and mute under it, also while the window is minimised. With the window in the tray there is no taskbar button; use the tray icon's menu.
- **It carries on where you left off**: the window's size and place, the playlist and filters, Shuffle and Repeat, and the queue, with the song that was playing cued where it stopped (press Play). This is saved every half minute too, so a power cut loses little.

### Lyrics
![The lyrics window](docs/screenshot-lyrics.png)

The *Lyrics* tab on the right shows the words of the song playing. The *Lyrics* button in the player bar (or `Ctrl+L`) opens them in a larger window, which can stay on top of other windows, beside the mini player too.
- **With times**, the line being sung stands out and a click on a line goes there. If the lines come too late or too soon, *−* and *+* move them for that song. If they do not fit at all, switch *Auto-scroll* off: the lyrics of that song then stay still, to scroll by hand. Lyrics without times show as plain text.
- **Where they come from**: first the song's own file, or an `.lrc` file with the same name beside it. Tick *Look online* (*Online* in the tab, for songs without timed lyrics) to have the others looked for at [lrclib.net](https://lrclib.net), a free site that needs no account. This is **off until you turn it on**, because the artist and title of the song are sent there. What is found is kept in your library, so it works offline afterwards; your music files are not changed.
- **Wrong or missing?** *Find others...* (*Find...* in the tab, or right-click a song > *Lyrics...*) shows everything the site has, with each recording's length, and lets you search by another name, correct the text or paste your own.
- **Find a song by its words**: type `lyrics:` and the words you remember, in the order they are sung, in the search box. It looks in the lyrics your library has.
- ***Library > Get lyrics for all songs...*** looks for all that are missing, one song at a time: about half an hour per 1,000 songs. You can go on using the app, stop it, and go on another day.

### Downloading and deleting files
- *Download > Download missing...* lists the missing songs and lets you tick which to fetch. The button above the song list that counts the missing ones does the same for the songs shown there.
- **Mass download**: highlight several playlists (`Ctrl`/`Shift`), on the Playlists page or in the Playlists tab, and right-click to download them all. The same chooser lists everything missing with its target folder; each playlist goes into its own folder (with an `.m3u`), and more than 500 songs asks for an explicit OK.
- **Background work**: the status bar shows a progress bar with the count and the time left. Scans, downloads, fingerprinting and tag writing have a **Cancel** button (downloads already running finish first, nothing is lost).
- **Delete file from computer...** (right-click songs, or the *Library* menu) sends the file to the Recycle Bin (the Trash on macOS and Linux), never deletes it outright. The song stays in the library and its playlists as missing, so a download can get it again.
- *Download > Update yt-dlp* gets the newest version of what does the downloading; an old one is the usual reason downloads fail. The app offers it before a download when yours is more than 60 days old.
- **Moved your files?** Songs whose file is gone from its old place show as missing. In a watched folder (*File > Music folders...*) they are found by themselves; elsewhere run *File > Scan folder...* to find them where they are now, before downloading anything again.

### Check files
*Library > Check files* reads the files in the folders your music is in and shows three lists. Nothing happens to a file until you choose it and say yes.
- **Second copies**: songs that have more than one file (same artist and title in the tags, lengths within 10 seconds). The better one stays and the others can go to the Recycle Bin. Have a look first: a copy may be in an album's folder on purpose.
- **Low quality**: 128 kbps or less, the lowest first. *Download again* helps with 96 kbps or less; YouTube's sound is not much better than a 128 kbps file.
- **Damaged**: empty, unreadable or never finished downloading.

*Download again* puts the new file in the old one's folder, with its album, year and cover, and only then moves the old one to the Recycle Bin. A song whose download fails, is no better, or turns out to be another version (its length differs) keeps the file it had.

### Backups and errors
- The app copies the library once a day and keeps the last seven copies: in `backups` beside the library or, when the library is on another drive than your user folder, in `musiclib-backups` in your user folder, so that one dead disk does not take both. *File > Backups...* lists them, makes one now, keeps them somewhere else and restores one. The library as it was before a restore is kept too, so that can be undone. The music files themselves are not copied.
- When something unexpected goes wrong the app carries on and says so in the status bar; *Help > Error log* opens the details (`musiclib.log`).

*View > Switch dark / light theme* switches the theme; the menus and the window's title bar follow it (the title bar on Windows 11; Windows 10 only turns it dark or light).

### Keyboard shortcuts
| Keys | Action |
|---|---|
| `Ctrl+Alt+Up` | play / pause |
| `Ctrl+Alt+Right` / `Ctrl+Alt+Left` | next / previous |
| `Ctrl+Alt+Down` | random pick (from the current filter, weighted towards what you have not heard lately) |
| `Space`, `Ctrl+Right`, `Ctrl+Left` | play/pause, next, previous while the window has focus |
| `Ctrl+F` | the search box, or the filter of the page on screen |
| `Ctrl+P` / `Ctrl+O` | choose the playlist / the owner the song list shows: type part of the name, `Enter` picks |
| `Ctrl+D` | add the selected songs (or the one playing) to your favourites, or remove them |
| `Ctrl+E` | edit the details of the selected songs, or of the highlighted albums' or folder's |
| `Ctrl+L` | the lyrics of the song playing |
| `Ctrl+I` | step inside the song playing; `Esc` comes back. With `Shift`, in a small window |
| `Ctrl+M` | the mini player, and back |
| Media player key | opens musiclib, or brings its window back, once *Player > The keyboard's media player key opens musiclib* is ticked (Windows) |
| Media keys | play/pause, next, previous and stop (which pauses) while musiclib plays, whatever program has focus (Windows) |
| `Up` / `Down`, `Page Up` / `Page Down`, `Home` / `End` | move through the song list (with `Shift` to select from where you started); `Ctrl+A` selects every song shown, `Ctrl`+click adds or takes away one and `Shift`+click selects a range |
| `Alt+Up` / `Alt+Down` | move the selected songs one place in a playlist you made |
| `Ctrl+1` to `Ctrl+6` | the Songs / Playlists / Albums / Folders / Favourites / Map page; `Enter` opens the highlighted playlist, album or folder; on the Playlists page `F2` renames one of yours and `Del` deletes the highlighted playlist |
| `Alt` + a menu's letter | open that menu: `Alt+F` File, `Alt+P` Playlists, `Alt+L` Library, `Alt+O` Online, `Alt+D` Download, `Alt+Y` Player, `Alt+V` View, `Alt+H` Help (the letters show underlined while `Alt` is held). In an open menu the arrows move (`Right` opens a submenu or the next menu, `Left` goes back), `Enter` chooses, `Esc` closes and a letter jumps to the entry starting with it |

On Windows the four `Ctrl+Alt` combinations are **global**: they work while another program has focus, so you can control the player from a game or a browser. If another program already uses one of them, the app says which in the status bar and the others still work. *Player > Global hotkeys* switches them off (they then only work while the window has focus). On other systems the keys work only while the window has focus.

The keyboard's own media keys go to one program at a time in Windows. musiclib takes them when it starts playing and gives them back when it stops; *Player > The keyboard's media keys* leaves them to other programs.

Many keyboards also have a key that opens the media player: a note or a disc, often on an `F` key together with `Fn`. Tick *Player > The keyboard's media player key opens musiclib* and it starts musiclib, or brings its window back from the tray. If another program has the key, musiclib names it and asks first. Windows remembers this for your user, so it works while musiclib is closed too; untick it and the key opens what it did before (do that before you delete musiclib). Double-clicking music files is another matter: they go on opening in your usual player.

## The map of your songs
The **✦ Map** page shows your songs as stars. It is optional: the first time, musiclib says what it has to download and asks.

**From a link to a star.** Paste a Spotify or YouTube link (to a song, an album or a playlist) into the box at the top, or type a song as
`Artist - Title`, and press *Get it*. After one question, musiclib downloads what you don't have, looks for the lyrics and puts it all on the map.
The three buttons below the box say how many songs, lyrics and stars you have, show which step is running, and do what is left of it: *1* downloads songs
without a file, *2* looks for lyrics, *3* makes or updates the map. If you leave *Keep the map up to date* ticked, every other download gets there
by itself too.

- **By sound**, songs that sound alike are close together. **By lyrics**, songs that are about similar things, whatever the language; that one is
  for songs whose lyrics musiclib has. Neighbours are often right and sometimes odd: it is a way to stumble on things, not an exact answer.
- Click a star and it plays, and after it always the closest song not played yet. While shuffle is on, those songs come mixed. Drag to turn the map, scroll to come closer,
  and type in *Find a star* to light some up.
- *Full screen* opens the map in 3D, in a window of its own: drag to look around, scroll or `W A S D` to fly, `N` for the next song, `M` for the other
  map, `/` to search, `T` to step inside the song.
- **Finding a song**: right-click a song, a playlist, an album or a folder and choose *Show on the map*. The map turns to the song, or lights up all
  their stars until you press *Show all stars*. With *Follow* ticked, it also turns to each song that starts.
- *✦ Inside* in the player bar (or `Ctrl+I`) steps inside the song playing: it plays on, in a full-screen world that moves with its
  beats, with the lyrics floating through it if they have times. It also works for songs that are not on the map. `1` to `6` choose a
  world, the up and down arrows make it stranger or calmer, `N` goes on to the closest song, and `Esc` brings you back. Scroll changes the volume, `M` mutes, and moving the mouse shows a bar with the song, its controls and a line to seek on, which is as high as the song is full there. The star on it (or `L`) has songs that sound like this one follow, and the crossed arrows (or `S`) mix what comes. The *?* on it lists all the keys. It is musiclib that plays, with its own volume and sound device. `H` turns on your webcam and lets your hands steer: move them to pull the
  space along, make a fist to hold it, spread both to open it (`Shift+H` for another camera; 22 MB more the first time, after a question). The pictures
  are only looked at on your computer, and never kept. It moves a lot. It is made to never flash, but if it makes you unwell,
  leave it.
- Right-click *✦ Inside* (or press `Ctrl+Shift+I`) for the same in a small window, to keep beside what you are doing. The pin keeps it on top of other
  windows, a double click fills the screen, and it remembers its place and size.
- Cats of your own can drift by, without weight. *Library > Your own cats inside a song* opens the folder for them (`map/visitors` beside your library):
  put transparent videos (`.webm`) there, and it says how many can be used. `C` calls one, and so does a word of its name in the lyrics.
- Updating the map only listens to songs it has not heard yet, and puts them beside the songs they are most like, in a few seconds. The other stars
  stay where you know them. When many have come, the whole map is arranged afresh, which takes a minute or more; you can also ask for that in
  *Library > Make or update the map*.

It needs [ffmpeg](https://ffmpeg.org/), and songs between 45 seconds and 15 minutes; with more than 6,000, the map has the ones you know
best. *Inside* and *Full screen* need Chrome or Edge with a graphics card. What it makes is in the folder `map` beside your library: delete that folder to be rid of it.

The models are not part of musiclib; you get them from their makers. [discogs-effnet](https://essentia.upf.edu/models.html) by the Music Technology Group of Universitat
Pompeu Fabra is under CC BY-NC-SA 4.0, so **not for commercial use**. [multilingual-e5-base](https://huggingface.co/intfloat/multilingual-e5-base) by Microsoft is under the MIT licence, and
[MediaPipe](https://github.com/google-ai-edge/mediapipe) by Google, for the hands, under Apache 2.0.

## Smart playlists
A query is a list of terms separated by spaces; all must match. Quote values containing spaces, and prefix a term with `-` to negate it.

| Term | Meaning |
|---|---|
| `local`, `missing`, `orphan` | has a file, has no file, is in no playlist |
| `favourite` | marked with the heart |
| `artist:x`, `title:x`, bare words | substring match, accents and case ignored |
| `any:"some words"` | all these words, in any order, in the artist, title, album, or the names and owners of its playlists, as in the search box |
| `album:x`, `genre:x` | the same, in the album or genre the song's file says |
| `lyrics:"some words"` | these words, one after the other, in the song's lyrics |
| `year:1972`, `year:1990..1999`, `year:>=2020` | the year its file says |
| `playlist:x`, `owner:x` | in a playlist whose name / owner contains `x` |
| `playlists:>=3`, `plays:0`, `duration:>300` | numeric comparisons (`>`, `>=`, `<`, `<=`, `=`, `a..b`); durations also as `3:30` |
| `played:<7d`, `unplayed:90d`, `added:<30d` | ages with `h`, `d`, `w`, `mo`, `y`; never-played tracks count as infinitely old |
| `has:spotify`, `has:youtube`, `has:file`, `has:album`, `has:year`, `has:genre`, `has:lyrics` | what the track has |

```bash
musiclib smart-save "Fresh" "local plays:0 added:<30d"
musiclib smart-list
musiclib smart-run "playlists:>=3 missing"
musiclib export-m3u Fresh fresh.m3u
```
`musiclib smart-help` prints the same reference. In the app, *Smart playlists...* has a live preview and examples.

## Discord
`musiclib discord-post <playlist> --dry-run` shows the messages; without `--dry-run` it sends the playlist link and one line per song through a channel webhook (song links are wrapped so Discord does not unfurl dozens of previews, and mentions are disabled). The webhook comes from `--webhook URL` (`--save-webhook` stores it), the `MUSICLIB_DISCORD_WEBHOOK` environment variable, or the app asks once. A saved webhook sits in `library.db` in plain text, so treat that file as private.

## Discord "now playing" (Rich Presence)
Like the foobar2000 Discord plugins, the app can show **Listening to musiclib / title / artist / elapsed time** on your Discord profile. It talks to the Discord desktop app on your computer and posts nothing to any channel.

- **Opt-in and off by default.** Turn it on with *View > Show what I'm playing on Discord*; the choice is remembered.
- **One-time setup** (a free Discord application, about two minutes): open <https://discord.com/developers/applications>, click *New Application* (its name is what friends see after "Listening to"), copy the **Application ID** from *General Information* (it is not a secret) and paste it when the app asks, or set `MUSICLIB_DISCORD_CLIENT_ID`. Optionally upload an image under *Rich Presence > Art Assets* and set `MUSICLIB_DISCORD_IMAGE` to its key.
- **Install the extra:** `pip install "musiclib[presence]"` (or `pip install pypresence`). Discord's *desktop* app must be running, and your Discord *Activity Privacy* settings must allow sharing activity.
- **Album art:** Discord can only show an image from the internet, so the cover is looked up by artist and title (Spotify's public oEmbed for songs with a Spotify link, Apple's iTunes Search otherwise) and its link is passed to Discord. Nothing is uploaded. Turn it off with *View > Show album art on Discord*; try it with `musiclib presence-check --art "Artist - Title"`.
- **What is shared:** the title and artist (and a timer, and the cover link above), never file paths or your own links, and only while playing; paused tracks show "(paused)" without a timer. The activity is cleared when playback stops, when you switch it off and when the app closes.
- **Behaves politely:** it runs on its own thread, so a closed Discord never freezes the player; updates are coalesced to Discord's rate limit (about one per 15 s); and it keeps retrying quietly while Discord is not running. The status bar tells you when the connection state changes.
- **Check your setup without playing anything:** `musiclib presence-check --client-id <id> --save` shows a test activity for 15 seconds.

## Importing from older JSON files
`musiclib import-json` accepts two shapes: `{"Playlist name": {"url": ..., "source": ..., "owner": ..., "songs": [{"artist": ..., "title": ..., "url": ...}]}}` and a list `[{"artist": ..., "title": ..., "filepath": ..., "duration": ...}]` for local files.

## How it works
- `db.py` — schema, migrations and merge logic. Importing the same song from several playlists or sources yields one track.
- `importers.py`, `spotify_scrape.py`, `sync.py` — legacy JSON, Spotify (public page scraper), YouTube (yt-dlp), and diffing a playlist against its live version; `update_all.py` — the same for all of them, with pauses.
- `files.py`, `watch.py`, `tags.py`, `details.py` — folder scanning, watching folders, tag reading/writing, cover art, and editing what songs say about themselves.
- `dedupe.py`, `fingerprint.py` — fuzzy and audio-based duplicate detection; `checkup.py` — second copies, low quality and damaged files.
- `backup.py`, `errors.py`, `updates.py` — daily copies of the library, the error log, and updating yt-dlp.
- `download.py`, `resolver.py`, `youtube_login.py` — yt-dlp downloads, your YouTube sign-in for when it is needed, choosing the right YouTube videos.
- `pick.py`, `smart.py`, `player.py` — shuffle, smart playlists, playback (pygame mixer).
- `stats.py`, `history.py`, `share.py`, `export.py` — dashboard, play-history lines and top lists, Discord, `.m3u`.
- `normalize.py` — the artist + title key that makes one track of many spellings, and `Artist - Title` file names.
- `lyrics.py` — lyrics in files, on lrclib.net and in the library, and their times.
- `art.py`, `presence.py` — cover lookup online and the Discord "now playing" status.
- `cli.py`, `gui.py` — front ends. The app's window is put together in `gui.py` from its parts in `ui/`, one module per area: `main_area.py` (song list, filters, search), `song_table.py` (the song list itself: a table that draws only the rows on screen), `side_scroll.py` (the scrollbars beside and under the lists), `divider.py` (between the list and the side panel), `slider.py` (the position and volume sliders), `text_fit.py` (texts cut to their place), `pick_box.py` (the Playlist and Owner filters), `cover_grid.py` (the album covers), `side_panel.py` (cover, Queue, History, Playlists tabs), `playing.py` (player bar, playback, carrying on after a restart), `playlists.py`, `drag_drop.py`, `downloads.py`, `library_tools.py`, `check_files.py` (the Check files window), `edit_details.py`, `favourites.py`, `lyrics_window.py`, `mini.py` (the mini player), `music_folders.py` (the watched folders), `youtube_sign_in.py` (the sign-in window), `tooltip.py`, `upkeep.py` (errors, backups, yt-dlp), `sharing.py`, `tasks.py` (background work), `desktop.py` and `placement.py` (tray, hotkeys, where the window opens); `playlist_page.py` is the Playlists page and `browse.py` the Albums and Folders ones.
- `theme.py`, `menus.py` — the app's colours, and its menu bar and menus drawn in them.
- `tray.py`, `taskbar.py`, `hotkeys.py` — tray icon, one window per library, taskbar pinning, the buttons in the taskbar preview, and global hotkeys (Windows); `player_key.py` — the keyboard key that opens the media player.

## Notes and limits
- Dedupe is conservative but not perfect (e.g. *Purple Pills*/*Purple Hills*); always review before `--apply`.
- The Spotify importer reads the public web page, not the official API, so it can break when Spotify changes the page. No Spotify or YouTube login is needed, and creating playlists on those services is not supported.
- Upgrading from an older `library.db`: new columns are added automatically on first start.
- While the app or a command runs, `library.db-wal` and `library.db-shm` sit next to the database (SQLite's write-ahead log); they go away when it closes. To copy `library.db` yourself, close musiclib first (its own backups need no such care), and keep the database on a local disk rather than a network share.
- The built-in player cannot play m4a/wma/aac; those open in your system player.
- Global hotkeys take `Ctrl+Alt`+arrows away from other programs while musiclib runs (editors use them for multi-cursor editing, some graphics drivers for screen rotation); switch them off under *Player* if that bothers you.

## Legal
musiclib is a tool for organising a library you are entitled to use. Only download content you have the right to download, and respect the terms of service of YouTube, Spotify and any other service you point it at. The authors are not responsible for how it is used.

## Development
```bash
pip install -e ".[dev,art]"
ruff check .
python -m pytest        # silent: the player tests use SDL's dummy audio driver
```
See [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md). Licensed under the [MIT License](LICENSE).
