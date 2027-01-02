"""Shows the map in a browser window and plays the songs in it. Only this computer can reach it, and no website can.

With musiclib open there is one player, musiclib's own, with its volume, sound device and queue. The page plays the same
file without a sound, because it needs it for what it draws, and keeps in step: /now says where the player is, /events
when something changes, and what you do on the page goes to the player through /do. From the command line there is no
player: the page then is one, and says when a listen counts."""
import json
import os
import queue
import re
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .. import tags
from ..db import Library
from . import parts

WEB = Path(__file__).parent / "web"
PORT = 8797  # always the same if it is free: the browser keeps your settings by it
TYPES = {".mp3": "audio/mpeg", ".flac": "audio/flac", ".m4a": "audio/mp4", ".ogg": "audio/ogg", ".opus": "audio/ogg",
         ".wav": "audio/wav", ".aac": "audio/aac", ".webm": "video/webm"}
SCRIPT = "text/javascript; charset=utf-8"
PAGES = {"/": ("index.html", "text/html; charset=utf-8"),
         **{f"/{name}": (name, SCRIPT) for name in ("trip.js", "hands.js", "handworker.js")}}
# The page may talk to this server and to nobody else, whatever a library in it would like.
RULES = ("default-src 'self'; script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; "
         "img-src 'self' data: blob:; media-src 'self' blob:; worker-src 'self' blob:")
MORE = WEB / "visitors"  # videos that come with this copy of musiclib, if there are any
STILL_THERE = 10  # seconds between signs of life to a page
SIGN = " \u00b7 inside"  # how the title of the small window ends: how it is found, to keep it on top
MOST_SAID = 1 << 14  # bytes the page may send at once
MOST_SONGS = 200  # of those: songs to play


def song_of(row):
    """A song of the library as map.json has it, for one that has no place there."""
    return {"id": row["id"], "artist": row["artist"] or "", "title": row["title"], "album": row["album"] or "",
            "year": None, "genres": [row["genre"]] if row["genre"] else [], "guessed": False,
            "duration": round(row["duration"] or 0), "favourite": bool(row["favourite"]), "plays": row["play_count"] or 0,
            "bright": 0.5, "about": []}


def wish_of(said):
    """What the page wants the player to do, checked: {"do": ...} and what belongs to it. ValueError if it makes no sense."""
    wish = json.loads(said)
    do = wish.get("do") if isinstance(wish, dict) else None
    if do in ("toggle", "next", "previous", "shuffle", "similar", "mute", "front", "pin"):
        return {"do": do}
    if do in ("seek", "volume"):
        to = float(wish["to"])
        if not 0 <= to < 1e6:
            raise ValueError(to)
        return {"do": do, "to": min(to, 1.0) if do == "volume" else to}
    if do == "place":  # where the small window is, and how large
        spot = [int(v) for v in wish["spot"]]
        if len(spot) == 4 and all(abs(v) < 20000 for v in spot) and min(spot[2:]) >= 100:
            return {"do": do, "spot": spot}
    if do == "play":
        ids = [i for i in wish["ids"][:MOST_SONGS] if type(i) is int]
        if ids:
            return {"do": do, "ids": ids}
    raise ValueError(do)


def videos_in(folder):
    """The videos there that can drift by. Only .webm can be transparent in a browser."""
    try:
        return [f for f in Path(folder).iterdir() if f.suffix.lower() == ".webm"]
    except OSError:
        return []


def byte_range(header, size):
    """(first, last) byte asked for; None for the whole file. ValueError if it lies outside the file."""
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header or "")
    if not match or not (match[1] or match[2]):
        return None
    if match[1]:
        first, last = int(match[1]), min(int(match[2] or size - 1), size - 1)
    else:
        first, last = max(0, size - int(match[2])), size - 1
    if first > last:
        raise ValueError("outside the file")
    return first, last


