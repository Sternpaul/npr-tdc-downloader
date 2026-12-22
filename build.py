"""Build the single-file Windows exe.

    python build.py [--version 1.2.3] [--ffmpeg path\\to\\ffmpeg.exe] [--catalogue]

Without --ffmpeg, ffmpeg.exe is taken from ./ffmpeg/ffmpeg.exe or from PATH.
Output: dist/NPR-TDC-Downloader.exe
"""
import argparse
import hashlib
import re
import shutil
import subprocess
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
NAME = "NPR-TDC-Downloader"

VERSION_INFO = """VSVersionInfo(
  ffi=FixedFileInfo(filevers={t}, prodvers={t}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'Sternpaul'),
      StringStruct('FileDescription', 'NPR Tiny Desk Downloader'),
      StringStruct('FileVersion', '{v}'),
      StringStruct('InternalName', '{n}'),
      StringStruct('OriginalFilename', '{n}.exe'),
      StringStruct('ProductName', 'NPR Tiny Desk Downloader'),
      StringStruct('ProductVersion', '{v}'),
      StringStruct('LegalCopyright', 'MIT License. Not affiliated with NPR.')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


SPEC = """# written by build.py
a = Analysis([{main!r}], pathex=[{src!r}], datas=collect_data_files("sv_ttk") + [({icon!r}, "."), ({seed!r}, ".")],
             hiddenimports=collect_submodules("yt_dlp.extractor") + ["mutagen.mp4", "mutagen.id3", "mutagen.oggopus"],
             excludes=["curl_cffi", "cryptography", "PIL", "numpy"])
# hundreds of small files the app never reads; each one makes starting slower
unused = ("_tcl_data/tzdata/", "_tcl_data/msgs/", "_tk_data/msgs/", "_tk_data/images/", "_tk_data/demos/")
a.datas = [d for d in a.datas if not d[0].replace("\\\\", "/").startswith(unused)]
splash = Splash({splash!r}, binaries=a.binaries, datas=a.datas, always_on_top=False)
exe = EXE(PYZ(a.pure), a.scripts, a.binaries, a.datas, splash, splash.binaries, name={name!r}, console=False,
          upx=False, icon={icon!r}, version={vfile!r}, resources=[{ffmpeg!r} + ",10,FFMPEG"])
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default="0.0.0-dev")
    ap.add_argument("--ffmpeg")
    ap.add_argument("--catalogue", action="store_true",
                    help="add new concerts to assets/catalogue-seed.json (the list new users start with) first")
    a = ap.parse_args()
    version = a.version.lstrip("v")

    ffmpeg = a.ffmpeg or (ROOT / "ffmpeg" / "ffmpeg.exe" if (ROOT / "ffmpeg" / "ffmpeg.exe").exists()
                          else shutil.which("ffmpeg"))
    if not ffmpeg or not Path(ffmpeg).is_file():
        sys.exit("ffmpeg.exe not found: pass --ffmpeg or put it in ./ffmpeg/")
    ffmpeg = Path(ffmpeg).resolve()  # PyInstaller resolves relative paths from --specpath
    print(f"version {version}\nffmpeg  {ffmpeg}")

    build = ROOT / "build"
    build.mkdir(exist_ok=True)
    data = ffmpeg.read_bytes()
    (SRC / "_version.py").write_text(f'__version__ = "{version}"\n'
                                     f'FFMPEG_SHA256 = "{hashlib.sha256(data).hexdigest()}"\n', encoding="utf-8")
    packed = build / "ffmpeg.bin"  # see src/tdc/ffmpeg.py
    packed.write_bytes(zlib.compress(data, 9))
    nums = [int(x) for x in re.findall(r"\d+", version)[:4]]
    nums += [0] * (4 - len(nums))
    vfile = build / "version_info.txt"
    vfile.write_text(VERSION_INFO.format(t=tuple(nums), v=version, n=NAME), encoding="utf-8")

    sys.path.insert(0, str(SRC))
    from tdc.catalogue import SEED, update_seed
    seed = ROOT / "assets" / SEED
    if a.catalogue:
        try:
            _, n, note = update_seed(seed, progress=lambda m: print("  " + m, flush=True))
            print(f"bundled catalogue: {n} concerts")
            if note:
                print(f"WARNING: {note}")
        except Exception as e:  # never fail the build over this: the app checks for new concerts itself
            print(f"WARNING: bundled catalogue not updated ({e})")

    icon = ROOT / "assets" / "icon.ico"
    spec = build / f"{NAME}.spec"
    paths = {"main": SRC / "npr_tdc_downloader.py", "src": SRC, "icon": icon, "seed": seed,
             "splash": ROOT / "assets" / "splash.png", "vfile": vfile, "ffmpeg": packed}
    spec.write_text("from PyInstaller.utils.hooks import collect_data_files, collect_submodules\n"
                    + SPEC.format(name=NAME, **{k: str(v) for k, v in paths.items()}), encoding="utf-8")
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
           "--workpath", str(build / "work"), "--distpath", str(ROOT / "dist"), str(spec)]
    subprocess.run(cmd, check=True)
    exe = ROOT / "dist" / f"{NAME}.exe"
    print(f"\nbuilt {exe} ({exe.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
