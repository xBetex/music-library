"""Notification-area (system tray) icon for the desktop app, Windows only (plain Win32 through ctypes).

The app hides its window into the tray when you press the close button, so the music keeps playing.

    left click / double click   show or hide the window
    right click                 menu: Show/Hide, Play/Pause, Next, Previous, Random pick, Quit

The icon lives on its own thread with its own hidden window (the same design as the global hotkeys); every action is
handed to `on_action(name)`, which must be thread safe (the app puts it on its queue). On other systems `start()`
does nothing and `supported()` is False.
"""
import os
import threading
from pathlib import Path

ICON_PATH = Path(__file__).resolve().parent / "assets" / "musiclib.ico"
APP_ID = "musiclib.player"

# menu entries: (action, label); None is a separator
MENU = [("toggle_window", "Show / hide window"), None,
        ("play_pause", "Play / pause"), ("next", "Next"), ("previous", "Previous"), ("random", "Random pick"), None,
        ("quit", "Quit")]

WM_USER, WM_NULL, WM_DESTROY, WM_RBUTTONUP = 0x0400, 0x0000, 0x0002, 0x0205
WM_LBUTTONDOWN, WM_LBUTTONUP, WM_LBUTTONDBLCLK = 0x0201, 0x0202, 0x0203
WM_TRAY = WM_USER + 20
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 1, 2, 4, 0x10
NIIF_INFO = 1
MF_STRING, MF_SEPARATOR = 0, 0x800
TPM_RETURNCMD, TPM_RIGHTBUTTON = 0x100, 0x2
IMAGE_ICON, LR_LOADFROMFILE = 1, 0x10
SM_CXSMICON = 49


def supported():
    return os.name == "nt"


def set_app_id():
    """Give the process its own taskbar identity, so the taskbar shows the musiclib icon and not python's."""
    if not supported():
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass


