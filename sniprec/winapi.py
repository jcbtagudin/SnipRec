"""Thin ctypes wrappers around the Win32 APIs SnipRec needs (no third-party packages)."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import threading
import uuid
from dataclasses import dataclass

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")
shcore = ctypes.WinDLL("shcore")
shell32 = ctypes.WinDLL("shell32")
ole32 = ctypes.WinDLL("ole32")
winmm = ctypes.WinDLL("winmm")

LONG_PTR = ctypes.c_ssize_t
HRESULT = ctypes.c_long


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]

    def __init__(self, text: str = "00000000-0000-0000-0000-000000000000"):
        u = uuid.UUID(text)
        super().__init__(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))

    def __eq__(self, other):
        return isinstance(other, GUID) and bytes(self) == bytes(other)


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT),
                ("dwFlags", wt.DWORD), ("szDevice", wt.WCHAR * 32)]


class DEVMODEW(ctypes.Structure):
    _fields_ = [("dmDeviceName", wt.WCHAR * 32), ("dmSpecVersion", wt.WORD), ("dmDriverVersion", wt.WORD),
                ("dmSize", wt.WORD), ("dmDriverExtra", wt.WORD), ("dmFields", wt.DWORD),
                ("dmPositionX", wt.LONG), ("dmPositionY", wt.LONG), ("dmDisplayOrientation", wt.DWORD),
                ("dmDisplayFixedOutput", wt.DWORD), ("dmColor", ctypes.c_short), ("dmDuplex", ctypes.c_short),
                ("dmYResolution", ctypes.c_short), ("dmTTOption", ctypes.c_short), ("dmCollate", ctypes.c_short),
                ("dmFormName", wt.WCHAR * 32), ("dmLogPixels", wt.WORD), ("dmBitsPerPel", wt.DWORD),
                ("dmPelsWidth", wt.DWORD), ("dmPelsHeight", wt.DWORD), ("dmDisplayFlags", wt.DWORD),
                ("dmDisplayFrequency", wt.DWORD), ("dmICMMethod", wt.DWORD), ("dmICMIntent", wt.DWORD),
                ("dmMediaType", wt.DWORD), ("dmDitherType", wt.DWORD), ("dmReserved1", wt.DWORD),
                ("dmReserved2", wt.DWORD), ("dmPanningWidth", wt.DWORD), ("dmPanningHeight", wt.DWORD)]


MONITORENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HMONITOR, wt.HDC, ctypes.POINTER(wt.RECT), wt.LPARAM)
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)


def _proto(dll, name, restype, *argtypes):
    fn = getattr(dll, name)
    fn.restype = restype
    fn.argtypes = argtypes
    return fn


# --- user32 ---
_EnumDisplayMonitors = _proto(user32, "EnumDisplayMonitors", wt.BOOL, wt.HDC, ctypes.POINTER(wt.RECT), MONITORENUMPROC, wt.LPARAM)
_GetMonitorInfoW = _proto(user32, "GetMonitorInfoW", wt.BOOL, wt.HMONITOR, ctypes.POINTER(MONITORINFOEXW))
_MonitorFromPoint = _proto(user32, "MonitorFromPoint", wt.HMONITOR, wt.POINT, wt.DWORD)
_EnumDisplaySettingsW = _proto(user32, "EnumDisplaySettingsW", wt.BOOL, wt.LPCWSTR, wt.DWORD, ctypes.POINTER(DEVMODEW))
_GetSystemMetrics = _proto(user32, "GetSystemMetrics", ctypes.c_int, ctypes.c_int)
_EnumWindows = _proto(user32, "EnumWindows", wt.BOOL, WNDENUMPROC, wt.LPARAM)
_IsWindowVisible = _proto(user32, "IsWindowVisible", wt.BOOL, wt.HWND)
_IsIconic = _proto(user32, "IsIconic", wt.BOOL, wt.HWND)
_GetWindowTextW = _proto(user32, "GetWindowTextW", ctypes.c_int, wt.HWND, wt.LPWSTR, ctypes.c_int)
_GetClassNameW = _proto(user32, "GetClassNameW", ctypes.c_int, wt.HWND, wt.LPWSTR, ctypes.c_int)
_GetWindowThreadProcessId = _proto(user32, "GetWindowThreadProcessId", wt.DWORD, wt.HWND, ctypes.POINTER(wt.DWORD))
_GetWindowLongPtrW = _proto(user32, "GetWindowLongPtrW", LONG_PTR, wt.HWND, ctypes.c_int)
_SetWindowLongPtrW = _proto(user32, "SetWindowLongPtrW", LONG_PTR, wt.HWND, ctypes.c_int, LONG_PTR)
_GetLayeredWindowAttributes = _proto(user32, "GetLayeredWindowAttributes", wt.BOOL, wt.HWND, ctypes.POINTER(wt.COLORREF),
                                     ctypes.POINTER(ctypes.c_ubyte), ctypes.POINTER(wt.DWORD))
_IsWindow = _proto(user32, "IsWindow", wt.BOOL, wt.HWND)
_SetWindowDisplayAffinity = _proto(user32, "SetWindowDisplayAffinity", wt.BOOL, wt.HWND, wt.DWORD)
_SetWindowPos = _proto(user32, "SetWindowPos", wt.BOOL, wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT)
_GetWindowRect = _proto(user32, "GetWindowRect", wt.BOOL, wt.HWND, ctypes.POINTER(wt.RECT))
_RegisterHotKey = _proto(user32, "RegisterHotKey", wt.BOOL, wt.HWND, ctypes.c_int, wt.UINT, wt.UINT)
_UnregisterHotKey = _proto(user32, "UnregisterHotKey", wt.BOOL, wt.HWND, ctypes.c_int)
_GetMessageW = _proto(user32, "GetMessageW", wt.BOOL, ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT)
_PostThreadMessageW = _proto(user32, "PostThreadMessageW", wt.BOOL, wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM)
_OpenClipboard = _proto(user32, "OpenClipboard", wt.BOOL, wt.HWND)
_EmptyClipboard = _proto(user32, "EmptyClipboard", wt.BOOL)
_SetClipboardData = _proto(user32, "SetClipboardData", wt.HANDLE, wt.UINT, wt.HANDLE)
_CloseClipboard = _proto(user32, "CloseClipboard", wt.BOOL)
_GetCursorPos = _proto(user32, "GetCursorPos", wt.BOOL, ctypes.POINTER(wt.POINT))
_FindWindowW = _proto(user32, "FindWindowW", wt.HWND, wt.LPCWSTR, wt.LPCWSTR)
_ShowWindow = _proto(user32, "ShowWindow", wt.BOOL, wt.HWND, ctypes.c_int)
_SetForegroundWindow = _proto(user32, "SetForegroundWindow", wt.BOOL, wt.HWND)
_VkKeyScanW = _proto(user32, "VkKeyScanW", ctypes.c_short, wt.WCHAR)
_GetShellWindow = _proto(user32, "GetShellWindow", wt.HWND)

# --- other dlls ---
_GetDpiForMonitor = _proto(shcore, "GetDpiForMonitor", HRESULT, wt.HMONITOR, ctypes.c_int, ctypes.POINTER(wt.UINT), ctypes.POINTER(wt.UINT))
_DwmSetWindowAttribute = _proto(dwmapi, "DwmSetWindowAttribute", HRESULT, wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD)
_DwmGetWindowAttribute = _proto(dwmapi, "DwmGetWindowAttribute", HRESULT, wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD)
_GetSystemTimePreciseAsFileTime = _proto(kernel32, "GetSystemTimePreciseAsFileTime", None, ctypes.POINTER(ctypes.c_uint64))
_QueryPerformanceCounter = _proto(kernel32, "QueryPerformanceCounter", wt.BOOL, ctypes.POINTER(ctypes.c_int64))
_QueryPerformanceFrequency = _proto(kernel32, "QueryPerformanceFrequency", wt.BOOL, ctypes.POINTER(ctypes.c_int64))
_GetCurrentThreadId = _proto(kernel32, "GetCurrentThreadId", wt.DWORD)
_GlobalAlloc = _proto(kernel32, "GlobalAlloc", wt.HGLOBAL, wt.UINT, ctypes.c_size_t)
_GlobalLock = _proto(kernel32, "GlobalLock", ctypes.c_void_p, wt.HGLOBAL)
_GlobalUnlock = _proto(kernel32, "GlobalUnlock", wt.BOOL, wt.HGLOBAL)
_GlobalFree = _proto(kernel32, "GlobalFree", wt.HGLOBAL, wt.HGLOBAL)
_CreateMutexW = _proto(kernel32, "CreateMutexW", wt.HANDLE, ctypes.c_void_p, wt.BOOL, wt.LPCWSTR)
_SHGetKnownFolderPath = _proto(shell32, "SHGetKnownFolderPath", HRESULT, ctypes.POINTER(GUID), wt.DWORD, wt.HANDLE, ctypes.POINTER(ctypes.c_wchar_p))
_CoTaskMemFree = _proto(ole32, "CoTaskMemFree", None, ctypes.c_void_p)


# ---------------------------------------------------------------- DPI / timing
def enable_dpi_awareness():
    """Per-monitor-v2 awareness: every coordinate we see is a physical pixel."""
    try:
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except Exception:
        pass
    try:
        shcore.SetProcessDpiAwareness(2)
    except Exception:
        user32.SetProcessDPIAware()


def high_res_timer(on: bool = True):
    (winmm.timeBeginPeriod if on else winmm.timeEndPeriod)(1)


_QPF = ctypes.c_int64()
_QueryPerformanceFrequency(ctypes.byref(_QPF))
QPC_FREQ = _QPF.value


def qpc_100ns() -> int:
    c = ctypes.c_int64()
    _QueryPerformanceCounter(ctypes.byref(c))
    return c.value * 10_000_000 // QPC_FREQ


def wall_us() -> int:
    """System wall clock in microseconds since the Unix epoch (same clock FFmpeg's time(0) reads)."""
    ft = ctypes.c_uint64()
    _GetSystemTimePreciseAsFileTime(ctypes.byref(ft))
    return ft.value // 10 - 11_644_473_600_000_000


def qpc_to_wall_offset_us() -> float:
    """Offset such that wall_us == qpc_100ns / 10 + offset (best of several back-to-back samples)."""
    best = None
    for _ in range(9):
        a = qpc_100ns()
        w = wall_us()
        b = qpc_100ns()
        span = b - a
        if best is None or span < best[0]:
            best = (span, w - (a + b) / 20.0)
    return best[1]


# ---------------------------------------------------------------- monitors
@dataclass
class Monitor:
    handle: int
    device: str
    left: int
    top: int
    right: int
    bottom: int
    dpi: int
    hz: int
    primary: bool
    index: int = 0

    @property
    def width(self):
        return self.right - self.left

    @property
    def height(self):
        return self.bottom - self.top

    @property
    def rect(self):
        return (self.left, self.top, self.width, self.height)

    def contains(self, x, y):
        return self.left <= x < self.right and self.top <= y < self.bottom

    def label(self):
        return f"Display {self.index + 1}: {self.width}×{self.height} @ {self.hz} Hz" + (" (main)" if self.primary else "")


def enum_monitors() -> list[Monitor]:
    found = []

    def cb(hmon, _hdc, _rc, _lp):
        mi = MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(mi)
        _GetMonitorInfoW(hmon, ctypes.byref(mi))
        dx, dy = wt.UINT(96), wt.UINT(96)
        _GetDpiForMonitor(hmon, 0, ctypes.byref(dx), ctypes.byref(dy))
        dm = DEVMODEW()
        dm.dmSize = ctypes.sizeof(dm)
        hz = 60
        if _EnumDisplaySettingsW(mi.szDevice, -1 & 0xFFFFFFFF, ctypes.byref(dm)) and dm.dmDisplayFrequency > 1:
            hz = int(dm.dmDisplayFrequency)
        r = mi.rcMonitor
        found.append(Monitor(int(hmon), mi.szDevice, r.left, r.top, r.right, r.bottom, int(dx.value), hz,
                             bool(mi.dwFlags & 1)))
        return True

    _EnumDisplayMonitors(None, None, MONITORENUMPROC(cb), 0)
    found.sort(key=lambda m: (not m.primary, m.left, m.top))
    for i, m in enumerate(found):
        m.index = i
    return found


def virtual_screen():
    return tuple(_GetSystemMetrics(i) for i in (76, 77, 78, 79))  # x, y, w, h


def monitor_at(monitors: list[Monitor], x: int, y: int) -> Monitor:
    for m in monitors:
        if m.contains(x, y):
            return m
    # nearest
    def dist(m):
        cx = min(max(x, m.left), m.right - 1)
        cy = min(max(y, m.top), m.bottom - 1)
        return (cx - x) ** 2 + (cy - y) ** 2
    return min(monitors, key=dist)


def cursor_pos():
    p = wt.POINT()
    _GetCursorPos(ctypes.byref(p))
    return p.x, p.y


# ---------------------------------------------------------------- windows
@dataclass
class WinInfo:
    hwnd: int
    title: str
    left: int
    top: int
    right: int
    bottom: int
    minimized: bool = False

    def contains(self, x, y):
        return self.left <= x < self.right and self.top <= y < self.bottom


_SKIP_CLASSES = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW", "Windows.UI.Core.CoreWindow",
                 "ApplicationFrameTitleBarWindow", "NotifyIconOverflowWindow", "TopLevelWindowForOverflowXamlIsland",
                 "XamlExplorerHostIslandWindow"}