class MapServer(ThreadingHTTPServer):
    allow_reuse_address = False  # on Windows, True would let two programs share the port
    daemon_threads = True

    def __init__(self, db_path, map_file, port=PORT, now=dict, on_wish=lambda wish: None):
        """now(): what the player does, {"player": True, "id", "at" (seconds), "playing", "volume", "muted", "shuffle", "song"}; empty
        without one. on_wish(what wish_of() gives): what was done on the page."""
        try:
            super().__init__(("127.0.0.1", port), _Request)
        except OSError:  # taken, by another library's map for one
            super().__init__(("127.0.0.1", 0), _Request)
        self.db_path, self.map_file = str(db_path), Path(map_file)
        self.now, self.on_wish = now, on_wish
        self._pages, self._lock, self._fetching = set(), threading.Lock(), threading.Lock()
        port = self.server_address[1]
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.address = f"http://127.0.0.1:{port}/"

    def start(self):
        threading.Thread(target=self.serve_forever, daemon=True).start()
        return self

    def stop(self):
        self.tell_pages("end")
        self.shutdown()
        self.server_close()

    def tell_now(self):
        """The player does something else."""
        if self._pages:
            self.tell_pages("now", json.dumps(self.now()))

    def tell_pages(self, what, more=""):
        with self._lock:
            for page in self._pages:
                page.put((what, more))

    def visitors(self):
        """[(name, video)]: who drifts through the world inside a song. The words of a name call it from the lyrics."""
        own = {video.stem: video for folder in (MORE, self.map_file.parent / "visitors") for video in videos_in(folder)}
        return sorted(own.items())  # yours take the place of one with the same name

    def fetch_hands(self):
        """Download the hand tracking: you said yes to it on the page."""
        if not self._fetching.acquire(blocking=False):
            return
        said = [0.0]

        def count(done, total):
            if time.monotonic() - said[0] > 0.3:
                said[0] = time.monotonic()
                self.tell_pages("hands", f"{done // 10**6} of {total // 10**6} MB")

        def work():
            try:
                parts.fetch(self.db_path, (parts.HANDS,), count)
                self.tell_pages("hands", "ready")
            except Exception as exc:
                self.tell_pages("hands", "failed " + " ".join(str(exc).split())[:200])
            finally:
                self._fetching.release()

        threading.Thread(target=work, daemon=True).start()

    def map_with(self, track_id):
        """The map, and this song on it even if it has no place there yet, or there is no map yet: its world needs none."""
        try:
            made = json.loads(self.map_file.read_bytes())
        except OSError:
            made = {"songs": [], "maps": {"sound": {"at": [], "near": [], "regions": []}}}
        lib = Library(self.db_path)
        try:
            r = lib.conn.execute("SELECT * FROM tracks WHERE id=?", (track_id,)).fetchone()
        finally:
            lib.close()
        if r is not None and all(s["id"] != track_id for s in made["songs"]):
            made["songs"].append(song_of(r))
            for name, one in made["maps"].items():
                one["at"].append([0.0, 0.0, 0.0] if name == "sound" else None)
                one["near"].append([] if name == "sound" else None)
        return made

    def heard(self, track_id):
        """A listen counts. Only without a player: musiclib's counts its own."""
        lib = Library(self.db_path)
        try:
            lib.record_play(track_id)
        finally:
            lib.close()


class _Request(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _from_our_page(self):
        """Not from a website that is open in the same browser."""
        return (self.headers.get("Host") in self.server.hosts
                and self.headers.get("Sec-Fetch-Site", "none") in ("none", "same-origin"))

    def do_GET(self):
        if not self._from_our_page():
            return self.send_error(403)
        path = self.path.split("?")[0]
        if path in PAGES:
            name, kind = PAGES[path]
            return self._send((WEB / name).read_bytes(), kind)
        if path == "/now":
            return self._send(json.dumps(self.server.now()).encode(), "application/json")
        guest = re.fullmatch(r"/map\.json\?with=(\d{1,15})", self.path)
        if guest:
            made = self.server.map_with(int(guest[1]))
            return self._send(json.dumps(made, ensure_ascii=False).encode(), "application/json")
        if path == "/map.json":
            return self._send(self.server.map_file.read_bytes(), "application/json")
        if path == "/events":
            return self._events()
        if path == "/extras":
            wanted = parts.models_wanted(self.server.db_path, (parts.HANDS,))
            found = {"hands": "absent" if wanted else "ready", "megabytes": round(sum(m.size for m in wanted) / 1e6)}
            return self._send(json.dumps(found).encode(), "application/json")
        if path == "/visitors":
            return self._send(json.dumps([name for name, _ in self.server.visitors()]).encode(), "application/json")
        if path.startswith("/hands/"):
            name = path[7:]
            if name not in {m.file for m in parts.MODELS if m.use == parts.HANDS}:
                return self.send_error(404)
            try:
                body = (parts.models_folder(self.server.db_path) / name).read_bytes()
            except OSError:
                return self.send_error(404)
            kinds = {"mjs": SCRIPT, "js": SCRIPT, "wasm": "application/wasm"}
            return self._send(body, kinds.get(name.rsplit(".", 1)[1], "application/octet-stream"))
        match = re.fullmatch(r"/visitor/(\d{1,3})", path)
        if match:
            visitors = self.server.visitors()
            return self._audio(visitors[int(match[1])][1]) if int(match[1]) < len(visitors) else self.send_error(404)
        match = re.fullmatch(r"/(audio|cover|ahead)/(\d{1,15})", path)
        if not match:
            return self.send_error(404)
        what, track_id = match[1], int(match[2])
        lib = Library(self.server.db_path)
        try:
            row = lib.conn.execute("SELECT local_path FROM tracks WHERE id=?", (track_id,)).fetchone()
            file = row["local_path"] if row else None
            if not file or not os.path.isfile(file):
                return self.send_error(404)
            if what == "ahead":  # what the page wants to know about a song before it is played
                from . import words
                from .ahead import scan

                found = {**scan(file), "words": words.sung_lines(lib, track_id)}
                return self._send(json.dumps(found, ensure_ascii=False).encode(), "application/json")
        finally:
            lib.close()
        if what == "audio":
            return self._audio(file)
        picture = tags.read_cover(file)
        kind = {b"\xff\xd8": "image/jpeg", b"\x89P": "image/png"}.get((picture or b"")[:2])
        return self._send(picture, kind, keep=True) if kind else self.send_error(404)

    def do_POST(self):
        self.close_connection = True  # whatever is not read must not be taken for the next request
        size = self.headers.get("Content-Length") or ""
        # closing with some of it unread, Windows may cut the answer off
        said = self.rfile.read(min(int(size), MOST_SAID)) if size.isdecimal() else b""
        if not self._from_our_page() or self.headers.get("Content-Type") != "application/json":
            return self.send_error(403)
        match = re.fullmatch(r"/heard/(\d{1,15})", self.path)
        if self.path == "/do":
            try:
                self.server.on_wish(wish_of(said))
            except (ValueError, KeyError, TypeError):
                return self.send_error(400)
        elif match:
            self.server.heard(int(match[1]))
        elif self.path == "/get-hands":
            self.server.fetch_hands()
        else:
            return self.send_error(404)
        return self._send(b"{}", "application/json")

    def _send(self, body, kind, keep=False):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "max-age=86400" if keep else "no-store")
        self.send_header("Content-Security-Policy", RULES)
        self.end_headers()
        self.wfile.write(body)

    def _events(self):
        """What musiclib has to say to the page, for as long as it is open."""
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        mine = queue.SimpleQueue()
        with self.server._lock:
            self.server._pages.add(mine)
        try:
            self.wfile.write(b": hello\n\n")
            while True:
                try:
                    what, more = mine.get(timeout=STILL_THERE)
                except queue.Empty:
                    self.wfile.write(b":\n\n")
                    continue
                if what == "end":
                    return
                self.wfile.write(f"event: {what}\ndata: {more or what}\n\n".encode())
        finally:
            with self.server._lock:
                self.server._pages.discard(mine)

    def _audio(self, file):
        with open(file, "rb") as source:
            size = source.seek(0, 2)
            try:
                part = byte_range(self.headers.get("Range"), size)
            except ValueError:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                return self.end_headers()
            first, last = part or (0, size - 1)
            self.send_response(206 if part else 200)
            self.send_header("Content-Type", TYPES.get(Path(file).suffix.lower(), "application/octet-stream"))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(last - first + 1))
            if part:
                self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
            self.end_headers()
            source.seek(first)
            left = last - first + 1
            while left and (chunk := source.read(min(left, 1 << 16))):
                self.wfile.write(chunk)
                left -= len(chunk)

    def handle(self):
        try:
            super().handle()
        except ConnectionError:
            pass  # the page went to another place in the song, or is gone

    def log_message(self, format, *args):
        pass


