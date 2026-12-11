"""The app's own window frame on Windows: no Windows title bar, borders or buttons.

The window is a plain borderless rectangle that the app decorates itself (see gui.py).
These helpers ask Windows for the few things a borderless window still needs: a taskbar
button, moving and resizing with the mouse, minimise, maximise to the work area, rounded
corners. Everywhere else (and in tests) they do nothing and the normal frame is used.
"""
from __future__ import annotations

import os
import sys

WINDOWS = sys.platform.startswith("win")
# Hit-test codes Windows uses for "the mouse is on this part of the frame".
CAPTION, LEFT, RIGHT, TOP, BOTTOM, BOTTOMLEFT, BOTTOMRIGHT = 2, 10, 11, 12, 15, 16, 17


def wanted() -> bool:
    """Custom frame on Windows; TOOLKIT_GUI_FRAME=native|custom overrides (custom is for previews)."""
    choice = os.environ.get("TOOLKIT_GUI_FRAME", "").lower()
    if choice in ("native", "custom"):
        return choice == "custom"
    return WINDOWS


def _hwnd(win) -> int:
    import ctypes
    return ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()


def round_corners(win, on: bool = True) -> None:
    """Rounded corners and a soft shadow (Windows 11; silently ignored on older Windows)."""
    if not WINDOWS:
        return
    try:
        import ctypes
        win.update_idletasks()
        value = ctypes.c_int(2 if on else 1)  # DWMWCP_ROUND / DWMWCP_DONOTROUND
        ctypes.windll.dwmapi.DwmSetWindowAttribute(_hwnd(win), 33, ctypes.byref(value), ctypes.sizeof(value))
    except Exception:
        pass


def reveal(root) -> None:
    """Put a window that frameless(show=False) left hidden on the screen."""
    root.deiconify()
    round_corners(root)
    root.focus_force()


def frameless(root, show: bool = True) -> bool:
    """Take the Windows frame off the main window but keep its taskbar button. True if done.
    show=False leaves the window hidden (the opening card is up); call reveal() later."""
    if not WINDOWS:
        return False
    try:
        import ctypes
        user32 = ctypes.windll.user32
        root.overrideredirect(True)
        root.update_idletasks()
        hwnd = _hwnd(root)
        ex = user32.GetWindowLongW(hwnd, -20)                       # GWL_EXSTYLE
        user32.SetWindowLongW(hwnd, -20, (ex & ~0x80) | 0x40000)    # not a tool window; an app window
        style = user32.GetWindowLongW(hwnd, -16)                    # GWL_STYLE
        user32.SetWindowLongW(hwnd, -16, style | 0x20000 | 0x80000)  # WS_MINIMIZEBOX | WS_SYSMENU
        root.withdraw()                                             # re-show so the taskbar notices
        if show:
            root.after(10, lambda: reveal(root))
        return True
    except Exception:
        try:
            root.overrideredirect(False)
        except Exception:
            pass
        return False


def frameless_dialog(win) -> None:
    """A small borderless window (the app's own dialogs). Call before the window is shown."""
    try:
        win.overrideredirect(True)
    except Exception:
        pass


def _box(win) -> tuple[int, int, int, int]:
    """width, height, x, y of a window, from its geometry string (works for borderless windows too)."""
    import re
    w, h, x, y = re.match(r"(\d+)x(\d+)\+?(-?\d+)\+?(-?\d+)", win.geometry()).groups()
    return int(w), int(h), int(x), int(y)


