# Changelog

## 0.11.3 - 2027-01-02
New
- **More like this, in the bar inside a song** (the star, or the key `L`): the song plays on, and the 50 that sound most like it follow,
  as with *Play similar songs* in the right-click menu. Mixed while Shuffle is on, the closest first while it is off.

Fixed
- **Shuffle counts on the map too.** A click on a star and *Play similar songs* played their songs from the closest on, whatever the
  Shuffle button said. They come mixed now while it is on, and from the closest on while it is off.

## 0.11.2 - 2027-01-02
New
- **Shuffle in the bar inside a song**, and on the key `S` there. It is the same as in musiclib's window.

Fixed
- *Next* under the queue names the right song as soon as Shuffle is switched on or off.

## 0.11.1 - 2027-01-02
Better
- **A proper bar inside a song**: move the mouse and it shows the cover, title and artist, previous, pause and next, the volume, and a
  line to seek on, drawn as high as the song is full there, so that you see where it opens up. The arrows left and right go 5
  seconds back or on, and `B` to the song before.
- The long line of keys is gone from the picture: they are behind the *?* of that bar, or the `?` key.

## 0.11.0 - 2027-01-02
New
- **The volume and the other controls inside a song**: scroll to change the volume, `M` mutes, and moving the mouse shows a bar with
  pause, next and volume. musiclib itself plays the sound now, also in full screen and on the 3D map, so its volume, sound device,
  queue and media keys always count, and the song plays on as you go in and out.
- **Step inside a song in a small window** (right-click *✦ Inside*, or `Ctrl+Shift+I`): any size, on top of other windows if you like,
  beside whatever you are doing. A double click there fills the screen. It remembers its place.
- **Show on the map**, when you right-click a song, a playlist, an album or a folder: the map turns to the song, or lights up
  all their stars.
- **The map follows the music**: it turns to the star of each song that starts (*Follow* switches that off). *Full screen* opens at the
  song that plays, or at the star you pointed out.

## 0.10.1 - 2027-01-01
New
- **Play similar songs**, when you right-click a song: it plays, and then the 50 songs on your map that sound most like it, the
  closest first. If it is playing already, it plays on and they follow.

## 0.10.0 - 2027-01-01
New
- **A map of your songs**, on a page of its own (*✦ Map*, `Ctrl+6`): your songs as stars, where songs that sound alike are close
  together. Click a star and it plays, and then always the closest song not played yet. A second map goes by what the lyrics are
  about, in any language. *Full screen* shows it in 3D, to fly through.
- **One box for any music** on that page: paste a Spotify or YouTube link to a song, an album or a playlist, or type a song as
  *Artist - Title*. One question, and musiclib downloads it, gets its lyrics and puts it on the map. The three buttons below the box
  show how far each of these is, and do what is left. Later downloads get on the map by themselves, if you like.
- **Step inside the song playing** (*✦ Inside* in the player bar, `Ctrl+I`): the song goes on from the same second in a full-screen
  world that moves with its beats, and `Esc` brings it back to the player. The lyrics
  float through it. Press `H` there, and your hands steer it through any webcam; the pictures never leave your computer. Transparent videos of your own can drift by.
- The map is optional. It needs a few packages and models, and musiclib says how much there is to download and asks first:
  about 50 MB, and 290 MB more for the map by lyrics. Everything happens on your computer. On the command line: `musiclib map`.

## 0.9.25 - 2026-12-30
Fixed
- **A file that names more artists than Spotify does is the same song now**: "Serpente Sapiente/Sujoground - INTRO" was added as a
  second song next to "Serpente Sapiente - INTRO". New files are matched by themselves; for the ones already in the library,
  use *Library > Relink loose files*.
- **Songs whose file you deleted no longer stay in the list for good**: *Library > Forget deleted files (prune)* now shows the ones
  with no file, no link and no playlist left, and takes them out if you say yes. If the same song is still there under another
  name, it gets their plays. On the command line: `musiclib prune --apply`.

## 0.9.24 - 2026-12-28
Fixed
- **The position slider works on files that do not say how long they are**, as unfinished downloads do: their length showed as
  0:00, and moving the slider only started the song again. *Library > Check files* lists such files as damaged.

