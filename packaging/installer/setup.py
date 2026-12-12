"""Instalator i deinstalator ReelForge dla Windows (bez uprawnień administratora).

Budowa pliku: ReelForge-Setup-X.exe = mały program instalatora + doklejone archiwum ZIP z aplikacją.
Archiwum jest czytane bezpośrednio z pliku .exe (bez rozpakowywania 200+ MB do folderu TEMP), więc okno
pojawia się od razu. Ten sam program bez archiwum to deinstalator ("Odinstaluj ReelForge.exe").

Instalacja:
- domyślnie %LOCALAPPDATA%\\Programs\\ReelForge (bez UAC), skróty na pulpicie i w menu Start,
  wpis w "Aplikacje zainstalowane",
- pliki trafiają najpierw do folderu tymczasowego obok celu i są podmieniane dopiero po poprawnym
  rozpakowaniu (sumy CRC) - przerwana instalacja nie psuje poprzedniej wersji,
- nigdy nie czyści obcego folderu: jeśli wskazany folder zawiera inne pliki, program trafia do podfolderu ReelForge,
- dane użytkownika (%LOCALAPPDATA%\\ReelForge) są osobno i aktualizacja ich nie dotyka,
- dziennik: %TEMP%\\ReelForge-Setup.log.

Parametry: --silent  --dir <folder>  --no-shortcuts  --no-register  --no-launch  --uninstall  --remove-data
"""

from __future__ import annotations

import argparse
import logging
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import zipfile
from collections.abc import Callable
from pathlib import Path

APP = "ReelForge"
PUBLISHER = "Szymon Pochopień"
EXE = "ReelForge.exe"
UNINSTALLER = "Odinstaluj ReelForge.exe"
MARKER = ".reelforge-install"
REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\ReelForge"
URL = "https://github.com/kameleon1312/ReelForge"
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
LOG_PATH = Path(tempfile.gettempdir()) / "ReelForge-Setup.log"

log = logging.getLogger("setup")
Progress = Callable[[float, str], None]


class SetupError(RuntimeError):
    """Błąd z czytelnym komunikatem dla użytkownika."""


def _setup_logging() -> None:
    try:
        h = logging.FileHandler(LOG_PATH, mode="a", encoding="utf-8")
    except OSError:
        return
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(h)
    log.setLevel(logging.INFO)


def resource(name: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    return base / name


def version() -> str:
    try:
        return resource("version.txt").read_text(encoding="utf-8").strip()
    except OSError:
        return "dev"


def _local() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")


def default_dir() -> Path:
    return _local() / "Programs" / APP


def data_dir() -> Path:
    return _local() / APP


def payload_path() -> Path | None:
    """Archiwum aplikacji: doklejone do instalatora (wydanie) albo payload.zip obok (testy)."""
    candidates = [Path(sys.executable)] if getattr(sys, "frozen", False) else []
    candidates += [resource("payload.zip"), Path(__file__).with_name("payload.zip")]
    for c in candidates:
        try:
            if c.is_file() and zipfile.is_zipfile(c):
                with zipfile.ZipFile(c) as z:
                    if EXE in z.namelist():
                        return c
        except (OSError, zipfile.BadZipFile):
            continue
    return None


def desktop_dir() -> Path:
    if sys.platform == "win32":
        try:  # prawdziwa ścieżka pulpitu (także przeniesionego do OneDrive)
            import ctypes
            from ctypes import wintypes

            buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 0x0010, None, 0, buf) == 0 and buf.value:  # CSIDL_DESKTOPDIRECTORY
                return Path(buf.value)
        except Exception:  # noqa: BLE001
            pass
    return Path.home() / "Desktop"


def start_menu_dir() -> Path:
    return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "Microsoft" / "Windows" / "Start Menu" / "Programs"


# --------------------------------------------------------------------------- bezpieczeństwo ścieżek


