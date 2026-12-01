"""Automatic updates from the GitHub releases of Zono.

How it works:
1. Zono asks GitHub for the newest release (12 s after start and every 4 hours, in the background).
2. When it is newer than the running version, its `Zono.exe` is downloaded to %LOCALAPPDATA%\\Zono\\Zono.exe
   (checked: size, SHA-256 that GitHub publishes for the file, a real Windows program).
3. Zono offers "Herstarten": the new Zono.exe starts and this one closes. Users never uninstall anything.
4. A Start-menu shortcut "Zono" points at that installed Zono.exe; an existing desktop shortcut "Zono" too.
5. Old unpacked versions under %LOCALAPPDATA%\\Zono\\app are removed to free disk space.

Only links from github.com/scoutr2019/zono are used, always over HTTPS.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

REPO = "scoutr2019/zono"
# all recent releases, not ".../latest": the TV apps are released here too (without Zono.exe), and one of
# those may be marked "latest" on GitHub; then Windows would never see its own updates
LATEST = f"https://api.github.com/repos/{REPO}/releases?per_page=30"
ASSET = "Zono.exe"
ROOT = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Zono"
INSTALLED = ROOT / "Zono.exe"
STATE = ROOT / "update.json"
CREATE_NO_WINDOW = 0x08000000
ALLOWED_HOSTS = {"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com",
                 "github-releases.githubusercontent.com", "api.github.com"}


def version_tuple(text):
    """ "v2.2.10" -> (2, 2, 10); anything unreadable -> ()."""
    numbers = re.findall(r"\d+", str(text or "").split("-")[0])
    return tuple(int(n) for n in numbers[:4]) if numbers else ()


def newer(candidate, current):
    return bool(version_tuple(candidate)) and version_tuple(candidate) > version_tuple(current)


def read_state():
    try:
        state = json.loads(STATE.read_text(encoding="utf-8"))
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def write_state(**values):
    state = read_state()
    state.update(values)
    try:
        ROOT.mkdir(parents=True, exist_ok=True)
        temporary = STATE.with_suffix(".tmp")
        temporary.write_text(json.dumps(state), encoding="utf-8")
        os.replace(temporary, STATE)
    except OSError:
        pass


def latest(timeout=10):
    """{version, url, size, sha256, notes} of the newest published release with a Zono.exe, or None."""
    request = Request(LATEST, headers={"Accept": "application/vnd.github+json", "User-Agent": "Zono-updater"})
    with urlopen(request, timeout=timeout) as response:
        answer = json.loads(response.read(5_000_000).decode("utf-8"))
    best = None
    for release in answer if isinstance(answer, list) else [answer]:
        if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
            continue
        assets = release.get("assets") or []
        found = next((a for a in assets if a.get("name") == ASSET), None) or \
            next((a for a in assets if str(a.get("name", "")).lower().endswith(".exe")), None)
        if found and (best is None or version_tuple(release.get("tag_name")) > version_tuple(best[0].get("tag_name"))):
            best = (release, found)
    if not best:
        return None
    release, asset = best
    digest = str(asset.get("digest") or "")
    return {"version": str(release.get("tag_name", "")).lstrip("vV"), "url": asset.get("browser_download_url", ""),
            "size": int(asset.get("size") or 0), "sha256": digest[7:].lower() if digest.startswith("sha256:") else "",
            "notes": str(release.get("body") or "")[:2000]}


def release_notes(body, language="nl"):
    """Bullet lines of a release text for one language.

    Convention (also used by zono.be): bullets ("- ...") under headings "### NL", "### FR", "### EN", "### DE".
    Without those headings every bullet counts. Markdown marks are removed."""
    parts, plain, current = {}, [], None
    for line in str(body or "").splitlines():
        head = re.match(r"^#{1,4}\s*(NL|FR|EN|DE|Nederlands|Fran[cç]ais|English|Deutsch)\b", line, re.I)
        if head:
            current = {"nederlands": "nl", "francais": "fr", "français": "fr", "english": "en", "deutsch": "de"}.get(head.group(1).lower(), head.group(1).lower())
            parts.setdefault(current, [])
            continue
        item = re.match(r"^\s*[-*]\s+(.+)", line)
        if item:
            text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", item.group(1))
            text = re.sub(r"\*\*|__|`", "", text).strip()
            (parts[current] if current else plain).append(text)
    return (parts.get(language) or parts.get("nl") or plain)[:8]


class Blocked(OSError):
    """The new Zono.exe was written but is gone or cannot be used: almost always a virus scanner (false alarm)."""


def _check_link(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in ALLOWED_HOSTS:
        raise ValueError(f"onverwachte downloadlink: {url}")


def download(info, progress=None, cancel=None):
    """Download the release into INSTALLED (via a temporary file) and check it. Returns the path."""
    _check_link(info["url"])
    ROOT.mkdir(parents=True, exist_ok=True)
    part = ROOT / "Zono.exe.part"
    digest, received = hashlib.sha256(), 0
    request = Request(info["url"], headers={"User-Agent": "Zono-updater", "Accept": "application/octet-stream"})
    try:
        output = part.open("wb")
    except PermissionError as error:
        raise Blocked(f"kan {part.name} niet schrijven: {error}") from error
    with urlopen(request, timeout=30) as response, output:
        _check_link(response.geturl())  # GitHub redirects to its file servers: those must be GitHub's too
        while True:
            if cancel is not None and cancel.is_set():
                raise InterruptedError("geannuleerd")
            chunk = response.read(256 * 1024)
            if not chunk:
                break
            output.write(chunk)
            digest.update(chunk)
            received += len(chunk)
            if progress:
                progress(received, info.get("size") or 0)
    try:
        if not part.is_file():
            raise Blocked("de download werd weggehaald (virusscanner?)")
        if info.get("size") and received != info["size"]:
            raise ValueError(f"onvolledige download ({received} van {info['size']} bytes)")
        if info.get("sha256") and digest.hexdigest() != info["sha256"]:
            raise ValueError("de download klopt niet (SHA-256)")
        with part.open("rb") as check:
            if check.read(2) != b"MZ":
                raise ValueError("de download is geen Windows-programma")
        if received < 5_000_000:
            raise ValueError("de download is te klein")
        inside = exe_version(part)
        if inside and inside != info["version"]:
            # a release with the wrong file: do not install it (it would restart on the same version for ever)
            raise ValueError(f"de Zono.exe in release {info['version']} is versie {inside}")
        try:
            replace_installed(part)
        except PermissionError as error:
            raise Blocked(f"kan Zono.exe niet vervangen: {error}") from error
        if not INSTALLED.is_file():
            raise Blocked("de nieuwe Zono.exe werd weggehaald (virusscanner?)")
    except Exception:
        part.unlink(missing_ok=True)
        raise
    write_state(installed=info["version"], downloaded=info["version"], notes=info.get("notes", ""),
                notes_version=info["version"])
    set_listed_version(info["version"])
    return INSTALLED


def replace_installed(new_file):
    """Windows cannot overwrite a running program, but it can rename it: move the old one aside first."""
    if INSTALLED.exists():
        old = INSTALLED.with_name("Zono.old.exe")
        try:
            old.unlink(missing_ok=True)
        except OSError:
            old = INSTALLED.with_name(f"Zono.old.{os.getpid()}.exe")
        os.replace(INSTALLED, old)
    os.replace(new_file, INSTALLED)


def adopt(launcher, version):
    """Copy the Zono.exe the user started (from Downloads, say) to the fixed place, so Start menu, updates and
    the desktop shortcut always point at one Zono."""
    launcher = Path(launcher)
    if launcher.resolve() == INSTALLED.resolve():
        write_state(installed=version)
        return INSTALLED
    ROOT.mkdir(parents=True, exist_ok=True)
    part = ROOT / "Zono.exe.part"
    shutil.copyfile(launcher, part)
    replace_installed(part)
    write_state(installed=version)
    return INSTALLED


def set_listed_version(version):
    """Keep the version in Settings > Apps right when the installer put Zono there."""
    try:
        import winreg
        key = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Zono"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as handle:
            winreg.SetValueEx(handle, "DisplayVersion", 0, winreg.REG_SZ, str(version))
    except (ImportError, OSError):
        pass  # not installed with the installer, or not on Windows


_FILE_VERSION = re.compile(r"F\0i\0l\0e\0V\0e\0r\0s\0i\0o\0n\0\0\0(?:\0\0)?((?:[0-9.]\0){3,23})".encode("latin-1"))


def exe_version(path):
    """The version written into a Zono.exe (its file properties), or "". Every build adds its own number, so the
    highest one is the file's real version."""
    try:
        with open(path, "rb") as file:
            file.seek(0, 2)
            file.seek(max(0, file.tell() - 600_000))
            tail = file.read()
    except OSError:
        return ""
    found = [m.group(1).decode("utf-16-le") for m in _FILE_VERSION.finditer(tail)]
    return max(found, key=version_tuple, default="")


