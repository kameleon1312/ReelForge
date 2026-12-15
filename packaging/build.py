"""Buduje instalator Windows: dist/ReelForge-Setup-<wersja>.exe

Użycie (z katalogu projektu, w środowisku z `pip install -e ".[desktop,speech,build]"`):

    python packaging/build.py

Kroki:
1. ikona i metadane plików .exe (wersja, wydawca - widoczne we Właściwościach pliku),
2. ReelForge.exe (PyInstaller, folder z aplikacją, bez okna konsoli) + ffmpeg,
3. autotest zbudowanej aplikacji (każda zależność i funkcja studia na prawdziwych plikach),
4. program instalatora; ta sama kopia trafia do aplikacji jako "Odinstaluj ReelForge.exe",
5. instalator = program instalatora + doklejone archiwum ZIP z aplikacją,
6. próbna instalacja i deinstalacja w folderze tymczasowym (zgodność plików bajt w bajt).

Opcje: --skip-app (użyj zbudowanej już aplikacji)  --allow-no-ffmpeg (tylko do testów budowania)
       --offline (autotest bez internetu)  --no-verify (bez kroków 3 i 6)
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "packaging"
BUILD = ROOT / "build" / "pyinstaller"
DIST = ROOT / "dist"
SEP = ";" if sys.platform == "win32" else ":"
PUBLISHER = "Szymon Pochopień"


def version() -> str:
    sys.path.insert(0, str(ROOT / "src"))
    from reelforge import __version__

    return __version__


def pyinstaller(*args: str) -> None:
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
           "--workpath", str(BUILD), *args]
    name = args[args.index("--name") + 1] if "--name" in args else "?"
    print(f"> PyInstaller: {name}", flush=True)
    subprocess.run(cmd, check=True, cwd=ROOT)


def version_file(dest: Path, ver: str, description: str, filename: str) -> Path:
    nums = [int(x) if x.isdigit() else 0 for x in ver.split(".")[:3]]
    nums += [0] * (4 - len(nums))
    t = tuple(nums[:4])
    dest.write_text(f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(filevers={t}, prodvers={t}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('041504B0', [
      StringStruct('CompanyName', '{PUBLISHER}'),
      StringStruct('FileDescription', '{description}'),
      StringStruct('FileVersion', '{ver}'),
      StringStruct('InternalName', '{filename}'),
      StringStruct('LegalCopyright', '© {time.strftime("%Y")} {PUBLISHER}'),
      StringStruct('OriginalFilename', '{filename}'),
      StringStruct('ProductName', 'ReelForge'),
      StringStruct('ProductVersion', '{ver}')])]),
    VarFileInfo([VarStruct('Translation', [0x0415, 1200])])
  ]
)
""", encoding="utf-8")
    return dest


def find_ffmpeg() -> tuple[Path | None, Path | None]:
    vendor = PKG / "vendor" / "ffmpeg"
    ff, fp = vendor / "ffmpeg.exe", vendor / "ffprobe.exe"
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


WHISPER_BUNDLED = "small"  # model mowy w instalatorze: napisy działają offline od pierwszego uruchomienia


def fetch_whisper_model(name: str = WHISPER_BUNDLED) -> Path:
    """Pobiera (raz) model faster-whisper do packaging/vendor/models - trafia do instalatora."""
    dest = PKG / "vendor" / "models" / f"faster-whisper-{name}"
    if (dest / "model.bin").exists():
        return dest
    print(f"Pobieram model mowy '{name}' (jednorazowo)…", flush=True)
    from huggingface_hub import snapshot_download

    snapshot_download(f"Systran/faster-whisper-{name}", local_dir=str(dest),
                      allow_patterns=["config.json", "model.bin", "tokenizer.json", "vocabulary.*", "preprocessor_config.json"])
    if not (dest / "model.bin").exists():
        sys.exit(f"Nie udało się pobrać modelu mowy {name}")
    return dest