## 0.9.23 - 2026-12-27
Better
- **A faster start**: the window no longer waits for the sound, the code for imports or the emoji in playlist names to load. The
  last song and queue come a moment after it.
- **Covers are read in the background**, so a slow disk, or one that has gone to sleep, no longer holds up the window.
- **Songs, playlists, albums and folders are read again only when the library has changed**: going from page to page, and the
  first search after a song was played, are quicker in a big library.

## 0.9.22 - 2026-12-26
Better
- **The keyboard's media player key**: when another program has it, musiclib names that program and asks before taking the key.

## 0.9.21 - 2026-12-17
New
- **Auto-scroll, on or off for each song's lyrics**: a button in the Lyrics tab and the lyrics window. Switched off, for songs whose
  times do not fit, the lyrics stay where you leave them and no line stands out. It is remembered for that song, and the
  others go on following the music.

## 0.9.20 - 2026-12-17
New
- **A divider between the list and the panel on the right**: drag it to share the width as you like, on every page. A double
  click gives the panel its usual width back. It is remembered.
- **The song list scrolls sideways**: drag the edge of a column and make it as wide as you need. When the columns no longer fit,
  a scrollbar shows under the list (or use `Shift` and the mouse wheel). The widths are remembered; *Fit the columns to the
  window* in the headings' right-click menu brings them all back into view. The Playlists, Albums and Folders tables have
  the scrollbar too, where their last columns could not be reached in a narrow window.

Fixed
- Columns made narrow by a small window get their own proportions back when there is room again.

## 0.9.19 - 2026-12-16
New
- **Smart terms in the search box**, alone or with words: `local unplayed:90d`, `blue year:1990..1999`, `artist:legiao plays:0`.
  *★ Save* beside it keeps the search as a smart playlist. In a smart playlist, `any:"some words"` looks where the search
  box does.
- **How many songs of the list have no file**, on a button above it that lets you choose which to download. Those songs are
  written in a quieter colour.

Better
- **More room for the songs**: the line about the selected song moved from under the list to under its cover, on the right.
  Rest the mouse on its playlists to see them all. On the other pages it is in the status bar.
- **A new player bar**: the song's position over the whole width of the window, the buttons in the middle, and slim sliders,
  in the mini player too.
- Titles and names too long for their column end in "…", and the headings start where the texts under them do.

## 0.9.18 - 2026-12-16
Fixed
- **Songs whose titles are only symbols**, such as "???" and "!!!", were taken for one song when they had the same artist. They
  are songs of their own now, also when looking for duplicates, matching files, downloading and in smart playlists. Libraries
  are put right when they open; a song that was lost in another one comes back the next time its playlist is updated.

## 0.9.17 - 2026-12-16
Better
- **A video that YouTube refuses no longer loses the song**: other videos of it are tried, if they have the same title and
  the right length (no concerts or remixes).
- Your YouTube sign-in is used only for the songs that need it. After one bot check it used to be tried first for all the rest.
- Downloads with a sign-in need Deno, a helper program of yt-dlp. musiclib says so when it is missing, and installs it if you
  say yes (*Get Deno...*).

Fixed
- "The video is not available any more" was also said of videos that are there, when YouTube only offered no sound for them.

## 0.9.16 - 2026-12-16
New
- **Lyrics of the song playing**, in a *Lyrics* tab on the right and in a window (the *Lyrics* button in the player bar, or
  `Ctrl+L`): the line being sung stands out and a click on a line goes there. They come from the song's file, or from lrclib.net once you allow it; that is off until you
  turn it on, and sends the artist and the title. Kept in the library; the music files are not changed.
- *Find others...* there, or *Lyrics...* on a song's right-click menu, to choose another result, correct the text or paste
  your own.
- **Songs by words of their lyrics**: `lyrics:words you remember` in the search box, and `lyrics:"..."` and `has:lyrics` in
  smart playlists.
- *Library > Get lyrics for all songs...* looks for the missing ones slowly, while you do something else. It can be stopped
  and goes on from there the next time.
