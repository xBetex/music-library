"""Keeping yt-dlp up to date: YouTube changes often, and an old yt-dlp is the usual reason downloads stop working.

Its version is the day it came out, so how old it is needs no internet."""
import datetime
import importlib
import importlib.metadata
import os
import re
import shutil
import subprocess
import sys
import sysconfig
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
    packages = ["yt-dlp"] + (["yt-dlp-ejs"] if version("yt-dlp-ejs") else [])  # its helper has to match it
    _pip("--upgrade", *packages, what="update yt-dlp")
    return before, version()


def deno():
    """Where Deno is, None without it. yt-dlp runs the JavaScript of YouTube's player with it, which downloads with a sign-in
    need. Pip puts it beside Python's other programs, which may not be on the PATH."""
    folders = [sysconfig.get_path("scripts"), sysconfig.get_path("scripts", f"{os.name}_user"), os.environ.get("PATH", "")]
    return shutil.which("deno", path=os.pathsep.join(f for f in folders if f))


def install_deno():
    """Install Deno, and the scripts yt-dlp has for it, with pip. Returns whether musiclib has to start again to use them.
    Raises RuntimeError with the reason if it fails."""
    again = loaded() and version("yt-dlp-ejs") is None  # yt-dlp looks for them when it starts
    _pip("yt-dlp[default]", "deno", what="install Deno")
    if not deno():
        raise RuntimeError("Deno was installed, but it cannot be found. Get it from https://deno.com instead.")
    return again


def _pip(*args, what):
    python = Path(sys.executable)
    if python.name.lower() == "pythonw.exe":  # pip needs the one with a console, kept hidden below
        python = python.with_name("python.exe")
    done = subprocess.run([str(python), "-m", "pip", "install", "--disable-pip-version-check", *args],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
                          stdin=subprocess.DEVNULL, creationflags=0x08000000 if os.name == "nt" else 0)  # no window
    if done.returncode:
        raise RuntimeError(f"pip could not {what}:\n" + (done.stderr or done.stdout).strip()[-600:])
    importlib.invalidate_caches()


def loaded():
    """yt-dlp was used since the app started: the new version only counts after a restart."""
    return "yt_dlp" in sys.modules
