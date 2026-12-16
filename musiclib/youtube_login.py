"""Your own YouTube sign-in, for the downloads YouTube refuses without one: "confirm you're not a bot", or your age.

You sign in on YouTube's own page in Firefox, and the sign-in stays there: its youtube.com cookies are read when a download
needs them and handed to yt-dlp in memory. A cookies.txt file, exported from any browser, does too. Chrome and Edge cannot be
read: on Windows they lock their cookies to themselves."""
import io
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from collections import namedtuple
from pathlib import Path

SETTING = "youtube_sign_in"  # "" for the one in Firefox, "file:C:\\...\\cookies.txt", or...
NEVER = "never"
PAGE = "https://www.youtube.com/signin"  # goes to Google's sign-in page and comes back to YouTube
GET_FIREFOX = "https://www.mozilla.org/firefox/new/"
HEADER = "# Netscape HTTP Cookie File"

Cookie = namedtuple("Cookie", "host name value path expires secure")  # expires: seconds, None for the session's own

_ASKS = ("not a bot", "confirm your age", "please sign in", "login details are needed", "youtube asks for a sign-in")


def asks(error):
    """Does this error say that YouTube wants somebody to sign in?"""
    error = str(error or "").lower()
    return any(text in error for text in _ASKS)


# ---- what you chose --------------------------------------------------------------------------------------------------
def choice(lib):
    return lib.get_setting(SETTING) or ""


def attempt(chosen):
    """The choice as a (browser, cookies file) pair, as the downloads take it; None for "never"."""
    if chosen == NEVER:
        return None
    return (None, chosen[5:]) if chosen.startswith("file:") else ("firefox", None)


def ready(pair):
    """Is there a YouTube sign-in to be had there?"""
    if not pair:
        return False
    try:
        return signed_in(firefox_cookies() if pair[0] == "firefox" else file_cookies(pair[1]))
    except OSError:
        return False


def ydl_opts(browser=None, cookies_file=None):
    """The options that give yt-dlp these cookies. For one YoutubeDL only: it uses them up."""
    if browser == "firefox":
        found = firefox_cookies()
        if found:
            return {"cookiefile": io.StringIO(as_text(found))}
    if cookies_file:
        text = _file_text(cookies_file)  # not the path: yt-dlp would write to the file, from each download at a time
        return {"cookiefile": io.StringIO(text if re.match(r"#( Netscape)? HTTP Cookie File", text) else f"{HEADER}\n{text}")}
    return {"cookiesfrombrowser": (browser,)} if browser else {}


def ways(chosen):
    """yt-dlp options to try one after the other: without a sign-in, then with yours if there is one."""
    yield {}
    pair = attempt(chosen)
    if ready(pair):
        yield ydl_opts(*pair)


def signed_in(cookies, now=None):
    """YouTube's cookies of somebody signed in, as yt-dlp tells them, that have not run out."""
    now = now or time.time()
    names = {c.name for c in cookies if c.value and (c.expires is None or c.expires > now)}
    return "LOGIN_INFO" in names and bool(names & {"SAPISID", "__Secure-1PAPISID", "__Secure-3PAPISID"})


def as_text(cookies):
    """As a cookies.txt file has them."""
    return "\n".join([HEADER, *("\t".join((
        c.host, "TRUE" if c.host.startswith(".") else "FALSE", c.path, "TRUE" if c.secure else "FALSE",
        str(int(c.expires or 0)), c.name, c.value)) for c in cookies), ""])


# ---- a cookies.txt file ----------------------------------------------------------------------------------------------
def _file_text(path):
    return Path(path).read_text(encoding="utf-8-sig", errors="replace")


def file_cookies(path):
    """The youtube.com cookies of a cookies.txt file. Raises OSError when it is not there."""
    out = []
    for line in _file_text(path).splitlines():
        cells = line.removeprefix("#HttpOnly_").split("\t")
        if len(cells) == 7 and re.search(r"(^|\.)youtube\.com$", cells[0]):
            host, _, where, secure, expires, name, value = cells
            out.append(Cookie(host, name, value, where, float(expires) if re.fullmatch(r"\d*[1-9]\d*(\.\d+)?", expires) else None,
                              secure == "TRUE"))
    return out