def _fully_transparent(hwnd) -> bool:
    """A layered window whose constant alpha is 0 (invisible)."""
    key, alpha, flags = wt.COLORREF(), ctypes.c_ubyte(), wt.DWORD()
    if not _GetLayeredWindowAttributes(hwnd, ctypes.byref(key), ctypes.byref(alpha), ctypes.byref(flags)):
        return False
    return bool(flags.value & 0x2) and alpha.value == 0  # LWA_ALPHA


def list_windows(exclude_pid: int | None = None, include_minimized: bool = False) -> list[WinInfo]:
    """Visible top-level windows in z-order (topmost first), with DWM-accurate bounds. Minimized
    windows are left out unless asked for (their bounds are then meaningless)."""
    exclude_pid = os.getpid() if exclude_pid is None else exclude_pid
    out = []
    title = ctypes.create_unicode_buffer(256)
    cls = ctypes.create_unicode_buffer(128)

    def cb(hwnd, _):
        if not _IsWindowVisible(hwnd):
            return True
        iconic = bool(_IsIconic(hwnd))
        if iconic and not include_minimized:
            return True
        pid = wt.DWORD()
        _GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == exclude_pid:
            return True
        cloaked = wt.DWORD(0)
        _DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4)
        if cloaked.value:
            return True
        _GetClassNameW(hwnd, cls, 128)
        if cls.value in _SKIP_CLASSES:
            return True
        r = wt.RECT()
        if _DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:
            _GetWindowRect(hwnd, ctypes.byref(r))
        if not iconic and (r.right - r.left < 40 or r.bottom - r.top < 40):
            return True
        ex = _GetWindowLongPtrW(hwnd, -20)
        # Click-through or fully transparent windows can't be clicked or seen: full-screen GPU and game
        # overlays (e.g. "NVIDIA GeForce Overlay DT") sit on top of everything and must not count.
        if ex & 0x20 or (ex & 0x80000 and _fully_transparent(hwnd)):
            return True
        _GetWindowTextW(hwnd, title, 256)
        if not title.value and (ex & 0x80 or iconic):  # untitled tool windows (tooltips, shadows...)
            return True
        out.append(WinInfo(int(hwnd), title.value, r.left, r.top, r.right, r.bottom, iconic))
        return True

    _EnumWindows(WNDENUMPROC(cb), 0)
    return out


