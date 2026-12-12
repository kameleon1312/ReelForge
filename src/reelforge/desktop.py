"""ReelForge jako aplikacja desktopowa: własne okno, serwer w tle, dane w profilu użytkownika.

Uruchomienie: `reelforge-desktop` (albo ReelForge.exe z instalatora).
- dane: %LOCALAPPDATA%\\ReelForge (Windows), ~/Library/Application Support/ReelForge (macOS), ~/.local/share/reelforge
- konfiguracja: plik .env w katalogu danych (edytowany z panelu: Ustawienia)
- jedna instancja: ponowne uruchomienie przywołuje istniejące okno
"""

from __future__ import annotations

import json
import logging
import os
import socket
import sys
import threading
import time
import urllib.request
from logging.handlers import RotatingFileHandler
from pathlib import Path

APP_NAME = "ReelForge"


def data_home() -> Path:
    override = os.environ.get("REELFORGE_HOME")
    if override:
        return Path(override)
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / APP_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "reelforge"


def _prepare_env(home: Path) -> None:
    """Ustawia zmienne przed importem aplikacji (ustawienia czytane przy starcie)."""
    from .config import ensure_secret_key

    home.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("REELFORGE_DATA_DIR", str(home / "data"))
    os.environ.setdefault("REELFORGE_ENV_FILE", str(home / ".env"))
    os.environ["REELFORGE_DESKTOP"] = "1"
    if not os.environ.get("REELFORGE_SECRET_KEY"):
        os.environ["REELFORGE_SECRET_KEY"] = ensure_secret_key(home / "secret.key")
    os.chdir(home)  # lokalny .env (jeśli ktoś go stworzy) też trafia do katalogu danych


def _logging(home: Path) -> None:
    logs = home / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(logs / "reelforge.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    if sys.stderr is None or not hasattr(sys.stderr, "write"):  # aplikacja okienkowa bez konsoli
        sys.stdout = sys.stderr = open(logs / "console.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115


def _free_port(preferred: int = 8765) -> int:
    for port in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    raise RuntimeError("Brak wolnego portu")


def _healthy(url: str, timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(url + "/health", timeout=timeout) as r:
            return r.status == 200
    except OSError:
        return False


def _instance_file(home: Path) -> Path:
    return home / "instance.json"


def _running_instance(home: Path) -> str | None:
    f = _instance_file(home)
    try:
        url = json.loads(f.read_text(encoding="utf-8"))["url"]
    except (OSError, ValueError, KeyError):
        return None
    return url if _healthy(url) else None


def _message(title: str, text: str) -> None:
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, text, title, 0x40)
            return
        except Exception:  # noqa: BLE001
            pass
    print(f"{title}: {text}")


class Server:
    def __init__(self, port: int):
        import uvicorn

        from .web.app import create_app

        self.url = f"http://127.0.0.1:{port}"
        config = uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="warning", access_log=False)
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, name="reelforge-server", daemon=True)

    def start(self, timeout: float = 30) -> None:
        self.thread.start()
        end = time.time() + timeout
        while time.time() < end:
            if self.server.started and _healthy(self.url, 1):
                return
            if not self.thread.is_alive():
                break
            time.sleep(0.1)
        raise RuntimeError("Serwer ReelForge nie wystartował - szczegóły w logs/reelforge.log")

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=8)


def _open_window(url: str, home: Path) -> bool:
    """Okno aplikacji (WebView2/WebKit). False = brak silnika - użyjemy przeglądarki."""
    try:
        import webview
    except Exception:  # noqa: BLE001
        logging.getLogger("reelforge.desktop").warning("Brak pakietu pywebview - otwieram przeglądarkę")
        return False
    try:
        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    except Exception:  # noqa: BLE001 - starsze wersje pywebview
        pass
    webview.create_window(
        APP_NAME, url, width=1480, height=920, min_size=(1100, 700), background_color="#0c0c12", text_select=True,
    )
    try:
        webview.start(private_mode=False, storage_path=str(home / "webview"))
    except Exception:  # noqa: BLE001 - np. brak WebView2
        logging.getLogger("reelforge.desktop").exception("Nie udało się otworzyć okna aplikacji")
        return False
    return True


def _browser_fallback(url: str) -> None:
    """Bez silnika okna: panel w domyślnej przeglądarce + małe okno sterujące (zamknięcie = wyłączenie)."""
    import webbrowser

    webbrowser.open(url)
    try:
        import tkinter as tk

        root = tk.Tk()
        root.title(APP_NAME)
        root.geometry("360x150")
        root.configure(bg="#13131c")
        tk.Label(root, text="ReelForge działa", fg="white", bg="#13131c", font=("Segoe UI", 13, "bold")).pack(pady=(18, 4))
        tk.Label(root, text=url, fg="#9897ad", bg="#13131c").pack()
        row = tk.Frame(root, bg="#13131c")
        row.pack(pady=14)
        tk.Button(row, text="Otwórz panel", command=lambda: webbrowser.open(url)).pack(side="left", padx=6)
        tk.Button(row, text="Zamknij ReelForge", command=root.destroy).pack(side="left", padx=6)
        root.mainloop()
    except Exception:  # noqa: BLE001 - brak Tk: działamy do przerwania
        while True:
            time.sleep(3600)


def main() -> None:
    if "--mcp" in sys.argv:  # serwer MCP dla Claude Code (stdio) - bez okna
        from .mcp_server import main as mcp_main

        mcp_main()
        return
    if "--selftest" in sys.argv:  # autotest zainstalowanej aplikacji (instalator/budowanie, diagnostyka)
        from .selftest import run

        sys.exit(run(sys.argv[sys.argv.index("--selftest") + 1:]))
    home = data_home()
    _prepare_env(home)
    _logging(home)
    log = logging.getLogger("reelforge.desktop")

    existing = _running_instance(home)
    if existing:
        # druga instancja: otwieramy kolejne okno tego samego serwera zamiast drugiego serwera
        log.info("ReelForge już działa (%s) - otwieram okno", existing)
        if not _open_window(existing, home):
            import webbrowser

            webbrowser.open(existing)
        return

    try:
        server = Server(_free_port())
        server.start()
    except Exception as exc:  # noqa: BLE001
        log.exception("Start nie powiódł się")
        _message(APP_NAME, f"Nie udało się uruchomić ReelForge:\n{exc}\n\nLogi: {home / 'logs'}")
        sys.exit(1)

    _instance_file(home).write_text(json.dumps({"url": server.url, "pid": os.getpid()}), encoding="utf-8")
    log.info("ReelForge działa: %s (dane: %s)", server.url, home)
    try:
        if not _open_window(server.url, home):
            _browser_fallback(server.url)
    finally:
        _instance_file(home).unlink(missing_ok=True)
        server.stop()
        log.info("ReelForge zamknięty")


if __name__ == "__main__":
    main()