# ---- Firefox ---------------------------------------------------------------------------------------------------------
def _firefox_dirs():
    home, env = Path.home(), os.environ.get
    if os.name == "nt":
        store = "Packages/Mozilla.Firefox_n80bbvh6b1yt2/LocalCache/Roaming"  # the one from the Microsoft Store
        return [Path(env("APPDATA") or home / "AppData/Roaming") / "Mozilla/Firefox/Profiles",
                Path(env("LOCALAPPDATA") or home / "AppData/Local") / store / "Mozilla/Firefox/Profiles"]
    if sys.platform == "darwin":
        return [home / "Library/Application Support/Firefox/Profiles"]
    return [Path(env("XDG_CONFIG_HOME") or home / ".config") / "mozilla/firefox", home / ".mozilla/firefox",
            home / ".var/app/org.mozilla.firefox/.mozilla/firefox", home / "snap/firefox/common/.mozilla/firefox"]


def _profiles():
    """The cookie databases of Firefox's profiles, the one used last first."""
    found = [db for folder in _firefox_dirs() for db in folder.glob("*/cookies.sqlite")]
    return sorted(found, key=lambda db: max(t for _, t, _ in _stamps(db)), reverse=True)


def _stamps(db):
    """(file, time changed, size) of a database and its journal."""
    out = []
    for path in (str(db), f"{db}-wal"):
        try:
            st = os.stat(path)
            out.append((path, st.st_mtime_ns, st.st_size))
        except OSError:
            out.append((path, 0, 0))
    return out


def stamp():
    """Another value than before when Firefox's cookies may have changed."""
    return [s for db in _profiles() for s in _stamps(db)]


def _containers(db):
    """[youtube.com cookies] of each of the profile's containers (Firefox's way to have more than one sign-in).
    While Firefox runs, what is new is in the database's journal, so both are copied (yt-dlp takes only the first)."""
    with tempfile.TemporaryDirectory(prefix="musiclib", ignore_cleanup_errors=True) as tmp:
        copy = os.path.join(tmp, "cookies.sqlite")
        shutil.copyfile(db, copy)
        if os.path.exists(f"{db}-wal"):
            shutil.copyfile(f"{db}-wal", f"{copy}-wal")
        conn = sqlite3.connect(copy)
        try:
            unit = 1000 if conn.execute("PRAGMA user_version").fetchone()[0] >= 16 else 1  # times in ms since Firefox 142
            rows = conn.execute("SELECT host, name, value, path, expiry, isSecure, originAttributes FROM moz_cookies "
                                "WHERE host='youtube.com' OR host LIKE '%.youtube.com'").fetchall()
        finally:
            conn.close()
    out = {}
    for host, name, value, path, expires, secure, where in rows:
        if "partitionKey" in where and "youtube.com" not in where:
            continue  # of a video shown inside another site
        container = re.search(r"userContextId=(\d+)", where)
        out.setdefault(container and container[1], []).append(
            Cookie(host, name, value, path, expires / unit if expires else None, bool(secure)))
    return list(out.values())


def firefox_cookies():
    """The youtube.com cookies of the Firefox profile that is signed in to YouTube; [] when none is."""
    for db in _profiles():
        for _ in range(2):  # Firefox may write just while its files are copied
            try:
                found = next((c for c in _containers(db) if signed_in(c)), None)
            except (OSError, sqlite3.Error):
                continue
            if found:
                return found
            break
    return []


def firefox_program():
    """Where Firefox is, None without one."""
    if os.name == "nt":
        import winreg

        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                path = winreg.QueryValue(root, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\firefox.exe").strip('"')
            except OSError:
                continue
            if os.path.exists(path):
                return path
    mac = "/Applications/Firefox.app/Contents/MacOS/firefox"
    return shutil.which("firefox") or (mac if os.path.exists(mac) else None)


def open_firefox():
    """Open YouTube's sign-in page in Firefox. Raises OSError when that does not work."""
    subprocess.Popen([firefox_program() or "firefox", PAGE], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)