def bind_drag(widget, win, part: int = CAPTION, enabled=lambda: True) -> None:
    """Holding the mouse on `widget` moves the window (CAPTION) or resizes it from that edge.

    The app follows the mouse itself. Handing the job to Windows (WM_NCLBUTTONDOWN) either crashed
    Python (sent from a Tk callback) or did nothing (posted), so this does not rely on it.
    """
    start: dict = {}

    def press(e):
        start.clear()
        if enabled():
            start.update(px=e.x_root, py=e.y_root, box=_box(win))

    def motion(e):
        if not start:
            return
        w, h, x, y = start["box"]
        dx, dy = e.x_root - start["px"], e.y_root - start["py"]
        if part == CAPTION:
            win.geometry(f"+{x + dx}+{y + dy}")
            return
        min_w, min_h = win.minsize()
        if part in (RIGHT, BOTTOMRIGHT):
            w = max(min_w, w + dx)
        if part in (BOTTOM, BOTTOMLEFT, BOTTOMRIGHT):
            h = max(min_h, h + dy)
        if part in (LEFT, BOTTOMLEFT):
            new_w = max(min_w, w - dx)
            x, w = x + (w - new_w), new_w
        if part == TOP:
            new_h = max(min_h, h - dy)
            y, h = y + (h - new_h), new_h
        win.geometry(f"{w}x{h}+{x}+{y}")

    widget.bind("<ButtonPress-1>", press, add="+")
    widget.bind("<B1-Motion>", motion, add="+")
    widget.bind("<ButtonRelease-1>", lambda e: start.clear(), add="+")


def move_to(win, x: int, y: int) -> None:
    """Put a window's top-left corner at a screen position (for the app's own dialogs)."""
    win.geometry(f"+{x}+{y}")
    if not WINDOWS:
        return
    try:
        import ctypes
        win.update_idletasks()
        ctypes.windll.user32.SetWindowPos(_hwnd(win), 0, int(x), int(y), 0, 0, 0x0001 | 0x0004 | 0x0010)
    except Exception:
        pass


def minimise(win) -> None:
    if not WINDOWS:
        win.iconify()
        return
    try:
        import ctypes
        ctypes.windll.user32.ShowWindow(_hwnd(win), 6)  # SW_MINIMIZE
    except Exception:
        pass


def activate(win) -> None:
    """Make a window the one the keyboard types into (so Enter and Esc reach the app's dialogs)."""
    try:
        win.lift()
        win.focus_force()
        if WINDOWS:
            import ctypes
            ctypes.windll.user32.SetForegroundWindow(_hwnd(win))
    except Exception:
        pass


def is_active(win) -> bool:
    if not WINDOWS:
        return True
    try:
        import ctypes
        return ctypes.windll.user32.GetForegroundWindow() == _hwnd(win)
    except Exception:
        return False


def restore(win) -> None:
    """Bring a minimised window back (what clicking its taskbar button does)."""
    if not WINDOWS:
        win.deiconify()
        return
    try:
        import ctypes
        ctypes.windll.user32.ShowWindow(_hwnd(win), 9)  # SW_RESTORE
    except Exception:
        pass


def work_area(win) -> tuple[int, int, int, int] | None:
    """x, y, width, height of the screen the window is on, without the taskbar."""
    if not WINDOWS:
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                        ("dwFlags", wintypes.DWORD)]

        user32 = ctypes.windll.user32
        user32.MonitorFromWindow.restype = wintypes.HANDLE
        user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
        mon = user32.MonitorFromWindow(wintypes.HWND(_hwnd(win)), 2)  # MONITOR_DEFAULTTONEAREST
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if not user32.GetMonitorInfoW(mon, ctypes.byref(info)):
            return None
        r = info.rcWork
        return r.left, r.top, r.right - r.left, r.bottom - r.top
    except Exception:
        return None


class Frame:
    """Remembers whether the main window is maximised, and switches between the two."""

    def __init__(self, root):
        self.root = root
        self.maximised = False
        self.normal = ""

    def toggle(self) -> None:
        if self.maximised:
            self.root.geometry(self.normal)
            self.maximised = False
            round_corners(self.root, True)
            return
        area = work_area(self.root)
        if area is None:
            area = (0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight())
        self.normal = self.root.geometry()
        self.root.geometry(f"{area[2]}x{area[3]}+{area[0]}+{area[1]}")
        self.maximised = True
        round_corners(self.root, False)

    def geometry(self) -> str:
        """The window's size and place when not maximised (what to remember for next time)."""
        return self.normal if self.maximised else self.root.geometry()
