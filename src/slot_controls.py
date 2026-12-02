"""Pointer input for embedded live video (Win32 video has its own child window)."""
import ctypes
import os
from ctypes import wintypes


class SlotPress:
    """A click must start and finish over the video, without becoming a drag."""

    def __init__(self):
        self.down = None
        self.origin = None

    def sample(self, down, over, point, drag):
        if down and self.down is False:
            self.origin = point if over else None
        origin = self.origin
        if origin is not None and (not over or any(abs(a - b) >= n for a, b, n in zip(point, origin, drag))):
            self.origin = None
        clicked = not down and self.down is True and self.origin is not None
        if not down:
            self.origin = None
        self.down = down
        return clicked


class NativePointer:
    """Read the primary button only while Zono's inline video is visible."""

    def __init__(self):
        if os.name != "nt":
            raise OSError("Win32 pointer unavailable")
        u = ctypes.WinDLL("user32")
        self.get_cursor = u.GetCursorPos
        self.get_cursor.argtypes, self.get_cursor.restype = [ctypes.POINTER(wintypes.POINT)], wintypes.BOOL
        self.hit = u.WindowFromPoint
        self.hit.argtypes, self.hit.restype = [wintypes.POINT], wintypes.HWND
        self.ancestor = u.GetAncestor
        self.ancestor.argtypes, self.ancestor.restype = [wintypes.HWND, wintypes.UINT], wintypes.HWND
        self.is_child = u.IsChild
        self.is_child.argtypes, self.is_child.restype = [wintypes.HWND, wintypes.HWND], wintypes.BOOL
        self.foreground = u.GetForegroundWindow
        self.foreground.argtypes, self.foreground.restype = [], wintypes.HWND
        self.key = u.GetAsyncKeyState
        self.key.argtypes, self.key.restype = [ctypes.c_int], ctypes.c_short
        self.metric = u.GetSystemMetrics
        self.metric.argtypes, self.metric.restype = [ctypes.c_int], ctypes.c_int
        u.GetDoubleClickTime.argtypes, u.GetDoubleClickTime.restype = [], wintypes.UINT
        self.double_ms = u.GetDoubleClickTime()
        self.double_dist = tuple(max(2, self.metric(n) // 2) for n in (36, 37))
        self.drag = tuple(max(2, self.metric(n)) for n in (68, 69))

    def sample(self, stage, overlay):
        point = wintypes.POINT()
        if not self.get_cursor(ctypes.byref(point)) or self.foreground() != self.ancestor(stage, 3):
            return False, False, (0, 0)
        hit = self.hit(point)
        overlay_root = self.ancestor(overlay, 2) if overlay else None
        over = bool(hit and (hit == stage or self.is_child(stage, hit)
                             or overlay_root and (hit == overlay_root or self.is_child(overlay_root, hit))))
        down = bool(self.key(2 if self.metric(23) else 1) & 0x8000)
        return down, over, (point.x, point.y)