class Tray:
    def __init__(self, on_action, icon_path=ICON_PATH, tooltip="musiclib"):
        self.on_action = on_action
        self.icon_path = str(icon_path)
        self.tooltip = tooltip
        self.hwnd = None
        self._thread = None
        self._ready = threading.Event()
        self._hicon = None
        self._taskbar_created = 0
        self._post = None
        self._in_dblclick = False  # between the double-click message and the button release that ends it

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive() and bool(self.hwnd)

    def start(self, timeout=3.0):
        """Show the icon. Returns True when it is up."""
        if not supported() or self.running:
            return self.running
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="tray-icon", daemon=True)
        self._thread.start()
        self._ready.wait(timeout)
        return self.running

    def stop(self):
        hwnd = self.hwnd
        if hwnd and self._post:
            self._post(hwnd, WM_DESTROY, 0, 0)
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self.hwnd = None

    def set_tooltip(self, text):
        self.tooltip = text
        if self.running:
            self._notify(NIM_MODIFY, NIF_TIP)

    def notify(self, title, message):
        """A balloon / toast next to the icon."""
        if self.running:
            self._info = (title[:63], message[:255])
            self._notify(NIM_MODIFY, NIF_INFO)

    # ---- Win32 -----------------------------------------------------------------
    def _run(self):
        import ctypes
        from ctypes import wintypes

        # private DLL objects: the argument types below must not leak into other modules' calls (hotkeys.py)
        user32, kernel32, shell32 = (ctypes.WinDLL(n, use_last_error=True) for n in ("user32", "kernel32", "shell32"))
        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

        class WNDCLASSEXW(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                        ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
                        ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                        ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR),
                        ("hIconSm", wintypes.HICON)]

        class NOTIFYICONDATAW(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
                        ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
                        ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD),
                        ("szInfo", wintypes.WCHAR * 256), ("uTimeoutOrVersion", wintypes.UINT),
                        ("szInfoTitle", wintypes.WCHAR * 64), ("dwInfoFlags", wintypes.DWORD),
                        ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", wintypes.HICON)]

        V, I, U = ctypes.c_void_p, ctypes.c_int, wintypes.UINT       # 64-bit handles must not become 32-bit ints
        kernel32.GetModuleHandleW.argtypes, kernel32.GetModuleHandleW.restype = [wintypes.LPCWSTR], V
        user32.DefWindowProcW.argtypes, user32.DefWindowProcW.restype = [V, U, wintypes.WPARAM, wintypes.LPARAM], ctypes.c_ssize_t
        user32.RegisterClassExW.argtypes, user32.RegisterClassExW.restype = [V], wintypes.ATOM
        user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                           I, I, I, I, V, V, V, V]
        user32.CreateWindowExW.restype = V
        user32.RegisterWindowMessageW.argtypes, user32.RegisterWindowMessageW.restype = [wintypes.LPCWSTR], U
        user32.GetMessageW.argtypes = [V, V, U, U]
        user32.TranslateMessage.argtypes = [V]
        user32.DispatchMessageW.argtypes, user32.DispatchMessageW.restype = [V], ctypes.c_ssize_t
        user32.PostMessageW.argtypes = [V, U, wintypes.WPARAM, wintypes.LPARAM]
        user32.PostQuitMessage.argtypes = [I]
        user32.DestroyWindow.argtypes = [V]
        user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, V]
        user32.CreatePopupMenu.restype = V
        user32.AppendMenuW.argtypes = [V, U, ctypes.c_size_t, wintypes.LPCWSTR]
        user32.DestroyMenu.argtypes = [V]
        user32.GetCursorPos.argtypes = [V]
        user32.SetForegroundWindow.argtypes = [V]
        user32.TrackPopupMenu.argtypes = [V, U, I, I, I, V, V]
        user32.LoadImageW.argtypes, user32.LoadImageW.restype = [V, wintypes.LPCWSTR, U, I, I, U], V
        user32.LoadIconW.argtypes, user32.LoadIconW.restype = [V, V], V
        shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, V]
        self._info = ("", "")
        self._post = user32.PostMessageW

        def nid(flags):
            d = NOTIFYICONDATAW()
            d.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            d.hWnd, d.uID, d.uFlags = self.hwnd, 1, flags
            if flags & NIF_MESSAGE:
                d.uCallbackMessage = WM_TRAY
            if flags & NIF_ICON:
                d.hIcon = self._hicon
            if flags & NIF_TIP:
                d.szTip = self.tooltip[:127]
            if flags & NIF_INFO:
                d.szInfoTitle, d.szInfo = self._info
                d.dwInfoFlags = NIIF_INFO
            return d

        def notify(op, flags):
            shell32.Shell_NotifyIconW(op, ctypes.byref(nid(flags)))

        self._notify = notify

        def menu():
            pt = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            hmenu = user32.CreatePopupMenu()
            for i, item in enumerate(MENU, 1):
                if item is None:
                    user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
                else:
                    user32.AppendMenuW(hmenu, MF_STRING, i, item[1])
            user32.SetForegroundWindow(self.hwnd)          # required, or the menu never closes by clicking away
            cmd = user32.TrackPopupMenu(hmenu, TPM_RETURNCMD | TPM_RIGHTBUTTON, pt.x, pt.y, 0, self.hwnd, None)
            user32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
            user32.DestroyMenu(hmenu)
            if cmd > 0:
                self._emit(MENU[cmd - 1][0])

        def proc(hwnd, msg, wparam, lparam):
            if msg == WM_TRAY:
                event = lparam & 0xFFFF
                # a double click arrives as down, up, DBLCLK, up: the first up already toggled the window, so the
                # second must not toggle it back (the window would open and close again at once)
                if event == WM_LBUTTONDOWN:
                    self._in_dblclick = False
                elif event == WM_LBUTTONDBLCLK:
                    self._in_dblclick = True
                elif event == WM_LBUTTONUP:
                    if self._in_dblclick:
                        self._in_dblclick = False
                    else:
                        self._emit("toggle_window")
                elif event == WM_RBUTTONUP:
                    menu()
                return 0
            if msg == self._taskbar_created and msg:       # Explorer restarted: put the icon back
                notify(NIM_ADD, NIF_MESSAGE | NIF_ICON | NIF_TIP)
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        proc_ref = WNDPROC(proc)          # keep a reference: the callback must outlive the window
        name = f"MusiclibTray_{os.getpid()}"
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc, wc.hInstance, wc.lpszClassName = proc_ref, hinst, name
        user32.RegisterClassExW(ctypes.byref(wc))
        self._taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
        hwnd = user32.CreateWindowExW(0, name, "musiclib tray", 0, 0, 0, 0, 0, None, None, hinst, None)
        if not hwnd:
            self._ready.set()
            return
        self.hwnd = hwnd
        size = user32.GetSystemMetrics(SM_CXSMICON) or 16
        self._hicon = user32.LoadImageW(None, self.icon_path, IMAGE_ICON, size, size, LR_LOADFROMFILE) \
            or user32.LoadIconW(None, 32512)
        notify(NIM_ADD, NIF_MESSAGE | NIF_ICON | NIF_TIP)
        self._ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        notify(NIM_DELETE, 0)
        user32.DestroyWindow(hwnd)
        user32.UnregisterClassW(name, hinst)
        self.hwnd = None

    def _emit(self, action):
        try:
            self.on_action(action)
        except Exception:
            pass
