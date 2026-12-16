import json
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from . import checkup, files, resolver, tags, updates, youtube_login
from .dedupe import DIFFERENT_SECONDS
from .normalize import only_symbols, safe_filename, track_key

LARGE_DOWNLOAD = 500   # more songs than this ask for an explicit OK (app) or --yes (command line)

# Errors that another cookie setup can fix: bot check, undecryptable/locked browser cookies, and the
# HTTP 403 YouTube returns when a (stale or logged-in) cookie set is rejected.
_COOKIE_PROBLEM_MARKERS = ("dpapi", "sign in to confirm", "not a bot", "cookies", "cookie",
                           "http error 403", "forbidden")


def is_cookie_problem(message) -> bool:
    m = str(message).lower()
    return any(k in m for k in _COOKIE_PROBLEM_MARKERS)


# What YouTube says about one video, where another of the same song may do.
_REFUSALS = ("not available", "unavailable", "private video", "removed", "no longer", "terminated", "copyright", "blocked",
             "members-only", "members only", "confirm your age", "login details", "sign in")
NO_SOUND = "Requested format is not available"  # yt-dlp's words when YouTube names no sound it can take
NEEDS_DENO = "YouTube wants a sign-in for it, and downloads with a sign-in need the helper program Deno"


def _refused(exc):
    m = str(exc).lower()
    return is_cookie_problem(exc) or any(k in m for k in _REFUSALS)


def needs_deno(error):
    """Was the song not downloaded because the helper program is not there?"""
    return NEEDS_DENO in str(error or "")


class CookieStrategy:
    """Ordered list of (browser, cookies_file) attempts shared by all download threads.

    Starts with what the user asked for. When a bot check, the Chrome/Edge DPAPI decrypt error
    (yt-dlp issue 10927) or a 403 shows up it falls back to no cookies (cheapest, usually enough), then
    to your YouTube sign-in: the one in Firefox and a cookies.txt next to the project, or what `sign_in` says
    (see youtube_login.py). Whatever works is tried first from then on; your sign-in only once it was needed for several
    songs in a row, as most need none."""

    IN_A_ROW = 3

    def __init__(self, browser=None, cookies_file=None, auto=True, extra_files=None, sign_in=""):
        self._lock = threading.Lock()
        self._yours = youtube_login.attempt(sign_in)
        self._needed = 0       # songs in a row that needed your sign-in
        self.no_sound = False  # YouTube gave none to a download with cookies (give_up)
        first = (browser, cookies_file)
        self.attempts = [first]
        if auto:
            alts = []
            if first != (None, None):
                alts.append((None, None))
            if sign_in.startswith("file:"):
                alts.append(self._yours)
            elif sign_in != youtube_login.NEVER and browser != "firefox":
                alts.append(("firefox", None))
            for f in (() if sign_in else extra_files if extra_files is not None else [Path("cookies.txt")]):
                if Path(f).exists() and str(f) != str(cookies_file):
                    alts.append((None, str(f)))
            for a in alts:
                if a not in self.attempts:
                    self.attempts.append(a)

    def snapshot(self):
        with self._lock:
            return list(self.attempts)

    def usable(self, attempt):
        """Is it worth trying, now that another one was refused? Your sign-in is only when there is one: it is looked up
        each time, so signing in helps the downloads that are waiting too."""
        return attempt != self._yours or youtube_login.ready(attempt)

    def is_yours(self, attempt):
        return attempt == self._yours

    def give_up(self, attempt):
        """No song gets any sound this way: not the next ones either."""
        with self._lock:
            self.no_sound = True
            if attempt in self.attempts and len(self.attempts) > 1:
                self.attempts.remove(attempt)

    def mark_good(self, attempt):
        with self._lock:
            self._needed = self._needed + 1 if attempt == self._yours else 0
            if attempt == self._yours and self._needed < self.IN_A_ROW:
                return
            if attempt in self.attempts:
                self.attempts.remove(attempt)
                self.attempts.insert(0, attempt)


def _label(row):
    return f"{row['artist']} - {row['title']}" if row["artist"] else row["title"]


_WIDE = {ord(c): ord(c) + 0xFEE0 for c in '<>:"/\\|?*.'}  # look-alikes of what a file name cannot have (or end in)


