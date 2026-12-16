"""The buttons in the taskbar's preview of the window (rest the mouse on musiclib's taskbar button): previous,
play/pause, next, random pick and mute. Windows only, plain Win32 through ctypes; elsewhere nothing happens.

- A click comes as a WM_COMMAND message to the window, marked THBN_CLICKED. Tk drops those, so `Buttons` puts its own
  procedure in front of the window's, takes them out and hands everything else on. `on_action(name)` is called in the
  middle of Tk's message handling: it must only pass the name on (the app puts it on its queue).
- Windows makes a new taskbar button each time the window comes back from the tray or Explorer restarts, without our
  buttons; its "TaskbarButtonCreated" message says when to add them again.
- The calls to the taskbar go through a thread of their own: they wait for Explorer, which may be slow or gone.
"""
import os
import queue
import threading

ACTIONS = ("previous", "play_pause", "next", "random", "mute")  # Windows shows seven at most
FIRST_ID = 100               # the buttons' ids in the click messages: FIRST_ID + place in ACTIONS
THBN_CLICKED = 0x1800
WM_SETTINGCHANGE, WM_NCDESTROY, WM_COMMAND = 0x001A, 0x0082, 0x0111
GWLP_WNDPROC = -4
SM_CXSMICON = 49
THB_ICON, THB_TOOLTIP, THB_FLAGS = 2, 4, 8
ADD_BUTTONS, UPDATE_BUTTONS = 15, 16  # their places in ITaskbarList3


def supported():
    return os.name == "nt"


def faces(playing, muted):
    """(icon, tooltip) for each of ACTIONS."""
    return [("previous", "Previous"), ("pause", "Pause") if playing else ("play", "Play"), ("next", "Next"),
            ("dice", "Random pick"),
            ("muted", "Unmute") if muted else ("sound", "Mute")]


# ---- icons: shapes in a 1 x 1 square, drawn at the size the screen asks for ----------------------------------------
def _inside(points, x, y):
    """Is (x, y) inside the polygon?"""
    inside = False
    for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


_CONE = [(.02, .34), (.2, .34), (.46, .1), (.46, .9), (.2, .66), (.02, .66)]


def _next(x, y):
    return _inside([(.12, .12), (.12, .88), (.7, .5)], x, y) or .74 <= x <= .88 and .12 <= y <= .88


def _sound(x, y):
    from_cone = ((x - .46) ** 2 + (y - .5) ** 2) ** .5
    return _inside(_CONE, x, y) or x > .5 and abs(y - .5) < x - .4 and (.17 <= from_cone <= .27 or .38 <= from_cone <= .48)


def _muted(x, y):
    across, down = x - .77, y - .5
    return _inside(_CONE, x, y) or max(abs(across), abs(down)) <= .19 and min(abs(across - down), abs(across + down)) <= .08


def _dice(x, y):
    across, down = abs(x - .5), abs(y - .5)
    corner = max(0, across - .3) ** 2 + max(0, down - .3) ** 2 <= .12 ** 2
    return corner and all((x - at) ** 2 + (y - at) ** 2 > .1 ** 2 for at in (.27, .5, .73))  # the three


SHAPES = {
    "dice": _dice,
    "previous": lambda x, y: _next(1 - x, y),
    "play": lambda x, y: _inside([(.2, .08), (.2, .92), (.9, .5)], x, y),
    "pause": lambda x, y: .1 <= y <= .9 and (.18 <= x <= .4 or .6 <= x <= .82),
    "next": _next,
    "sound": _sound,
    "muted": _muted,
}