def installed_version():
    """Version of %LOCALAPPDATA%\\Zono\\Zono.exe when it is there, else "".

    The file itself decides, not only what update.json says: in 2.4.4 a release held the 2.4.3 program; Zono noted
    "2.4.4 installed", restarted on 2.4.3 and offered the same restart again and again."""
    if not INSTALLED.is_file():
        return ""
    noted, real = read_state().get("installed", ""), exe_version(INSTALLED)
    return real or noted


def start_installed():
    subprocess.Popen([str(INSTALLED)], cwd=str(ROOT), close_fds=True,
                     env=dict(os.environ, ZONO_UPDATED="1"))


def make_shortcuts(desktop=False):
    """Start-menu shortcut "Zono" (always) and the desktop shortcut "Zono" (when one exists, or `desktop`)."""
    if os.name != "nt" or not INSTALLED.is_file():
        return
    script = (
        "$t=$env:ZONO_TARGET;$w=New-Object -ComObject WScript.Shell;"
        "$m=Join-Path ([Environment]::GetFolderPath('Programs')) 'Zono.lnk';"
        "$d=Join-Path ([Environment]::GetFolderPath('Desktop')) 'Zono.lnk';"
        "foreach($p in @($m,$d)){ if($p -eq $d -and -not (Test-Path $d) -and $env:ZONO_DESKTOP -ne '1'){continue};"
        "$s=$w.CreateShortcut($p);$s.TargetPath=$t;$s.WorkingDirectory=(Split-Path $t);"
        "$s.IconLocation=\"$t,0\";$s.Description='Zono';$s.Save() }")
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
                       env=dict(os.environ, ZONO_TARGET=str(INSTALLED), ZONO_DESKTOP="1" if desktop else "0"), creationflags=CREATE_NO_WINDOW,
                       capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        pass


def cleanup(current_folder):
    """Remove unpacked older versions (each is a few hundred MB) and the set-aside old Zono.exe."""
    removed = 0
    apps = ROOT / "app"
    current = Path(current_folder).resolve() if current_folder else None
    try:
        folders = [f for f in apps.iterdir() if f.is_dir()] if apps.is_dir() else []
    except OSError:
        folders = []
    for folder in folders:
        if current is not None and folder.resolve() == current:
            continue
        if not version_tuple(folder.name) or (current is not None and not newer(current.name, folder.name)):
            continue  # only folders of older versions than the one running now
        shutil.rmtree(folder, ignore_errors=True)
        removed += not folder.exists()
    for old in ROOT.glob("Zono.old*.exe"):
        try:
            old.unlink()
        except OSError:
            pass  # still running: next time
    return removed


def running_folder():
    """%LOCALAPPDATA%\\Zono\\app\\<version> when Zono runs from its unpacked release, else None (source checkout)."""
    executable = Path(sys.executable).resolve()
    if executable.parent.name.lower() == "runtime" and executable.parents[2].name.lower() == "app":
        return executable.parents[1]
    return None