def _stem(row):
    """The name of a song's file. Of a title like "???" nothing would be left, and another such song have the same name."""
    title = row["title"].translate(_WIDE) if only_symbols(row["title"]) else row["title"]
    return safe_filename(_label({"artist": row["artist"], "title": title}))


class _Videos:
    """The videos to try for a song, best first: its own link if it has one, then what a search finds. The search waits
    until it is needed."""

    def __init__(self, row, strict_match):
        self.row, self.strict, self.searched = row, strict_match, False
        self.found = [row["youtube_url"]] if row["youtube_url"] else []

    def __iter__(self):
        n = 0
        while True:
            while n < len(self.found):
                yield self.found[n]
                n += 1
            if self.searched:
                return
            self.searched = True
            self.found += [u for u in resolver.find_urls(self.row) if u not in self.found]
            if not self.found:
                if self.strict:
                    raise RuntimeError("no convincing YouTube match (use --loose to take the first search result)")
                self.found.append(f"ytsearch1:{self.row['artist']} {self.row['title']}".strip())


def _fetch(row, dest, stem, attempt, embed_art):
    """Download the video at row["youtube_url"] as an mp3."""
    import yt_dlp

    post = [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}]
    opts = {
        "format": "bestaudio/best",
        "outtmpl": str(dest / f"{stem}.%(ext)s"),
        "quiet": True, "noprogress": True, "no_warnings": True,
        "noplaylist": True,
    }
    if embed_art:
        opts["writethumbnail"] = True
        post += [{"key": "FFmpegThumbnailsConvertor", "format": "jpg", "when": "before_dl"},
                 {"key": "EmbedThumbnail"}]
        # video thumbnails are 16:9; crop the centre square so players show proper cover art
        opts["postprocessor_args"] = {"thumbnailsconvertor+ffmpeg_o": ["-c:v", "mjpeg", "-vf", "crop=ih:ih"]}
    opts["postprocessors"] = post
    opts.update(youtube_login.ydl_opts(*attempt))
    if deno := updates.deno():
        opts["js_runtimes"] = {"deno": {"path": deno}}
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([row["youtube_url"]])


def download_track(row, dest: Path, cookies_from_browser=None, cookies_file=None, strategy=None,
                   embed_art=True, strict_match=True):
    """Download one track as a tagged mp3 with yt-dlp (needs ffmpeg). Returns the file path. When YouTube refuses a video,
    other good matches are tried; your sign-in comes last, and only for the videos that ask for one."""
    dest = Path(dest)
    stem = _stem(row)
    target = dest / f"{stem}.mp3"
    if target.exists():
        return str(target)
    strategy = strategy or CookieStrategy(cookies_from_browser, cookies_file, auto=False)
    videos, first = _Videos(row, strict_match), None  # the first thing that went wrong says most
    gone, locked = set(), []                           # refused whoever asks; refused without a (good) sign-in

    def get(url, attempt):
        one = {**dict(row), "youtube_url": url}
        try:
            _fetch(one, dest, stem, attempt, embed_art)
        except Exception as exc:
            if target.exists():
                return  # audio is there; only the cover-art step failed
            if not embed_art or _refused(exc):
                raise
            _fetch(one, dest, stem, attempt, False)  # retry once without artwork

    def download():
        nonlocal first
        for attempt in strategy.snapshot():
            if first is not None and not strategy.usable(attempt):
                continue
            for url in locked[:2] if first is not None and strategy.is_yours(attempt) else videos:
                if url in gone:
                    continue
                try:
                    get(url, attempt)
                    if "confirm your age" not in str(first):  # that was this video: the next one may need no sign-in
                        strategy.mark_good(attempt)
                    return True
                except Exception as exc:
                    first = first or exc
                    if NO_SOUND in str(exc) and attempt != (None, None):
                        strategy.give_up(attempt)
                        break
                    if not _refused(exc):
                        raise  # no internet, no ffmpeg...: the same for any video
                    if not youtube_login.asks(exc) and not is_cookie_problem(exc):
                        gone.add(url)
                    elif url not in locked:
                        locked.append(url)
                    if attempt != (None, None) and not youtube_login.asks(exc) and is_cookie_problem(exc):
                        break  # these cookies are no good
        return False

    if not download():
        if strategy.no_sound and (youtube_login.asks(first) or NO_SOUND in str(first)) and not updates.deno():
            raise RuntimeError(NEEDS_DENO)
        raise first
    if not target.exists():
        raise RuntimeError("download produced no file")
    try:
        tags.write_tags(target, row["artist"], row["title"], overwrite=True)
    except Exception:
        pass  # tagging is a bonus; the file is good
    return str(target)


