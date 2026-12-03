"""Optional Win32 play/pause hotkey while the player is active.

Win32 owns the registration on a private thread. Only the application's UI
thread may handle playback, so the caller supplies its thread-safe dispatcher.
"""
import ctypes
from ctypes import wintypes
import os
import threading

WM_HOTKEY = 0x0312
VK_MEDIA_PLAY_PAUSE = 0xB3
MOD_NOREPEAT = 0x4000
PM_REMOVE = 1
HOTKEY_ID = 1


class Win32Hotkey:
    def __init__(self):
        api = ctypes.WinDLL("user32", use_last_error=True)
        self.register = api.RegisterHotKey
        self.register.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT)
        self.register.restype = wintypes.BOOL
        self.unregister = api.UnregisterHotKey
        self.unregister.argtypes = (wintypes.HWND, ctypes.c_int)
        self.unregister.restype = wintypes.BOOL
        self.peek = api.PeekMessageW
        self.peek.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT,
                              wintypes.UINT, wintypes.UINT)
        self.peek.restype = wintypes.BOOL
        self.message = wintypes.MSG()

    def acquire(self):
        return bool(self.register(None, HOTKEY_ID, MOD_NOREPEAT, VK_MEDIA_PLAY_PAUSE))

    def release(self):
        self.unregister(None, HOTKEY_ID)

    def pressed(self):
        while self.peek(ctypes.byref(self.message), None, WM_HOTKEY, WM_HOTKEY, PM_REMOVE):
            if self.message.wParam == HOTKEY_ID:
                return True
        return False


class MediaKeys:
    def __init__(self, dispatch, toggle_pause, *, native_factory=None):
        self._native_factory = native_factory or (Win32Hotkey if os.name == "nt" else None)
        self._dispatch = dispatch
        self._toggle_pause = toggle_pause
        self._lock = threading.Condition()
        self._session = None
        self._thread = None
        self._closed = False

    def set_playback(self, session):
        """Pass the currently playing or paused session; None hands the key back to Windows."""
        if self._native_factory is None:
            return
        with self._lock:
            if self._closed or self._session is session:
                return
            self._session = session
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="zono-media-keys", daemon=True)
                self._thread.start()
            self._lock.notify()

    def close(self):
        with self._lock:
            self._closed = True
            self._session = None
            self._lock.notify()

    def _deliver(self, session):
        with self._lock:
            if self._closed or self._session is not session:
                return
        self._toggle_pause()

    def _run(self):
        registered = False
        attempted = None
        try:
            native = self._native_factory()
            while True:
                with self._lock:
                    if self._closed:
                        return
                    active = self._session
                    if active is not attempted:
                        attempted = active
                        if active is None:
                            if registered:
                                native.release()
                                registered = False
                            while native.pressed():
                                pass
                        elif not registered:
                            # If a different application owns the key, don't steal it or retry in a loop.
                            registered = native.acquire()
                    if not registered:
                        self._lock.wait()
                        continue
                while native.pressed():
                    self._dispatch(lambda active=active: self._deliver(active))
                with self._lock:
                    if self._closed or self._session is not active:
                        continue
                    self._lock.wait(timeout=0.05)
        except (AttributeError, OSError):
            # Keys are optional: restricted Windows sessions may not expose user32.
            pass
        finally:
            if registered:
                native.release()