def _is_our_install(p: Path) -> bool:
    return (p / MARKER).exists() or (p / EXE).exists()


def _protected(p: Path) -> bool:
    """Foldery, których instalator nigdy nie przejmuje na własność."""
    try:
        r = p.resolve()
    except OSError:
        r = p
    if r == Path(r.anchor) or len(r.parts) <= 2:
        return True
    home = Path.home().resolve()
    special = {home, home / "Desktop", home / "Documents", home / "Downloads", home / "Pictures", home / "Videos", home / "Music",
               desktop_dir(), _local(), _local() / "Programs", Path(os.environ.get("APPDATA") or home), Path(tempfile.gettempdir())}
    for var in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData", "USERPROFILE"):
        if os.environ.get(var):
            special.add(Path(os.environ[var]))
    return any(r == s.resolve() if s.exists() else r == s for s in special)


def resolve_target(p: Path) -> Path:
    """Folder instalacji: wskazany, jeśli jest pusty lub to nasza instalacja; w innym razie podfolder ReelForge."""
    p = Path(os.path.expandvars(str(p))).expanduser()
    if not p.is_absolute():
        raise SetupError("Podaj pełną ścieżkę folderu instalacji (np. C:\\Programy\\ReelForge).")
    if p.exists() and not p.is_dir():
        raise SetupError(f"{p} jest plikiem, a nie folderem.")
    if _protected(p) or (p.exists() and any(p.iterdir()) and not _is_our_install(p)):
        p = p / APP
        if p.exists() and any(p.iterdir()) and not _is_our_install(p):
            raise SetupError(f"Folder {p} zawiera inne pliki. Wybierz pusty folder.")
    return p


# --------------------------------------------------------------------------- operacje


def app_running() -> bool:
    try:
        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {EXE}", "/NH"], capture_output=True, text=True,
                             timeout=20, creationflags=NO_WINDOW).stdout
        return EXE.lower() in out.lower()
    except (OSError, subprocess.SubprocessError):
        return False


def close_app() -> None:
    log.info("zamykam działający %s", EXE)
    subprocess.run(["taskkill", "/IM", EXE, "/F", "/T"], capture_output=True, creationflags=NO_WINDOW)
    for _ in range(50):
        if not app_running():
            time.sleep(0.3)  # system zwalnia blokady plików chwilę po zakończeniu procesu
            return
        time.sleep(0.2)
    raise SetupError("Nie udało się zamknąć ReelForge. Zamknij program ręcznie i spróbuj ponownie.")


def make_shortcut(lnk: Path, target: Path, icon: Path) -> None:
    lnk.parent.mkdir(parents=True, exist_ok=True)
    ps = (
        "$ErrorActionPreference='Stop';"
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:RF_LNK);"
        "$s.TargetPath=$env:RF_TARGET;$s.WorkingDirectory=$env:RF_DIR;$s.IconLocation=$env:RF_ICON;"
        "$s.Description='ReelForge - studio rolek i postów';$s.Save()"
    )
    env = dict(os.environ, RF_LNK=str(lnk), RF_TARGET=str(target), RF_DIR=str(target.parent), RF_ICON=f"{icon},0")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps], env=env,
                       capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW)
    if r.returncode != 0 or not lnk.exists():
        raise SetupError(f"Nie udało się utworzyć skrótu {lnk.name}: {(r.stderr or r.stdout).strip()[:300]}")


def register(install: Path, size_kb: int) -> None:
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REG_KEY) as k:
        vals = {
            "DisplayName": APP, "DisplayVersion": version(), "Publisher": PUBLISHER,
            "DisplayIcon": f"{install / EXE},0", "InstallLocation": str(install),
            "UninstallString": f'"{install / UNINSTALLER}"', "QuietUninstallString": f'"{install / UNINSTALLER}" --silent',
            "URLInfoAbout": URL, "InstallDate": time.strftime("%Y%m%d"),
        }
        for name, val in vals.items():
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, val)
        for name, val in (("EstimatedSize", size_kb), ("NoModify", 1), ("NoRepair", 1)):
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, val)