def tk_hwnd(widget) -> int:
    """Top-level HWND of a Tk toplevel (the wm frame)."""
    widget.update_idletasks()
    return int(widget.wm_frame(), 16)


def exclude_from_capture(hwnd: int) -> bool:
    """Hide a window from all screen capture (WDA_EXCLUDEFROMCAPTURE, Windows 10 2004+)."""
    return bool(_SetWindowDisplayAffinity(hwnd, 0x11))


def make_tool_window(hwnd: int, no_activate: bool = True):
    ex = _GetWindowLongPtrW(hwnd, -20)
    ex |= 0x80  # WS_EX_TOOLWINDOW
    if no_activate:
        ex |= 0x08000000  # WS_EX_NOACTIVATE
    _SetWindowLongPtrW(hwnd, -20, ex)
    _SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)


def style_window(hwnd: int, dark: bool = True, corners: int = 2):
    """Dark title bar + Windows 11 rounded corners (no-ops on older Windows)."""
    v = ctypes.c_int(1 if dark else 0)
    _DwmSetWindowAttribute(hwnd, 20, ctypes.byref(v), 4)
    c = ctypes.c_int(corners)
    _DwmSetWindowAttribute(hwnd, 33, ctypes.byref(c), 4)


comctl32 = ctypes.WinDLL("comctl32")
SUBCLASSPROC = ctypes.WINFUNCTYPE(LONG_PTR, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, ctypes.c_size_t, ctypes.c_size_t)
_SetWindowSubclass = _proto(comctl32, "SetWindowSubclass", wt.BOOL, wt.HWND, SUBCLASSPROC, ctypes.c_size_t,
                            ctypes.c_size_t)
