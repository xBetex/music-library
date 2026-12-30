import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .normalize import track_key

LIBRARY_FILE = "library.db"
PROJECT_DIR = Path(__file__).resolve().parent.parent


def home_dir():
    """Where the library lives when nothing says otherwise: the project folder when musiclib runs from a copy of the
    project (what Instalar.bat and `pip install -e .` set up), else a folder of the user's own."""
    if (PROJECT_DIR / "pyproject.toml").is_file():
        return PROJECT_DIR
    if os.name == "nt":
        return Path(os.environ.get("APPDATA") or Path.home()) / "musiclib"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "musiclib"


def default_path():
    """The library to open when none is named: $MUSICLIB_DB; else library.db in the current folder, if there is one
    (a folder with its own library keeps working); else library.db in home_dir(). The app and the command line both
    use this, so they open the same library from any folder: a taskbar pin, for one, starts the app in some unrelated
    folder, where it used to make a new, empty library."""
    env = os.environ.get("MUSICLIB_DB")
    if env:
        return env
    here = Path(LIBRARY_FILE)
    if here.is_file():
        return str(here.resolve())
    return str(home_dir() / LIBRARY_FILE)


def beside(db_path, name):
    """A file that belongs with a library, such as failed_downloads.json: in the library's folder."""
    return name if str(db_path) == ":memory:" else str(Path(db_path).resolve().parent / name)

SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks(
    id INTEGER PRIMARY KEY,
    artist TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    key TEXT NOT NULL UNIQUE,
    spotify_url TEXT,
    youtube_url TEXT,
    local_path TEXT,
    duration REAL,
    play_count INTEGER NOT NULL DEFAULT 0,
    last_played REAL,
    added_at REAL,
    fingerprint TEXT,
    album TEXT,
    year TEXT,
    track_no INTEGER,  -- in its album; the second disc's start at 1001
    genre TEXT,
    favourite INTEGER NOT NULL DEFAULT 0,
    tags_path TEXT  -- the file album, year and genre were read from (files.read_details)
);
CREATE TABLE IF NOT EXISTS playlists(
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    url TEXT,
    source TEXT,
    owner TEXT,
    checked_at REAL,      -- when it was last seen that the library has all of the online playlist, and how many songs
    online_total INTEGER  -- that had then (update_all.py)
);
CREATE TABLE IF NOT EXISTS playlist_tracks(
    playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
    track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
    position INTEGER,
    PRIMARY KEY(playlist_id, track_id)
);
CREATE INDEX IF NOT EXISTS idx_pt_track ON playlist_tracks(track_id);
CREATE TABLE IF NOT EXISTS plays(
    id INTEGER PRIMARY KEY,
    track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
    played_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_plays_time ON plays(played_at);
CREATE INDEX IF NOT EXISTS idx_plays_track ON plays(track_id);
CREATE TABLE IF NOT EXISTS smart_playlists(
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    query TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings(
    key TEXT PRIMARY KEY,
    value TEXT
);
-- keys of tracks that were merged into another one: importing that spelling again finds the kept track
CREATE TABLE IF NOT EXISTS track_aliases(
    key TEXT PRIMARY KEY,
    track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_alias_track ON track_aliases(track_id);
-- files a scan has read, as they were then: while one stays the same it need not be read again (files.scan_folder)
CREATE TABLE IF NOT EXISTS seen_files(
    path TEXT PRIMARY KEY,      -- os.path.normcase of it
    size INTEGER NOT NULL,
    changed INTEGER NOT NULL,   -- st_mtime_ns
    track_id INTEGER NOT NULL   -- its song, which may play another copy; 0: it could not be read
);
CREATE TABLE IF NOT EXISTS lyrics(
    track_id INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
    text TEXT,                         -- with times if it has them, as in .lrc files; NULL: none known
    timed INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT '',   -- see lyrics.py
    words TEXT,                        -- what a search looks in (lyrics.words_of)
    shift REAL NOT NULL DEFAULT 0,     -- seconds the lines come later than their times say
    still INTEGER NOT NULL DEFAULT 0,  -- 1: they do not follow the song (their times do not fit it)
    path TEXT,                         -- the file that was read for lyrics
    looked_at REAL                     -- when it was looked for online
);
"""

# Columns added after the first release; existing databases get them via ALTER TABLE.
DETAILS_READ = "2"  # what files.read_details takes from a file's tags; raise it when that grows (2: the genre)
KEYS_MADE = "2"  # how normalize.track_key makes keys; raise it when it makes other ones (2: titles of symbols, like "???")
_TRACK_MIGRATIONS = {
    "play_count": "INTEGER NOT NULL DEFAULT 0",
    "last_played": "REAL",
    "added_at": "REAL",
    "fingerprint": "TEXT",
    "album": "TEXT",
    "year": "TEXT",
    "tags_path": "TEXT",
    "track_no": "INTEGER",
    "genre": "TEXT",
    "favourite": "INTEGER NOT NULL DEFAULT 0",
}


def _url_column(url: str):
    if not url:
        return None
    if "spotify.com" in url:
        return "spotify_url"
    if "youtu" in url:
        return "youtube_url"
    return None


class Library:
    def __init__(self, path="library.db"):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self._in_tx = False
        self._settings_changes = 0  # rows of settings written by this connection (version)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        if self.path != ":memory:":
            # write-ahead log: the app can read (and briefly write) while a background task is saving
            try:
                self.conn.execute("PRAGMA journal_mode=WAL")
            except sqlite3.DatabaseError:
                pass  # e.g. a read-only folder: the default journal still works
        fresh_log = not self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='plays'").fetchone()
        self.conn.executescript(SCHEMA)
        self._migrate()
        if fresh_log:
            # databases from before the play log: keep each song's last known listen as its first entry
            with self.tx():
                self.conn.execute("INSERT INTO plays(track_id,played_at) "
                                  "SELECT id,last_played FROM tracks WHERE last_played IS NOT NULL")

    def _migrate(self):
        have = {r["name"] for r in self.conn.execute("PRAGMA table_info(tracks)")}
        for col, decl in _TRACK_MIGRATIONS.items():
            if col not in have:
                self.conn.execute(f"ALTER TABLE tracks ADD COLUMN {col} {decl}")
        have = {r["name"] for r in self.conn.execute("PRAGMA table_info(playlists)")}
        for col, decl in (("checked_at", "REAL"), ("online_total", "INTEGER")):
            if col not in have:
                self.conn.execute(f"ALTER TABLE playlists ADD COLUMN {col} {decl}")
        if "still" not in {r["name"] for r in self.conn.execute("PRAGMA table_info(lyrics)")}:
            self.conn.execute("ALTER TABLE lyrics ADD COLUMN still INTEGER NOT NULL DEFAULT 0")
        # files whose tags were read by a version that took less from them are read again. A mark of its own, not "is the
        # genre column new?": an older version may go on reading them after this one has added the column
        if self.get_setting("details_read") != DETAILS_READ:
            self.conn.execute("UPDATE tracks SET tags_path=NULL, year=NULLIF(year,'0000')")
            self.conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('details_read',?)", (DETAILS_READ,))
        # titles like "???" and "!!!" used to have the same, empty key, so an artist had one song for all of them. The playlists
        # that one is in are read whole the next time they are looked at online (update_all.py), which finds the others
        if self.get_setting("keys_made") != KEYS_MADE:
            for r in self.conn.execute("SELECT id, artist, title, key FROM tracks WHERE key LIKE '%|' OR key LIKE '|%'").fetchall():
                key = track_key(r["artist"], r["title"])
                if key != r["key"] and self.track_id_for_key(key) is None:
                    self.conn.execute("UPDATE tracks SET key=? WHERE id=?", (key, r["id"]))
                    self.conn.execute("UPDATE playlists SET online_total=NULL WHERE id IN "
                                      "(SELECT playlist_id FROM playlist_tracks WHERE track_id=?)", (r["id"],))
            self.conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('keys_made',?)", (KEYS_MADE,))
        # playlist order: older databases get the position column; their existing order is the order
        # the songs were added in (for imported playlists that is the order of the online playlist)
        links = {r["name"] for r in self.conn.execute("PRAGMA table_info(playlist_tracks)")}
        if "position" not in links:
            self.conn.execute("ALTER TABLE playlist_tracks ADD COLUMN position INTEGER")
        todo = {r[0] for r in self.conn.execute("SELECT DISTINCT playlist_id FROM playlist_tracks WHERE position IS NULL")}
        for pid in todo:
            rows = self.conn.execute(
                "SELECT rowid FROM playlist_tracks WHERE playlist_id=? ORDER BY rowid", (pid,)).fetchall()
            self.conn.executemany("UPDATE playlist_tracks SET position=? WHERE rowid=?",
                                  [(n, r[0]) for n, r in enumerate(rows, 1)])
        self.conn.commit()

    @contextmanager
    def tx(self):
        """Save what is done inside, or none of it if it fails. One inside another is saved with the outer one."""
        if self._in_tx:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN")  # else the savepoint would be saved by itself
            self.conn.execute("SAVEPOINT inner_tx")
            try:
                yield self.conn
            except BaseException:
                self.conn.execute("ROLLBACK TO inner_tx")
                raise
            finally:
                self.conn.execute("RELEASE inner_tx")
            return
        self._in_tx = True
        try:
            yield self.conn
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        finally:
            self._in_tx = False

    # --- tracks -----------------------------------------------------------
    def upsert_track(self, artist, title, url=None, local_path=None, duration=None) -> int:
        """Insert or merge by normalised key; returns track id."""
        title = (title or "").strip()
        artist = (artist or "").strip()
        if not title:
            raise ValueError("title required")
        key = track_key(artist, title)
        tid = self.track_id_for_key(key)
        col = _url_column(url)
        if tid is None:
            cur = self.conn.execute(
                "INSERT INTO tracks(artist,title,key,local_path,duration,added_at) VALUES(?,?,?,?,?,?)",
                (artist, title, key, local_path, duration, time.time()),
            )
            tid = cur.lastrowid
        else:
            if local_path:
                self.conn.execute("UPDATE tracks SET local_path=? WHERE id=?", (local_path, tid))
            if duration:  # a real file's length beats an online estimate; otherwise only fill gaps
                sql = "UPDATE tracks SET duration=? WHERE id=?" if local_path else                       "UPDATE tracks SET duration=COALESCE(duration,?) WHERE id=?"
                self.conn.execute(sql, (duration, tid))
        if col:
            self.conn.execute(f"UPDATE tracks SET {col}=COALESCE({col}, ?) WHERE id=?", (url, tid))
        return tid

    def track_id_for_key(self, key):
        """Id of the track a normalised key belongs to: its own key, or the key of a duplicate that was merged
        into it (so merged songs stay merged when a playlist is imported or updated again). None if unknown."""
        row = self.conn.execute("SELECT id FROM tracks WHERE key=?", (key,)).fetchone()
        if row is None:
            row = self.conn.execute("SELECT track_id FROM track_aliases WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    _EDITABLE = ("title", "artist", "album", "year", "genre", "track_no")

    def _edit_key(self, track_id, changes):
        row = self.conn.execute("SELECT * FROM tracks WHERE id=?", (track_id,)).fetchone()
        artist, title = ((changes.get(f, row[f]) or "").strip() for f in ("artist", "title"))
        if not title:
            raise ValueError("a song needs a title")
        return row, track_key(artist, title)

    def check_edit(self, track_id, changes):
        """Raise ValueError if edit_track could not make these changes: the library has one song per artist and title."""
        row, key = self._edit_key(track_id, changes)
        if key != row["key"] and self.track_id_for_key(key) not in (None, track_id):
            raise ValueError("The library already has another song with this artist and title. If they are the same song, "
                             "Library > Find duplicates (by name) can make them one.")

    def edit_track(self, track_id, changes, remember=True):
        """Change a song's title, artist, album, year, genre or track_no. Its old artist and title go on meaning this song
        (unless `remember` is False), so updating a playlist that has the old spelling does not add it a second time.
        Returns the values it had."""
        assert set(changes) <= set(self._EDITABLE)
        self.check_edit(track_id, changes)
        row, key = self._edit_key(track_id, changes)
        with self.tx():
            if key != row["key"]:
                self.conn.execute("DELETE FROM track_aliases WHERE key=?", (key,))
                if remember:
                    self.conn.execute("INSERT OR REPLACE INTO track_aliases(key,track_id) VALUES(?,?)", (row["key"], track_id))
                self.conn.execute("UPDATE lyrics SET looked_at=NULL WHERE track_id=?", (track_id,))  # by its new name
            sets = "".join(f", {f}=?" for f in changes)
            self.conn.execute(f"UPDATE tracks SET key=?{sets} WHERE id=?", (key, *changes.values(), track_id))
        return {f: row[f] for f in changes}

    def track_id(self, artist, title):
        return self.track_id_for_key(track_key(artist or "", title or ""))

    def upsert_playlist(self, name, url=None, source=None, owner=None) -> int:
        row = self.conn.execute("SELECT id FROM playlists WHERE name=?", (name,)).fetchone()
        if row:
            self.conn.execute(
                "UPDATE playlists SET url=COALESCE(?,url), source=COALESCE(?,source), owner=COALESCE(?,owner) WHERE id=?",
                (url, source, owner, row["id"]),
            )
            return row["id"]
        self._name_is_free(name, smart_too=True)
        return self.conn.execute(
            "INSERT INTO playlists(name,url,source,owner) VALUES(?,?,?,?)", (name, url, source, owner)
        ).lastrowid

    def link(self, playlist_id, track_id):
        """Put a track at the end of a playlist (nothing happens if it is already in it)."""
        self.conn.execute(
            "INSERT OR IGNORE INTO playlist_tracks(playlist_id,track_id,position) "
            "SELECT ?,?,COALESCE(MAX(position),0)+1 FROM playlist_tracks WHERE playlist_id=?",
            (playlist_id, track_id, playlist_id))

    def add_playlist(self, name, tracks, url=None, source=None, owner=None) -> int:
        """tracks: iterable of dicts with artist/title/url. Returns number of tracks linked."""
        n = 0
        with self.tx():
            pid = self.upsert_playlist(name, url, source, owner)
            for t in tracks:
                if not t.get("title"):
                    continue
                tid = self.upsert_track(t.get("artist", ""), t["title"], t.get("url"), duration=t.get("duration"))
                self.link(pid, tid)
                n += 1
        return n

    # --- playlists you make yourself ---------------------------------------
    # They have source='manual'. Imported playlists mirror Spotify/YouTube (update-playlist diffs them
    # against the live version), so editing and renaming are limited to manual ones; any can be deleted.
    MANUAL = "manual"

    def create_playlist(self, name, track_ids=()) -> int:
        name = " ".join((name or "").split())
        if not name:
            raise ValueError("a playlist needs a name")
        if name.startswith("★"):
            raise ValueError("names cannot start with the star used for smart playlists")
        self._name_is_free(name)
        with self.tx():
            pid = self.conn.execute("INSERT INTO playlists(name,source) VALUES(?,?)", (name, self.MANUAL)).lastrowid
            for tid in track_ids:
                self.link(pid, tid)
        return pid

    def is_manual(self, name) -> bool:
        row = self.conn.execute("SELECT source FROM playlists WHERE name=?", (name,)).fetchone()
        return bool(row) and row["source"] == self.MANUAL

    def _manual_id(self, name):
        pid = self.playlist_id(name)
        if pid is None:
            raise ValueError(f"no playlist called '{name}'")
        if not self.is_manual(name):
            raise ValueError(f"'{name}' is imported from Spotify/YouTube; only playlists you created here can be edited")
        return pid

    def manual_playlists(self):
        return [r["name"] for r in self.conn.execute(
            "SELECT name FROM playlists WHERE source=? ORDER BY name COLLATE NOCASE", (self.MANUAL,))]

    def add_to_playlist(self, name, track_ids) -> int:
        """Returns how many tracks were newly added (ones already in it are skipped)."""
        pid = self._manual_id(name)
        with self.tx():
            before = self.conn.total_changes
            for tid in dict.fromkeys(track_ids):
                self.link(pid, tid)
            return self.conn.total_changes - before

    def remove_from_playlist(self, name, track_ids) -> int:
        pid = self._manual_id(name)
        with self.tx():
            n = 0
            for tid in dict.fromkeys(track_ids):
                n += self.conn.execute("DELETE FROM playlist_tracks WHERE playlist_id=? AND track_id=?",
                                       (pid, tid)).rowcount
        return n

    def playlist_order(self, name):
        """Track ids of a playlist, in playlist order."""
        return [r[0] for r in self.conn.execute(
            "SELECT pt.track_id FROM playlist_tracks pt JOIN playlists p ON p.id=pt.playlist_id "
            "WHERE p.name=? ORDER BY pt.position, pt.rowid", (name,))]

    def move_in_playlist(self, name, track_ids, before_id=None):
        """Move tracks (keeping their relative order) in front of `before_id`, or to the end when it is
        None. Only for playlists you created. Returns True if the order changed."""
        pid = self._manual_id(name)
        order = self.playlist_order(name)
        moving_set = set(track_ids) & set(order)
        if not moving_set:
            return False
        moving = [t for t in order if t in moving_set]
        if before_id in moving_set:  # dropped onto itself: in front of the next track that stays put
            later = order[order.index(before_id) + 1:]
            before_id = next((t for t in later if t not in moving_set), None)
        rest = [t for t in order if t not in moving_set]
        at = rest.index(before_id) if before_id in rest else len(rest)
        new = rest[:at] + moving + rest[at:]
        if new == order:
            return False
        with self.tx():
            self.conn.executemany("UPDATE playlist_tracks SET position=? WHERE playlist_id=? AND track_id=?",
                                  [(n, pid, t) for n, t in enumerate(new, 1)])
        return True

    def rename_playlist(self, old, new):
        pid = self._manual_id(old)
        new = " ".join((new or "").split())
        if not new or new.startswith("★"):
            raise ValueError("choose a different name")
        if self.playlist_id(new) != pid:
            self._name_is_free(new)
        with self.tx():
            self.conn.execute("UPDATE playlists SET name=? WHERE id=?", (new, pid))

    def delete_playlist(self, name):
        """Deletes the playlist only, yours or imported; its tracks stay in the library. Importing an imported
        one's link again brings it back."""
        pid = self.playlist_id(name)
        if pid is None:
            raise ValueError(f"no playlist called '{name}'")
        with self.tx():
            self.conn.execute("DELETE FROM playlists WHERE id=?", (pid,))

    def playlist_files(self, name):
        """The files of playlist `name`'s songs, split in two: {track id: file} of the songs that are in no other
        playlist, and how many of its songs with a file are in another playlist too."""
        own, shared = {}, 0
        for r in self.conn.execute(
                "SELECT t.id, t.local_path, EXISTS(SELECT 1 FROM playlist_tracks o WHERE o.track_id=t.id "
                "AND o.playlist_id<>pt.playlist_id) elsewhere FROM playlist_tracks pt JOIN tracks t ON t.id=pt.track_id "
                "JOIN playlists p ON p.id=pt.playlist_id WHERE p.name=? AND t.local_path IS NOT NULL", (name,)):
            if r["elsewhere"]:
                shared += 1
            else:
                own[r["id"]] = r["local_path"]
        return own, shared

    # --- queries ----------------------------------------------------------
    def stats(self):
        q = lambda s: self.conn.execute(s).fetchone()[0]
        return {
            "tracks": q("SELECT COUNT(*) FROM tracks"),
            "playlists": q("SELECT COUNT(*) FROM playlists"),
            "local": q("SELECT COUNT(*) FROM tracks WHERE local_path IS NOT NULL"),
            "missing": q("SELECT COUNT(*) FROM tracks WHERE local_path IS NULL"),
        }

    def playlist_id(self, name):
        row = self.conn.execute("SELECT id FROM playlists WHERE name=?", (name,)).fetchone()
        return row["id"] if row else None

    def mark_checked(self, name, online_total, when=None):
        """The library has every song of this online playlist, which has `online_total` of them (update_all.py)."""
        with self.tx():
            self.conn.execute("UPDATE playlists SET checked_at=?, online_total=? WHERE name=?",
                              (when or time.time(), online_total, name))

    def playlist_summaries(self):
        """One row per playlist, by name: name, source, owner, url, songs, local (songs with a file), seconds (their
        known length), plays (listens of its songs, wherever they were played from) and last_played (the latest)."""
        return self.conn.execute(
            "SELECT p.name, p.source, COALESCE(p.owner,'') owner, p.url, COUNT(t.id) songs, "
            "COUNT(t.local_path) local, COALESCE(SUM(t.duration),0) seconds, COALESCE(SUM(t.play_count),0) plays, "
            "MAX(t.last_played) last_played "
            "FROM playlists p LEFT JOIN playlist_tracks pt ON pt.playlist_id=p.id LEFT JOIN tracks t ON t.id=pt.track_id "
            "GROUP BY p.id ORDER BY p.name COLLATE NOCASE").fetchall()

    def tracks(self, playlist=None, local=None):
        """local: True = only local, False = only missing, None = all."""
        sql = "SELECT t.* FROM tracks t"
        args = []
        where = []
        if playlist:
            # a playlist's tracks come in playlist order, with that order in the `position` column
            sql = "SELECT t.*, pt.position AS position FROM tracks t"
            sql += " JOIN playlist_tracks pt ON pt.track_id=t.id JOIN playlists p ON p.id=pt.playlist_id"
            where.append("p.name=?")
            args.append(playlist)
        if local is True:
            where.append("t.local_path IS NOT NULL")
        elif local is False:
            where.append("t.local_path IS NULL")
        if where:
            sql += " WHERE " + " AND ".join(where)
        order = "pt.position, pt.rowid" if playlist else "t.artist, t.title"
        return self.conn.execute(sql + " ORDER BY " + order, args).fetchall()

    def merge_tracks(self, keep_id, drop_id):
        """Merge drop into keep: urls/local path fill gaps, playlist links move."""
        k = self.conn.execute("SELECT * FROM tracks WHERE id=?", (keep_id,)).fetchone()
        d = self.conn.execute("SELECT * FROM tracks WHERE id=?", (drop_id,)).fetchone()
        links = [(r[0], r[1]) for r in self.conn.execute(
            "SELECT playlist_id, position FROM playlist_tracks WHERE track_id=?", (drop_id,))]
        self.conn.execute("UPDATE plays SET track_id=? WHERE track_id=?", (keep_id, drop_id))  # before the cascade
        # the dropped spelling (and any it had absorbed) now means the kept track
        self.conn.execute("UPDATE track_aliases SET track_id=? WHERE track_id=?", (keep_id, drop_id))
        self.conn.execute("INSERT OR REPLACE INTO track_aliases(key,track_id) VALUES(?,?)", (d["key"], keep_id))
        self.conn.execute("UPDATE seen_files SET track_id=? WHERE track_id=?", (keep_id, drop_id))
        if not self.conn.execute("SELECT 1 FROM lyrics WHERE track_id=? AND text IS NOT NULL", (keep_id,)).fetchone():
            self.conn.execute("UPDATE OR REPLACE lyrics SET track_id=? WHERE track_id=? AND text IS NOT NULL", (keep_id, drop_id))
        self.conn.execute("DELETE FROM tracks WHERE id=?", (drop_id,))  # cascades its links
        for col in ("spotify_url", "youtube_url", "local_path", "duration", "fingerprint", "album", "year", "track_no",
                    "genre"):
            if k[col] is None and d[col] is not None:
                self.conn.execute(f"UPDATE tracks SET {col}=? WHERE id=?", (d[col], keep_id))
        # listening history and age are combined, not lost
        self.conn.execute(
            "UPDATE tracks SET play_count=play_count+?, favourite=MAX(favourite,?), "
            "last_played=MAX(COALESCE(last_played,0),?), "
            "added_at=MIN(COALESCE(added_at,?),?) WHERE id=?",
            (d["play_count"] or 0, d["favourite"], d["last_played"] or 0, d["added_at"] or 0, d["added_at"] or 0, keep_id))
        self.conn.execute("UPDATE tracks SET last_played=NULL WHERE id=? AND last_played=0", (keep_id,))
        self.conn.execute("UPDATE tracks SET added_at=NULL WHERE id=? AND added_at=0", (keep_id,))
        for pid, pos in links:  # the kept track takes the dropped one's place in each playlist
            self.conn.execute("INSERT OR IGNORE INTO playlist_tracks(playlist_id,track_id,position) VALUES(?,?,?)",
                              (pid, keep_id, pos))

    def remove_track(self, track_id):
        """Take a song out of the library, with its plays and lyrics. No file is touched."""
        self.conn.execute("DELETE FROM seen_files WHERE track_id=?", (track_id,))  # a new song may get the same id
        self.conn.execute("DELETE FROM tracks WHERE id=?", (track_id,))  # cascades the rest

    # --- favourites ---------------------------------------------------------
    def set_favourite(self, track_ids, on=True):
        with self.tx():
            self.conn.executemany("UPDATE tracks SET favourite=? WHERE id=?", [(int(bool(on)), t) for t in track_ids])

    def favourites(self):
        """The ids of the favourite songs."""
        return {r[0] for r in self.conn.execute("SELECT id FROM tracks WHERE favourite")}

    # --- listening history -------------------------------------------------
    def record_play(self, track_id, when=None):
        when = when or time.time()
        with self.tx():
            self.conn.execute(
                "UPDATE tracks SET play_count=play_count+1, last_played=? WHERE id=?", (when, track_id))
            self.conn.execute("INSERT INTO plays(track_id,played_at) VALUES(?,?)", (track_id, when))

    def history(self, limit=200, since=None, until=None):
        """Plays, newest first: rows with the track's columns plus play_id and played_at."""
        sql = ("SELECT p.id AS play_id, p.played_at, t.* FROM plays p JOIN tracks t ON t.id=p.track_id")
        where, args = [], []
        if since is not None:
            where.append("p.played_at>=?")
            args.append(since)
        if until is not None:
            where.append("p.played_at<?")
            args.append(until)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY p.played_at DESC, p.id DESC"
        if limit:
            sql += " LIMIT ?"
            args.append(limit)
        return self.conn.execute(sql, args).fetchall()

    def history_count(self):
        return self.conn.execute("SELECT COUNT(*) FROM plays").fetchone()[0]

    def clear_history(self):
        """Empty the play log. Per-song play counts and last-played dates are kept."""
        with self.tx():
            return self.conn.execute("DELETE FROM plays").rowcount

    # --- smart playlists (saved queries, see smart.py) ---------------------
    def _name_is_free(self, name, smart_too=True):
        """A name means one playlist: a playlist and a smart playlist never share it, or the app, the exports and
        Discord could act on the wrong one. Raises ValueError when `name` is taken."""
        if self.playlist_id(name) is not None:
            raise ValueError(f"a playlist called '{name}' already exists")
        if smart_too and self.smart_query(name) is not None:
            raise ValueError(f"a smart playlist called '{name}' already exists")

    def save_smart(self, name, query):
        """Save a smart playlist, or change the query of one. Its name cannot be a playlist's (ValueError)."""
        name = (name or "").strip()
        if not name:
            raise ValueError("a smart playlist needs a name")
        self._name_is_free(name, smart_too=False)
        with self.tx():
            self.conn.execute(
                "INSERT INTO smart_playlists(name,query) VALUES(?,?) "
                "ON CONFLICT(name) DO UPDATE SET query=excluded.query", (name, query))

    def smart_playlists(self):
        return self.conn.execute("SELECT name,query FROM smart_playlists ORDER BY name COLLATE NOCASE").fetchall()

    def smart_query(self, name):
        row = self.conn.execute("SELECT query FROM smart_playlists WHERE name=?", (name,)).fetchone()
        return row["query"] if row else None

    def delete_smart(self, name):
        with self.tx():
            return self.conn.execute("DELETE FROM smart_playlists WHERE name=?", (name,)).rowcount

    # --- small key/value settings -------------------------------------------
    def get_setting(self, key, default=None):
        row = self.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def version(self):
        """Something else after each change to the library, whoever makes it, except this connection's to the settings.
        While it is the same, what was read before is still so."""
        return self.conn.execute("PRAGMA data_version").fetchone()[0], self.conn.total_changes - self._settings_changes

    @contextmanager
    def _settings_tx(self):
        with self.tx():
            before = self.conn.total_changes
            try:
                yield
            finally:
                self._settings_changes += self.conn.total_changes - before

    def set_settings(self, values):
        """Save several settings at once (one write): {key: value}."""
        with self._settings_tx():
            self.conn.executemany(
                "INSERT INTO settings(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value", list(values.items()))

    def set_setting(self, key, value):
        with self._settings_tx():
            if value is None:
                self.conn.execute("DELETE FROM settings WHERE key=?", (key,))
            else:
                self.conn.execute(
                    "INSERT INTO settings(key,value) VALUES(?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    def close(self):
        self.conn.close()