- The buttons in the taskbar's preview of the window have a fifth: a random pick (the dice).

Better
- The covers on the Albums page no longer creep up a row when the window changes its width.

## 0.9.15 - 2026-12-16
New
- **YouTube sign-in** (*Download > YouTube sign-in...*), for the songs YouTube refuses with "confirm you're not a bot" or an
  age check: one button opens YouTube's sign-in page in Firefox, musiclib notices when you are signed in, and uses that
  when a download is refused without it. No command to type. A cookies.txt file works too, and so does never using one.
- **A window for the songs that were not downloaded**, with the reason in plain words: sign in, try them again or copy the
  list from there. The songs being downloaded again from *Check files* have it too.

Better
- A sign-in made in Firefox counts at once. Until now it was only seen after Firefox was closed.
- Importing or updating a YouTube playlist uses the sign-in too, if YouTube asks for one.
- A cookies.txt file is only read. Several downloads at a time used to write to it.

## 0.9.14 - 2026-12-16
New
- **Music folders** that musiclib watches (*File > Music folders...*): songs you add to them show up by themselves a few
  seconds after they are copied, with no scan. It also catches up when it starts, marks deleted files as missing, and songs
  whose file was moved or renamed keep their plays, playlists and edited details. A scan by hand offers to watch its folder.
- *Read every file again* in that window, and `scan --again` on the command line, for a scan that takes nothing as known.

Better
- **Scanning a folder again takes a moment**: only new and changed files are read (0.2 seconds instead of 8 for 3,400
  files). The album, year and genre of files changed by another program are read again too.
- When you add another copy of a song you have, the song plays the new file, unless that is clearly worse. A scan used to
  take the last one by name.
- The song list stays where it was when a background task ends, and what a scan found is said in words.

## 0.9.13 - 2026-12-16
- The keyboard's **media player key** (the one with a note, often `Fn` and an `F` key) can open musiclib, or bring its
  window back: *Player > The keyboard's media player key opens musiclib* (Windows). Off until you tick it, and unticking
  it gives the key back to what it opened before.

## 0.9.12 - 2026-12-16
New
- **Edit details**: title, artist, album, year, genre and track number of one song, or of many at once (right-click >
  *Edit details...*, or `Ctrl+E`; on the Albums and Folders pages too). They are saved in the files' tags as well, also
  while the song plays. *Save and next song* goes through a list one by one, and *Library > Undo the last change of
  details* puts the songs and their files back as they were. Three new smart playlist examples find the songs on disk
  without an album, a year or a genre.
- **Update all playlists**: *Update all...* on the Playlists page looks online for new songs in every playlist from
  Spotify or YouTube, then lists them to add all at once or playlist by playlist. Highlight some and right-click to look at
  only those. It is gentle: one page at a time with pauses, the whole playlist is read only when it seems to have
  changed, and when Spotify asks for a break it gets one. It can be cancelled and goes on another time where it stopped.
  On the command line: `update-playlist --all`.
- A **mini player** (the *Mini* button in the player bar, or `Ctrl+M`): a small window in place of the big one, on top of
  other windows if you like (its pin).
- **Notifications when the song changes**, with its cover and without a sound, while another program is in use. Off until you
  turn them on: *View > Notify me when the song changes* (Windows).

Better
- Spotify playlists of up to 100 songs are read whole without the hidden browser (it was 30).
- A click on the progress bar or the volume goes to that point. It moved the song by one second only.
- A maximised window is maximised again when it comes back from the tray.

Fixed
- Updating a playlist that could only be read in part listed the songs it had not seen as no longer online. Now it says how
  much could be read, and takes nothing for gone.
- A Spotify playlist that was deleted or made private looked like an empty one called "Unknown Playlist". Now it says so.

## 0.9.11 - 2026-12-16
- A **Favourites** page: *♥ Favourites* beside *Folders*, or `Ctrl+5`. It is the song list with only the songs you marked,
  and it has its own search and filters, so the Songs page stays as you left it.