_RemoveWindowSubclass = _proto(comctl32, "RemoveWindowSubclass", wt.BOOL, wt.HWND, SUBCLASSPROC, ctypes.c_size_t)
_DefSubclassProc = _proto(comctl32, "DefSubclassProc", LONG_PTR, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
_alt_menu_procs: dict[int, SUBCLASSPROC] = {}
_retired_procs: list = []  # callbacks of destroyed windows: freeing one while it runs would crash


def block_alt_menu(widget) -> bool:
    """Keep a lone Alt tap or F10 from putting a Tk window into Windows' invisible menu mode, which
    freezes Tk (timers, the shortcut, hover) and eats the next click. Alt+Space still opens the window
    menu and Alt+F4 still closes it: only SC_KEYMENU without a mnemonic key is dropped."""
    hwnd = tk_hwnd(widget)
    if not hwnd or hwnd in _alt_menu_procs:
        return bool(hwnd)

    def proc(h, msg, wp, lp, uid, _ref):
        if msg == 0x0112 and (wp & 0xFFF0) == 0xF100 and lp == 0:  # WM_SYSCOMMAND, SC_KEYMENU, no key
            return 0
        if msg == 0x0082 and h in _alt_menu_procs:  # WM_NCDESTROY
            _RemoveWindowSubclass(h, _alt_menu_procs[h], uid)
            _retired_procs.append(_alt_menu_procs.pop(h))
        return _DefSubclassProc(h, msg, wp, lp)

    cb = SUBCLASSPROC(proc)
    if not _SetWindowSubclass(hwnd, cb, 1, 0):
        return False
    _alt_menu_procs[hwnd] = cb  # the callback must outlive the window
    return True


def focus_window_by_title(title: str, cls: str | None = None) -> bool:
    """Bring a *visible* window with exactly this title (and class) to the front. Hidden windows are
    left alone: showing a withdrawn Tk window behind Tk's back would confuse it."""
    hwnd = _FindWindowW(cls, title)
    if not hwnd or not _IsWindowVisible(hwnd):
        return False
    if _IsIconic(hwnd):
        _ShowWindow(hwnd, 9)
    _SetForegroundWindow(hwnd)
    return True


def force_foreground(hwnd: int):
    _ShowWindow(hwnd, 9)
    _SetForegroundWindow(hwnd)


# ---------------------------------------------------------------- misc shell
def videos_folder() -> str:
    p = ctypes.c_wchar_p()
    if _SHGetKnownFolderPath(ctypes.byref(GUID("18989B1D-99B5-455B-841C-AB7C74E4DDFC")), 0, None, ctypes.byref(p)) == 0:
        try:
            return p.value
        finally:
            _CoTaskMemFree(p)
    return os.path.join(os.path.expanduser("~"), "Videos")


def copy_files_to_clipboard(paths: list[str]) -> bool:
    """Put files on the clipboard (CF_HDROP) so they paste into Explorer, Premiere, Discord, ..."""
    data = ("\0".join(paths) + "\0\0").encode("utf-16-le")
    header = ctypes.c_uint32 * 5
    size = ctypes.sizeof(header) + len(data)
    h = _GlobalAlloc(0x0042, size)  # GMEM_MOVEABLE | GMEM_ZEROINIT
    if not h:
        return False
    ptr = _GlobalLock(h)
    ctypes.memmove(ptr, bytes(header(20, 0, 0, 0, 1)), 20)  # pFiles=20, pt=(0,0), fNC=0, fWide=1
    ctypes.memmove(ptr + 20, data, len(data))
    _GlobalUnlock(h)
    for _ in range(10):
        if _OpenClipboard(None):
            break
        threading.Event().wait(0.05)
    else:
        _GlobalFree(h)
        return False
    try:
        _EmptyClipboard()
        if not _SetClipboardData(15, h):  # CF_HDROP
            _GlobalFree(h)
            return False
        return True
    finally:
        _CloseClipboard()


_mutex = None


def single_instance(name: str = "SnipRec.SingleInstance.v1") -> bool:
    global _mutex
    _mutex = _CreateMutexW(None, False, name)
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


# ---------------------------------------------------------------- global hotkey
MOD = {"alt": 0x1, "ctrl": 0x2, "control": 0x2, "shift": 0x4, "win": 0x8}


def parse_hotkey(text: str):
    """'ctrl+alt+r' -> (mods, vk). Raises ValueError for junk."""
    parts = [p.strip().lower() for p in text.replace(" ", "").split("+") if p.strip()]
    if not parts:
        raise ValueError("empty hotkey")
    mods = 0
    for p in parts[:-1]:
        if p not in MOD:
            raise ValueError(f"unknown modifier '{p}'")
        mods |= MOD[p]
    key = parts[-1]
    if len(key) == 1:
        vk = _VkKeyScanW(key) & 0xFF
        if vk == 0xFF:
            raise ValueError(f"unknown key '{key}'")
    elif key.startswith("f") and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        vk = 0x6F + int(key[1:])
    else:
        named = {"space": 0x20, "pause": 0x13, "scrolllock": 0x91, "insert": 0x2D, "home": 0x24, "end": 0x23,
                 "pageup": 0x21, "pagedown": 0x22, "printscreen": 0x2C, "prtsc": 0x2C}
        if key not in named:
            raise ValueError(f"unknown key '{key}'")
        vk = named[key]
    if mods == 0 and not (0x70 <= vk <= 0x87 or vk in (0x13, 0x91, 0x2C)):
        raise ValueError("add a modifier (ctrl/alt/shift/win)")
    return mods, vk


def pretty_hotkey(text: str) -> str:
    names = {"ctrl": "Ctrl", "control": "Ctrl", "alt": "Alt", "shift": "Shift", "win": "Win",
             "pageup": "PgUp", "pagedown": "PgDn", "printscreen": "PrtSc", "prtsc": "PrtSc", "scrolllock": "ScrLk"}
    parts = [p.strip() for p in text.split("+") if p.strip()]
    return "+".join(names.get(p.lower(), p.upper() if len(p) == 1 else p.capitalize()) for p in parts)


_GetAsyncKeyState = _proto(user32, "GetAsyncKeyState", ctypes.c_short, ctypes.c_int)
_MapVirtualKeyW = _proto(user32, "MapVirtualKeyW", wt.UINT, wt.UINT, wt.UINT)


def key_down(vk: int) -> bool:
    """Whether a key or mouse button (virtual-key code; 1 = left button) is held right now."""
    return bool(_GetAsyncKeyState(vk) & 0x8000)


def modifiers_down() -> list[str]:
    """The modifier keys held right now, in hotkey order."""
    def down(vk):
        return bool(_GetAsyncKeyState(vk) & 0x8000)
    mods = [name for vk, name in ((0x11, "ctrl"), (0x12, "alt"), (0x10, "shift")) if down(vk)]
    if down(0x5B) or down(0x5C):
        mods.append("win")
    return mods


def vk_name(vk: int) -> str | None:
    """A key's name as parse_hotkey() reads it, or None for modifiers and keys a shortcut can't use."""
    if 0x41 <= vk <= 0x5A or 0x30 <= vk <= 0x39:
        return chr(vk).lower()
    if 0x70 <= vk <= 0x87:
        return f"f{vk - 0x6F}"
    named = {0x20: "space", 0x13: "pause", 0x91: "scrolllock", 0x2D: "insert", 0x24: "home", 0x23: "end",
             0x21: "pageup", 0x22: "pagedown", 0x2C: "printscreen"}
    if vk in named:
        return named[vk]
    if vk in (0x10, 0x11, 0x12, 0x5B, 0x5C) or 0xA0 <= vk <= 0xA5 or 0x60 <= vk <= 0x6F:
        return None  # modifiers; the number pad (parse_hotkey maps digits to the top row)
    ch = _MapVirtualKeyW(vk, 2)  # MAPVK_VK_TO_CHAR: the unshifted character (top bit set for dead keys)
    if ch and not ch & 0x80000000:
        c = chr(ch & 0xFFFF).lower()
        if len(c) == 1 and c.isprintable() and not c.isspace() and c != "+":
            return c
    return None


class GlobalHotkey(threading.Thread):
    """RegisterHotKey on a private message-loop thread; calls `callback` (from that thread) on each press."""

    def __init__(self, text: str, callback):
        super().__init__(daemon=True, name="hotkey")
        self.mods, self.vk = parse_hotkey(text)
        self.callback = callback
        self.ok = False
        self.ready = threading.Event()
        self._tid = 0

    def run(self):
        self._tid = _GetCurrentThreadId()
        self.ok = bool(_RegisterHotKey(None, 1, self.mods | 0x4000, self.vk))  # MOD_NOREPEAT
        self.ready.set()
        if not self.ok:
            return
        msg = wt.MSG()
        try:
            while _GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == 0x0312:  # WM_HOTKEY
                    try:
                        self.callback()
                    except Exception:
                        pass
        finally:
            _UnregisterHotKey(None, 1)

    def stop(self):
        if self._tid:
            _PostThreadMessageW(self._tid, 0x0012, 0, 0)  # WM_QUIT


# ------------------------------------------------------------------ capture heartbeat
WNDPROC = ctypes.WINFUNCTYPE(LONG_PTR, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
                ("lpszClassName", wt.LPCWSTR), ("hIconSm", wt.HICON)]


class PAINTSTRUCT(ctypes.Structure):
    _fields_ = [("hdc", wt.HDC), ("fErase", wt.BOOL), ("rcPaint", wt.RECT), ("fRestore", wt.BOOL),
                ("fIncUpdate", wt.BOOL), ("rgbReserved", ctypes.c_byte * 32)]


gdi32 = ctypes.WinDLL("gdi32")
_RegisterClassExW = _proto(user32, "RegisterClassExW", wt.ATOM, ctypes.POINTER(WNDCLASSEXW))
_CreateWindowExW = _proto(user32, "CreateWindowExW", wt.HWND, wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
                          ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU,
                          wt.HINSTANCE, wt.LPVOID)
_DefWindowProcW = _proto(user32, "DefWindowProcW", LONG_PTR, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
_DestroyWindow = _proto(user32, "DestroyWindow", wt.BOOL, wt.HWND)
_PostMessageW = _proto(user32, "PostMessageW", wt.BOOL, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
_PostQuitMessage = _proto(user32, "PostQuitMessage", None, ctypes.c_int)
_SetTimer = _proto(user32, "SetTimer", ctypes.c_size_t, wt.HWND, ctypes.c_size_t, wt.UINT, ctypes.c_void_p)
_KillTimer = _proto(user32, "KillTimer", wt.BOOL, wt.HWND, ctypes.c_size_t)
_InvalidateRect = _proto(user32, "InvalidateRect", wt.BOOL, wt.HWND, ctypes.c_void_p, wt.BOOL)
_BeginPaint = _proto(user32, "BeginPaint", wt.HDC, wt.HWND, ctypes.POINTER(PAINTSTRUCT))
_EndPaint = _proto(user32, "EndPaint", wt.BOOL, wt.HWND, ctypes.POINTER(PAINTSTRUCT))
_FillRect = _proto(user32, "FillRect", ctypes.c_int, wt.HDC, ctypes.POINTER(wt.RECT), wt.HBRUSH)
_TranslateMessage = _proto(user32, "TranslateMessage", wt.BOOL, ctypes.POINTER(wt.MSG))
_DispatchMessageW = _proto(user32, "DispatchMessageW", LONG_PTR, ctypes.POINTER(wt.MSG))
_SetLayeredWindowAttributes = _proto(user32, "SetLayeredWindowAttributes", wt.BOOL, wt.HWND, wt.COLORREF,
                                     wt.BYTE, wt.DWORD)
_GetModuleHandleW = _proto(kernel32, "GetModuleHandleW", wt.HMODULE, wt.LPCWSTR)
_CreateSolidBrush = _proto(gdi32, "CreateSolidBrush", wt.HBRUSH, wt.COLORREF)

_HB_CLASS = "SnipRecCaptureHeartbeat"
_hb_lock = threading.Lock()
_hb_registered = False
_hb_brushes: list = []
_hb_phase: dict = {}


def _hb_wndproc(hwnd, msg, wp, lp):
    if msg == 0x0113:  # WM_TIMER: flip the pixel
        _hb_phase[hwnd] = not _hb_phase.get(hwnd, False)
        _InvalidateRect(hwnd, None, False)
        return 0
    if msg == 0x000F:  # WM_PAINT
        ps = PAINTSTRUCT()
        hdc = _BeginPaint(hwnd, ctypes.byref(ps))
        _FillRect(hdc, ctypes.byref(ps.rcPaint), _hb_brushes[1 if _hb_phase.get(hwnd) else 0])
        _EndPaint(hwnd, ctypes.byref(ps))
        return 0
    if msg == 0x0014:  # WM_ERASEBKGND
        return 1
    if msg == 0x0084:  # WM_NCHITTEST -> HTTRANSPARENT
        return -1
    if msg == 0x0010:  # WM_CLOSE
        _DestroyWindow(hwnd)
        return 0
    if msg == 0x0002:  # WM_DESTROY
        _hb_phase.pop(hwnd, None)
        _PostQuitMessage(0)
        return 0
    return _DefWindowProcW(hwnd, msg, wp, lp)


_HB_PROC = WNDPROC(_hb_wndproc)


class CaptureHeartbeat(threading.Thread):
    """A 1x1 px click-through window, hidden from screen capture, that flips between two
    near-identical blacks ~60 times a second at (x, y).

    Windows Graphics Capture only delivers a frame when the desktop is recomposed. On a still
    screen no frames come, and FFmpeg cannot fill the time (the end of the recording would be
    lost). Repainting this invisible pixel makes the compositor produce frames for the monitor,
    while the pixel itself never appears in the video."""

    def __init__(self, x: int, y: int, interval_ms: int = 15):
        super().__init__(daemon=True, name="capture-heartbeat")
        self.x, self.y, self.interval = int(x), int(y), int(interval_ms)
        self.hwnd = None
        self.ready = threading.Event()

    def run(self):
        global _hb_registered
        try:
            hinst = _GetModuleHandleW(None)
            with _hb_lock:
                if not _hb_registered:
                    _hb_brushes[:] = [_CreateSolidBrush(0x000000), _CreateSolidBrush(0x010101)]
                    wc = WNDCLASSEXW()
                    wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
                    wc.lpfnWndProc = _HB_PROC
                    wc.hInstance = hinst
                    wc.lpszClassName = _HB_CLASS
                    _hb_registered = bool(_RegisterClassExW(ctypes.byref(wc)))
            ex = 0x8 | 0x80 | 0x20 | 0x80000 | 0x08000000  # TOPMOST|TOOLWINDOW|TRANSPARENT|LAYERED|NOACTIVATE
            self.hwnd = _CreateWindowExW(ex, _HB_CLASS, "", 0x80000000, self.x, self.y, 1, 1,  # WS_POPUP
                                         None, None, hinst, None)
            if not self.hwnd:
                return
            _SetLayeredWindowAttributes(self.hwnd, 0, 255, 0x2)  # LWA_ALPHA, opaque
            _SetWindowDisplayAffinity(self.hwnd, 0x11)  # WDA_EXCLUDEFROMCAPTURE
            _ShowWindow(self.hwnd, 4)  # SW_SHOWNOACTIVATE
            _SetWindowPos(self.hwnd, wt.HWND(-1), self.x, self.y, 1, 1, 0x0010)  # HWND_TOPMOST, SWP_NOACTIVATE
            _SetTimer(self.hwnd, 1, self.interval, None)
        finally:
            self.ready.set()
        msg = wt.MSG()
        while _GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            _TranslateMessage(ctypes.byref(msg))
            _DispatchMessageW(ctypes.byref(msg))

    def stop(self):
        if self.hwnd:
            _PostMessageW(self.hwnd, 0x0010, 0, 0)  # WM_CLOSE
        self.join(2)


# ------------------------------------------------------------------ recording frame (no Tk needed)
_RF_CLASS = "SnipRecRecordingFrame"
_RF_SETCOLOR = 0x8001  # WM_APP + 1, wParam = COLORREF
_rf_lock = threading.Lock()
_rf_registered = False
_rf_color: dict = {}    # hwnd -> COLORREF
_rf_brushes: dict = {}  # COLORREF -> HBRUSH


def _colorref(rgb: int) -> int:
    return ((rgb & 0xFF) << 16) | (rgb & 0xFF00) | ((rgb >> 16) & 0xFF)


def _rf_wndproc(hwnd, msg, wp, lp):
    if msg == 0x000F:  # WM_PAINT
        ps = PAINTSTRUCT()
        hdc = _BeginPaint(hwnd, ctypes.byref(ps))
        cr = _rf_color.get(hwnd, 0x4444EF)
        brush = _rf_brushes.get(cr)
        if brush is None:
            brush = _rf_brushes[cr] = _CreateSolidBrush(cr)
        _FillRect(hdc, ctypes.byref(ps.rcPaint), brush)
        _EndPaint(hwnd, ctypes.byref(ps))
        return 0
    if msg == 0x0014:  # WM_ERASEBKGND
        return 1
    if msg == 0x0084:  # WM_NCHITTEST -> HTTRANSPARENT
        return -1
    if msg == _RF_SETCOLOR:
        _rf_color[hwnd] = int(wp)
        _InvalidateRect(hwnd, None, False)
        return 0
    if msg == 0x0010:  # WM_CLOSE: only the owning thread closes these
        return 0
    if msg == 0x0002:  # WM_DESTROY
        _rf_color.pop(hwnd, None)
        return 0
    return _DefWindowProcW(hwnd, msg, wp, lp)


_RF_PROC = WNDPROC(_rf_wndproc)


def frame_strips(rect, mon: Monitor, t: int) -> list[tuple]:
    """Four strips t px thick just outside `rect`; inside it where the area touches the display edge."""
    x, y, w, h = rect
    top_y = y - t if y - t >= mon.top else y
    bot_y = y + h if y + h + t <= mon.bottom else y + h - t
    left_x = x - t if x - t >= mon.left else x
    right_x = x + w if x + w + t <= mon.right else x + w - t
    return [(left_x, top_y, right_x + t - left_x, t), (left_x, bot_y, right_x + t - left_x, t),
            (left_x, top_y, t, bot_y + t - top_y), (right_x, top_y, t, bot_y + t - top_y)]


class RecordingFrame(threading.Thread):
    """A thin coloured frame around a screen area, made of four click-through strips that are hidden
    from screen capture: people see what is being recorded, the video (and screenshots) don't.
    For processes without Tk (the background recorder). set_color() works from any thread."""

    def __init__(self, rect, mon: Monitor, rgb: int = 0xEF4444):
        super().__init__(daemon=True, name="recording-frame")
        self.rect, self.mon = tuple(rect), mon
        self.color = _colorref(rgb)
        self.hwnds: list[int] = []
        self.ready = threading.Event()
        self._tid = 0

    def run(self):
        global _rf_registered
        self._tid = _GetCurrentThreadId()
        try:
            hinst = _GetModuleHandleW(None)
            with _rf_lock:
                if not _rf_registered:
                    wc = WNDCLASSEXW()
                    wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
                    wc.lpfnWndProc = _RF_PROC
                    wc.hInstance = hinst
                    wc.lpszClassName = _RF_CLASS
                    _rf_registered = bool(_RegisterClassExW(ctypes.byref(wc)))
            t = max(2, round(2 * self.mon.dpi / 96))
            ex = 0x8 | 0x80 | 0x20 | 0x80000 | 0x08000000  # TOPMOST|TOOLWINDOW|TRANSPARENT|LAYERED|NOACTIVATE
            for sx, sy, sw, sh in frame_strips(self.rect, self.mon, t):
                sw, sh = max(1, sw), max(1, sh)
                h = _CreateWindowExW(ex, _RF_CLASS, "SnipRec frame", 0x80000000, sx, sy, sw, sh,
                                     None, None, hinst, None)
                if not h:
                    continue
                _rf_color[h] = self.color
                _SetLayeredWindowAttributes(h, 0, 242, 0x2)  # LWA_ALPHA 95 %
                _SetWindowDisplayAffinity(h, 0x11)  # WDA_EXCLUDEFROMCAPTURE
                _ShowWindow(h, 4)  # SW_SHOWNOACTIVATE
                _SetWindowPos(h, wt.HWND(-1), sx, sy, sw, sh, 0x0010)  # HWND_TOPMOST, SWP_NOACTIVATE
                self.hwnds.append(h)
        finally:
            self.ready.set()
        msg = wt.MSG()
        while _GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            _TranslateMessage(ctypes.byref(msg))
            _DispatchMessageW(ctypes.byref(msg))
        for h in self.hwnds:
            _DestroyWindow(h)

    def set_color(self, rgb: int):
        self.color = _colorref(rgb)
        for h in self.hwnds:
            _PostMessageW(h, _RF_SETCOLOR, self.color, 0)

    def stop(self):
        if self._tid:
            _PostThreadMessageW(self._tid, 0x0012, 0, 0)  # WM_QUIT
        self.join(2)


# ------------------------------------------------------------------ small UI helpers
def make_click_through(hwnd: int):
    """Let mouse clicks pass through a window (layered + WS_EX_TRANSPARENT)."""
    ex = _GetWindowLongPtrW(hwnd, -20)
    if not ex & 0x80000:  # not layered yet: make it layered and fully opaque first
        _SetWindowLongPtrW(hwnd, -20, ex | 0x80000)
        _SetLayeredWindowAttributes(hwnd, 0, 255, 0x2)
        ex |= 0x80000
    _SetWindowLongPtrW(hwnd, -20, ex | 0x20)


def set_border_color(hwnd: int, rgb: int | None):
    """Windows 11 window border colour (0xRRGGBB), or None for no border."""
    v = ctypes.c_uint(0xFFFFFFFE if rgb is None else ((rgb & 0xFF) << 16) | (rgb & 0xFF00) | ((rgb >> 16) & 0xFF))
    _DwmSetWindowAttribute(hwnd, 34, ctypes.byref(v), 4)


def set_caption_colors(hwnd: int, caption_rgb: int, text_rgb: int):
    """Windows 11 title bar background and text colours (0xRRGGBB); ignored by older Windows."""
    for attr, c in ((35, caption_rgb), (36, text_rgb)):  # DWMWA_CAPTION_COLOR, DWMWA_TEXT_COLOR
        v = ctypes.c_uint(((c & 0xFF) << 16) | (c & 0xFF00) | ((c >> 16) & 0xFF))
        _DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), 4)


class SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", wt.HWND), ("wFunc", wt.UINT), ("pFrom", wt.LPCWSTR), ("pTo", wt.LPCWSTR),
                ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wt.BOOL),
                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wt.LPCWSTR)]


