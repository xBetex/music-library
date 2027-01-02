"""What has been heard and read is kept beside the library, in map/heard.db, so that it is only done once."""
import hashlib
import os
import sqlite3


class Store:
    def __init__(self, path):
        self.conn = sqlite3.connect(path, timeout=60)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(
            "CREATE TABLE IF NOT EXISTS sounds(path TEXT PRIMARY KEY, stamp TEXT, sound BLOB, problem TEXT);"
            "CREATE TABLE IF NOT EXISTS meanings(mark TEXT PRIMARY KEY, meaning BLOB);")

    def close(self):
        self.conn.close()

    # a song's sound, by its file; a changed file counts as a new one
    def sounds(self):
        return {path: (stamp, sound) for path, stamp, sound in self.conn.execute("SELECT path,stamp,sound FROM sounds")}

    def save_sound(self, path, stamp, sound, problem=None):
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO sounds VALUES(?,?,?,?)", (path, stamp, sound, problem))

    # the meaning of a text, by the text itself
    def meanings(self):
        return dict(self.conn.execute("SELECT mark,meaning FROM meanings"))

    def save_meaning(self, mark, meaning):
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO meanings VALUES(?,?)", (mark, meaning))


def file_stamp(version, path):
    info = os.stat(path)
    return f"{version}:{info.st_size}:{info.st_mtime_ns}"


def text_mark(version, text):
    return hashlib.sha256(f"{version}:{text}".encode()).hexdigest()
