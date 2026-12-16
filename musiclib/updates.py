"""Keeping yt-dlp up to date: YouTube changes often, and an old yt-dlp is the usual reason downloads stop working.

Its version is the day it came out, so how old it is needs no internet."""
import datetime
import importlib
import importlib.metadata
import os
import re
import subprocess
import sys
from pathlib import Path

OLD_DAYS = 60        # older than this, the app offers to update it before a download...
ASK_AGAIN_DAYS = 14  # ...and not again for this long


def version(package="yt-dlp"):
    try:
        return importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:
        return None


def age_days(text, today=None):
    """Days since yt-dlp version "2026.8.19" came out; None if it does not say."""
    m = re.match(r"(\d{4})\.(\d{1,2})\.(\d{1,2})", text or "")
    try:
        return max(0, ((today or datetime.date.today()) - datetime.date(*map(int, m.groups()))).days) if m else None
    except ValueError:
        return None


def update():
    """Update yt-dlp with pip, in the Python the app runs on. Returns (version before, version now). Raises
    RuntimeError with pip's own words if it fails."""
    before = version()
    python = Path(sys.executable)
    if python.name.lower() == "pythonw.exe":  # pip needs the one with a console, kept hidden below
        python = python.with_name("python.exe")
    packages = ["yt-dlp"] + (["yt-dlp-ejs"] if version("yt-dlp-ejs") else [])  # its helper has to match it
    done = subprocess.run([str(python), "-m", "pip", "install", "--upgrade", "--disable-pip-version-check", *packages],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
                          stdin=subprocess.DEVNULL, creationflags=0x08000000 if os.name == "nt" else 0)  # no window
    if done.returncode:
        raise RuntimeError("pip could not update yt-dlp:\n" + (done.stderr or done.stdout).strip()[-600:])
    importlib.invalidate_caches()
    return before, version()


def loaded():
    """yt-dlp was used since the app started: the new version only counts after a restart."""
    return "yt_dlp" in sys.modules
