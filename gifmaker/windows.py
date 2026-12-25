"""Windows open where they were last time, and as big as they were then."""

import re
import sys
import tkinter as tk

from . import theme

SETTING = "windows"  # {name: [width, height, x, y, maximized]}
SAVE_AFTER_MS = 300  # once it's been still this long
TITLE_BAR = 15  # pixels down from a window's top that are surely its title bar


def remember(window, name):
    """Put window (which has been given its usual size) where it was last time, and keep
    note of where it goes from now on."""
    place = _load().get(name)
    place = list(place) if _valid(place) else None
    if place:
        _restore(window, place)
    job = None

    def changed(event):
        nonlocal job
        if event.widget is window:
            if job:
                window.after_cancel(job)
            job = window.after(SAVE_AFTER_MS, note)

    def note():
        nonlocal job, place
        job = None
        now = _place_now(window, place)
        if now and now != place:
            place = now
            theme.save_setting(SETTING, {**_load(), name: place})

    window.bind("<Configure>", changed, add="+")


def _load():
    saved = theme.load_setting(SETTING, {})
    return saved if isinstance(saved, dict) else {}


def _valid(place):
    return isinstance(place, list) and len(place) == 5 and \
        all(isinstance(n, int) for n in place) and place[0] > 0 and place[1] > 0


def _place_now(window, last):
    """[width, height, x, y, maximized], or None while that's not worth keeping (it's
    minimized, hidden or fullscreen). A maximized window keeps the size it goes back to."""
    try:
        state = window.state()
        if state not in ("normal", "zoomed") or window.attributes("-fullscreen"):
            return None
        if state == "zoomed" or (sys.platform.startswith("linux")
                                 and window.attributes("-zoomed")):
            return [*last[:4], True] if last else None
        found = re.fullmatch(r"(\d+)x(\d+)\+(-?\d+)\+(-?\d+)", window.geometry())
    except tk.TclError:
        return None
    return [*map(int, found.groups()), False] if found else None


def _restore(window, place):
    width, height, x, y, maximized = place
    # Only where its title bar can be reached: a screen may have been unplugged since.
    spots = (x + width // 2, x + 80, x + width - 80)
    screen = next(filter(None, (screen_at(window, s, y + TITLE_BAR) for s in spots)), None)
    if screen:
        width, height = min(width, screen[2]), min(height, screen[3])
    least_w, least_h = window.minsize()
    size = f"{max(width, least_w)}x{max(height, least_h)}"
    window.geometry(f"{size}+{x}+{y}" if screen else size)
    if maximized:
        try:
            window.state("zoomed")
        except tk.TclError:  # (Linux)
            window.attributes("-zoomed", True)


def screen_at(window, x, y):
    """(x, y, width, height) of the screen that point is on, less the taskbar, or None."""
    if sys.platform != "win32":
        width, height = window.winfo_screenwidth(), window.winfo_screenheight()
        return (0, 0, width, height) if 0 <= x < width and 0 <= y < height else None
    import ctypes
    from ctypes import wintypes

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    user32 = ctypes.WinDLL("user32")  # (its own copy, so these types don't affect others')
    user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    user32.MonitorFromPoint.restype = wintypes.HANDLE
    user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
    monitor = user32.MonitorFromPoint(wintypes.POINT(x, y), 0)  # 0: none if it's off them all
    info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    if not monitor or not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return None
    r = info.rcWork
    return r.left, r.top, r.right - r.left, r.bottom - r.top
