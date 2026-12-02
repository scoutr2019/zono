"""Compare published and candidate Windows packages on the same fresh GitHub Actions runner.

"Cold" means Zono's extracted runtime is absent, not a cold Windows file cache.
"Warm" is the following launch with the same profile and extracted runtime.
"""
import ctypes
import importlib.util
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path


def fixture(root, size):
    path = Path(__file__).resolve().parents[1] / "tests" / "fakes.py"
    spec = importlib.util.spec_from_file_location("benchmark_fakes", path)
    fakes = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fakes)
    items = fakes.library(size)
    (root / "profiles.json").write_text(json.dumps({
        "profiles": [{"id": "main", "name": "Benchmark", "folder": "", "color": 0, "kids": False}],
        "last": "main",
    }), encoding="utf-8")
    (root / "library.json").write_text(json.dumps({
        "revision": "bench", "library": items, "source": fakes.SOURCE, "favorites": {}, "progress": {},
    }), encoding="utf-8")
    (root / "install.json").write_text('{"share": false}', encoding="utf-8")


def until(predicate, seconds, message):
    deadline = time.perf_counter() + seconds
    while time.perf_counter() < deadline:
        outcome = predicate()
        if outcome:
            return outcome
        time.sleep(0.025)
    raise RuntimeError(message)


def measure(root, count, label):
    user32 = ctypes.windll.user32
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowW.restype = wintypes.HWND
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    title = "Zono  ·  Benchmark"
    flag = root / "running.flag"
    trace = root / "start.log"
    trace.unlink(missing_ok=True)
    if flag.exists() or user32.FindWindowW(None, title):
        raise RuntimeError("The previous launch did not close cleanly")

    def ready():
        if not trace.exists():
            return False
        return "startpagina getekend" in trace.read_text(encoding="utf-8", errors="replace")

    started = time.perf_counter()
    launcher = subprocess.Popen([str(root / "Zono.exe")])
    try:
        until(ready, 55, "Zono did not draw the initial page")
        elapsed = (time.perf_counter() - started) * 1000
        log = trace.read_text(encoding="utf-8", errors="replace")
        if f"bibliotheek gelezen: {count} titels" not in log:
            raise RuntimeError(f"Synthetic catalogue did not load: {log}")
        print(f"STARTUP_BASELINE {label} titles={count} ready_ms={elapsed:.1f}", flush=True)
        hwnd = until(lambda: user32.FindWindowW(None, title), 8, "Zono window not found")
        if not user32.PostMessageW(hwnd, 0x0010, 0, 0):
            raise OSError("Could not request graceful close")
        until(lambda: not flag.exists() and not user32.FindWindowW(None, title), 12,
              "Zono did not close cleanly")
        # Give the closing process time to write health.json and release the app mutex.
        time.sleep(.65)
        return elapsed
    finally:
        if launcher.poll() is None:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(launcher.pid)],
                           capture_output=True, check=False)


def main(baseline, candidate, repeats=5, size=56000):
    if sys.platform != "win32" or os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Run only on a fresh Windows GitHub Actions runner")
    root = Path(os.environ["LOCALAPPDATA"]) / "Zono"
    root.mkdir(exist_ok=False)  # fail rather than touching any existing installation
    samples = {label: {"cold": [], "warm": []} for label in ("baseline", "candidate")}
    paths = {"baseline": Path(baseline).resolve(), "candidate": Path(candidate).resolve()}
    for index in range(repeats):
        order = ("baseline", "candidate") if index % 2 == 0 else ("candidate", "baseline")
        for version in order:
            shutil.rmtree(root)
            root.mkdir()
            shutil.copyfile(paths[version], root / "Zono.exe")
            fixture(root, size)
            count = len(json.loads((root / "library.json").read_text(encoding="utf-8"))["library"])
            if count != size:
                raise RuntimeError(f"Expected {size} titles, found {count}")
            for label in ("cold", "warm"):
                samples[version][label].append(measure(root, count, f"{version}/{label}"))
    for label in ("cold", "warm"):
        base = statistics.median(samples["baseline"][label])
        tested = statistics.median(samples["candidate"][label])
        delta = (base - tested) / base * 100
        print(f"STARTUP_COMPARE {label} pairs={repeats} baseline_ms={base:.1f} candidate_ms={tested:.1f} "
              f"reduction_pct={delta:.2f}", flush=True)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
