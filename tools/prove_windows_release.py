"""Install a prior real Zono, then exercise the normal updater with the exact next release EXE."""
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import updater


def check_start(exe, expected_dir):
    proc = subprocess.Popen([str(exe)])
    try:
        until = time.monotonic() + 40
        trace = exe.parent / "start.log"
        while time.monotonic() < until:
            if proc.poll() not in (None, 0):
                raise RuntimeError(f"Zono launcher exited {proc.returncode}")
            if expected_dir.is_dir() and trace.is_file():
                log = trace.read_text(encoding="utf-8", errors="replace")
                if "startscherm getoond" in log and "startpagina getekend" in log:
                    print("Packaged Zono started and reached its UI startup trace")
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
    assert updater.exe_version(updater.INSTALLED) == "2.5.0"
    assert updater.read_state()["installed"] == "2.5.0"
    print("2.5.0 installer wrote the expected executable and state")
    new_hash = hashlib.file_digest(new_exe.open("rb"), "sha256").hexdigest()
    link = f"https://github.com/{updater.REPO}/releases/download/v2.6.0/Zono.exe"

    def response(*_args, **_kwargs):
        handle = new_exe.open("rb")
        handle.geturl = lambda: link
        return handle

    info = {"url": link, "size": new_exe.stat().st_size, "sha256": new_hash, "version": "2.6.0"}
    with patch.object(updater, "urlopen", response):
        updater.download(info)
    assert updater.exe_version(updater.INSTALLED) == "2.6.0"
    assert updater.read_state()["installed"] == "2.6.0"
    with updater.INSTALLED.with_name("Zono.old.exe").open("rb") as f:
        assert hashlib.file_digest(f, "sha256").hexdigest() == old_hash
    with updater.INSTALLED.open("rb") as f:
        assert hashlib.file_digest(f, "sha256").hexdigest() == new_hash
    print("Updater validated SHA and version, saved 2.5.0 fallback, and installed 2.6.0")
    subprocess.run([str(new_setup), "/S"], check=True, timeout=60)
    assert json.loads(updater.STATE.read_text(encoding="utf-8"))["installed"] == "2.6.0"
    with updater.INSTALLED.open("rb") as f:
        assert hashlib.file_digest(f, "sha256").hexdigest() == new_hash
    print("2.6.0 installer wrote exactly the same executable")
    check_start(updater.INSTALLED, updater.ROOT / "app" / "2.6.0")


if __name__ == "__main__":
    main(*sys.argv[1:])
