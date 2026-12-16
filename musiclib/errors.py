"""The error log: what went wrong in the desktop app, which has no console to say it in.

It is a text file beside the library (musiclib.log, kept small). Writing to it never fails the caller."""
import threading
import time
import traceback
from pathlib import Path

LOG_FILE = "musiclib.log"
MAX_BYTES = 300_000   # past this the older half goes
SAME_AGAIN = 60.0     # seconds in which the same error again is not written twice


class ErrorLog:
    def __init__(self, path):
        self.path = Path(path)
        self.count = 0  # errors seen since the start
        self._lock = threading.Lock()
        self._last = ("", 0.0)

    def write(self, where, exc):
        """Log an exception, from any thread. Returns it in one line, for the window."""
        line = " ".join(f"{type(exc).__name__}: {exc}".split())[:300]
        text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        with self._lock:
            self.count += 1
            now = time.monotonic()
            if text == self._last[0] and now - self._last[1] < SAME_AGAIN:
                return line
            self._last = (text, now)
            try:
                old = self.path.read_text(encoding="utf-8", errors="replace") if self.path.exists() else ""
                if len(old) > MAX_BYTES:
                    old = "(older errors were dropped)\n" + old[-MAX_BYTES // 2:]
                self.path.write_text(f"{old}{time.strftime('%Y-%m-%d %H:%M:%S')}  {where}\n{text}\n", encoding="utf-8")
            except OSError:
                pass  # a read-only folder, a full disk
        return line