# --- failure log --------------------------------------------------------------
def load_failed(failed_log):
    p = Path(failed_log)
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


_REASONS = (  # (text in the error, what it means), first match wins
    ("HTTP Error 403", "YouTube refused the download (403); a newer yt-dlp usually fixes this"),
    ("not a bot", "YouTube asks for a sign-in (bot check)"),
    ("confirm your age", "YouTube asks for a sign-in (age-restricted video)"),
    ("Login details are needed", "YouTube asks for a sign-in"),
    ("Please sign in", "YouTube asks for a sign-in"),
    ("Private video", "private video"),
    (NEEDS_DENO, "YouTube wants a sign-in, which needs a helper program (Deno)"),
    (NO_SOUND, "YouTube offered no sound to download for this video"),
    ("in your country", "the video is not available in your country"),
    ("not available", "the video is not available"),
    ("unavailable", "the video is not available"),
    ("no convincing YouTube match", "no YouTube video matched well enough"),
    ("timed out", "the connection timed out"),
)


def failure_reason(error):
    """A short, plain reason for an error recorded in the failure log."""
    error = str(error or "")
    plain = re.sub(r"^\s*(ERROR:\s*)?(\[[\w:]+\] *([\w-]+: *)?)?", "", error)  # "ERROR: [youtube] OvhkvDyY8eU: ..."
    plain = re.split(r"\s+(?:Use --|See  ?https?:)", plain)[0]  # advice for the command line
    return next((text for needle, text in _REASONS if needle in error), plain[:120] or "unknown")


def is_missing(row):
    """A song to download: it has no file, or its file was deleted or moved away since (files.gone_files)."""
    return not row["local_path"] or files.file_gone(row["local_path"])


def _update_failed_log(failed_log, attempted_keys, failures):
    """Drop entries for tracks we just retried, then add this run's failures."""
    if not failed_log:
        return
    keep = [e for e in load_failed(failed_log) if track_key(e.get("artist", ""), e.get("title", "")) not in attempted_keys]
    Path(failed_log).write_text(json.dumps(keep + failures, ensure_ascii=False, indent=2), encoding="utf-8")


