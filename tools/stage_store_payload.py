"""Extract the Windows EXE's exact application files for Microsoft's MakeAppx packager."""
import sys
from pathlib import Path, PurePosixPath

from build_msix import app_files, launcher, manifest, tiles

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import updater


def stage(exe, target):
    version = updater.exe_version(exe)
    assert updater.version_tuple(version), "The EXE must have a Windows file version"
    files = app_files(exe)
    assert {"app.py", "zono_main.pyc", "runtime/pythonw.exe"}.issubset(files)
    files["Zono.exe"] = launcher(version)
    files.update(tiles())
    files["AppxManifest.xml"] = manifest(version)
    seen = set()
    for name, contents in files.items():
        relative = PurePosixPath(name)
        assert not relative.is_absolute() and ".." not in relative.parts and "\\" not in name
        assert name.casefold() not in seen, name
        seen.add(name.casefold())
        dest = Path(target).joinpath(*relative.parts)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(contents)
    print(f"Staged Zono {version}: {len(files)} files")


if __name__ == "__main__":
    stage(*sys.argv[1:])