def unregister() -> None:
    try:
        import winreg

        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, REG_KEY)
    except OSError:
        pass


def registered_dir() -> Path | None:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_KEY) as k:
            return Path(winreg.QueryValueEx(k, "InstallLocation")[0])
    except OSError:
        return None


def _rmtree(p: Path, tries: int = 10) -> bool:
    for _ in range(tries):
        shutil.rmtree(p, ignore_errors=True)
        if not p.exists():
            return True
        time.sleep(0.5)
    return not p.exists()


def install(target: Path, desktop: bool = True, start_menu: bool = True, reg: bool = True,
            progress: Progress = lambda p, m: None) -> list[str]:
    """Instaluje aplikację. Zwraca listę ostrzeżeń (np. nieudany skrót) - instalacja i tak jest kompletna."""
    warnings: list[str] = []
    payload = payload_path()
    if payload is None:
        raise SetupError("Plik instalatora jest niekompletny (brak archiwum aplikacji). Pobierz instalator ponownie.")
    target = resolve_target(target)
    log.info("instalacja %s -> %s (archiwum: %s)", version(), target, payload)

    with zipfile.ZipFile(payload) as z:
        members = [m for m in z.infolist() if not m.is_dir()]
        total = sum(m.file_size for m in members) or 1
        parent = target.parent
        parent.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(parent).free
        need = int(total * 1.1) + 100 * 1024 * 1024
        if free < need:
            raise SetupError(f"Za mało miejsca na dysku: potrzeba {need / 1048576:.0f} MB, wolne {free / 1048576:.0f} MB.")
        if app_running():
            progress(1, "Zamykam działający ReelForge…")
            close_app()

        stage = parent / f".{target.name}.new-{os.getpid()}"
        _rmtree(stage)
        stage.mkdir()
        try:
            done = 0
            last = -1.0
            for m in members:
                dest = (stage / m.filename).resolve()
                if stage.resolve() not in dest.parents:
                    raise SetupError(f"Nieprawidłowa ścieżka w archiwum: {m.filename}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                with z.open(m) as src, open(dest, "wb") as out:  # odczyt sprawdza sumę CRC każdego pliku
                    shutil.copyfileobj(src, out, 1024 * 1024)
                done += m.file_size
                pct = 3 + 82 * done / total
                if pct - last >= 0.5:
                    progress(pct, "Kopiuję pliki programu…")
                    last = pct
            missing = [m.filename for m in members if not (stage / m.filename).is_file()]
            if missing:
                raise SetupError(f"Nie udało się zapisać {len(missing)} plików (np. {missing[0]}).")
            (stage / MARKER).write_text(version(), encoding="utf-8")
        except zipfile.BadZipFile as exc:
            _rmtree(stage)
            raise SetupError("Archiwum w instalatorze jest uszkodzone. Pobierz instalator ponownie.") from exc
        except BaseException:
            _rmtree(stage)
            raise

    progress(87, "Podmieniam pliki programu…")
    old = parent / f".{target.name}.old-{os.getpid()}"
    try:
        if target.exists():
            for attempt in range(10):
                try:
                    target.rename(old)
                    break
                except OSError:
                    if attempt == 3 and app_running():
                        close_app()
                    time.sleep(0.5)
            else:
                raise SetupError(f"Folder {target} jest używany przez inny program. Zamknij go i spróbuj ponownie.")
        stage.rename(target)
    except BaseException:
        if not target.exists() and old.exists():
            old.rename(target)  # przywracamy poprzednią wersję
        _rmtree(stage)
        raise
    if old.exists() and not _rmtree(old, 4):
        warnings.append(f"Nie udało się usunąć starych plików: {old}")
    log.info("pliki zainstalowane")

    icon = target / EXE
    if desktop:
        progress(92, "Tworzę skrót na pulpicie…")
        try:
            make_shortcut(desktop_dir() / f"{APP}.lnk", target / EXE, icon)
        except Exception as exc:  # noqa: BLE001
            log.warning("skrót pulpit: %s", exc)
            warnings.append(str(exc))
    if start_menu:
        progress(95, "Dodaję do menu Start…")
        try:
            make_shortcut(start_menu_dir() / f"{APP}.lnk", target / EXE, icon)
        except Exception as exc:  # noqa: BLE001
            log.warning("skrót menu Start: %s", exc)
            warnings.append(str(exc))
    if reg:
        progress(98, "Rejestruję w systemie…")
        try:
            size_kb = sum(f.stat().st_size for f in target.rglob("*") if f.is_file()) // 1024
            register(target, int(size_kb))
        except Exception as exc:  # noqa: BLE001
            log.warning("rejestr: %s", exc)
            warnings.append(f"Nie udało się dodać wpisu w Aplikacjach zainstalowanych: {exc}")
    progress(100, "Gotowe")
    log.info("instalacja zakończona, ostrzeżenia: %s", warnings)
    return warnings


def uninstall(target: Path, keep_data: bool, progress: Progress = lambda p, m: None) -> None:
    log.info("deinstalacja %s (dane: %s)", target, "zostają" if keep_data else "usuwane")
    if not _is_our_install(target) or _protected(target):
        raise SetupError(f"W folderze {target} nie ma instalacji ReelForge - nic nie usunięto.")
    if app_running():
        progress(10, "Zamykam ReelForge…")
        close_app()
    progress(30, "Usuwam skróty…")
    for lnk in (desktop_dir() / f"{APP}.lnk", start_menu_dir() / f"{APP}.lnk"):
        try:
            lnk.unlink()
        except OSError:
            pass
    reg = registered_dir()
    if reg is None or reg.resolve() == target.resolve():
        unregister()
    progress(50, "Usuwam pliki programu…")
    if not _rmtree(target):
        raise SetupError(f"Nie udało się usunąć wszystkich plików z {target}. Uruchom ponownie komputer i powtórz.")
    if not keep_data:
        progress(80, "Usuwam projekty i ustawienia…")
        _rmtree(data_dir())
    progress(100, "Gotowe")


def relaunch_from_temp(args: list[str]) -> None:
    """Deinstalator nie usunie sam siebie - uruchamia swoją kopię z folderu tymczasowego."""
    tmp = Path(tempfile.gettempdir()) / f"reelforge-uninstall-{os.getpid()}.exe"
    shutil.copy2(sys.executable, tmp)
    subprocess.Popen([str(tmp), *args, "--from-temp"], close_fds=True)


def cleanup_self_later() -> None:
    if getattr(sys, "frozen", False):
        subprocess.Popen(f'cmd /c ping 127.0.0.1 -n 4 > nul & del /f /q "{sys.executable}"', shell=True,
                         creationflags=NO_WINDOW)


def launch_app(target: Path) -> None:
    exe = target / EXE
    if exe.exists():
        subprocess.Popen([str(exe)], cwd=str(target), close_fds=True)


# --------------------------------------------------------------------------- interfejs


BG, CARD, LINE, TEXT, MUTED, ACCENT = "#0c0c12", "#181824", "#2a2a3c", "#ecebf4", "#9897ad", "#ff3d6e"


def _single_instance() -> bool:
    if sys.platform != "win32":
        return True
    try:
        import ctypes

        ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\ReelForgeSetup")
        return ctypes.windll.kernel32.GetLastError() != 183  # ERROR_ALREADY_EXISTS
    except Exception:  # noqa: BLE001
        return True


def _message(title: str, text: str, error: bool = True) -> None:
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, text, title, 0x10 if error else 0x40)
            return
        except Exception:  # noqa: BLE001
            pass
    print(f"{title}: {text}", file=sys.stderr)