_SHFileOperationW = _proto(shell32, "SHFileOperationW", ctypes.c_int, ctypes.POINTER(SHFILEOPSTRUCTW))


def recycle(path: str) -> bool:
    """Move a file to the Recycle Bin (recoverable), silently."""
    op = SHFILEOPSTRUCTW()
    op.wFunc = 3  # FO_DELETE
    op.pFrom = os.path.abspath(path) + "\0"  # double-null terminated list
    op.fFlags = 0x40 | 0x10 | 0x4 | 0x400  # ALLOWUNDO | NOCONFIRMATION | SILENT | NOERRORUI
    return _SHFileOperationW(ctypes.byref(op)) == 0 and not op.fAnyOperationsAborted


def set_app_id(app_id: str):
    """Own taskbar identity (icon/grouping) instead of python.exe's."""
    try:
        shell32.SetCurrentProcessExplicitAppUserModelID(ctypes.c_wchar_p(app_id))
    except Exception:
        pass


_GetForegroundWindow = _proto(user32, "GetForegroundWindow", wt.HWND)
_AttachThreadInput = _proto(user32, "AttachThreadInput", wt.BOOL, wt.DWORD, wt.DWORD, wt.BOOL)
_BringWindowToTop = _proto(user32, "BringWindowToTop", wt.BOOL, wt.HWND)


