"""Buduje instalator Windows: dist/ReelForge-Setup-<wersja>.exe

Użycie (z katalogu projektu, w środowisku z zainstalowanym `pip install -e ".[desktop,speech,build]"`):

    python packaging/build.py

Kroki:
1. ikona aplikacji,
2. ReelForge.exe (PyInstaller, folder z aplikacją, bez okna konsoli),
3. ffmpeg + ffprobe dołączone do aplikacji (z packaging/vendor/ffmpeg, PATH lub imageio-ffmpeg),
4. deinstalator i instalator z paczką aplikacji (jeden plik .exe).

Opcje: --skip-app (użyj zbudowanej już aplikacji)  --allow-no-ffmpeg (tylko do testów budowania)
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "packaging"
BUILD = ROOT / "build" / "pyinstaller"
DIST = ROOT / "dist"
SEP = ";" if sys.platform == "win32" else ":"


def version() -> str:
    sys.path.insert(0, str(ROOT / "src"))
    from reelforge import __version__

    return __version__


def pyinstaller(*args: str) -> None:
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
           "--workpath", str(BUILD), *args]
    print(">", " ".join(cmd[3:8]), "…", flush=True)
    subprocess.run(cmd, check=True, cwd=ROOT)


def find_ffmpeg() -> tuple[Path | None, Path | None]:
    vendor = PKG / "vendor" / "ffmpeg"
    ff = vendor / "ffmpeg.exe"
    fp = vendor / "ffprobe.exe"
    if not ff.exists():
        found = shutil.which("ffmpeg")
        if found:
            ff = Path(found)
            probe = shutil.which("ffprobe")
            fp = Path(probe) if probe else fp
        else:
            try:
                import imageio_ffmpeg

                ff = Path(imageio_ffmpeg.get_ffmpeg_exe())
            except Exception:  # noqa: BLE001
                return None, None
    return ff, (fp if fp.exists() else None)


def build_app(icon: Path, allow_no_ffmpeg: bool) -> Path:
    ff, fp = find_ffmpeg()
    if ff is None and not allow_no_ffmpeg:
        sys.exit("Brak ffmpeg: umieść ffmpeg.exe (i ffprobe.exe) w packaging/vendor/ffmpeg/ albo `pip install imageio-ffmpeg`.")
    web = ROOT / "src" / "reelforge" / "web"
    args = [
        "--name", "ReelForge", "--windowed", "--onedir", "--icon", str(icon),
        "--distpath", str(DIST / "app"), "--specpath", str(BUILD),
        "--paths", str(ROOT / "src"),
        "--add-data", f"{web / 'templates'}{SEP}reelforge/web/templates",
        "--add-data", f"{web / 'static'}{SEP}reelforge/web/static",
        "--add-data", f"{ROOT / 'assets' / 'fonts'}{SEP}assets/fonts",
        "--collect-submodules", "uvicorn",
        "--collect-submodules", "reelforge",
        "--collect-all", "webview",
        "--collect-all", "faster_whisper",
        "--collect-all", "ctranslate2",
        "--collect-data", "edge_tts",
        "--collect-data", "certifi",
        "--hidden-import", "tzdata",
        "--collect-data", "tzdata",
        "--exclude-module", "tkinter.test",
        "--exclude-module", "pytest",
        str(PKG / "ReelForge.py"),
    ]
    pyinstaller(*args)
    app = DIST / "app" / "ReelForge"
    if ff is not None:
        dest = app / "ffmpeg"
        dest.mkdir(exist_ok=True)
        shutil.copy2(ff, dest / "ffmpeg.exe")
        if fp is not None:
            shutil.copy2(fp, dest / "ffprobe.exe")
        lic = PKG / "vendor" / "ffmpeg" / "LICENSE.txt"
        (dest / "LICENSE.txt").write_text(
            lic.read_text(encoding="utf-8", errors="replace") if lic.exists()
            else "FFmpeg (https://ffmpeg.org) - licencja GPL/LGPL. Kod źródłowy: https://ffmpeg.org/download.html\n",
            encoding="utf-8",
        )
        print(f"ffmpeg dołączony: {ff}" + (f" + {fp}" if fp else " (bez ffprobe - odczyt plików przez ffmpeg)"))
    else:
        print("UWAGA: aplikacja zbudowana BEZ ffmpeg - render wideo nie zadziała.")
    shutil.copy2(ROOT / "assets" / "fonts" / "OFL.txt", app / "FONTS-OFL.txt")
    return app


def build_installer(app: Path, icon: Path, ver: str) -> Path:
    stage = BUILD / "installer"
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    (stage / "version.txt").write_text(ver, encoding="utf-8")
    shutil.copy2(icon, stage / "icon.ico")
    shutil.copy2(ROOT / "assets" / "icon.png", stage / "icon.png")
    common = ["--onefile", "--windowed", "--icon", str(icon), "--specpath", str(stage),
              "--add-data", f"{stage / 'version.txt'}{SEP}.", "--add-data", f"{stage / 'icon.ico'}{SEP}.",
              "--add-data", f"{stage / 'icon.png'}{SEP}.", "--exclude-module", "numpy"]
    # 1) deinstalator (bez paczki) - trafia do folderu aplikacji
    pyinstaller(*common, "--name", "Odinstaluj ReelForge", "--distpath", str(stage / "un"), str(PKG / "installer" / "setup.py"))
    shutil.copy2(stage / "un" / "Odinstaluj ReelForge.exe", app / "Odinstaluj ReelForge.exe")
    # 2) paczka aplikacji
    payload = stage / "payload.zip"
    print("Pakuję aplikację…", flush=True)
    with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for f in sorted(app.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(app))
    # 3) instalator
    name = f"ReelForge-Setup-{ver}"
    pyinstaller(*common, "--name", name, "--distpath", str(DIST), "--add-data", f"{payload}{SEP}.", str(PKG / "installer" / "setup.py"))
    out = DIST / f"{name}.exe"
    print(f"\nGotowe: {out}  ({out.stat().st_size / 1048576:.0f} MB)")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-app", action="store_true")
    ap.add_argument("--allow-no-ffmpeg", action="store_true")
    args = ap.parse_args()
    if sys.platform != "win32":
        sys.exit("Instalator buduje się na Windows.")
    ver = version()
    subprocess.run([sys.executable, str(PKG / "make_icon.py")], check=True)
    icon = ROOT / "assets" / "icon.ico"
    app = DIST / "app" / "ReelForge" if args.skip_app else build_app(icon, args.allow_no_ffmpeg)
    build_installer(app, icon, ver)


if __name__ == "__main__":
    main()
