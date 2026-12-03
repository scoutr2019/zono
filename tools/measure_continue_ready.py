"""Measure launch to a real Continue Watching card click, against the v2.6.0 source.

Use the same Windows runner, Python, canvas scale, catalogue and profile for both versions:
    python tools/measure_continue_ready.py path/to/zono-v2.6.0 path/to/candidate
This comparison includes Python startup and a warmed OS file cache, not EXE extraction time.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

PREFIX = "CONTINUE_READY_MS="
ITEM_ID = "m0"


def fixture(folder, size):
    path = Path(__file__).resolve().parents[1] / "tests" / "fakes.py"
    spec = importlib.util.spec_from_file_location("benchmark_fakes", path)
    fakes = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fakes)
    items = fakes.library(size)
    assert len(items) == size
    watched = next(item for item in items if item["id"] == ITEM_ID)
    root = folder / "Zono"
    root.mkdir()
    content = {
        "profiles.json": {"profiles": [{"id": "main", "name": "Benchmark", "folder": "", "color": 0, "kids": False}],
                          "last": "main"},
        "library.json": {"revision": "bench", "library": items, "source": fakes.SOURCE, "favorites": {},
                         "progress": {ITEM_ID: {"item": watched, "time": 245, "duration": 5400, "updated": 1}}},
        "preferences.json": {"home_hero": "off", "home_layout": [["resume", True], ["welcome", False]],
                             "share_enabled": False, "startup": "home"},
        "install.json": {"share": False},
    }
    for name, value in content.items():
        (root / name).write_text(json.dumps(value), encoding="utf-8")


def child(src, started_ns):
    sys.path.insert(0, str(src / "src"))
    import tkinter as tk
    import app

    # Fixed window and scale, and a known detail response without contacting a remote service.
    app.size_window = lambda root: root.geometry("1280x800+20+20")
    if sys.platform != "win32":  # develop the harness under Xvfb; Windows still uses the real mutex
        app.claim_single_instance = lambda: True
        tk.Tk.iconbitmap = lambda *_, **__: None  # the production .ico is Windows-only
    app.data.details = lambda *_: ({}, [])
    splash = app.splash
    cover = None
    rail_to_click = None
    original_card = app.Zono.rail_card
    original_enter = app.Zono.enter_profile

    def observed_splash(root):
        nonlocal cover
        cover = splash(root)
        return cover

    def observed_card(self, rail, x, item, *args, **kwargs):
        nonlocal rail_to_click
        result = original_card(self, rail, x, item, *args, **kwargs)
        # Resume is the first row in this fixture and the hero and welcome sections are off.
        if self.tab == "home" and item["id"] == ITEM_ID and rail_to_click is None:
            rail_to_click = rail
        return result

    def observed_enter(self, *args, **kwargs):
        original_enter(self, *args, **kwargs)

        def click_when_visible():
            rail = rail_to_click
            if (rail is None or cover.winfo_exists() or not rail.winfo_ismapped() or
                    self.root.winfo_containing(rail.winfo_rootx() + 40, rail.winfo_rooty() + 40) != rail):
                self.root.after(5, click_when_visible)
                return
            # This exercises the card canvas tag binding, not a call to show_detail.
            rail.event_generate("<Motion>", x=40, y=40)
            rail.event_generate("<ButtonPress-1>", x=40, y=40)
            rail.event_generate("<ButtonRelease-1>", x=40, y=40)
            if not self.detail_item or self.detail_item.get("id") != ITEM_ID:
                raise RuntimeError("The visible Continue Watching card did not open its detail")
            print(f"{PREFIX}{(time.perf_counter_ns() - started_ns) / 1e6:.3f}", flush=True)
            self.root.after(25, self.root.destroy)

        self.root.after(5, click_when_visible)

    app.splash = observed_splash
    app.Zono.rail_card = observed_card
    app.Zono.enter_profile = observed_enter
    try:
        app.main()
    except tk.TclError as exc:
        raise RuntimeError(f"Tk startup failed: {exc}") from exc


def compare(baseline, candidate, repeats, size):
    here = Path(__file__).resolve()
    samples = {"baseline": [], "candidate": []}
    for index in range(repeats):
        order = [("baseline", baseline), ("candidate", candidate)]
        for label, src in order[::1 if index % 2 == 0 else -1]:
            with tempfile.TemporaryDirectory(prefix="zono-startup-proof-") as directory:
                folder = Path(directory)
                fixture(folder, size)
                bad = "http://127.0.0.1:9"
                env = dict(os.environ, LOCALAPPDATA=directory, APPDATA=directory, ZONO_LANGUAGE="nl",
                           ZONO_SYNC_API=bad, HTTP_PROXY=bad, HTTPS_PROXY=bad, ALL_PROXY=bad,
                           http_proxy=bad, https_proxy=bad, all_proxy=bad)
                result = subprocess.run([sys.executable, str(here), "--child", str(src), str(time.perf_counter_ns())],
                                        env=env, text=True, capture_output=True, timeout=40, check=False)
                lines = [line for line in result.stdout.splitlines() if line.startswith(PREFIX)]
                if result.returncode or len(lines) != 1:
                    log = folder / "Zono" / "zono.log"
                    raise RuntimeError(f"{label} failed to open Continue Watching: {result.stdout}\n{result.stderr}\n"
                                       f"{log.read_text(encoding='utf-8') if log.exists() else ''}")
                value = float(lines[0].removeprefix(PREFIX))
                samples[label].append(value)
                print(f"{label} sample {index + 1}, {size} titles: {value:.0f} ms", flush=True)
    b, c = (statistics.median(samples[label]) for label in ("baseline", "candidate"))
    print(f"CONTINUE_READY pairs={repeats} titles={size} baseline_ms={b:.1f} candidate_ms={c:.1f} "
          f"reduction_pct={(b - c) / b * 100:.2f}", flush=True)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--child":
        child(Path(sys.argv[2]), int(sys.argv[3]))
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("baseline", type=Path)
        parser.add_argument("candidate", type=Path)
        parser.add_argument("--repeats", type=int, default=5)
        parser.add_argument("--size", type=int, default=56000)
        args = parser.parse_args()
        if args.repeats < 1 or args.size < 10 or args.size % 10:
            parser.error("Use positive repetitions and a catalogue size divisible by 10")
        compare(args.baseline.resolve(), args.candidate.resolve(), args.repeats, args.size)