class Wizard:
    def __init__(self, mode: str, target: Path):
        if sys.platform == "win32":
            try:
                import ctypes

                ctypes.windll.shcore.SetProcessDpiAwareness(1)  # ostre napisy na ekranach 125-200%
            except Exception:  # noqa: BLE001
                pass
        import tkinter as tk
        from tkinter import ttk

        self.tk, self.ttk = tk, ttk
        self.mode, self.target = mode, target
        self.events: queue.Queue[tuple] = queue.Queue()
        self.busy = False
        self.root = tk.Tk()
        self.scale = max(1.0, self.root.winfo_fpixels("1i") / 96)
        self.root.title(f"{APP} {version()} - " + ("instalacja" if mode == "install" else "odinstalowanie"))
        w, h = int(620 * self.scale), int(440 * self.scale)
        x = (self.root.winfo_screenwidth() - w) // 2
        y = (self.root.winfo_screenheight() - h) // 3
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self.root.resizable(False, False)
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        try:
            self.root.iconbitmap(default=str(resource("icon.ico")))
        except Exception:  # noqa: BLE001
            pass
        st = ttk.Style(self.root)
        st.theme_use("clam")
        st.configure(".", background=BG, foreground=TEXT, font=("Segoe UI", 10))
        st.configure("TFrame", background=BG)
        st.configure("TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 10))
        st.configure("Muted.TLabel", foreground=MUTED)
        st.configure("Title.TLabel", font=("Segoe UI Semibold", 20))
        st.configure("TCheckbutton", background=BG, foreground=TEXT, font=("Segoe UI", 10), focuscolor=BG,
                     indicatorbackground=CARD, indicatorforeground="white", indicatorrelief="flat", indicatormargin=(0, 0, 10, 0),
                     indicatorsize=int(15 * self.scale), upperbordercolor=LINE, lowerbordercolor=LINE)
        st.map("TCheckbutton", background=[("active", BG)], indicatorbackground=[("selected", ACCENT), ("active", LINE)],
               upperbordercolor=[("selected", ACCENT)], lowerbordercolor=[("selected", ACCENT)])
        st.configure("Accent.TButton", background=ACCENT, foreground="white", font=("Segoe UI Semibold", 10),
                     padding=(20, 8), borderwidth=0, focuscolor=ACCENT)
        st.map("Accent.TButton", background=[("disabled", "#5a2a38"), ("active", "#ff5a84")])
        st.configure("TButton", background=CARD, foreground=TEXT, padding=(14, 8), borderwidth=0, focuscolor=CARD)
        st.map("TButton", background=[("active", LINE)])
        st.configure("TEntry", fieldbackground=CARD, foreground=TEXT, insertcolor=TEXT, bordercolor=LINE,
                     lightcolor=LINE, darkcolor=LINE, padding=6)
        st.configure("Horizontal.TProgressbar", troughcolor=CARD, background=ACCENT, bordercolor=BG, lightcolor=ACCENT, darkcolor=ACCENT)
        self.frame = ttk.Frame(self.root, padding=int(28 * self.scale))
        self.frame.pack(fill="both", expand=True)
        self.logo = None
        try:
            img = tk.PhotoImage(file=str(resource("icon.png")))
            factor = max(1, round(img.width() / (64 * self.scale)))
            self.logo = img.subsample(factor, factor)
        except Exception:  # noqa: BLE001
            self.logo = None
        (self.page_welcome if mode == "install" else self.page_uninstall)()
        self.root.after(60, self.poll)
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(400, lambda: self.root.attributes("-topmost", False))

    # -- pętla zdarzeń: wątek roboczy wysyła komunikaty przez kolejkę, interfejs zmienia tylko wątek główny
    def poll(self) -> None:
        try:
            while True:
                kind, *data = self.events.get_nowait()
                if kind == "progress":
                    self.bar.configure(value=data[0])
                    self.msg.set(data[1])
                elif kind == "done":
                    self.busy = False
                    data[0]()
        except queue.Empty:
            pass
        self.root.after(60, self.poll)

    def report(self, p: float, m: str) -> None:
        self.events.put(("progress", p, m))

    def then(self, fn: Callable[[], None]) -> None:
        self.events.put(("done", fn))

    def on_close(self) -> None:
        if self.busy:
            from tkinter import messagebox

            messagebox.showinfo(APP, "Poczekaj, aż operacja się zakończy (przerwanie mogłoby zostawić niekompletne pliki).")
            return
        self.root.destroy()

    def clear(self) -> None:
        for w in self.frame.winfo_children():
            w.destroy()

    def header(self, title: str, sub: str) -> None:
        ttk = self.ttk
        row = ttk.Frame(self.frame)
        row.pack(fill="x", pady=(0, 18))
        if self.logo:
            ttk.Label(row, image=self.logo).pack(side="left", padx=(0, 16), anchor="n")
        box = ttk.Frame(row)
        box.pack(side="left", fill="x", expand=True)
        ttk.Label(box, text=title, style="Title.TLabel").pack(anchor="w")
        ttk.Label(box, text=sub, style="Muted.TLabel", wraplength=int(440 * self.scale), justify="left").pack(anchor="w")

    def buttons(self, *spec: tuple[str, Callable[[], None], bool]) -> None:
        bar = self.ttk.Frame(self.frame)
        bar.pack(side="bottom", fill="x")
        for i, (text, cmd, accent) in enumerate(reversed(spec)):
            b = self.ttk.Button(bar, text=text, command=cmd, style="Accent.TButton" if accent else "TButton")
            b.pack(side="right", padx=(8, 0) if i else 0)
            if accent:
                b.focus_set()
                self.root.bind("<Return>", lambda _e, c=cmd: c())

    def page_welcome(self) -> None:
        tk, ttk = self.tk, self.ttk
        self.clear()
        self.header(f"{APP} {version()}", "Studio rolek, postów i filmów sprzedażowych z agentem AI i publikacją na Instagram, TikTok i Facebook.")
        ttk.Label(self.frame, text="Folder instalacji").pack(anchor="w")
        row = ttk.Frame(self.frame)
        row.pack(fill="x", pady=(4, 14))
        self.dir_var = tk.StringVar(value=str(self.target))
        ttk.Entry(row, textvariable=self.dir_var).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Zmień…", command=self.browse).pack(side="left", padx=(8, 0))
        self.v_desktop = tk.BooleanVar(value=True)
        self.v_start = tk.BooleanVar(value=True)
        self.v_launch = tk.BooleanVar(value=True)
        for text, var in (("Skrót na pulpicie", self.v_desktop), ("Skrót w menu Start", self.v_start),
                          ("Uruchom ReelForge po instalacji", self.v_launch)):
            ttk.Checkbutton(self.frame, text=text, variable=var).pack(anchor="w", pady=3)
        existing = registered_dir()
        note = f"Twoje projekty i ustawienia: {data_dir()}"
        if existing and (existing / EXE).exists():
            note = "Wykryto zainstalowany ReelForge - zostanie zaktualizowany. Projekty i ustawienia zostają.\n" + note
        ttk.Label(self.frame, text=note, style="Muted.TLabel", wraplength=int(560 * self.scale), justify="left").pack(anchor="w", pady=(14, 0))
        self.buttons(("Zainstaluj", self.start_install, True), ("Anuluj", self.root.destroy, False))

    def browse(self) -> None:
        from tkinter import filedialog

        d = filedialog.askdirectory(initialdir=str(Path(self.dir_var.get()).parent), mustexist=False)
        if d:
            p = Path(d)
            self.dir_var.set(str(p if p.name.lower() == APP.lower() else p / APP))

    def page_progress(self, title: str) -> None:
        tk, ttk = self.tk, self.ttk
        self.clear()
        self.header(title, "To potrwa chwilę - nie zamykaj tego okna.")
        self.msg = tk.StringVar(value="Przygotowanie…")
        ttk.Label(self.frame, textvariable=self.msg).pack(anchor="w", pady=(10, 6))
        self.bar = ttk.Progressbar(self.frame, mode="determinate", maximum=100)
        self.bar.pack(fill="x", ipady=3)

    def run_work(self, work: Callable[[], Callable[[], None]]) -> None:
        self.busy = True

        def runner() -> None:
            try:
                nxt = work()
            except SetupError as exc:
                log.error("%s", exc)
                nxt = lambda e=str(exc): self.page_error(e)  # noqa: E731
            except Exception as exc:  # noqa: BLE001
                log.error("nieoczekiwany błąd:\n%s", traceback.format_exc())
                nxt = lambda e=f"{type(exc).__name__}: {exc}": self.page_error(e)  # noqa: E731
            self.then(nxt)

        threading.Thread(target=runner, daemon=True).start()

    def start_install(self) -> None:
        from tkinter import messagebox

        try:
            target = resolve_target(Path(self.dir_var.get().strip().strip('"')))
        except SetupError as exc:
            messagebox.showerror(APP, str(exc))
            return
        if app_running() and not messagebox.askyesno(APP, "ReelForge jest uruchomiony. Zamknąć go i kontynuować?\n(Zapisz najpierw otwarte projekty.)"):
            return
        desktop, start, launch = self.v_desktop.get(), self.v_start.get(), self.v_launch.get()
        self.page_progress("Instalowanie…")
        def work() -> Callable[[], None]:
            warnings = install(target, desktop, start, True, self.report)
            return lambda: self.page_done(target, launch, warnings)

        self.run_work(work)

    def page_done(self, target: Path, launch: bool, warnings: list[str]) -> None:
        ttk = self.ttk
        self.clear()
        self.header("Gotowe!", f"{APP} jest zainstalowany w {target}.")
        ttk.Label(self.frame, text="Uruchamiaj go ikoną ReelForge na pulpicie lub z menu Start.\n"
                                   "Na start otwórz Ustawienia i wklej klucz API Claude - reszta działa od razu.",
                  wraplength=int(560 * self.scale), justify="left").pack(anchor="w")
        if warnings:
            ttk.Label(self.frame, text="Uwagi:\n• " + "\n• ".join(warnings), style="Muted.TLabel",
                      wraplength=int(560 * self.scale), justify="left").pack(anchor="w", pady=(12, 0))

        def finish() -> None:
            if launch:
                launch_app(target)
            self.root.destroy()

        self.buttons(("Uruchom ReelForge" if launch else "Zakończ", finish, True))

    def page_error(self, err: str) -> None:
        ttk = self.ttk
        self.clear()
        self.header("Nie udało się", err)
        ttk.Label(self.frame, text=f"Szczegóły zapisano w dzienniku:\n{LOG_PATH}", style="Muted.TLabel",
                  wraplength=int(560 * self.scale), justify="left").pack(anchor="w")

        def open_log() -> None:
            try:
                os.startfile(LOG_PATH)  # type: ignore[attr-defined]
            except OSError:
                pass

        back = self.page_welcome if self.mode == "install" else self.page_uninstall
        self.buttons(("Pokaż dziennik", open_log, False), ("Spróbuj ponownie", back, False), ("Zamknij", self.root.destroy, True))

    def page_uninstall(self) -> None:
        tk, ttk = self.tk, self.ttk
        self.clear()
        self.header(f"Odinstaluj {APP}", f"Program zostanie usunięty z: {self.target}")
        self.v_data = tk.BooleanVar(value=False)
        ttk.Checkbutton(self.frame, text="Usuń także moje projekty, materiały i ustawienia", variable=self.v_data).pack(anchor="w")
        ttk.Label(self.frame, text=str(data_dir()), style="Muted.TLabel").pack(anchor="w", padx=(26, 0))
        self.buttons(("Odinstaluj", self.start_uninstall, True), ("Anuluj", self.root.destroy, False))

    def start_uninstall(self) -> None:
        from tkinter import messagebox

        keep = not self.v_data.get()
        if not keep and not messagebox.askyesno(APP, "Usunąć bezpowrotnie wszystkie projekty, materiały i ustawienia ReelForge?"):
            return
        self.page_progress("Usuwanie…")

        def work() -> Callable[[], None]:
            uninstall(self.target, keep, self.report)
            return self.page_removed

        self.run_work(work)

    def page_removed(self) -> None:
        self.clear()
        self.header("Odinstalowano", f"{APP} został usunięty z komputera.")
        self.buttons(("Zamknij", self.root.destroy, True))

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    _setup_logging()
    ap = argparse.ArgumentParser(description="Instalator ReelForge")
    ap.add_argument("--silent", action="store_true")
    ap.add_argument("--dir")
    ap.add_argument("--no-shortcuts", action="store_true")
    ap.add_argument("--no-register", action="store_true")
    ap.add_argument("--no-launch", action="store_true")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--remove-data", action="store_true", help="przy cichej deinstalacji usuń też dane użytkownika")
    ap.add_argument("--from-temp", action="store_true")
    args, _unknown = ap.parse_known_args()
    log.info("start %s %s argv=%s exe=%s", APP, version(), sys.argv[1:], sys.executable)

    is_uninstaller = args.uninstall or payload_path() is None
    if is_uninstaller:
        if getattr(sys, "frozen", False) and not args.from_temp:
            target = Path(args.dir) if args.dir else Path(sys.executable).parent
            fwd = ["--uninstall", "--dir", str(target)] + (["--silent"] if args.silent else []) + (["--remove-data"] if args.remove_data else [])
            relaunch_from_temp(fwd)
            return
        target = Path(args.dir) if args.dir else (registered_dir() or default_dir())
        try:
            if args.silent:
                uninstall(target, keep_data=not args.remove_data)  # dane użytkownika zostają, chyba że jawnie inaczej
            elif not _is_our_install(target):
                _message(APP, f"Nie znaleziono instalacji ReelForge w:\n{target}")
            else:
                Wizard("uninstall", target).run()
        finally:
            if args.from_temp:
                cleanup_self_later()
        return

    target = Path(args.dir) if args.dir else (registered_dir() or default_dir())
    if args.silent:
        last = {"p": -1}

        def report(p: float, m: str) -> None:
            if int(p) != last["p"]:
                last["p"] = int(p)
                print(f"[{int(p):3d}%] {m}", flush=True)

        warnings = install(target, desktop=not args.no_shortcuts, start_menu=not args.no_shortcuts,
                           reg=not args.no_register, progress=report)
        for w in warnings:
            print("UWAGA:", w, flush=True)
        if not args.no_launch:
            launch_app(resolve_target(target))
        return
    if not _single_instance():
        _message(APP, "Instalator ReelForge jest już otwarty.", error=False)
        return
    Wizard("install", target).run()


def _entry() -> None:
    try:
        main()
    except SetupError as exc:
        log.error("%s", exc)
        if "--silent" in sys.argv:
            print("BŁĄD:", exc, file=sys.stderr)
            sys.exit(1)
        _message(f"{APP} - instalator", f"{exc}\n\nDziennik: {LOG_PATH}")
        sys.exit(1)
    except Exception as exc:  # noqa: BLE001
        log.error("nieoczekiwany błąd:\n%s", traceback.format_exc())
        if "--silent" in sys.argv:
            traceback.print_exc()
            sys.exit(2)
        _message(f"{APP} - instalator", f"Wystąpił nieoczekiwany błąd:\n{type(exc).__name__}: {exc}\n\nDziennik: {LOG_PATH}")
        sys.exit(2)


if __name__ == "__main__":
    _entry()