def _download_rows(lib, rows, dest, workers, failed_log, progress, cookies_from_browser, cookies_file,
                   auto_cookies, embed_art, strict_match, on_count=None, cancel=None, dest_for=None, finish=None, settle=None):
    """`dest_for` maps track id -> folder for rows that do not go to `dest` itself. `finish(row, path)`, if given,
    has the last word on a downloaded file: it returns where it ended up, or raises to turn it down. `settle(row, path)` follows once the song has the file."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    dest_for = dest_for or {}
    for folder in set(dest_for.values()):
        Path(folder).mkdir(parents=True, exist_ok=True)
    strategy = CookieStrategy(cookies_from_browser, cookies_file, auto=auto_cookies, sign_in=youtube_login.choice(lib))
    ok, failed, attempted = 0, [], set()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(download_track, r, Path(dest_for.get(r["id"], dest)), strategy=strategy,
                               embed_art=embed_art, strict_match=strict_match): r for r in rows}
        for fut in as_completed(futures):
            if fut.cancelled():
                continue  # cancelled before it started: not attempted, not failed
            r = futures[fut]
            attempted.add(r["key"])
            try:
                path = fut.result()
                if finish:
                    path = finish(r, path)
                with lib.tx():
                    lib.conn.execute("UPDATE tracks SET local_path=? WHERE id=?", (path, r["id"]))
                if settle:
                    settle(r, path)
                ok += 1
                progress(f"[ok] {r['artist']} - {r['title']}")
            except Exception as e:  # keep going; report at the end
                failed.append({"artist": r["artist"], "title": r["title"], "error": str(e)[:200]})
                progress(f"[fail] {r['artist']} - {r['title']}: {failure_reason(e)}")
            if on_count:
                on_count(ok + len(failed), len(rows))
            if cancel is not None and cancel.is_set():
                for f in futures:  # downloads already running finish; the rest never start
                    f.cancel()
    _update_failed_log(failed_log, attempted, failed)
    return ok, failed


def download_missing(lib, dest, playlist=None, limit=None, workers=4, failed_log=None, progress=print,
                     cookies_from_browser=None, cookies_file=None, auto_cookies=True, embed_art=True,
                     strict_match=True, rows=None, on_count=None, cancel=None):
    """Download every track without a local file (or just `rows`, e.g. a smart playlist's).
    on_count(done, total) reports progress; set `cancel` (an Event) to stop starting new downloads.
    Returns (ok, failed list)."""
    if rows is None:
        rows = lib.tracks(playlist=playlist)
    rows = [r for r in rows if is_missing(r)]
    if limit:
        rows = rows[:limit]
    return _download_rows(lib, rows, dest, workers, failed_log, progress, cookies_from_browser, cookies_file,
                          auto_cookies, embed_art, strict_match, on_count, cancel)


NEW_FOLDER = ".musiclib-new"  # downloads that will replace a file wait here, beside it


def replace_files(lib, rows, workers=4, progress=print, cookies_from_browser=None, cookies_file=None,
                  auto_cookies=True, strict_match=True, on_count=None, cancel=None):
    """Download songs again whose file is damaged or of low quality. The new file goes in the old one's folder, with
    what the old one's tags said (album, year, cover...), and only then does the old one go to the Recycle Bin: a
    song whose download fails, or is no better, keeps its file. Returns (ids of the songs with a new file, failed
    list, old files that could not be moved)."""
    rows = [r for r in rows if r["local_path"]]
    old = {r["id"]: Path(r["local_path"]) for r in rows}
    dest_for = {tid: p.parent / NEW_FOLDER for tid, p in old.items()}
    if not rows:
        return [], [], []

    def finish(row, path):
        was, now = checkup.inspect(old[row["id"]]), checkup.inspect(path)
        problem = now["why"] and f"the new file is no good: {now['why']}"
        if not now["why"] and not was["why"]:
            if abs(now["length"] - was["length"]) > DIFFERENT_SECONDS:
                problem = "only another version of it was found (its length differs)"
            elif now["bitrate"] <= was["bitrate"]:
                problem = "no better one was found"
        if problem:
            os.remove(path)
            raise RuntimeError(problem)
        try:
            tags.copy_extra_tags(old[row["id"]], path)
        except Exception:
            pass  # not an mp3, or too damaged to read: the new file has its artist and title
        folder, stem, n = old[row["id"]].parent, Path(path).stem, 1
        final = wanted[row["id"]] = folder / f"{stem}.mp3"
        while final.exists():
            n += 1
            final = folder / f"{stem} ({n}).mp3"
        os.replace(path, final)
        return str(final)

    def settle(row, path):
        done.append(row["id"])
        was, name = str(old[row["id"]]), wanted[row["id"]]
        with lib.tx():  # what was read from the old file, the new one may even have its name: it is read again
            lib.conn.execute("UPDATE tracks SET tags_path=NULL, duration=NULL, fingerprint=NULL WHERE id=?", (row["id"],))
            lib.conn.execute("UPDATE lyrics SET path=NULL WHERE track_id=?", (row["id"],))
        if lib.conn.execute("SELECT 1 FROM tracks WHERE local_path=?", (was,)).fetchone():
            return  # another song has that file too
        try:
            stayed = files.trash([was])
        except OSError:
            stayed = [was]
        left.extend(stayed)
        if not stayed and not name.exists():  # the old one had the name that the new one should have
            try:
                os.rename(path, name)
            except OSError:
                return  # it is playing already
            with lib.tx():
                lib.conn.execute("UPDATE tracks SET local_path=? WHERE id=?", (str(name), row["id"]))

    wanted, done, left = {}, [], []
    try:
        _, failed = _download_rows(lib, rows, next(iter(dest_for.values())), workers, None, progress,
                                    cookies_from_browser, cookies_file, auto_cookies, True, strict_match, on_count,
                                    cancel, dest_for=dest_for, finish=finish, settle=settle)
    finally:
        for folder in set(dest_for.values()):
            try:
                folder.rmdir()
            except OSError:
                pass  # something is still in it
    return done, failed, left


def playlist_folders(playlists):
    """{playlist name: folder name}, one per playlist; two names that clean up to the same text get " (2)"..."""
    out, used = {}, set()
    for name in playlists:
        base = safe_filename(name) or "playlist"
        folder, n = base, 1
        while folder.lower() in used:
            n += 1
            folder = f"{base} ({n})"
        used.add(folder.lower())
        out[name] = folder
    return out


def plan_playlists(lib, playlists, rows=None):
    """Which missing songs go in which playlist's folder: {playlist name: [rows]}. A song that is in several of
    the playlists is taken once, by the first of them in the order given. `rows` limits it to chosen songs."""
    want = None if rows is None else {r["id"] for r in rows}
    plan, taken = {}, set()
    for name in playlists:
        mine = []
        for r in lib.tracks(playlist=name):
            if r["id"] in taken or (want is not None and r["id"] not in want) or not is_missing(r):
                continue
            taken.add(r["id"])
            mine.append(r)
        plan[name] = mine
    return plan


def download_playlists(lib, dest, playlists, rows=None, workers=4, failed_log=None, progress=print,
                       cookies_from_browser=None, cookies_file=None, auto_cookies=True, embed_art=True,
                       strict_match=True, on_count=None, cancel=None, write_m3u=True):
    """Download the missing songs of several playlists, each playlist into its own folder `dest/<name>/`.
    A song that belongs to more than one of them is downloaded once, into the first one; every folder also gets
    `<name>.m3u` listing all the playlist's songs that exist on disk (absolute paths, so the shared ones work).
    `rows` limits the download to chosen songs. Returns (ok, failed list)."""
    plan = plan_playlists(lib, playlists, rows)
    folders = playlist_folders(playlists)
    dest = Path(dest)
    dest_for, todo = {}, []
    for name, mine in plan.items():
        for r in mine:
            dest_for[r["id"]] = dest / folders[name]
            todo.append(r)
    ok, failed = _download_rows(lib, todo, dest, workers, failed_log, progress, cookies_from_browser, cookies_file,
                                auto_cookies, embed_art, strict_match, on_count, cancel, dest_for=dest_for)
    if write_m3u:
        from .export import export_m3u

        for name in playlists:
            try:
                folder = dest / folders[name]
                folder.mkdir(parents=True, exist_ok=True)
                export_m3u(lib, name, folder / f"{folders[name]}.m3u")
            except OSError as exc:
                progress(f"[warn] could not write the .m3u of {name}: {exc}")
    return ok, failed


def failed_rows(lib, failed_log):
    """The failure log against the library: ([(row, entry)] of the songs still to get, one per song, and the entries
    no longer needed - the song has a file now, or is not in the library any more)."""
    todo, stale, seen = [], [], set()
    for e in load_failed(failed_log):
        tid = lib.track_id(e.get("artist", ""), e.get("title", ""))  # also finds a song merged since it failed
        row = lib.conn.execute("SELECT * FROM tracks WHERE id=?", (tid,)).fetchone() if tid is not None else None
        if row is None or not is_missing(row):
            stale.append(e)
        elif row["id"] not in seen:
            seen.add(row["id"])
            todo.append((row, e))
    return todo, stale


def retry_failed(lib, dest, failed_log="failed_downloads.json", workers=4, progress=print,
                 cookies_from_browser=None, cookies_file=None, auto_cookies=True, embed_art=True,
                 strict_match=True, on_count=None, cancel=None, only=None):
    """Retry the songs of the failure log that are still missing; with `only` (track ids), just those. Entries no
    longer needed leave the log. Returns (ok, failed list, skipped) - skipped = those entries."""
    todo, stale = failed_rows(lib, failed_log)
    if stale:
        _update_failed_log(failed_log, {track_key(e.get("artist", ""), e.get("title", "")) for e in stale}, [])
    rows = [r for r, _ in todo if only is None or r["id"] in only]
    if not rows:
        return 0, [], len(stale)
    ok, failed = _download_rows(lib, rows, dest, workers, failed_log, progress, cookies_from_browser,
                                cookies_file, auto_cookies, embed_art, strict_match, on_count, cancel)
    return ok, failed, len(stale)
