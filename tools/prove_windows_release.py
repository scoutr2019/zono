"""Install a prior real Zono, then exercise the normal updater with the exact next release EXE."""
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import catalogue
import updater


def check_start(exe, expected_dir, *, first_source):
    proc = subprocess.Popen([str(exe)])
    try:
        until = time.monotonic() + 40
        trace = exe.parent / "start.log"
        while time.monotonic() < until:
            if proc.poll() not in (None, 0):
                raise RuntimeError(f"Zono launcher exited {proc.returncode}")
            if expected_dir.is_dir() and trace.is_file():
                log = trace.read_text(encoding="utf-8", errors="replace")
                if all(marker in log for marker in ("startscherm getoond", "startpagina getekend",
                                                    "eerste startcontrole afgerond")):
                    assert ("uitnodiging bron koppelen getoond" in log) is first_source, log
                    print(f"Packaged Zono reached the UI (first-source invitation: {first_source})")
                    return
            time.sleep(.25)
        print(trace.read_text(encoding="utf-8", errors="replace") if trace.is_file() else "No startup trace")
        raise RuntimeError(f"Zono did not reach expected UI startup in {expected_dir}")
    finally:
        if proc.poll() is None:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], check=False, capture_output=True)


def main(prior_setup, new_setup, new_exe):
    prior_setup, new_setup, new_exe = map(lambda x: Path(x).resolve(), (prior_setup, new_setup, new_exe))
    assert not updater.INSTALLED.exists(), "Use a clean Windows runner"
    subprocess.run([str(prior_setup), "/S"], check=True, timeout=60)
    old_hash = hashlib.file_digest(updater.INSTALLED.open("rb"), "sha256").hexdigest()
    assert updater.exe_version(updater.INSTALLED) == "2.7.0"
    assert updater.read_state()["installed"] == "2.7.0"
    print("2.7.0 installer wrote the expected executable and state")
    fixture_profile = {"id": "main", "name": "Upgrade Fixture", "color": 0, "folder": "", "kids": False}
    catalogue.save_profiles({"profiles": [fixture_profile], "last": "main"})
    catalogue.use_profile(fixture_profile)
    movie = {"id": "fixture-movie", "kind": "movie", "title": "Upgrade film", "group": "Fixtures"}
    catalogue.save_state({"library": [movie], "revision": "release-proof"})
    favorites = {movie["id"]: movie}
    progress = {movie["id"]: {"item": movie, "time": 42, "duration": 120}}
    catalogue.save_activity({"revision": "release-proof"}, favorites, progress)
    lists = {"a" * 24: {"name": "Upgrade list", "titles": []}}
    lists_path = updater.ROOT / "watchlists.json"
    catalogue.write_json(lists_path, lists)
    new_hash = hashlib.file_digest(new_exe.open("rb"), "sha256").hexdigest()
    link = f"https://github.com/{updater.REPO}/releases/download/v2.7.1/Zono.exe"

    def response(*_args, **_kwargs):
        handle = new_exe.open("rb")
        handle.geturl = lambda: link
        return handle

    info = {"url": link, "size": new_exe.stat().st_size, "sha256": new_hash, "version": "2.7.1"}
    with patch.object(updater, "urlopen", response):
        updater.download(info)
    assert updater.exe_version(updater.INSTALLED) == "2.7.1"
    assert updater.read_state()["installed"] == "2.7.1"
    with updater.INSTALLED.with_name("Zono.old.exe").open("rb") as f:
        assert hashlib.file_digest(f, "sha256").hexdigest() == old_hash
    with updater.INSTALLED.open("rb") as f:
        assert hashlib.file_digest(f, "sha256").hexdigest() == new_hash
    print("Updater validated SHA and version, saved 2.7.0 fallback, and installed 2.7.1")
    subprocess.run([str(new_setup), "/S"], check=True, timeout=60)
    assert json.loads(updater.STATE.read_text(encoding="utf-8"))["installed"] == "2.7.1"
    with updater.INSTALLED.open("rb") as f:
        assert hashlib.file_digest(f, "sha256").hexdigest() == new_hash
    print("2.7.1 installer wrote exactly the same executable")
    (updater.ROOT / "start.log").unlink(missing_ok=True)
    check_start(updater.INSTALLED, updater.ROOT / "app" / "2.7.1", first_source=False)
    assert catalogue.load_profiles()["profiles"][0]["name"] == fixture_profile["name"]
    assert catalogue.load()["favorites"][movie["id"]]["title"] == movie["title"]
    assert catalogue.load()["progress"][movie["id"]]["time"] == 42
    assert catalogue.read_json_safely(lists_path) == lists
    print("Existing profile, favorites, watch progress, and watchlist survived upgrade and launch")


def fresh(new_setup, new_exe):
    assert not updater.ROOT.exists(), "Use a clean Windows runner"
    subprocess.run([str(Path(new_setup).resolve()), "/S"], check=True, timeout=60)
    with Path(new_exe).open("rb") as f, updater.INSTALLED.open("rb") as installed:
        assert hashlib.file_digest(f, "sha256").digest() == hashlib.file_digest(installed, "sha256").digest()
    assert updater.exe_version(updater.INSTALLED) == "2.7.1"
    check_start(updater.INSTALLED, updater.ROOT / "app" / "2.7.1", first_source=True)


if __name__ == "__main__":
    if sys.argv[1] == "--fresh":
        fresh(*sys.argv[2:])
    else:
        main(*sys.argv[1:])
