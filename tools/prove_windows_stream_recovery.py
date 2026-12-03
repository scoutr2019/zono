"""Windows real-VLC proof: drop a synthetic localhost live feed and restore it."""
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def generate(path):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=160x96:rate=15", "-t", "165", "-c:v", "mpeg2video", "-g", "15",
                    "-bf", "0", "-b:v", "110k", "-muxrate", "230k", "-f", "mpegts", str(path)],
                   check=True, timeout=30)
    return path.read_bytes()


def feed(payload):
    cutoff = threading.Event()
    severed = threading.Event()
    served = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            if cutoff.is_set():
                self.send_error(503)
                return
            served.append(time.monotonic())
            self.send_response(200)
            self.send_header("Content-Type", "video/mp2t")
            self.end_headers()
            try:
                for offset in range(0, len(payload), 188 * 7):
                    if cutoff.is_set():
                        self.connection.shutdown(socket.SHUT_RDWR)
                        severed.set()
                        break
                    self.wfile.write(payload[offset:offset + 188 * 7])
                    self.wfile.flush()
                    time.sleep(.045)
            except OSError:
                if cutoff.is_set():
                    severed.set()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    return server, cutoff, severed, served


def proof(folder):
    os.environ["LOCALAPPDATA"] = str(folder)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    import tkinter as tk
    from app import Zono, configure_scale
    from i18n import T
    import ui
    import catalogue as data

    owned = folder / "Zono"
    owned.mkdir()
    (owned / "install.json").write_text('{"share": false}', encoding="utf-8")
    payload = generate(folder / "test.ts")
    server, cutoff, severed, served = feed(payload)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = tk.Tk()
    root.geometry("1000x700+40+40")
    configure_scale(root)
    z = Zono(root, data.load_profiles())
    z.preferences.update(reconnect=True, buffer_ms=500, live_buffer_min_v2=0, hw_decode=False)
    item = {"id": "test-live", "title": "Synthetic local stream", "kind": "live",
            "url": f"http://127.0.0.1:{server.server_port}/sample.ts", "image": ""}
    z.preferences["last_channel"] = item["id"]
    metrics = []
    previous = time.monotonic()

    def heartbeat():
        nonlocal previous
        now = time.monotonic()
        metrics.append((now - previous) * 1000)
        previous = now
        root.after(25, heartbeat)

    def await_state(check, seconds, failure):
        limit = time.monotonic() + seconds
        while time.monotonic() < limit:
            root.update()
            if check():
                return
            time.sleep(.01)
        state = z.engine.media_player_get_state(z.engine.player)
        raise AssertionError(f"{failure}: VLC state={state}, requests={len(served)}, retries={z.session['retries']}")

    def playing():
        return (z.engine.media_player_get_state(z.engine.player) == 3
                and z.engine.media_player_get_time(z.engine.player) > 400)

    try:
        z.open_player(item, [item])
        assert z.session and z.engine, "Zono did not open the real VLC stream"
        await_state(playing, 18, "No playback before interruption")
        print("PASS real VLC began playing the local transport stream", flush=True)
        previous = time.monotonic()
        root.after(25, heartbeat)
        for attempt in range(3):
            manual = attempt in (1, 2)
            z.preferences["reconnect"] = attempt != 2
            severed.clear()
            cutoff.set()
            await_state(severed.is_set, 5, "The active HTTP connection did not drop")
            prior = len(served)
            await_state(lambda: z.session.get("failed"), 15, "Zono did not detect the interruption")

            def visible_retry():
                return next((w for w in ui.descendants(z.player_view)
                             if isinstance(w, ui.Pill) and w.opts["text"] == T("Nu opnieuw proberen")
                             and w.winfo_ismapped()), None)

            await_state(lambda: visible_retry() is not None, 2, "Retry action was not visible")
            cutoff.clear()
            if manual:
                visible_retry().fire()
            await_state(lambda: len(served) > prior and playing(), 18, "VLC did not resume after restoring the feed")
            resumed = z.engine.media_player_get_time(z.engine.player)
            await_state(lambda: z.engine.media_player_get_time(z.engine.player) > resumed + 500,
                        6, "Playback timestamp did not move after reconnect")
            await_state(lambda: visible_retry() is None, 3, "Retry action did not clear after recovery")
            print(f"PASS interruption {attempt + 1} recovered ({'manual' if manual else 'automatic'}); "
                  f"HTTP requests={len(served)}", flush=True)

        started = z.engine.media_player_get_time(z.engine.player)
        for seconds in (30, 60, 90, 120):
            await_state(lambda: z.engine.media_player_get_time(z.engine.player) >= started + seconds * 1000,
                        40, f"Playback did not continue for {seconds} seconds")
        assert metrics and max(metrics) < 1500, f"UI heartbeat stalled for {max(metrics):.0f} ms"
        print(f"PASS 120 seconds of playback after 3 interruptions, max UI heartbeat gap={max(metrics):.0f} ms",
              flush=True)
    finally:
        if z.engine:
            z.stop_playback()
        root.destroy()
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    if os.name != "nt":
        raise RuntimeError("Run on a Windows runner")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        proof(Path(directory))
