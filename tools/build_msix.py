"""Build Zono.msix for the Microsoft Store from a built Zono.exe (see build_exe.py).

    python3 tools/build_msix.py dist/Zono.exe --out dist/Zono-2.4.8.msix

The Store installs a package unpacked in a read-only folder and signs it itself (no own certificate needed).
The package holds what Zono.exe would extract (Python, VLC, Zono's files), a small Zono.exe that starts it
(tools/msix/launcher.c, built with mingw-w64), the Store's tile pictures and AppxManifest.xml.

An MSIX package is a ZIP file with three extra files (APPX packaging format):
- AppxManifest.xml: identity (from Partner Center > Product identity), the app, its pictures and capabilities;
- AppxBlockMap.xml: every file with a SHA-256 hash of each 64 KB block (the Store checks these);
- [Content_Types].xml: a content type for every file.
Each 64 KB block is compressed on its own (deflate, full flush), as the format asks.
"""
import argparse
import base64
import hashlib
import io
import re
import struct
import subprocess
import tempfile
import zipfile
import zlib
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
ZIP_SIZE_AT = 1360  # build_exe.py: the launcher stores the size of its zip here, the zip itself follows

# Partner Center > Zono > Product identity
IDENTITY_NAME = "Zono.Zono"
PUBLISHER = "CN=3BBD4175-39C5-4975-8302-FB665AEB9179"
PUBLISHER_NAME = "Zono"
BLOCK = 64 * 1024
LANGUAGES = ("nl-NL", "fr-FR", "en-US", "de-DE")
DESCRIPTION = "Zono: a fast, clean player for your own IPTV subscription."
TILES = {"Assets/Square44x44Logo.png": 44, "Assets/Square44x44Logo.targetsize-256.png": 256,
         "Assets/Square150x150Logo.png": 150, "Assets/StoreLogo.png": 50, "Assets/Wide310x150Logo.png": (310, 150)}


def app_files(exe):
    """{path in the package: bytes} of what Zono.exe carries."""
    data = Path(exe).read_bytes()
    size = struct.unpack_from("<I", data, ZIP_SIZE_AT)[0]
    inner = zipfile.ZipFile(io.BytesIO(data[ZIP_SIZE_AT + 4:ZIP_SIZE_AT + 4 + size]))
    return {name: inner.read(name) for name in inner.namelist() if not name.endswith("/")}


def launcher(version):
    """The small Zono.exe that starts runtime\\pythonw.exe app.py from the package folder."""
    v1, v2, v3 = (version.split(".") + ["0", "0"])[:3]
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        (folder / "Zono.ico").write_bytes((SRC / "Zono.ico").read_bytes())
        (folder / "launcher.rc").write_bytes((ROOT / "tools/msix/launcher.rc").read_bytes())
        subprocess.run(["x86_64-w64-mingw32-windres", f"-DZONO_V1={v1}", f"-DZONO_V2={v2}", f"-DZONO_V3={v3}",
                        f'-DZONO_VERSION=\\"{version}\\"', "launcher.rc", "-O", "coff", "-o", "launcher.res"],
                       cwd=folder, check=True)
        subprocess.run(["x86_64-w64-mingw32-gcc", "-O2", "-municode", "-mwindows", "-s", "-o", "Zono.exe",
                        str(ROOT / "tools/msix/launcher.c"), "launcher.res"], cwd=folder, check=True)
        return (folder / "Zono.exe").read_bytes()