def window_command(address, profile, whole_screen=False, small=None):
    """`small`: where a small window is to be and how large, (x, y, width, height). Opens the map in a window of its own, with settings of its own. An everyday browser can be set to draw without
    the graphics card, and then the map crawls; and nothing in that browser should have to change. None without Chrome
    or Edge: the map then opens in the usual browser."""
    for name, place in (("chrome", r"Google\Chrome\Application\chrome.exe"),
                        ("edge", r"Microsoft\Edge\Application\msedge.exe")):
        for root in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData"):
            browser = Path(os.environ.get(root) or ".") / place
            if os.environ.get(root) and browser.is_file():
                own = Path(profile) / (f"{name}-small" if small else name)  # they do not get in each other's way
                size = ["--start-fullscreen" if whole_screen else "--start-maximized"] if not small else \
                    ["--window-position={},{}".format(*small[:2]), "--window-size={},{}".format(*small[2:])]
                return [str(browser), f"--app={address}", f"--user-data-dir={own}", *size, "--no-first-run",
                        "--no-default-browser-check",
                        "--autoplay-policy=no-user-gesture-required"]  # the click was in musiclib's window
    return None


def open_window(address, profile, whole_screen=False, small=None):
    command = window_command(address, profile, whole_screen, small) if os.name == "nt" else None
    if command:
        subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        import webbrowser

        webbrowser.open(address)


def small_window():
    """The small window, by the sign in its title; None if there is none."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32")
    found, each = [], ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def look(window, _):
        name, title = ctypes.create_unicode_buffer(32), ctypes.create_unicode_buffer(512)
        user32.GetClassNameW(wintypes.HWND(window), name, 32)
        user32.GetWindowTextW(wintypes.HWND(window), title, 512)
        if name.value.startswith("Chrome_WidgetWin") and title.value.endswith(SIGN):
            found.append(window)
        return not found

    user32.EnumWindows(each(look), 0)
    return found[0] if found else None


def keep_on_top(on, patience=12.0):
    """Have the small window stay on top of the others, or not; while it is opening, wait for it. False without one."""
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes

    end = time.monotonic() + patience
    while (window := small_window()) is None:
        if time.monotonic() > end:
            return False
        time.sleep(0.2)
    place = ctypes.WinDLL("user32").SetWindowPos
    place.argtypes = [wintypes.HWND, wintypes.HWND, *[ctypes.c_int] * 4, wintypes.UINT]
    return bool(place(window, wintypes.HWND(-1 if on else -2), 0, 0, 0, 0, 0x0013))  # same place and size, and not in front