def soundfont_dir() -> Path:
    """Brzmienia instrumentów dla kompozytora (GeneralUser GS) - plik trzeba umieścić ręcznie, nie jest częścią repozytorium."""
    d = PKG / "vendor" / "soundfont"
    if not (d / "GeneralUser-GS.sf2").is_file() or not (d / "GeneralUser-LICENSE.txt").is_file():
        sys.exit(f"Brak brzmień: umieść GeneralUser-GS.sf2 i GeneralUser-LICENSE.txt w {d}\n"
                 "(strona autora: https://schristiancollins.com/generaluser.php)")
    return d


def build_app(icon: Path, ver: str, allow_no_ffmpeg: bool) -> Path:
    ff, fp = find_ffmpeg()
    if ff is None and not allow_no_ffmpeg:
        sys.exit("Brak ffmpeg: umieść ffmpeg.exe (i ffprobe.exe) w packaging/vendor/ffmpeg/ albo `pip install imageio-ffmpeg`.")
    sf = soundfont_dir()
    BUILD.mkdir(parents=True, exist_ok=True)
    vf = version_file(BUILD / "version-app.txt", ver, "ReelForge - studio rolek i postów", "ReelForge.exe")
    web = ROOT / "src" / "reelforge" / "web"
    args = [
        "--name", "ReelForge", "--windowed", "--onedir", "--noupx", "--icon", str(icon), "--version-file", str(vf),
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
        "--collect-all", "onnxruntime",
        "--collect-data", "edge_tts",
        "--collect-data", "certifi",
        "--collect-submodules", "truststore",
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
    shutil.copy2(ROOT / "assets" / "fonts" / "OFL-fonts.txt", app / "FONTS-OFL-pozostale.txt")
    (app / "soundfont").mkdir(exist_ok=True)
    for f in ("GeneralUser-GS.sf2", "GeneralUser-LICENSE.txt"):
        shutil.copy2(sf / f, app / "soundfont" / f)
    for dll in app.rglob("opencv_videoio_ffmpeg*.dll"):  # program używa własnego ffmpeg.exe
        dll.unlink()
    model = fetch_whisper_model()
    shutil.copytree(model, app / "models" / model.name, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns(".cache", ".gitattributes", "README.md"))
    print(f"model mowy dołączony: {model.name}")
    return app


def selftest(app: Path, offline: bool) -> None:
    report = BUILD / "selftest.txt"
    report.unlink(missing_ok=True)
    print("Autotest zbudowanej aplikacji…", flush=True)
    cmd = [str(app / "ReelForge.exe"), "--selftest", str(report)] + (["--offline"] if offline else [])
    code = subprocess.run(cmd, timeout=1800).returncode
    print(report.read_text(encoding="utf-8") if report.exists() else "(brak raportu)")
    if code != 0:
        sys.exit(f"Autotest nie przeszedł (kod {code}) - instalator NIE został zbudowany.")


def build_installer(app: Path, icon: Path, ver: str) -> Path:
    stage = BUILD / "installer"
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    (stage / "version.txt").write_text(ver, encoding="utf-8")
    shutil.copy2(icon, stage / "icon.ico")
    shutil.copy2(ROOT / "assets" / "icon.png", stage / "icon.png")
    vf = version_file(stage / "version-setup.txt", ver, "Instalator ReelForge", f"ReelForge-Setup-{ver}.exe")
    # 1) program instalatora/deinstalatora (bez aplikacji w środku - mały i szybko startuje)
    pyinstaller("--onefile", "--windowed", "--noupx", "--icon", str(icon), "--version-file", str(vf),
                "--specpath", str(stage), "--distpath", str(stage / "bin"), "--name", "setup",
                "--add-data", f"{stage / 'version.txt'}{SEP}.", "--add-data", f"{stage / 'icon.ico'}{SEP}.",
                "--add-data", f"{stage / 'icon.png'}{SEP}.",
                "--exclude-module", "numpy", "--exclude-module", "PIL", "--exclude-module", "reelforge",
                str(PKG / "installer" / "setup.py"))
    stub = stage / "bin" / "setup.exe"
    shutil.copy2(stub, app / "Odinstaluj ReelForge.exe")
    # 2) archiwum aplikacji
    payload = stage / "payload.zip"
    print("Pakuję aplikację…", flush=True)
    files = sorted(f for f in app.rglob("*") if f.is_file())
    with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for f in files:
            z.write(f, f.relative_to(app).as_posix())
    # 3) instalator = program + archiwum (zipfile czyta archiwum od końca pliku .exe)
    out = DIST / f"ReelForge-Setup-{ver}.exe"
    DIST.mkdir(exist_ok=True)
    for old in DIST.glob("ReelForge-Setup-*.exe"):
        old.unlink()
    with open(out, "wb") as dst:
        for part in (stub, payload):
            with open(part, "rb") as src:
                shutil.copyfileobj(src, dst, 4 * 1024 * 1024)
    with zipfile.ZipFile(out) as z:
        bad = z.testzip()
        if bad or "ReelForge.exe" not in z.namelist():
            sys.exit(f"Archiwum w instalatorze jest uszkodzone ({bad})")
    print(f"Instalator: {out}  ({out.stat().st_size / 1048576:.0f} MB, {len(files)} plików)")
    return out


def _digest(p: Path) -> str:
    h = hashlib.sha1()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_install(installer: Path, app: Path) -> None:
    """Próbna cicha instalacja (bez skrótów i wpisu w systemie), porównanie plików i deinstalacja."""
    print("Próbna instalacja…", flush=True)
    tmp = Path(tempfile.mkdtemp(prefix="reelforge-verify-"))
    target = tmp / "ReelForge"
    try:
        r = subprocess.run([str(installer), "--silent", "--dir", str(target), "--no-shortcuts", "--no-register", "--no-launch"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
        if r.returncode != 0:
            sys.exit(f"Próbna instalacja nie powiodła się:\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}")
        src = {f.relative_to(app).as_posix(): f for f in app.rglob("*") if f.is_file()}
        dst = {f.relative_to(target).as_posix(): f for f in target.rglob("*") if f.is_file()}
        missing = sorted(set(src) - set(dst))
        if missing:
            sys.exit(f"Po instalacji brakuje {len(missing)} plików, np. {missing[:3]}")
        differ = [k for k in src if _digest(src[k]) != _digest(dst[k])]
        if differ:
            sys.exit(f"{len(differ)} plików po instalacji różni się od zbudowanych, np. {differ[:3]}")
        print(f"  zainstalowano {len(dst)} plików - identyczne z zbudowanymi")
        print("Próbna deinstalacja…", flush=True)
        un = tmp / "uninstall.exe"
        shutil.copy2(target / "Odinstaluj ReelForge.exe", un)
        r = subprocess.run([str(un), "--uninstall", "--silent", "--dir", str(target), "--from-temp"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        if r.returncode != 0 or target.exists():
            sys.exit(f"Próbna deinstalacja nie powiodła się (kod {r.returncode}): {r.stderr[-1000:]}")
        print("  deinstalacja OK")
    finally:
        time.sleep(5)  # deinstalator kasuje swoją kopię po chwili
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-app", action="store_true")
    ap.add_argument("--allow-no-ffmpeg", action="store_true")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--no-verify", action="store_true")
    args = ap.parse_args()
    if sys.platform != "win32":
        sys.exit("Instalator buduje się na Windows.")
    ver = version()
    subprocess.run([sys.executable, str(PKG / "make_icon.py")], check=True)
    icon = ROOT / "assets" / "icon.ico"
    app = DIST / "app" / "ReelForge" if args.skip_app else build_app(icon, ver, args.allow_no_ffmpeg)
    (app / "Odinstaluj ReelForge.exe").unlink(missing_ok=True)
    if not args.no_verify:
        selftest(app, args.offline)
    installer = build_installer(app, icon, ver)
    if not args.no_verify:
        verify_install(installer, app)
    print(f"\nGotowe: {installer}")


if __name__ == "__main__":
    main()