def foreground_window() -> int:
    return int(_GetForegroundWindow() or 0)


def is_window(hwnd: int) -> bool:
    return bool(hwnd and _IsWindow(hwnd))


def window_pid(hwnd: int) -> int:
    pid = wt.DWORD(0)
    if hwnd:
        _GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def window_title(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    _GetWindowTextW(hwnd, buf, 256)
    return buf.value


def window_rect(hwnd: int) -> tuple | None:
    """Visible bounds (x, y, w, h) of a window, without the invisible resize borders."""
    r = wt.RECT()
    if _DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:
        if not _GetWindowRect(hwnd, ctypes.byref(r)):
            return None
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def is_minimized(hwnd: int) -> bool:
    return bool(_IsIconic(hwnd))


def window_class(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(128)
    _GetClassNameW(hwnd, buf, 128)
    return buf.value


_WindowFromPoint = _proto(user32, "WindowFromPoint", wt.HWND, wt.POINT)
_GetAncestor = _proto(user32, "GetAncestor", wt.HWND, wt.HWND, wt.UINT)


def top_window_at(x: int, y: int) -> int:
    """The top-level window that is visible at a screen point (click-through windows don't count)."""
    h = _WindowFromPoint(wt.POINT(int(x), int(y)))
    if not h:
        return 0
    return int(_GetAncestor(h, 2) or h)  # GA_ROOT


def bring_to_front(hwnd: int) -> bool:
    """Restore a minimized window (a maximized one stays maximized) and give it the focus."""
    if _IsIconic(hwnd):
        _ShowWindow(hwnd, 9)  # SW_RESTORE
    return activate(hwnd)


_OpenProcess = _proto(kernel32, "OpenProcess", wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
_CloseHandle = _proto(kernel32, "CloseHandle", wt.BOOL, wt.HANDLE)
_QueryFullProcessImageNameW = _proto(kernel32, "QueryFullProcessImageNameW", wt.BOOL, wt.HANDLE, wt.DWORD,
                                     wt.LPWSTR, ctypes.POINTER(wt.DWORD))
_OpenMutexW = _proto(kernel32, "OpenMutexW", wt.HANDLE, wt.DWORD, wt.BOOL, wt.LPCWSTR)


def process_name(pid: int) -> str:
    """Executable file name of a process ("chrome.exe"), or "" if it can't be read."""
    h = _OpenProcess(0x1000, False, pid) if pid else None  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wt.DWORD(1024)
        return os.path.basename(buf.value) if _QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else ""
    finally:
        _CloseHandle(h)


_held_mutexes: list = []


def take_mutex(name: str) -> bool:
    """Create and keep a named mutex for the life of this process. False if another process has it."""
    h = _CreateMutexW(None, False, name)
    if not h:
        return False
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        _CloseHandle(h)
        return False
    _held_mutexes.append(h)
    return True


def mutex_exists(name: str) -> bool:
    """Is some process holding this named mutex (see take_mutex)?"""
    h = _OpenMutexW(0x00100000, False, name)  # SYNCHRONIZE
    if h:
        _CloseHandle(h)
        return True
    return ctypes.get_last_error() == 5  # ERROR_ACCESS_DENIED: it exists, we just may not open it


_ntdll = ctypes.WinDLL("ntdll")
_NtSuspendProcess = _proto(_ntdll, "NtSuspendProcess", ctypes.c_long, wt.HANDLE)
_NtResumeProcess = _proto(_ntdll, "NtResumeProcess", ctypes.c_long, wt.HANDLE)


def suspend_process(pid: int, suspend: bool = True) -> bool:
    """Pause every thread of a process, or (suspend=False) let it go on. True if that worked."""
    h = _OpenProcess(0x0800, False, pid) if pid else None  # PROCESS_SUSPEND_RESUME
    if not h:
        return False
    try:
        return (_NtSuspendProcess if suspend else _NtResumeProcess)(h) >= 0  # NTSTATUS: >= 0 is success
    finally:
        _CloseHandle(h)


def activate(hwnd: int) -> bool:
    """Give keyboard focus to a window without restoring/un-maximizing it.

    If Windows' focus-stealing protection refuses, briefly share input state with the thread
    that owns the current foreground window and try again."""
    try:
        if _SetForegroundWindow(hwnd) and foreground_window() == hwnd:
            return True
        fg = _GetForegroundWindow()
        me = _GetCurrentThreadId()
        other = _GetWindowThreadProcessId(fg, None) if fg else 0
        attached = bool(other and other != me and _AttachThreadInput(me, other, True))
        try:
            _BringWindowToTop(hwnd)
            _SetForegroundWindow(hwnd)
        finally:
            if attached:
                _AttachThreadInput(me, other, False)
        return foreground_window() == hwnd
    except Exception:
        return False