- The **Playlist** and **Owner** filters open a list you can type in: words in any order, accents and case ignored, found
  by the playlist's name or its owner. It shows whose each playlist is and how many songs it has, with the smart
  playlists first. `Ctrl+P` and `Ctrl+O` open them, a × clears them, and the mouse wheel no longer changes them by
  accident.
- The filters have their own row above the song list, so the names chosen can be read in a small window too.
- Double-clicking a playlist in the side tab, or *Show in the song list* in the History tab, goes to the Songs page when
  another page is on screen.
- Fixed: the last row of the song list could stay hidden under the edge until the window was resized.

## 0.9.10 - 2026-12-16
- Rest the mouse on musiclib's taskbar button and the preview of the window has buttons for previous, play/pause, next
  and mute (Windows). They work while the window is minimised too.
- Mute: the speaker beside the volume, in the player bar. The volume is kept, and moving it brings the sound back.

## 0.9.9 - 2026-12-15
Fixed
- Scanning a folder again added a second song for every file that had been matched by a rough name match. A file that
  has a song now stays with it, and the next scan merges the doubles an earlier one made (plays and dates are kept). A
  renamed file finds its song again too.
- One unexpected error could leave the app deaf: no progress, no hotkeys, no end of a download until a restart. Now the
  app goes on, says so in the status bar and writes the details to `musiclib.log`, beside the library (*Help > Error
  log*). If the library cannot be opened at all, a message says why and where the newest backup is.
- *Find duplicates (by audio fingerprint)* and *Fingerprint local files* did nothing.

New
- **Backups**: the library is copied once a day and the last seven copies are kept, on your user folder's drive if the
  library is on another one. *File > Backups...* lists them, makes one now and puts one back (which can be undone).
- **Favourites**: mark songs with a heart (`Ctrl+D`, the song menu, or the heart in the player bar). The first one makes
  a *Favourites* smart playlist.
- *Library > Check files* finds second copies of a song, files of 128 kbps or less, and empty or unfinished ones. Copies
  go to the Recycle Bin; the others can be downloaded again, keeping the old file unless the new one is better.
- Smart playlists: `album:`, `genre:`, `year:` (`year:1990..1999`), `favourite`, and `has:album`, `has:year`,
  `has:genre`. Genres are read from the files' tags, once, after this update.
- The Albums page leaves out albums with a single song, until you tick *One-song albums* or type in the filter.
- `Ctrl+F` goes to the search box, or to the filter of the page on screen.
- The keyboard's media keys control musiclib while it plays (Windows; *Player* menu to turn off).
- *Download > Update yt-dlp*, also offered before a download when yt-dlp is more than 60 days old.

## 0.9.8 - 2026-12-15
- The Albums page can show a grid of covers: *Table | Covers* above the list switches, and the choice is kept. The grid
  has a *Sort* box, and the same filter, double-click and right-click menu as the table. Covers come from the songs'
  files and are read as you scroll (needs Pillow, like the other covers).
- README: the desktop app's part is in sections now, with new screenshots.
- An empty Albums or Folders page names the right menu for scanning: *File > Scan folder...*.

## 0.9.7 - 2026-12-15
- Two new pages beside Songs and Playlists: *Albums* (Ctrl+3) and *Folders* (Ctrl+4). Double-click one to see it in the
  song list, or right-click to play or queue it. An album plays in track order; a folder includes the folders inside it.
- Right-click a song > *Album* or *Folder* shows, plays or queues the album or folder it is in.
- Search looks in album names too.
- An arrow on the column heading shows how the song list is sorted.
- In a small window the Playlist and Owner boxes get narrower instead of pushing Search out.

## 0.9.6 - 2026-12-15
- Drag a column heading in the song list to move the column; the order is kept. *Reset columns*, in the headings'
  right-click menu, brings back the usual columns, order and widths.

## 0.9.5 - 2026-12-15
- New columns in the song list: Album, Year, Duration, Date added and File path. Right-click the column headings (or
  View > *Columns in the song list*) to choose the ones that show; the choice is kept. They all sort, songs without a
  value always last, and Date added starts with the newest.
- Album and year come from the files' tags, read in the background the first time and for new files after that.
- The columns share the window's width, so none is left outside it.
- All / Local / Missing stays as you left it the next time the app opens.

