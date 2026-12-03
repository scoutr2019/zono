"""Opt-in Windows desktop proof: real VLC, real Win32 media key, foreign foreground PID.

Run on a disposable, interactive Windows CI runner with Pillow and the packaged
VLC runtime available in src/video. No provider, hardware, or audio device needed.
Do not run on a desktop where someone could be using the keyboard.
"""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from prove_inline_live_vlc import avi, wait

OTHER_WINDOW = r"""
import ctypes
import os
import tkinter as tk
from ctypes import wintypes

root = tk.Tk()
root.title("Zono media-key proof: separate foreground window")
root.geometry("360x120+150+100")
root.attributes("-topmost", True)
root.update_idletasks()
user = ctypes.WinDLL("user32")
user.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
user.GetAncestor.restype = wintypes.HWND
user.SetForegroundWindow.argtypes = (wintypes.HWND,)
user.SetForegroundWindow.restype = wintypes.BOOL
user.SetForegroundWindow(user.GetAncestor(root.winfo_id(), 2))
root.focus_force()
print(os.getpid(), flush=True)
root.mainloop()
"""


def proof(folder):
    os.environ["LOCALAPPDATA"] = str(folder)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    import tkinter as tk
    from app import Zono, configure_scale
    import catalogue as data
    from windows_media_keys import VK_MEDIA_PLAY_PAUSE, Win32Hotkey

    state_dir = folder / "Zono"
    state_dir.mkdir()
    (state_dir / "install.json").write_text('{"share": false}', encoding="utf-8")
    clip = folder / "synthetic.avi"
    avi(clip)

    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetForegroundWindow.argtypes = ()
    user.GetForegroundWindow.restype = wintypes.HWND
    user.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user.GetWindowThreadProcessId.restype = wintypes.DWORD
    user.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
    user.GetAncestor.restype = wintypes.HWND
    user.SetForegroundWindow.argtypes = (wintypes.HWND,)
    user.SetForegroundWindow.restype = wintypes.BOOL
    user.AllowSetForegroundWindow.argtypes = (wintypes.DWORD,)
    user.AllowSetForegroundWindow.restype = wintypes.BOOL
    user.keybd_event.argtypes = (wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t)
    user.keybd_event.restype = None

    def foreground_pid():
        window = user.GetForegroundWindow()
        pid = wintypes.DWORD()
        if window:
            user.GetWindowThreadProcessId(window, ctypes.byref(pid))
        return pid.value

    def send_media_key():
        assert foreground_pid() == other.pid, "Other process lost focus; hotkey proof is inconclusive"
        user.keybd_event(VK_MEDIA_PLAY_PAUSE, 0, 0, 0)
        user.keybd_event(VK_MEDIA_PLAY_PAUSE, 0, 2, 0)  # KEYEVENTF_KEYUP

    root = tk.Tk()
    root.geometry("1000x700+40+40")
    configure_scale(root)
    zono = Zono(root, data.load_profiles())
    zono.preferences.update(hw_decode=False)
    other = None
    try:
        # Keep test video and app state completely local.
        item = {"id": "test-key", "title": "Synthetic media", "kind": "movie",
                "file": str(clip), "url": "", "image": "", "group": "Test"}
        zono.open_player(item, [item])
        assert zono.engine and zono.session, "Zono did not open the synthetic video"
        engine = zono.engine

        def state():
            return engine.media_player_get_state(engine.player)

        assert wait(root, lambda: state() == 3 and zono.session.get("state") == 3, 10), "VLC did not start"
        root.update_idletasks()
        user.SetForegroundWindow(user.GetAncestor(root.winfo_id(), 2))
        root.focus_force()
        assert wait(root, lambda: foreground_pid() == os.getpid(), 3), "Runner did not grant a foreground desktop"

        # Ensure the launcher process grants the child permission before it asks for focus.
        go = folder / "focus-child"
        starter = ("from pathlib import Path\nimport time\n"
                   f"ready = Path({str(go)!r})\n"
                   "end = time.monotonic() + 8\n"
                   "while not ready.exists() and time.monotonic() < end:\n"
                   "    time.sleep(.02)\n"
                   "if not ready.exists(): raise SystemExit(2)\n")
        other = subprocess.Popen([sys.executable, "-c", starter + OTHER_WINDOW], stdout=subprocess.DEVNULL)
        user.AllowSetForegroundWindow(other.pid)
        go.touch()
        assert wait(root, lambda: foreground_pid() == other.pid, 6), (
            "Runner cannot foreground the separate test process; no background media-key coverage"
        )

        send_media_key()
        assert wait(root, lambda: state() == 4, 4), "Background media key did not pause Zono"
        assert foreground_pid() == other.pid, "Zono took focus instead of handling the hotkey in background"
        send_media_key()
        assert wait(root, lambda: state() == 3, 4), "Second background media key did not resume Zono"
        assert foreground_pid() == other.pid, "Zono took focus while resuming"

        zono.stop_playback()
        key = Win32Hotkey()
        assert wait(root, key.acquire, 4), "Zono did not release Play/Pause on stop"
        key.release()
        print("PASS actual Windows Play/Pause paused and resumed real VLC with a different process focused, "
              "then Zono released the key after stop", flush=True)
    finally:
        if other is not None:
            other.terminate()
            other.wait(timeout=5)
        zono.media_keys.close()
        if zono.engine:
            zono.stop_playback()
            zono.engine.close()
        root.destroy()


if __name__ == "__main__":
    if os.name != "nt" or os.getenv("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Run on a disposable Windows GitHub Actions runner")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        proof(Path(directory))
