import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from . import resolver, tags
from .normalize import safe_filename, track_key

# Errors that another cookie setup can fix: bot check, undecryptable/locked browser cookies, and the
# HTTP 403 YouTube returns when a (stale or logged-in) cookie set is rejected.
_COOKIE_PROBLEM_MARKERS = ("dpapi", "sign in to confirm", "not a bot", "cookies", "cookie",
                           "http error 403", "forbidden")


def is_cookie_problem(message) -> bool:
    m = str(message).lower()
    return any(k in m for k in _COOKIE_PROBLEM_MARKERS)


def _firefox_available() -> bool:
    appdata = os.environ.get("APPDATA")
    candidates = [Path(appdata) / "Mozilla" / "Firefox" / "profiles.ini"] if appdata else []
    candidates.append(Path.home() / ".mozilla" / "firefox" / "profiles.ini")
    return any(p.exists() for p in candidates)


class CookieStrategy:
    """Ordered list of (browser, cookies_file) attempts shared by all download threads.

    Starts with what the user asked for. When a bot check, the Chrome/Edge DPAPI decrypt error
    (yt-dlp issue 10927) or a 403 shows up it falls back to no cookies (cheapest, usually enough), then
    Firefox cookies, then a cookies.txt next to the project. Whatever works is tried first from then on."""

    def __init__(self, browser=None, cookies_file=None, auto=True, extra_files=None):
        self._lock = threading.Lock()
        first = (browser, cookies_file)
        self.attempts = [first]
        if auto:
            alts = []
            if first != (None, None):
                alts.append((None, None))
            if _firefox_available() and browser != "firefox":
                alts.append(("firefox", None))
            for f in (extra_files if extra_files is not None else [Path("cookies.txt")]):
                if Path(f).exists() and str(f) != str(cookies_file):
                    alts.append((None, str(f)))
            for a in alts:
                if a not in self.attempts:
                    self.attempts.append(a)

    def snapshot(self):
        with self._lock:
            return list(self.attempts)

    def mark_good(self, attempt):
        with self._lock:
            if attempt in self.attempts:
                self.attempts.remove(attempt)
                self.attempts.insert(0, attempt)


def _ydl_cookie_opts(attempt):
    browser, cookies_file = attempt
    opts = {}
    if browser:
        opts["cookiesfrombrowser"] = (browser,)
    if cookies_file:
        opts["cookiefile"] = cookies_file
    return opts


def _label(row):
    return f"{row['artist']} - {row['title']}" if row["artist"] else row["title"]


def _fetch(row, dest, stem, attempt, embed_art, strict_match):
    import yt_dlp

    cookie_opts = _ydl_cookie_opts(attempt)
    url = row["youtube_url"]
    if not url:
        url = resolver.find_best_url(row, ydl_opts=cookie_opts)
        if not url:
            if strict_match:
                raise RuntimeError("no convincing YouTube match (use --loose to take the first search result)")
            url = f"ytsearch1:{row['artist']} {row['title']}".strip()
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
    opts.update(cookie_opts)
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])


def download_track(row, dest: Path, cookies_from_browser=None, cookies_file=None, strategy=None,
                   embed_art=True, strict_match=True):
    """Download one track as a tagged mp3 with yt-dlp (needs ffmpeg). Returns the file path."""
    dest = Path(dest)
    stem = safe_filename(_label(row))
    target = dest / f"{stem}.mp3"
    if target.exists():
        return str(target)
    strategy = strategy or CookieStrategy(cookies_from_browser, cookies_file, auto=False)
    last = None
    for attempt in strategy.snapshot():
        try:
            try:
                _fetch(row, dest, stem, attempt, embed_art, strict_match)
            except Exception as exc:
                if target.exists():
                    pass  # audio is there; only the cover-art step failed
                elif embed_art and not is_cookie_problem(exc) and "no convincing" not in str(exc):
                    _fetch(row, dest, stem, attempt, False, strict_match)  # retry once without artwork
                else:
                    raise
            strategy.mark_good(attempt)
            last = None
            break
        except Exception as exc:
            last = exc
            if not is_cookie_problem(exc):
                break  # a real failure (video gone, no match...): other cookies will not help
    if last is not None:
        raise last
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


def _update_failed_log(failed_log, attempted_keys, failures):
    """Drop entries for tracks we just retried, then add this run's failures."""
    if not failed_log:
        return
    keep = [e for e in load_failed(failed_log) if track_key(e.get("artist", ""), e.get("title", "")) not in attempted_keys]
    Path(failed_log).write_text(json.dumps(keep + failures, ensure_ascii=False, indent=2), encoding="utf-8")


def _download_rows(lib, rows, dest, workers, failed_log, progress, cookies_from_browser, cookies_file,
                   auto_cookies, embed_art, strict_match, on_count=None, cancel=None):
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    strategy = CookieStrategy(cookies_from_browser, cookies_file, auto=auto_cookies)
    ok, failed, attempted = 0, [], set()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(download_track, r, dest, strategy=strategy, embed_art=embed_art,
                               strict_match=strict_match): r for r in rows}
        for fut in as_completed(futures):
            if fut.cancelled():
                continue  # cancelled before it started: not attempted, not failed
            r = futures[fut]
            attempted.add(r["key"])
            try:
                path = fut.result()
                with lib.tx():
                    lib.conn.execute("UPDATE tracks SET local_path=? WHERE id=?", (path, r["id"]))
                ok += 1
                progress(f"[ok] {r['artist']} - {r['title']}")
            except Exception as e:  # keep going; report at the end
                failed.append({"artist": r["artist"], "title": r["title"], "error": str(e)[:200]})
                progress(f"[fail] {r['artist']} - {r['title']}: {str(e)[:80]}")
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
        rows = lib.tracks(playlist=playlist, local=False)
    rows = [r for r in rows if not r["local_path"]]
    if limit:
        rows = rows[:limit]
    return _download_rows(lib, rows, dest, workers, failed_log, progress, cookies_from_browser, cookies_file,
                          auto_cookies, embed_art, strict_match, on_count, cancel)


def retry_failed(lib, dest, failed_log="failed_downloads.json", workers=4, progress=print,
                 cookies_from_browser=None, cookies_file=None, auto_cookies=True, embed_art=True,
                 strict_match=True, on_count=None, cancel=None):
    """Retry every track listed in the failure log that still has no local file.
    Returns (ok, failed list, skipped) - skipped = log entries no longer relevant."""
    rows, skipped = [], 0
    for e in load_failed(failed_log):
        row = lib.conn.execute("SELECT * FROM tracks WHERE key=?",
                               (track_key(e.get("artist", ""), e.get("title", "")),)).fetchone()
        if row is None or row["local_path"]:
            skipped += 1
            continue
        rows.append(row)
    if not rows:
        _update_failed_log(failed_log, {track_key(e.get("artist", ""), e.get("title", ""))
                                        for e in load_failed(failed_log)}, [])
        return 0, [], skipped
    ok, failed = _download_rows(lib, rows, dest, workers, failed_log, progress, cookies_from_browser,
                                cookies_file, auto_cookies, embed_art, strict_match, on_count, cancel)
    return ok, failed, skipped