## 0.9.4 - 2026-12-15
- Right-click a song (in the song list or the History tab) > *Show in Explorer* opens its folder with the file selected.
- New scrollbar beside every list. Its handle stays big enough to grab however long the list is, a click beside it goes
  straight there, and while dragging a bubble says where you are ("Gorillaz, 12,345 of 41,692").
- The song list's scrollbar no longer disappears past the edge when the columns need more room than the window has.

## 0.9.3 - 2026-12-11
- The song list shows every song, however big the library: it used to stop at the first 3,000. It now draws only
  the rows on screen, so its length costs nothing: on a library of 41,700 songs, showing all of them takes about a
  quarter of a second (it was two thirds of a second for 3,000), a key in Search 0.03-0.07 s, a click on a column
  heading about 0.1 s (it no longer reads the library again just to sort) and scrolling 0.02 s. The app opens in
  about half the time. The search text of every song is made while the app is idle, so the first key typed is as
  quick as the rest.
- In the song list, `Shift` with the arrows, `Page Up/Down` and `Home/End` selects from where you started, and
  `Ctrl+A` selects every song shown. Working on a selection of thousands of songs (all of them, say) no longer
  stalls: getting the selected songs used to slow down with every song selected.

## 0.9.2 - 2026-12-11
- Playlists imported from Spotify or YouTube can be deleted like your own: *Del* or right-click > *Delete...* on the
  Playlists page, right-click > *Delete...* in the Playlists tab, or *Playlists > Delete this playlist...*. Their
  songs stay in the library, and importing one again brings it back. `musiclib playlist-delete` takes them too.
- Songs' files can be deleted from the app: right-click songs > *Delete file from computer...* (or *Library >
  Delete selected songs' files...*). The files go to the Recycle Bin (the Trash on macOS and Linux), never deleted
  outright; a song that is playing stops first, since Windows can't move a file that is open. The songs stay in the
  library and in their playlists, as missing, so *Download missing* can get them again. Deleting a playlist offers
  the same for the files of its songs that are in no other playlist (`playlist-delete --files` on the command line).

## 0.9.1 - 2026-12-10
- A song whose file you delete or move away outside musiclib becomes missing again on its own: the app looks at
  start, when you come back to its window (after deleting files in Explorer, say) and when a song can't be played
  for want of its file. Before, it kept saying *Local: yes*, the Missing filter left it out and no download would
  get it again. Downloads, in the app and with `musiclib download`, also count such a song as missing. A song on a
  drive that is not connected (an unplugged external disk) keeps its file, and *Forget deleted files (prune)* now
  leaves those alone too instead of forgetting them all.
- *Retry failed downloads* shows the list first: each song with its playlists and why it failed in plain words
  (YouTube refused it, age-restricted, no good match...). The songs of the playlist shown start selected, so a
  retry no longer quietly goes after other playlists' old failures. Entries for songs that have a file now leave
  the list. `musiclib retry-failed` drops those too.

## 0.9.0 - 2026-12-10
- Search ignores accents and word order: "legiao tempo" finds *Legião Urbana - Tempo Perdido*. The song search, the
  Playlists page's filter and the Playlists tab's filter now match the same way (every word, anywhere in the song,
  its playlists and their owners), as smart playlists and the commands already did.
- The song search runs once you stop typing (or at `Enter`) and reuses the songs it read and sorted before, instead
  of reading and sorting the whole library on every key: with 41,000 songs each key took 0.4 to 1.1 s; now the
  search runs once per pause and takes 0.1 to 0.3 s.
- The app carries on where you left off: the window's size and place (and whether it was maximized), Shuffle,
  Repeat, the chosen playlist and owner, the queue, up next and the song that was playing, cued at the spot it
  had reached: press Play to go on. It is saved every half minute as well as on close, so a power cut loses
  little. A window saved on a monitor that is no longer there opens on the main screen.
- Your own playlists are "(yours)" in the Owner box, in the dashboard's owners and in `playlists` (`[yours]`),
  instead of "(unknown)" next to old imports without an owner and `[manual]`.
