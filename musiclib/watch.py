"""Watching music folders: says when files were added, changed, moved or taken away, so nobody has to ask for a scan.

On a disk inside this computer Windows tells when something in the folder changes, and only then is the folder looked at.
Anywhere else (other systems, USB disks, which Windows would not let go of while they are watched, and network folders) it
is looked at every half minute. A look lists the folder and opens no file (files.listing): 0.1 s for 3,400 songs."""
import os
import threading
import time

from . import files

SETTLE = 3.0         # seconds a file must stay the same before it counts: it may still be being copied
POLL = 30.0          # between looks where Windows does not tell
POLL_ANYWAY = 600.0  # and where it does
BREATH = 1.0         # at least, between two looks
_INSIDE = {3, 8, 10, 11, 17}  # STORAGE_BUS_TYPE of disks that do not come and go: ATA, RAID, SAS, SATA, NVMe


class FolderWatch:
    """Calls on_change(folder, listing) on a thread of its own: once at the start, then when the folder changed, with
    the files that have stopped changing. What goes wrong goes to on_error(exception) and is tried again later."""

    def __init__(self, folder, on_change, on_error):
        self.folder, self.on_change, self.on_error = str(folder), on_change, on_error
        self.connected = None  # is the folder there? None: not looked yet
        self._stopped = False
        self._poke = threading.Event()
        self._thread = threading.Thread(target=self._run, name="folder-watch", daemon=True)

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._stopped = True
        self._poke.set()

    def look_now(self):
        """Look again and tell, changed or not."""
        self._poke.set()

    def _run(self):
        told, notice = None, None  # the listing on_change knows; what Windows tells changes with
        failed = False
        try:
            while not self._stopped:
                asked = self._poke.is_set()
                self._poke.clear()
                if notice is None:
                    notice = open_notice(self.folder)  # before the look: what changes after it is told
                start = time.monotonic()
                found = files.listing(self.folder)
                took = time.monotonic() - start
                self.connected = found is not None
                if found is None:  # its drive is not connected, or the folder is gone: nothing is known of its files
                    if notice is not None:
                        notice.close()
                        notice = None
                    self._poke.wait(POLL)
                    continue
                if found != told or asked:
                    before = found
                    if told is not None and not asked or failed:
                        self._sleep(SETTLE)
                        found = files.listing(self.folder)
                        if self._stopped or found is None:
                            continue
                    ready = {p: s for p, s in found.items() if before.get(p) == s}
                    try:
                        if ready != told or asked:
                            self.on_change(self.folder, ready)
                        told, failed = ready, False
                    except Exception as exc:
                        if not failed:
                            self.on_error(exc)
                        failed = True
                        self._poke.wait(POLL)
                        continue
                    if len(ready) < len(found):  # something is still being written
                        self._sleep(SETTLE)
                        continue
                if notice is None:
                    self._poke.wait(max(POLL, 20 * took))
                else:
                    self._wait(notice, POLL_ANYWAY)
                    if not self._poke.is_set():  # a program that writes there all the time must not keep us looking
                        self._sleep(max(BREATH, 10 * took))
        finally:
            if notice is not None:
                notice.close()

    def _sleep(self, seconds):
        end = time.monotonic() + seconds
        while not self._stopped and time.monotonic() < end:
            time.sleep(min(0.1, seconds))

    def _wait(self, notice, seconds):
        """Until something changes, somebody asks, or the time is up."""
        end = time.monotonic() + seconds
        while not self._poke.is_set() and time.monotonic() < end:
            if notice.changed(0.5):
                return


def open_notice(folder):
    """What Windows tells changes in `folder` (and the folders in it) with, or None where it is to be looked at now and
    then instead."""
    if os.name != "nt" or not _inside(folder):
        return None
    try:
        return _Notice(folder)
    except OSError:
        return None


def _kernel32():
    import ctypes
    from ctypes import wintypes as w

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.FindFirstChangeNotificationW.argtypes = [w.LPCWSTR, w.BOOL, w.DWORD]
    k.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD, w.DWORD, w.HANDLE]
    k.FindFirstChangeNotificationW.restype = k.CreateFileW.restype = ctypes.c_void_p
    k.FindNextChangeNotification.argtypes = k.FindCloseChangeNotification.argtypes = k.CloseHandle.argtypes = [ctypes.c_void_p]
    k.WaitForSingleObject.argtypes = [ctypes.c_void_p, w.DWORD]
    k.DeviceIoControl.argtypes = [ctypes.c_void_p, w.DWORD, ctypes.c_void_p, w.DWORD, ctypes.c_void_p, w.DWORD,
                                  ctypes.POINTER(w.DWORD), ctypes.c_void_p]
    return k


def _bad(handle):
    import ctypes

    return handle in (None, ctypes.c_void_p(-1).value)


class _Notice:
    """Windows' change notifications for a folder. Not which file it was: looking at the folder says that."""

    def __init__(self, folder):
        self._k = _kernel32()
        # names of files and folders, sizes, last writes
        self._handle = self._k.FindFirstChangeNotificationW(folder, True, 0x1 | 0x2 | 0x8 | 0x10)
        if _bad(self._handle):
            raise OSError("this folder cannot be watched")

    def changed(self, seconds):
        answer = self._k.WaitForSingleObject(self._handle, int(seconds * 1000))
        if answer == 0x102:  # WAIT_TIMEOUT
            return False
        if answer != 0 or not self._k.FindNextChangeNotification(self._handle):
            time.sleep(seconds)  # the folder went away: the look that follows says so
        return True

    def close(self):
        self._k.FindCloseChangeNotification(self._handle)


def _inside(folder):
    """Is the folder on a disk inside this computer? Asks the drive how it is connected, which needs no special rights."""
    import ctypes
    from ctypes import wintypes as w

    drive = os.path.splitdrive(os.path.abspath(folder))[0]
    if len(drive) != 2:  # a network folder
        return False
    k = _kernel32()
    disk = k.CreateFileW(rf"\\.\{drive}", 0, 3, None, 3, 0, None)
    if _bad(disk):
        return False
    try:
        query, answer, size = (ctypes.c_ubyte * 12)(), (ctypes.c_ubyte * 1024)(), w.DWORD()
        # IOCTL_STORAGE_QUERY_PROPERTY, StorageDeviceProperty: the bus type is at byte 28 of the answer
        ok = k.DeviceIoControl(disk, 0x2D1400, query, 12, answer, 1024, ctypes.byref(size), None)
        return bool(ok) and size.value >= 32 and int.from_bytes(bytes(answer[28:32]), "little") in _INSIDE
    finally:
        k.CloseHandle(disk)
