"""Opt-in Windows proof for real VLC and inline Live TV controls.

Uses a generated, seekable video, not an IPTV account or network source.
On a noninteractive runner it reports the precise pointer coverage omitted.
"""
import ctypes
import io
import os
import struct
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

from PIL import Image, ImageDraw


def chunk(kind, payload):
    return kind + struct.pack("<I", len(payload)) + payload + (b"\x00" if len(payload) % 2 else b"")


def avi(path):
    # MJPEG in a minimal indexed AVI; no external encoder needed on the runner.
    w, h, fps, seconds = 320, 180, 15, 30
    frames = []
    for phase in range(fps):
        image = Image.new("RGB", (w, h), (32 + 12 * phase, 60, 106))
        ImageDraw.Draw(image).rectangle((12 + phase * 15, 62, 33 + phase * 15, 118), fill="white")
        data = io.BytesIO()
        image.save(data, format="JPEG")
        frames.append(data.getvalue())
    biggest = max(map(len, frames))
    count = fps * seconds
    header = struct.pack("<14I", 1_000_000 // fps, biggest * fps, 0, 0x10,
                         count, 0, 1, biggest, w, h, 0, 0, 0, 0)
    stream = struct.pack("<4s4sIHHIIIIIIIIhhhh", b"vids", b"MJPG", 0, 0, 0,
                         0, 1, fps, 0, count, biggest, 0xFFFFFFFF, 0, 0, 0, w, h)
    bitmap = struct.pack("<IiiHH4sIiiII", 40, w, h, 1, 24, b"MJPG", w * h * 3, 0, 0, 0, 0)
    headers = chunk(b"LIST", b"hdrl" + chunk(b"avih", header) +
                    chunk(b"LIST", b"strl" + chunk(b"strh", stream) + chunk(b"strf", bitmap)))
    movie, index = bytearray(b"movi"), bytearray()
    for payload in frames * seconds:
        index += struct.pack("<4sIII", b"00dc", 0x10, len(movie), len(payload))
        movie += chunk(b"00dc", payload)
    path.write_bytes(chunk(b"RIFF", b"AVI " + headers + chunk(b"LIST", movie) + chunk(b"idx1", index)))


def wait(root, check, seconds=4):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        root.update()
        if check():
            return True
        time.sleep(0.005)
    return False


def main():
    if os.name != "nt":
        raise RuntimeError("This proof requires Windows")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    import tkinter as tk
    from app import Zono, configure_scale
    from player import Player

    root = tk.Tk()
    root.title("Zono inline VLC proof (synthetic media)")
    root.geometry("660x430+80+80")
    configure_scale(root)
    z = Zono.__new__(Zono)
    z.root = z.main = root
    z.listeners = {}
    z.picker = z.sheet_close = z.trailer_view = z.multiview = z.player_view = None
    z.place_job = None
    z.stage_mode = "slot"
    z.session = {"live": True, "buffer": None, "state": 1}
    z.stage_target = tk.Frame(root, bg="black")
    z.stage_target.place(x=20, y=20, width=580, height=350)
    z.build_stage()
    user32 = ctypes.WinDLL("user32")
    hwnd = wintypes.HWND
    child = ctypes.WINFUNCTYPE(wintypes.BOOL, hwnd, wintypes.LPARAM)
    user32.EnumChildWindows.argtypes = [hwnd, child, wintypes.LPARAM]
    user32.EnumChildWindows.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [hwnd]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    user32.SetCursorPos.restype = wintypes.BOOL
    user32.mouse_event.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t]
    user32.mouse_event.restype = None

    def state():
        value = z.engine.media_player_get_state(z.engine.player)
        z.session["state"] = value
        return value

    def vout():
        function = z.engine.dll.libvlc_media_player_has_vout
        function.argtypes, function.restype = [ctypes.c_void_p], ctypes.c_uint
        return function(z.engine.player)

    def viewport_child():
        handles = []

        @child
        def add(handle, _):
            handles.append(handle)
            return True

        user32.EnumChildWindows(z.stage.winfo_id(), add, 0)
        return handles

    def press():
        user32.mouse_event(0x0002, 0, 0, 0, 0)
        try:
            assert wait(root, lambda: z.slot_press.down is True, 0.6), "Native poll did not see the mouse press"
        finally:
            user32.mouse_event(0x0004, 0, 0, 0, 0)
        assert wait(root, lambda: z.slot_press.down is False, 0.6), "Native poll did not see the mouse release"

    z.engine = None
    original = wintypes.POINT()
    try:
        with tempfile.TemporaryDirectory() as folder:
            media = Path(folder) / "stage-proof.avi"
            avi(media)
            root.update()
            z.place_stage()
            root.update()
            z.engine = Player(z.stage.winfo_id())
            z.engine.open(media.as_uri(), (":no-audio", ":avcodec-hw=none"))
            assert wait(root, lambda: state() == 3 and z.engine.media_player_get_time(z.engine.player) > 250, 12), "VLC did not play"
            assert wait(root, lambda: vout() and viewport_child(), 8), "VLC did not create an embedded video output/child HWND"
            print(f"PASS real VLC playback and embedded Win32 child: vout={vout()}, children={len(viewport_child())}", flush=True)

            native = z.slot_native
            assert native is not None, "Windows native pointer bridge not initialized"
            native.get_cursor(ctypes.byref(original))
            root.focus_force()
            foreground = native.ancestor(z.stage.winfo_id(), 3)
            user32.SetForegroundWindow(foreground)
            x, y = z.stage.winfo_rootx() + 55, z.stage.winfo_rooty() + 55
            user32.SetCursorPos(x, y)
            desktop = wait(root, lambda: native.foreground() == foreground and native.sample(z.stage.winfo_id(), 0)[1], 3)
            if desktop:
                assert wait(root, lambda: z.slot_overlay_shown and z.slot_button.opts["icon"] == "pause"), "Hover did not show Pause"
                press()
                assert wait(root, lambda: state() == 4), "Mouse click did not pause real VLC"
                assert wait(root, lambda: z.slot_button.opts["icon"] == "play"), "Overlay did not change to Play"
                center_x = z.slot_overlay.winfo_rootx() + z.slot_overlay.winfo_width() // 2
                center_y = z.slot_overlay.winfo_rooty() + z.slot_overlay.winfo_height() // 2
                user32.SetCursorPos(center_x, center_y)
                assert wait(root, lambda: native.sample(z.stage.winfo_id(), z.slot_overlay.winfo_id())[1]), "Overlay blocked native hit testing"
                press()
                assert wait(root, lambda: state() == 3), "Overlay click did not resume real VLC"
                user32.SetCursorPos(root.winfo_rootx() + 635, root.winfo_rooty() + 400)
                assert wait(root, lambda: not z.slot_overlay_shown), "Mouse leave did not hide the overlay"
                print("PASS OS-generated hover, surface pause, overlay resume and mouse-leave with real VLC", flush=True)
            else:
                print("POINTER NOT VERIFIED: runner did not expose a foreground, hit-testable window", flush=True)
                z.slot_click_at((x, y))
                assert wait(root, lambda: state() == 4), "Inline control handler did not pause real VLC"
                z.slot_click_at((x, y))
                assert wait(root, lambda: state() == 3), "Inline control handler did not resume real VLC"
                print("PASS inline click handler pauses/resumes real VLC; no OS-generated mouse coverage", flush=True)
            z.engine.close()
            z.engine = None
    finally:
        z.stop_slot_controls()
        if z.engine is not None:
            z.engine.close()
        if original.x or original.y:
            user32.SetCursorPos(original.x, original.y)
        root.destroy()


if __name__ == "__main__":
    main()