- *Online > Open song / playlist in Spotify / YouTube*: the menu said Spotify but opens a YouTube link when that is
  what the song or playlist has.
- `gui.py` (2,700 lines in one class) is split by area of the window into `musiclib/ui/`, and the tests now start
  the real app: searching, owners, carrying on after a restart.

## 0.8.3 - 2026-12-09
- New commands for playlists you make: `playlist-rename`, `playlist-add` and `playlist-remove`. Songs are written
  `"Artist - Title"` (accents and case ignored) or chosen with `--from QUERY`; a song that is not in the library is
  named and the command exits with 1.
- The Playlists page counts a listen as soon as it is saved (*Plays*, *Last played*), not at the next refresh.
- The *Player* menu and the song list's right-click menu show their keys in the menus' key column, like *View*;
  the right-click menu of a playlist you made gains *Move up / down one place* (`Alt+Up` / `Alt+Down`).
- The line under the song list calls your own playlists "yours" instead of "owner: unknown".
- CI runs the window tests (menus, Playlists page) on Linux too, under a virtual display, and fails there if they
  cannot open a window instead of skipping them.
- New screenshots, and one of the Playlists page; the README lists every module and command.

## 0.8.2 - 2026-12-09
- Importing a Spotify or YouTube playlist (or the old tools' JSON) with the name of one of your own playlists
  merged it into yours: your playlist became read-only, with the other playlist's songs and owner added. The
  import now gets its own "name (1)", as two online playlists with the same name already did, and the same
  goes for a smart playlist's name.
- A name is now either a playlist or a smart playlist, never both: creating, renaming or importing a playlist
  and `smart-save` refuse a name the other kind has (the app's smart playlist editor already did). In a library
  that already has both, *Export .m3u* and *Post to Discord* now act on the one you chose (the ★ entry in the
  Playlist box or the Smart row on the Playlists page) instead of always the plain playlist.
- The Playlists page no longer re-runs every smart playlist's query for each key typed in its filter, each sort
  or *Show* click (about 270 ms a key with 9,400 songs and five smart playlists, now a few ms); a refresh reads
  the library once for all of them.

## 0.8.1 - 2026-12-09
- A folder scan links every file whose name matches a song exactly before it matches the rest loosely, and goes
  through the files in name order. On Linux and macOS a near miss ("One More Tyme") listed before the right file
  could take its song, leaving the right file as an extra local-only song; Windows lists folders by name, which
  hid it there.

## 0.8.0 - 2026-12-09
- **Playlists page**: every playlist in one table in the main area, instead of only the narrow list in the side
  panel. A *Songs | Playlists* switch at the top left (or `Ctrl+1` / `Ctrl+2`, or *View*) changes page. Each
  playlist shows its songs, how many have no file yet, its length, how often its songs were played and when one
  last was, its source and its owner; click a heading to sort, *Show All / Mine / Imported / Smart* and a filter
  narrow it down, and smart playlists are listed too. Double-click or `Enter` opens a playlist in the song list;
  the right-click menu plays it, queues it, downloads what is missing, exports it, posts it to Discord, renames or
  deletes it (`F2`, `Del`) or updates it from Spotify/YouTube, and several highlighted ones download at once. The
  app opens on the page you used last; the side tab stays as the quick list to drop songs on.
- Menus show an entry's key at the right (*View > Playlists* `Ctrl+2`).

## 0.7.0 - 2026-12-09
- The top of the window now follows the theme: on Windows 11 the title bar takes the theme's colours (Windows 10: dark or
  light), and the menu bar, which Windows always drew white, is now a flat bar of menus in the same colour. Alt + a
  menu's letter still opens it (Player is Alt+Y); the letters show underlined while Alt is held. Pop-up windows such as
  song details get the coloured title bar too, and switching theme recolours all of them at once.
- The drop-down and right-click menus are drawn by the app in the theme's colours too, with a thin border instead of
  the white bevelled frame Windows put around them. With one menu open, pointing at another menu name opens that one
  and a click anywhere else closes it. Keys inside a menu: the arrows move (Right opens a submenu, or the next menu of
  the bar), Enter or Space chooses, Left and Esc go back, and a letter jumps to the next entry starting with it.
- Windows: the app can be pinned to the taskbar. Since 0.6.1 its own taskbar identity kept Windows from offering
  *Pin to taskbar*; the window now also tells Windows how to start musiclib again (`musiclib/launch.py`, which works
  from any folder, installed or not, and reopens the same library), with its name and icon.
- Starting musiclib while it is already open on the same library (a pin, a shortcut, `musiclib-gui`) brings the open
  window back, from the tray too, instead of a second copy with its own tray icon and player (Windows).
- The library is found the same way from any folder, by the app and the commands: `--db` / `MUSICLIB_DB`, else
  `library.db` in the current folder if there is one, else the one in the project folder (`%APPDATA%\musiclib` or
  `~/.local/share/musiclib` when installed without it). Before, starting from another folder made a new, empty
  library there. `failed_downloads.json` now sits next to the library; `musiclib-gui` takes `--db` too.
- Fix: scanning a big folder no longer freezes the app for a few seconds when a song reaches its play count, and that
  listen is no longer lost. The scan now saves every 200 files (or half a second) instead of once at the end, the
  database uses SQLite's write-ahead log, and a listen the busy database refuses is kept and saved a moment later.
- Fix: a scan could link a song to the wrong file. When a folder held both `Daft Punk - One More Time.mp3` and a near-miss
  such as `Daft Punk - One More Tyme.mp3`, the second file took the link from the exact match; now an exact match is final.
- Fix: merged duplicates came back. After `dedupe --apply` or relink, importing the playlist again, `update-playlist` and
  `retry-failed` recreated the song under its old spelling; merged spellings are now remembered (new `track_aliases`
  table, added to existing databases automatically), and `update-playlist` no longer lists such a song as new + gone.
- Fix: a YouTube link that cannot be read (private, deleted, mistyped) now says why instead of failing with
  `'NoneType' object has no attribute 'get'`, a single-video link is refused instead of becoming an empty playlist, and
  two different YouTube playlists with the same title are kept apart ("Mix", "Mix (1)") as Spotify ones already were.
- Fix: `musiclib download <dest>` with no or one `--playlist` now also stops above 500 songs until you add `--yes`.
- Fix: double-clicking the tray icon opened the window and closed it again at once (each half of the double click
  toggled it); a double click now toggles it once, like a single click.
- Fix: fingerprinting from the app (Windows) no longer opens a console window for every file `fpcalc` reads.

## 0.6.1 - 2026-12-08
- **App icon and tray** (Windows): the window, dialogs and taskbar now show the musiclib icon (two beamed notes) instead of
  the Python feather, and the app puts an icon in the notification area. The **close button hides the window to the tray**
  and the music keeps playing; left-click the tray icon to show or hide the window, right-click for *Play / pause*, *Next*,
  *Previous*, *Random pick* and *Quit* (the tooltip shows the song). *View > Close button hides the window to the tray* turns
  that off, and *File > Quit* always quits. The icon is drawn by `tools/make_icon.py`.

## 0.6.0 - 2026-12-05
- **Play history**: every listen is now logged with its date and time (new `plays` table; existing databases are upgraded
  automatically and each song's last known listen becomes its first entry). The app has a **History** tab next to Queue and
  Playlists, newest first: double-click plays a song again, right-click gives *Play next*, *Add to queue* and *Show in the
  song list*, and *Clear history...* empties the log without touching the play counts. Command line:
  `musiclib history [-n N] [--days N]`, `musiclib history --days 30 --top` for the most played songs of a period, and
  `musiclib history --clear --yes`. Merging duplicate songs moves their history to the song that is kept.
- Playlist order: every playlist now remembers the order of its songs (existing databases are upgraded automatically; imported
  playlists keep the order of the online playlist). A **#** column shows it and opening a playlist sorts by it; playing,
  `export-m3u`, link lists and Discord posts follow it. "Save queue as playlist" keeps the queue's order.
- Drag and drop: drag songs onto the Queue list (at the place you drop them) or onto a playlist in the new **Playlists** tab;
  in a playlist you made, sorted by #, drag songs to a new place, or use `Alt+Up` / `Alt+Down` and the right-click
  *Move to top / bottom*. Queue entries can be dragged into a new order. Imported playlists stay read-only.
- `musiclib import-spotify-profile <open.spotify.com/user/...>` imports every public playlist listed on a profile (a logged-out
  profile page shows only about ten of them; the command says how many were not shown). One failing playlist does not stop the rest.
- App: **File > Import Spotify profile URL...** imports every playlist a profile page lists (with progress bar and Cancel).
- App: *Download > Download missing...* now opens a list where you choose which songs to download (songs highlighted in the main
  list start selected, otherwise all do; *Select all* / *Select none*).
- Fix: creating a playlist no longer switches to the (empty) new playlist, which hid every song. The song list stays as it
  was, the Playlists tab comes forward with the new playlist highlighted, and **Add selected songs** puts the songs you
  selected in the main list into it (dragging and right-click > Add to playlist still work).
- The Playlists tab lists every playlist (yours first, imported ones in grey) with a filter box. Right-click a playlist:
  *Open playlist*, *Download playlist...*, and for your own *Rename* / *Delete*. Right-click songs: *Download song(s)*.
- Playlists with more than ~30 songs imported incomplete (e.g. 30 of 33) on computers without the `playwright` package, because
  Spotify's plain page lists only the first ~30 and the rest is read with a hidden Edge window. `playwright` is now a normal
  dependency, and the app's import message says how many songs came in and how to fix a short import.
- `Instalar.bat`: one double-click setup for Windows (Python and ffmpeg through winget when missing, the dependencies, optional
  desktop shortcut). `MusicLibrary.bat` now tells you to run it when the dependencies are missing, and starts the app without
  keeping a console window open.
- Mass download: highlight several playlists in the Playlists tab (Ctrl/Shift) and right-click > *Download N playlists*.
  The chooser lists every missing song with the playlist it goes to; each playlist gets its **own folder** under the
  destination (a song in two of them is downloaded once, into the first) and an `<playlist>.m3u` in that folder.
  Command line: `musiclib download <dest> --playlist A --playlist B` (or `--folders` for one playlist).
- Size guard: more than 500 songs in one go asks again with the total, an estimate of the disk space, and defaults to No
  (command line: add `--yes`).
- Two different Spotify playlists with the same name are no longer merged on import; the second becomes "name (1)".
- The preview caption is always three lines tall, so the tabs below it no longer jump when you select another song.

## 0.5.0 - 2026-12-05
- Global hotkeys on Windows: `Ctrl+Alt+Up` play/pause, `Ctrl+Alt+Right` next, `Ctrl+Alt+Left` previous, `Ctrl+Alt+Down`
  random pick, working while another window has focus. Combinations another program owns are reported and skipped;
  *Player > Global hotkeys* turns them off, and the same keys then work while the window has focus.
- Progress bar in the status bar for scans, downloads, retries, fingerprinting and tag writing: `done/total`, an estimate of
  the time left, and a Cancel button (downloads already running finish, the rest never start, cancelled tracks are not
  logged as failures). Imports show a moving bar.

## 0.4.0 - 2026-12-05
- Cover preview: the side panel shows the embedded cover of the selected song (click it to enlarge); with nothing
  selected it shows the playing one.
- Queue: *Play next* / *Add to queue* (right-click a song, or the Player menu) line up songs from any playlist; they play
  before the current list, which then carries on. The Queue tab reorders, removes and can save the queue as a playlist.
- Your own playlists: create one (empty or from the selected songs), add/remove songs from the right-click menu or the new
  Playlists menu, rename, delete, or save the shown list / the queue as a playlist. CLI: `playlist-new [--from QUERY]`,
  `playlist-delete`. Playlists imported from Spotify/YouTube stay read-only because they mirror the online version.
- Discord: the card can show the album cover. Discord needs a public image link, so the cover is looked up by artist and
  title (Spotify's public oEmbed for tracks with a Spotify link, Apple's iTunes Search otherwise). View > *Show album art
  on Discord* turns it off. `presence-check --art "Artist - Title"` tests it.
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
