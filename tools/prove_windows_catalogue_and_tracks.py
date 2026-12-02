"""Release practice with 56,000 generated titles and two real multitrack episodes."""
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def generate(folder, languages, name):
    subs = folder / "test.srt"
    subs.write_text("1\n00:00:00,800 --> 00:01:50,000\nGenerated Zono test\n", encoding="utf-8")
    clip = folder / f"{name}.mkv"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=160x96:rate=12", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100",
                    "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=44100", "-i", str(subs),
                    "-map", "0:v", "-map", "1:a", "-map", "2:a", "-map", "3:s",
                    "-metadata:s:a:0", f"language={languages[0]}", "-metadata:s:a:1", f"language={languages[1]}",
                    "-metadata:s:s:0", "language=nld",
                    "-disposition:a:0", "default" if languages[0] == "nld" else "0",
                    "-disposition:a:1", "default" if languages[1] == "nld" else "0",
                    "-disposition:s:0", "0", "-c:v", "mpeg2video", "-c:a", "mp2", "-c:s", "srt",
                    "-t", "125", str(clip)], check=True, timeout=60)
    return clip


def proof(folder):
    os.environ["LOCALAPPDATA"] = str(folder)
    repo = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(repo / "src"), str(repo)]
    # Don't import package tests: its initializer redirects app data.
    sys.path.insert(0, str(repo / "tests"))
    import tkinter as tk
    from fakes import library
    from app import Zono, configure_scale
    from i18n import T
    import catalogue as data
    import series_tracks
    import ui

    owned = folder / "Zono"
    owned.mkdir()
    (owned / "install.json").write_text('{"share": false}', encoding="utf-8")
    first = generate(folder, ("nld", "eng"), "episode1")
    second = generate(folder, ("eng", "nld"), "episode2")
    root = tk.Tk()
    root.geometry("1280x800+20+20")
    configure_scale(root)
    z = Zono(root, data.load_profiles())

    def pump(until, timeout, failure):
        limit = time.monotonic() + timeout
        while time.monotonic() < limit:
            root.update()
            if until():
                return
            time.sleep(.007)
        raise AssertionError(failure)

    def settle(seconds):
        limit = time.monotonic() + seconds
        pump(lambda: time.monotonic() >= limit, seconds + 5, "Tk stopped processing events")

    try:
        fixture = library(56000)
        assert len(fixture) == 56000
        # The catalogue is intentionally local. Empty image URLs exercise Zono's fallback poster rendering.
        z.set_library(fixture)
        real_card = z.card
        built = []

        def observed(parent, item, *args, **kwargs):
            built.append(item["id"])
            return real_card(parent, item, *args, **kwargs)

        z.card = observed
        more_prefix = T("Meer tonen  ·  nog {}").split("{}", 1)[0].strip()
        assert more_prefix, "Translated pagination label has no prefix"
        for tab in ("movie", "series"):
            built.clear()
            z.select(tab)
            pump(lambda: len(built) >= 24, 6, f"{tab}: first page did not render")
            assert len(built) == 24
            samples = []
            last = time.monotonic()

            def beat():
                nonlocal last
                now = time.monotonic()
                samples.append((now - last) * 1000)
                last = now

            for batch in range(1, 7):
                for _ in range(12):
                    z.canvas.yview_scroll(10, "units")
                    root.update()
                    beat()
                    time.sleep(.006)
                    z.canvas.yview_scroll(-8, "units")
                    root.update()
                    beat()
                assert len(built) == batch * 24, "Scrolling unexpectedly constructed more cards"
                buttons = [w for w in ui.descendants(z.content)
                           if isinstance(w, ui.Pill) and w.opts["text"].startswith(more_prefix)]
                assert len(buttons) == 1, f"{tab}: expected one {more_prefix!r} button; found {len(buttons)}"
                button = buttons[0]
                z.canvas.yview_moveto(1)
                root.update()
                beat()
                button.fire()
                deadline = time.monotonic() + 8
                while len(built) < (batch + 1) * 24 and time.monotonic() < deadline:
                    root.update()
                    beat()
                    time.sleep(.006)
                assert len(built) == (batch + 1) * 24
            assert len(set(built)) == len(built)
            p95 = statistics.quantiles(samples, n=20)[18]
            longest = max(samples)
            assert longest < 1000 and p95 < 180, f"{tab}: max UI gap {longest:.0f} ms, p95 {p95:.0f} ms"
            print(f"PASS {tab}: {len(fixture)} titles, {len(built)} rendered cards, "
                  f"p95 UI gap {p95:.0f} ms, max {longest:.0f} ms", flush=True)

        z.card = real_card
        z.select("home")
        z.preferences.update(reconnect=True, buffer_ms=500, hw_decode=False)
        z.source = {"server": "http://127.0.0.1:9", "user": "test"}
        common = {"kind": "movie", "series": "Generated series", "series_sid": "300", "group": "Seizoen 1",
                  "image": "", "url": ""}
        episodes = [dict(common, id=f"episode{index}", title=f"Episode {index}", file=str(path))
                    for index, path in enumerate((first, second), 1)]
        z.open_player(episodes[0], episodes)
        assert z.session and z.engine, "First episode did not open"
        pump(lambda: z.engine.media_player_get_state(z.engine.player) == 3 and
             len([track for track, _ in z.engine.tracks("audio") if track >= 0]) == 2, 15, "VLC did not expose audio")
        initial = z.engine.tracks("audio")
        pump(lambda: any(track >= 0 for track, _ in z.engine.tracks("subtitles")),
             5, "VLC did not expose the built-in subtitle")
        target = next((track for track, label in initial if "english" in label.casefold()), None)
        assert target is not None, f"Could not identify English in {initial!r}"
        confirmed = []
        z.choose_playback_track("audio", target, confirmed.append)
        pump(lambda: confirmed, 5, "VLC did not confirm the user's track choice")
        assert confirmed == [True]
        identity = series_tracks.series_key(z.source, episodes[0])
        choice = z.series_track_choices[identity]["audio"]
        embedded, = [track for track, _ in z.engine.tracks("subtitles") if track >= 0]
        subtitle_confirmation = []
        z.choose_playback_track("subtitles", embedded, subtitle_confirmation.append)
        pump(lambda: subtitle_confirmation, 5, "VLC did not confirm enabling the built-in subtitle")
        assert subtitle_confirmation == [True]
        subtitle_choice = z.series_track_choices[identity]["subtitles"]
        print(f"PASS first episode audio tracks {initial!r}; selected {target}", flush=True)

        z.open_player(episodes[1], episodes)
        def restored():
            available = z.engine.tracks("audio")
            match = series_tracks.match("audio", available, choice)
            subtitle = series_tracks.match("subtitles", z.engine.tracks("subtitles"), subtitle_choice)
            return (match is not None and match != target and z.engine.current_track("audio") == match
                    and subtitle is not None and z.engine.current_track("subtitles") == subtitle)

        pump(restored, 20, "VLC did not restore audio across changed track IDs and the built-in subtitle")
        print(f"PASS changed track IDs: {z.engine.tracks('audio')!r}; current {z.engine.current_track('audio')}", flush=True)

        start = z.engine.media_player_get_time(z.engine.player)
        for seconds in (15, 30, 45, 60, 75, 90):
            pump(lambda: z.engine.media_player_get_time(z.engine.player) >= start + seconds * 1000,
                 20, f"Playback did not progress to {seconds} seconds")
            assert restored(), "Audio selection changed during playback"
        print("PASS real VLC played the second episode for at least 90 seconds", flush=True)
        settle(.2)
        log = data.LOG.read_text(encoding="utf-8") if data.LOG.exists() else ""
        assert "Traceback" not in log, log
    finally:
        if z.engine:
            z.stop_playback()
            z.engine.close()
        root.destroy()


if __name__ == "__main__":
    if os.name != "nt" or os.getenv("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Run on a disposable GitHub Actions Windows runner")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        proof(Path(directory))