def draw(name, size, light=False):
    """The icon as size x size BGRA pixels: white, or near black for a light taskbar. Each pixel is as solid as the
    part of it the shape covers (4 x 4 points), which keeps the edges smooth."""
    shape, shade = SHAPES[name], 0x20 if light else 0xFF
    steps = [(i + .5) / 4 for i in range(4)]
    pixels = bytearray()
    for row in range(size):
        for col in range(size):
            hits = sum(bool(shape((col + dx) / size, (row + dy) / size)) for dx in steps for dy in steps)
            pixels += bytes((shade, shade, shade, hits * 255 // 16))
    return bytes(pixels)


def light_taskbar():
    """Does Windows show the taskbar in its light mode?"""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return bool(winreg.QueryValueEx(key, "SystemUsesLightTheme")[0])
    except OSError:
        return False


class Buttons:
    def __init__(self, root, on_action):
        self.root, self.on_action = root, on_action
        self._faces = faces(False, False)
        self._jobs = queue.SimpleQueue()  # (vtable place, window) for the taskbar thread; None ends it
        self._windows = {}                # Tk's frame window -> the procedure it had before ours
        self._thread = None

    def start(self):
        """Call before the window first shows, so that the first "TaskbarButtonCreated" is not missed. Returns True
        when the buttons are on their way."""
        if not supported() or self._thread:
            return bool(self._thread)
        try:
            self._prepare()
            self.root.update_idletasks()  # Tk makes the frame window only when it is first needed
            self._hook()
        except Exception:
            return False  # the app works without them
        self.root.bind("<Map>", self._hook, add="+")  # should Tk ever replace its frame window
        self._thread = threading.Thread(target=self._run, name="taskbar-buttons", daemon=True)
        self._thread.start()
        return True

    def show(self, playing, muted):
        """Make the play and mute buttons fit what the player is doing."""
        new = faces(playing, muted)
        if new != self._faces:
            self._faces = new
            self._update()

    def stop(self):
        for hwnd in list(self._windows):
            self._unhook(hwnd)
        if self._thread:
            self._jobs.put(None)
            self._thread.join(timeout=1)
            self._thread = None

    def _update(self):
        for hwnd in list(self._windows):
            self._jobs.put((UPDATE_BUTTONS, hwnd))

    # ---- the window's messages (Tk's thread) --------------------------------------------------------------------
    def _prepare(self):
        import ctypes
        from ctypes import wintypes

        self._ct, V, U, W, L = ctypes, ctypes.c_void_p, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
        self._user32 = user32 = ctypes.WinDLL("user32", use_last_error=True)
        # 32-bit Windows has only the older name
        self._set_proc = getattr(user32, "SetWindowLongPtrW", None) or user32.SetWindowLongW
        self._set_proc.argtypes, self._set_proc.restype = [V, ctypes.c_int, V], V
        user32.CallWindowProcW.argtypes, user32.CallWindowProcW.restype = [V, V, U, W, L], ctypes.c_ssize_t
        user32.DefWindowProcW.argtypes, user32.DefWindowProcW.restype = [V, U, W, L], ctypes.c_ssize_t
        user32.CreateIcon.argtypes = [V, ctypes.c_int, ctypes.c_int, ctypes.c_ubyte, ctypes.c_ubyte, V, V]
        user32.CreateIcon.restype = V
        user32.DestroyIcon.argtypes = [V]
        self._created = user32.RegisterWindowMessageW("TaskbarButtonCreated")
        self._proc = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, V, U, W, L)(self._message)  # kept: Windows calls it

    def add(self, window):
        """The same buttons for another window of the app (the mini player). Call before it first shows. They go with it."""
        if self._thread:
            window.update_idletasks()
            self._hook(window=window)

    def _hook(self, event=None, window=None):
        if event is not None and event.widget is not self.root:
            return  # <Map> on the root also fires for every widget inside it
        hwnd = int((window or self.root).wm_frame(), 16)
        if hwnd not in self._windows:
            before = self._set_proc(hwnd, GWLP_WNDPROC, self._ct.cast(self._proc, self._ct.c_void_p))
            if before:
                self._windows[hwnd] = before

    def _unhook(self, hwnd):
        before = self._windows.pop(hwnd, None)
        if before:
            self._set_proc(hwnd, GWLP_WNDPROC, before)
        return before

    def _message(self, hwnd, msg, wparam, lparam):
        if msg == WM_COMMAND and (wparam >> 16) & 0xFFFF == THBN_CLICKED:
            place = (wparam & 0xFFFF) - FIRST_ID
            if 0 <= place < len(ACTIONS):
                self.on_action(ACTIONS[place])
                return 0
        elif msg == self._created:
            self._jobs.put((ADD_BUTTONS, hwnd))
        elif msg == WM_SETTINGCHANGE:
            self._jobs.put((UPDATE_BUTTONS, hwnd))  # the taskbar may have gone light or dark
        before = self._unhook(hwnd) if msg == WM_NCDESTROY else self._windows.get(hwnd)
        if not before:
            return self._user32.DefWindowProcW(hwnd, msg, wparam, lparam)
        return self._user32.CallWindowProcW(before, hwnd, msg, wparam, lparam)

    # ---- the taskbar (its own thread) ---------------------------------------------------------------------------
    def _run(self):
        ct, icons = self._ct, {}
        from ctypes import wintypes

        class THUMBBUTTON(ct.Structure):
            _fields_ = [("dwMask", wintypes.DWORD), ("iId", wintypes.UINT), ("iBitmap", wintypes.UINT),
                        ("hIcon", ct.c_void_p), ("szTip", wintypes.WCHAR * 260), ("dwFlags", wintypes.DWORD)]

        ole32 = ct.OleDLL("ole32")  # OleDLL: a failing HRESULT raises OSError

        def guid(text):
            out = (ct.c_byte * 16)()
            ole32.CLSIDFromString(text, out)
            return out

        taskbar = ct.c_void_p()
        try:
            ole32.CoInitialize(None)
            ole32.CoCreateInstance(guid("{56FDF344-FD6D-11d0-958A-006097C9A090}"), None, 1,  # in this process
                                   guid("{EA1AFB91-9E28-4B86-90E9-9E9F8A5EEFAF}"), ct.byref(taskbar))  # ITaskbarList3
            table = ct.cast(taskbar, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
            ct.WINFUNCTYPE(ct.HRESULT, ct.c_void_p)(table[3])(taskbar)  # HrInit
        except OSError:
            return  # no taskbar (another shell)
        size = self._user32.GetSystemMetrics(SM_CXSMICON) or 16

        def icon(name, light):
            if (name, light) not in icons:
                icons[name, light] = self._user32.CreateIcon(None, size, size, 1, 32, bytes(size * size),
                                                             draw(name, size, light))
            return icons[name, light]

        while (job := self._jobs.get()) is not None:
            place, hwnd = job
            light, buttons = light_taskbar(), (THUMBBUTTON * len(ACTIONS))()
            for i, (name, tip) in enumerate(self._faces):
                b = buttons[i]
                b.dwMask, b.iId = THB_ICON | THB_TOOLTIP | THB_FLAGS, FIRST_ID + i
                b.hIcon, b.szTip = icon(name, light), tip
            try:
                ct.WINFUNCTYPE(ct.HRESULT, ct.c_void_p, ct.c_void_p, wintypes.UINT, ct.c_void_p)(table[place])(
                    taskbar, hwnd, len(ACTIONS), buttons)
            except OSError:
                pass  # no taskbar button now (hidden in the tray); it is told again when there is one
        ct.WINFUNCTYPE(ct.c_ulong, ct.c_void_p)(table[2])(taskbar)  # Release
        ole32.CoUninitialize()
        for handle in icons.values():
            self._user32.DestroyIcon(handle)
