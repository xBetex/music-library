"""System-wide keyboard shortcuts, so the player can be controlled while another window has focus.

    Ctrl+Alt+Up     play / pause
    Ctrl+Alt+Right  next
    Ctrl+Alt+Left   previous
    Ctrl+Alt+Down   random pick

and, if asked for, the keyboard's own media keys (play/pause, next, previous, stop).

Windows only (the Win32 RegisterHotKey API, no extra package). The keys are listened for on their own
thread and handed to `on_action(name)`, which must be thread safe (the app just puts them on its queue).
A combination another program already owns cannot be registered; those are listed in `failed`.
On other systems `start()` does nothing and `supported()` is False (the same keys still work while the
app window has focus).
"""
import os
import threading

MOD_ALT, MOD_CONTROL, MOD_NOREPEAT = 0x0001, 0x0002, 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012

# (action, key name, virtual-key code)
KEYS = [
    ("play_pause", "Up", 0x26),
    ("next", "Right", 0x27),
    ("previous", "Left", 0x25),
    ("random", "Down", 0x28),
]
# (action, key name, virtual-key code) of the media keys: pressed alone
MEDIA_KEYS = [
    ("play_pause", "Play/Pause", 0xB3),
    ("next", "Next track", 0xB0),
    ("previous", "Previous track", 0xB1),
    ("stop", "Stop", 0xB2),
]
ACTION_LABELS = {"stop": "pause", "play_pause": "play/pause", "next": "next", "previous": "previous", "random": "random pick"}


def supported():
    return os.name == "nt"


def combo(name):
    return f"Ctrl+Alt+{name}"


class GlobalHotkeys:
    def __init__(self, on_action):
        self.on_action = on_action
        self._keys = []         # (action, name, virtual-key code, modifiers) asked for
        self.failed = []        # combos that could not be registered (already used elsewhere)
        self.registered = []
        self._thread = None
        self._thread_id = None
        self._ready = threading.Event()

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self, timeout=2.0, arrows=True, media=False):
        """Register the Ctrl+Alt+arrows and/or the media keys. Returns True when at least one is active."""
        if not supported() or self.running:
            return self.running
        self.failed, self.registered = [], []
        self._keys = [(a, combo(n), vk, MOD_CONTROL | MOD_ALT) for a, n, vk in KEYS] if arrows else []
        self._keys += [(a, n, vk, 0) for a, n, vk in MEDIA_KEYS] if media else []
        if not self._keys:
            return False
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="global-hotkeys", daemon=True)
        self._thread.start()
        self._ready.wait(timeout)
        return bool(self.registered)

    def stop(self, timeout=2.0):
        t, tid = self._thread, self._thread_id
        if t is not None and t.is_alive() and tid:
            import ctypes

            ctypes.windll.user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
            t.join(timeout)
        self._thread = self._thread_id = None
        self.registered = []

    def _run(self):
        import ctypes
        from ctypes import wintypes

        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        self._thread_id = kernel32.GetCurrentThreadId()
        ids = {}
        for n, (action, name, vk, modifiers) in enumerate(self._keys, 1):
            # hWnd=None ties the hotkey to this thread's message queue; NOREPEAT ignores a held-down key
            if user32.RegisterHotKey(None, n, modifiers | MOD_NOREPEAT, vk):
                ids[n] = action
                self.registered.append(name)
            else:
                self.failed.append(name)
        self._ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY and msg.wParam in ids:
                try:
                    self.on_action(ids[msg.wParam])
                except Exception:
                    pass  # a failing handler must never kill the listener
        for n in ids:
            user32.UnregisterHotKey(None, n)