def tiles():
    """The Start menu and Store pictures, made from the Zono mark."""
    mark = Image.open(SRC / "zono_mark.png").convert("RGBA")
    out = {}
    for name, size in TILES.items():
        w, h = size if isinstance(size, tuple) else (size, size)
        canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        side = int(min(w, h) * (0.62 if w != h else 0.86))
        logo = mark.resize((side, side), Image.LANCZOS)
        canvas.alpha_composite(logo, ((w - side) // 2, (h - side) // 2))
        buffer = io.BytesIO()
        canvas.save(buffer, "PNG")
        out[name] = buffer.getvalue()
    return out


def manifest(version):
    resources = "".join(f'<Resource Language="{language}"/>' for language in LANGUAGES)
    return f"""<?xml version="1.0" encoding="utf-8"?>
<Package xmlns="http://schemas.microsoft.com/appx/manifest/foundation/windows10"
         xmlns:uap="http://schemas.microsoft.com/appx/manifest/uap/windows10"
         xmlns:rescap="http://schemas.microsoft.com/appx/manifest/foundation/windows10/restrictedcapabilities"
         IgnorableNamespaces="uap rescap">
  <Identity Name="{IDENTITY_NAME}" Publisher="{PUBLISHER}" Version="{version}.0" ProcessorArchitecture="x64"/>
  <Properties>
    <DisplayName>Zono</DisplayName>
    <PublisherDisplayName>{escape(PUBLISHER_NAME)}</PublisherDisplayName>
    <Logo>Assets\\StoreLogo.png</Logo>
  </Properties>
  <Dependencies>
    <TargetDeviceFamily Name="Windows.Desktop" MinVersion="10.0.17763.0" MaxVersionTested="10.0.26100.0"/>
  </Dependencies>
  <Resources>{resources}</Resources>
  <Applications>
    <Application Id="Zono" Executable="Zono.exe" EntryPoint="Windows.FullTrustApplication">
      <uap:VisualElements DisplayName="Zono" Description={quoteattr(DESCRIPTION)} BackgroundColor="transparent"
                          Square150x150Logo="Assets\\Square150x150Logo.png" Square44x44Logo="Assets\\Square44x44Logo.png">
        <uap:DefaultTile Wide310x150Logo="Assets\\Wide310x150Logo.png"/>
      </uap:VisualElements>
    </Application>
  </Applications>
  <Capabilities>
    <Capability Name="internetClient"/>
    <rescap:Capability Name="runFullTrust"/>
  </Capabilities>
</Package>
""".encode("utf-8")


def content_types(names):
    defaults, overrides = {}, []
    for name in names:
        last = name.rsplit("/", 1)[-1]
        if "." in last and not last.endswith("."):
            extension = last.rsplit(".", 1)[1].lower()
            defaults.setdefault(extension, "text/xml" if extension == "xml" else "application/octet-stream")
        else:
            overrides.append((name, "application/octet-stream"))
    overrides += [("AppxManifest.xml", "application/vnd.ms-appx.manifest+xml"),
                  ("AppxBlockMap.xml", "application/vnd.ms-appx.blockmap+xml")]
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">']
    lines += [f'<Default Extension={quoteattr(e)} ContentType="{t}"/>' for e, t in sorted(defaults.items())]
    lines += [f'<Override PartName={quoteattr("/" + zip_name(n))} ContentType="{t}"/>' for n, t in overrides]
    lines.append("</Types>")
    return "\r\n".join(lines).encode("utf-8")


def zip_name(name):
    """A file name as it is written in the ZIP: percent-encoded where URIs need it (spaces, %, #, …)."""
    return re.sub(r"[^A-Za-z0-9\-._~/!$&'()*+,;=:@]", lambda m: "".join(f"%{b:02X}" for b in m.group().encode()), name)


def compress_blocks(data):
    """Deflate every 64 KB block on its own: (compressed bytes, [(sha256 of the block, compressed size)])."""
    packer = zlib.compressobj(9, zlib.DEFLATED, -15)
    pieces, blocks = [], []
    for start in range(0, len(data), BLOCK):
        chunk = data[start:start + BLOCK]
        piece = packer.compress(chunk) + packer.flush(zlib.Z_FULL_FLUSH)
        pieces.append(piece)
        blocks.append([hashlib.sha256(chunk).digest(), len(piece)])
    tail = packer.flush(zlib.Z_FINISH)
    if blocks:
        blocks[-1][1] += len(tail)
    pieces.append(tail)
    return b"".join(pieces), blocks


def build(files, out):
    """Write the package: the files (compressed per block), AppxBlockMap.xml, then [Content_Types].xml."""
    out = Path(out)
    entries, block_map = [], []
    with out.open("wb") as package:
        def write(name, data, compressed, blocks, literal=False):
            # the package's own files keep their exact names ("[Content_Types].xml" must not become "%5B…")
            encoded = (name if literal else zip_name(name)).encode("utf-8")
            crc = zlib.crc32(data)
            method = 8 if compressed is not None else 0
            payload = compressed if compressed is not None else data
            header = struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0x0800, method, 0, 0x21, crc, len(payload),
                                 len(data), len(encoded), 0) + encoded
            offset = package.tell()
            package.write(header)
            package.write(payload)
            entries.append((encoded, method, crc, len(payload), len(data), offset))
            return len(header)

        for name, data in files.items():
            if data:
                compressed, blocks = compress_blocks(data)
                header = write(name, data, compressed, blocks)
            else:
                blocks, header = [], write(name, data, None, [])
            block_map.append((name, len(data), header, blocks))
        lines = ['<?xml version="1.0" encoding="UTF-8"?>',
                 '<BlockMap xmlns="http://schemas.microsoft.com/appx/2010/blockmap" '
                 'HashMethod="http://www.w3.org/2001/04/xmlenc#sha256">']
        for name, size, header, blocks in block_map:
            lines.append(f'<File Name={quoteattr(name.replace("/", chr(92)))} Size="{size}" LfhSize="{header}">')
            lines += [f'<Block Hash="{base64.b64encode(h).decode()}" Size="{s}"/>' for h, s in blocks]
            lines.append("</File>")
        lines.append("</BlockMap>")
        for name, data in (("AppxBlockMap.xml", "\r\n".join(lines).encode("utf-8")),
                           ("[Content_Types].xml", content_types(list(files)))):
            write(name, data, *compress_or_store(data), literal=True)
        directory = package.tell()
        for encoded, method, crc, packed, size, offset in entries:
            package.write(struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 20, 20, 0x0800, method, 0, 0x21, crc, packed,
                                      size, len(encoded), 0, 0, 0, 0, 0, offset) + encoded)
        length = package.tell() - directory
        package.write(struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, len(entries), len(entries), length, directory, 0))
    return out


def compress_or_store(data):
    packer = zlib.compressobj(9, zlib.DEFLATED, -15)
    return packer.compress(data) + packer.flush(), []


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("exe", help="the built Zono.exe")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    files = app_files(args.exe)
    import sys
    sys.path.insert(0, str(SRC))
    import updater
    version = updater.exe_version(args.exe)  # the version written into the built Zono.exe, not the source
    if not re.fullmatch(r"\d+\.\d+\.\d+", version or ""):
        raise SystemExit(f"Geen versie gevonden in {args.exe}")
    files["Zono.exe"] = launcher(version)
    files.update(tiles())
    files["AppxManifest.xml"] = manifest(version)
    out = build(files, args.out)
    print(f"{out}  ({out.stat().st_size / 1048576:.1f} MB, Zono {version}, {len(files)} files)")


if __name__ == "__main__":
    main()
