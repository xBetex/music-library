"""The keyboard's media player key: the one many keyboards have to open a music program, often Fn and an F key with a
note on it.

Windows itself answers that key. It runs what `ShellExecute` in this registry key says, for the user first and for the
whole computer next; with neither, the player that opens audio CDs. So musiclib does not have to be running: the key
starts it, or brings its window up. Windows only; only the user's own setting is ever changed.
"""
import ntpath
import os
import re

from . import tray

KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\AppKey\16"  # 16: APPCOMMAND_LAUNCH_MEDIA_SELECT
VALUE, BEFORE = "ShellExecute", "before musiclib"  # what the key runs; what it ran for this user until musiclib took it


def supported():
    return os.name == "nt"


def _read(name, everyone=False):
    """A value of the user's own setting, or of the one for the whole computer (`everyone`); "" if there is none."""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE if everyone else winreg.HKEY_CURRENT_USER, KEY) as key:
            return str(winreg.QueryValueEx(key, name)[0])
    except OSError:
        return ""


def _opens(command, db_path):
    """True when `command` starts musiclib, from whatever folder and Python, on this library."""
    end = f'{tray.LAUNCHER.name}" --db "{os.path.abspath(db_path)}"'
    return os.path.normcase(command).endswith(os.path.normcase(end))


def is_on(db_path):
    """Does the key open this library? If it does with a Python or a musiclib folder that has changed since, it is put
    right first."""
    if not supported() or not _opens(_read(VALUE), db_path):
        return False
    if _read(VALUE) != tray.relaunch_command(db_path):
        try:
            turn_on(db_path)
        except OSError:
            return False
    return True


def other_program():
    """(name, command) of the other program the key was set to open; None if there is none."""
    command = (_read(VALUE) or _read(VALUE, everyone=True)).strip()
    if not command or tray.LAUNCHER.name in command:
        return None
    path = next(filter(None, re.match(r'"([^"]+)|(.+?\.exe)\b|(\S+)', command, re.I).groups()), command)
    return ntpath.splitext(ntpath.basename(path))[0] or command, command


def turn_on(db_path):
    """Make the key open musiclib on this library. Raises OSError when Windows does not let it."""
    import winreg

    old = _read(VALUE)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, KEY) as key:
        if old and tray.LAUNCHER.name not in old:  # another program's, not musiclib's on another library
            winreg.SetValueEx(key, BEFORE, 0, winreg.REG_SZ, old)
        winreg.SetValueEx(key, VALUE, 0, winreg.REG_SZ, tray.relaunch_command(db_path))


def turn_off(db_path):
    """Give the key back to what it opened before. Nothing happens if it does not open this library."""
    import winreg

    if not _opens(_read(VALUE), db_path):
        return
    before = _read(BEFORE)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY, 0, winreg.KEY_SET_VALUE) as key:
        if before:
            winreg.SetValueEx(key, VALUE, 0, winreg.REG_SZ, before)
            winreg.DeleteValue(key, BEFORE)
        else:
            winreg.DeleteValue(key, VALUE)
    if not before:
        _remove_if_empty(KEY)


def _remove_if_empty(path):
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
        keys, values, _ = winreg.QueryInfoKey(key)
    if not keys and not values:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
