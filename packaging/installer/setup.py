"""Instalator i deinstalator ReelForge dla Windows (bez uprawnień administratora).

Instalator (ReelForge-Setup-X.exe) zawiera spakowaną aplikację (payload.zip). Instaluje ją w
%LOCALAPPDATA%\\Programs\\ReelForge, tworzy skróty (Pulpit, menu Start) i wpis w "Aplikacje
zainstalowane". Deinstalator ("Odinstaluj ReelForge.exe") to ten sam program bez paczki.

Parametry: --silent  --dir <folder>  --no-shortcuts  --no-register  --no-launch  --uninstall  --remove-data
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

APP = "ReelForge"
PUBLISHER = "Szymon Pochopień"
EXE = "ReelForge.exe"
UNINSTALLER = "Odinstaluj ReelForge.exe"
REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\ReelForge"
NO_WINDOW = 0x08000000


def resource(name: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    return base / name


def version() -> str:
    try:
        return resource("version.txt").read_text(encoding="utf-8").strip()
    except OSError:
        return "dev"


def default_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Programs" / APP


def data_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / APP


def desktop_dir() -> Path:
    try:  # prawdziwa ścieżka pulpitu (także przeniesionego do OneDrive)
        out = subprocess.run(["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
                             capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW).stdout.strip()
        if out:
            return Path(out)
    except (OSError, subprocess.SubprocessError):
        pass
    return Path.home() / "Desktop"


def start_menu_dir() -> Path:
    return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"


# --------------------------------------------------------------------------- operacje


def app_running() -> bool:
    try:
        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {EXE}", "/NH"], capture_output=True, text=True,
                             timeout=20, creationflags=NO_WINDOW).stdout
        return EXE.lower() in out.lower()
    except (OSError, subprocess.SubprocessError):
        return False


def close_app() -> None:
    subprocess.run(["taskkill", "/IM", EXE, "/F"], capture_output=True, creationflags=NO_WINDOW)
    for _ in range(30):
        if not app_running():
            return
        time.sleep(0.2)


def make_shortcut(lnk: Path, target: Path, icon: Path) -> None:
    lnk.parent.mkdir(parents=True, exist_ok=True)
    ps = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:RF_LNK);"
        "$s.TargetPath=$env:RF_TARGET;$s.WorkingDirectory=$env:RF_DIR;$s.IconLocation=$env:RF_ICON;"
        "$s.Description='ReelForge - studio rolek i postów';$s.Save()"
    )
    env = dict(os.environ, RF_LNK=str(lnk), RF_TARGET=str(target), RF_DIR=str(target.parent), RF_ICON=f"{icon},0")
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps], env=env,
                   capture_output=True, timeout=60, creationflags=NO_WINDOW, check=True)


def register(install: Path, size_kb: int) -> None:
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REG_KEY) as k:
        vals = {
            "DisplayName": APP, "DisplayVersion": version(), "Publisher": PUBLISHER,
            "DisplayIcon": str(install / EXE), "InstallLocation": str(install),
            "UninstallString": f'"{install / UNINSTALLER}"', "QuietUninstallString": f'"{install / UNINSTALLER}" --silent',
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


def install(target: Path, shortcuts: bool, reg: bool, progress=lambda p, m: None) -> None:  # type: ignore[no-untyped-def]
    payload = resource("payload.zip")
    if not payload.exists():
        raise RuntimeError("Instalator jest uszkodzony (brak paczki aplikacji)")
    if app_running():
        progress(0, "Zamykam działający ReelForge…")
        close_app()
    progress(2, "Usuwam poprzednią wersję…")
    if target.exists():
        for child in target.iterdir():  # aktualizacja: stare pliki programu (dane są w osobnym folderze)
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                try:
                    child.unlink()
                except OSError:
                    pass
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(payload) as z:
        members = z.infolist()
        total = sum(m.file_size for m in members) or 1
        done = 0
        for m in members:
            z.extract(m, target)
            done += m.file_size
            progress(5 + 85 * done / total, "Kopiuję pliki…")
    if shortcuts:
        progress(92, "Tworzę skróty…")
        icon = target / EXE
        make_shortcut(desktop_dir() / f"{APP}.lnk", target / EXE, icon)
        make_shortcut(start_menu_dir() / f"{APP}.lnk", target / EXE, icon)
    if reg:
        progress(97, "Rejestruję aplikację…")
        size_kb = sum(f.stat().st_size for f in target.rglob("*") if f.is_file()) // 1024
        register(target, int(size_kb))
    progress(100, "Gotowe")


def uninstall(target: Path, keep_data: bool) -> None:
    if app_running():
        close_app()
    for lnk in (desktop_dir() / f"{APP}.lnk", start_menu_dir() / f"{APP}.lnk"):
        try:
            lnk.unlink()
        except OSError:
            pass
    unregister()
    for _ in range(10):
        shutil.rmtree(target, ignore_errors=True)
        if not target.exists():
            break
        time.sleep(0.5)
    if not keep_data:
        shutil.rmtree(data_dir(), ignore_errors=True)


def relaunch_from_temp(args: list[str]) -> None:
    """Deinstalator nie usunie sam siebie - uruchamia kopię z folderu tymczasowego."""
    tmp = Path(tempfile.gettempdir()) / f"reelforge-uninstall-{os.getpid()}.exe"
    shutil.copy2(sys.executable, tmp)
    subprocess.Popen([str(tmp), *args, "--from-temp"], close_fds=True)


def cleanup_self_later() -> None:
    if getattr(sys, "frozen", False):
        subprocess.Popen(f'cmd /c ping 127.0.0.1 -n 4 > nul & del /f /q "{sys.executable}"', shell=True,
                         creationflags=NO_WINDOW)


# --------------------------------------------------------------------------- interfejs


BG, CARD, TEXT, MUTED, ACCENT = "#0c0c12", "#181824", "#ecebf4", "#9897ad", "#ff3d6e"


class Wizard:
    def __init__(self, mode: str, target: Path):
        import tkinter as tk
        from tkinter import ttk

        self.tk, self.ttk = tk, ttk
        self.mode, self.target = mode, target
        self.root = tk.Tk()
        self.root.title(f"{APP} {version()} - " + ("instalacja" if mode == "install" else "odinstalowanie"))
        self.root.geometry("600x420")
        self.root.resizable(False, False)
        self.root.configure(bg=BG)
        try:
            self.root.iconbitmap(str(resource("icon.ico")))
        except Exception:  # noqa: BLE001
            pass
        st = ttk.Style(self.root)
        st.theme_use("clam")
        st.configure("TFrame", background=BG)
        st.configure("TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 10))
        st.configure("Muted.TLabel", foreground=MUTED)
        st.configure("Title.TLabel", font=("Segoe UI Semibold", 20))
        st.configure("TCheckbutton", background=BG, foreground=TEXT, font=("Segoe UI", 10))
        st.map("TCheckbutton", background=[("active", BG)])
        st.configure("Accent.TButton", background=ACCENT, foreground="white", font=("Segoe UI Semibold", 10), padding=(18, 8), borderwidth=0)
        st.map("Accent.TButton", background=[("active", "#ff5a84"), ("disabled", "#5a2a38")])
        st.configure("TButton", background=CARD, foreground=TEXT, padding=(14, 8), borderwidth=0)
        st.map("TButton", background=[("active", "#24243a")])
        st.configure("TEntry", fieldbackground=CARD, foreground=TEXT, insertcolor=TEXT)
        st.configure("Horizontal.TProgressbar", troughcolor=CARD, background=ACCENT, bordercolor=BG, lightcolor=ACCENT, darkcolor=ACCENT)
        self.frame = ttk.Frame(self.root, padding=28)
        self.frame.pack(fill="both", expand=True)
        self.logo = None
        try:
            from PIL import Image, ImageTk  # noqa: F401 - opcjonalnie

            img = Image.open(resource("icon.png")).resize((64, 64))
            self.logo = ImageTk.PhotoImage(img)
        except Exception:  # noqa: BLE001
            try:
                self.logo = tk.PhotoImage(file=str(resource("icon.png"))).subsample(16, 16)
            except Exception:  # noqa: BLE001
                self.logo = None
        (self.page_welcome if mode == "install" else self.page_uninstall)()

    def clear(self) -> None:
        for w in self.frame.winfo_children():
            w.destroy()

    def header(self, title: str, sub: str) -> None:
        ttk = self.ttk
        row = ttk.Frame(self.frame)
        row.pack(fill="x", pady=(0, 18))
        if self.logo:
            ttk.Label(row, image=self.logo).pack(side="left", padx=(0, 16))
        box = ttk.Frame(row)
        box.pack(side="left")
        ttk.Label(box, text=title, style="Title.TLabel").pack(anchor="w")
        ttk.Label(box, text=sub, style="Muted.TLabel", wraplength=440, justify="left").pack(anchor="w")

    def page_welcome(self) -> None:
        tk, ttk = self.tk, self.ttk
        self.clear()
        self.header(f"{APP} {version()}", "Studio rolek, postów i filmów sprzedażowych z agentem AI i publikacją na Instagram, TikTok i Facebook.")
        ttk.Label(self.frame, text="Folder instalacji").pack(anchor="w")
        row = ttk.Frame(self.frame)
        row.pack(fill="x", pady=(4, 14))
        self.dir_var = tk.StringVar(value=str(self.target))
        ttk.Entry(row, textvariable=self.dir_var).pack(side="left", fill="x", expand=True, ipady=4)
        ttk.Button(row, text="Zmień…", command=self.browse).pack(side="left", padx=(8, 0))
        self.v_desktop = tk.BooleanVar(value=True)
        self.v_start = tk.BooleanVar(value=True)
        self.v_launch = tk.BooleanVar(value=True)
        ttk.Checkbutton(self.frame, text="Skrót na pulpicie", variable=self.v_desktop).pack(anchor="w", pady=2)
        ttk.Checkbutton(self.frame, text="Skrót w menu Start", variable=self.v_start).pack(anchor="w", pady=2)
        ttk.Checkbutton(self.frame, text="Uruchom ReelForge po instalacji", variable=self.v_launch).pack(anchor="w", pady=2)
        ttk.Label(self.frame, text=f"Twoje projekty i ustawienia: {data_dir()}", style="Muted.TLabel").pack(anchor="w", pady=(14, 0))
        bar = ttk.Frame(self.frame)
        bar.pack(side="bottom", fill="x")
        ttk.Button(bar, text="Anuluj", command=self.root.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(bar, text="Zainstaluj", style="Accent.TButton", command=self.start_install).pack(side="right")

    def browse(self) -> None:
        from tkinter import filedialog

        d = filedialog.askdirectory(initialdir=self.dir_var.get())
        if d:
            p = Path(d)
            self.dir_var.set(str(p if p.name.lower() == APP.lower() else p / APP))

    def page_progress(self, title: str) -> None:
        tk, ttk = self.tk, self.ttk
        self.clear()
        self.header(title, "To potrwa chwilę.")
        self.msg = tk.StringVar(value="Przygotowanie…")
        ttk.Label(self.frame, textvariable=self.msg).pack(anchor="w", pady=(10, 6))
        self.bar = ttk.Progressbar(self.frame, mode="determinate", maximum=100)
        self.bar.pack(fill="x", ipady=3)

    def set_progress(self, p: float, m: str) -> None:
        self.root.after(0, lambda: (self.bar.configure(value=p), self.msg.set(m)))

    def start_install(self) -> None:
        from tkinter import messagebox

        target = Path(self.dir_var.get()).expanduser()
        if app_running() and not messagebox.askyesno(APP, "ReelForge jest uruchomiony. Zamknąć go i kontynuować?"):
            return
        shortcuts = self.v_desktop.get() or self.v_start.get()
        desktop, start, launch = self.v_desktop.get(), self.v_start.get(), self.v_launch.get()
        self.page_progress("Instalowanie…")

        def work() -> None:
            try:
                install(target, False, True, self.set_progress)
                if shortcuts:
                    self.set_progress(95, "Tworzę skróty…")
                    if desktop:
                        make_shortcut(desktop_dir() / f"{APP}.lnk", target / EXE, target / EXE)
                    if start:
                        make_shortcut(start_menu_dir() / f"{APP}.lnk", target / EXE, target / EXE)
                self.root.after(0, lambda: self.page_done(target, launch))
            except Exception as exc:  # noqa: BLE001
                self.root.after(0, lambda e=exc: self.page_error(str(e)))

        threading.Thread(target=work, daemon=True).start()

    def page_done(self, target: Path, launch: bool) -> None:
        ttk = self.ttk
        self.clear()
        self.header("Gotowe!", f"{APP} jest zainstalowany. Znajdziesz go na pulpicie i w menu Start.")
        ttk.Label(self.frame, text="Na start: w aplikacji otwórz Ustawienia i wklej klucz API Claude - reszta działa od razu.",
                  style="Muted.TLabel", wraplength=540, justify="left").pack(anchor="w")
        bar = ttk.Frame(self.frame)
        bar.pack(side="bottom", fill="x")

        def finish() -> None:
            if launch:
                subprocess.Popen([str(target / EXE)], cwd=str(target), close_fds=True)
            self.root.destroy()

        ttk.Button(bar, text="Zakończ", style="Accent.TButton", command=finish).pack(side="right")

    def page_error(self, err: str) -> None:
        ttk = self.ttk
        self.clear()
        self.header("Coś poszło nie tak", err)
        bar = ttk.Frame(self.frame)
        bar.pack(side="bottom", fill="x")
        ttk.Button(bar, text="Zamknij", command=self.root.destroy).pack(side="right")

    def page_uninstall(self) -> None:
        tk, ttk = self.tk, self.ttk
        self.clear()
        self.header(f"Odinstaluj {APP}", f"Program zostanie usunięty z: {self.target}")
        self.v_data = tk.BooleanVar(value=False)
        ttk.Checkbutton(self.frame, text="Usuń także moje projekty, materiały i ustawienia", variable=self.v_data).pack(anchor="w")
        ttk.Label(self.frame, text=str(data_dir()), style="Muted.TLabel").pack(anchor="w", padx=(24, 0))
        bar = ttk.Frame(self.frame)
        bar.pack(side="bottom", fill="x")
        ttk.Button(bar, text="Anuluj", command=self.root.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(bar, text="Odinstaluj", style="Accent.TButton", command=self.start_uninstall).pack(side="right")

    def start_uninstall(self) -> None:
        keep = not self.v_data.get()
        self.page_progress("Usuwanie…")
        self.set_progress(30, "Usuwam pliki programu…")

        def work() -> None:
            try:
                uninstall(self.target, keep)
                self.root.after(0, self.page_removed)
            except Exception as exc:  # noqa: BLE001
                self.root.after(0, lambda e=exc: self.page_error(str(e)))

        threading.Thread(target=work, daemon=True).start()

    def page_removed(self) -> None:
        ttk = self.ttk
        self.clear()
        self.header("Odinstalowano", f"{APP} został usunięty z komputera.")
        bar = ttk.Frame(self.frame)
        bar.pack(side="bottom", fill="x")
        ttk.Button(bar, text="Zamknij", style="Accent.TButton", command=self.root.destroy).pack(side="right")

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    ap = argparse.ArgumentParser(description="Instalator ReelForge")
    ap.add_argument("--silent", action="store_true")
    ap.add_argument("--dir")
    ap.add_argument("--no-shortcuts", action="store_true")
    ap.add_argument("--no-register", action="store_true")
    ap.add_argument("--no-launch", action="store_true")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--keep-data", action="store_true")
    ap.add_argument("--remove-data", action="store_true", help="przy cichej deinstalacji usuń też dane użytkownika")
    ap.add_argument("--from-temp", action="store_true")
    args = ap.parse_args()

    exe_name = Path(sys.executable).name.lower()
    is_uninstaller = args.uninstall or "odinstaluj" in exe_name or "uninstall" in exe_name
    if is_uninstaller:
        target = Path(args.dir) if args.dir else (Path(sys.executable).parent if getattr(sys, "frozen", False) and not args.from_temp else default_dir())
        if getattr(sys, "frozen", False) and not args.from_temp:
            fwd = ["--uninstall", "--dir", str(target)] + (["--silent"] if args.silent else []) + (["--remove-data"] if args.remove_data else [])
            relaunch_from_temp(fwd)
            return
        if args.silent:
            uninstall(target, keep_data=not args.remove_data)  # dane użytkownika zostają, chyba że jawnie inaczej
        else:
            Wizard("uninstall", target).run()
        if args.from_temp:
            cleanup_self_later()
        return

    target = Path(args.dir) if args.dir else default_dir()
    if args.silent:
        last = {"p": -1, "m": ""}

        def report(p, m):
            if int(p) != last["p"] or m != last["m"]:
                last.update(p=int(p), m=m)
                print(f"[{int(p):3d}%] {m}", flush=True)

        install(target, shortcuts=not args.no_shortcuts, reg=not args.no_register, progress=report)
        if not args.no_launch:
            subprocess.Popen([str(target / EXE)], cwd=str(target), close_fds=True)
        return
    Wizard("install", target).run()


if __name__ == "__main__":
    main()
