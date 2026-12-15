"""Serwer MCP: Claude Code jako agent ReelForge - bez klucza API, na subskrypcji Claude Code.

Claude Code uruchamia ten serwer i dostaje wszystkie narzędzia studia (montaż, render, napisy,
lektor, muzyka, Reżyser, publikacja) oraz instrukcje producenta treści i profil marki.
Dane są wspólne z aplikacją ReelForge (ta sama biblioteka, treści i ustawienia).

Podłączenie (raz):
    claude mcp add --scope user reelforge -- "%LOCALAPPDATA%\\Programs\\ReelForge\\ReelForge.exe" --mcp
albo z kodu źródłowego:
    claude mcp add --scope user reelforge -- python -m reelforge.mcp_server

Protokół: JSON-RPC 2.0, jedna wiadomość na linię (stdio), wersje MCP 2024-11-05 … 2025-06-18.
"""

from __future__ import annotations

import io
import json
import logging
import os
import shutil
import sys
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, BinaryIO

SUPPORTED = ("2025-06-18", "2025-03-26", "2024-11-05")
log = logging.getLogger("reelforge.mcp")

READ_ONLY = {"get_brand", "list_assets", "view_asset", "list_content", "get_content", "list_accounts", "tiktok_creator_info",
             "list_publications", "get_performance", "analyze_music", "analyze_footage", "list_styles", "app_status", "open_in_app"}

CLAUDE_CODE_NOTES = """
# Praca w Claude Code (serwer MCP ReelForge)
- Jesteś agentem ReelForge uruchomionym w Claude Code: narzędzia mcp__reelforge__* to pełne studio montażowe.
  Program działa offline - nie potrzebuje klucza API; teksty, haczyki i opisy piszesz sam.
- Pliki użytkownika z dysku dodajesz do biblioteki narzędziem import_files (ścieżki bezwzględne, także całe foldery).
  Gotowe filmy i grafiki kopiujesz tam, gdzie chce użytkownik, narzędziem export_content.
- Wyniki renderu mają ścieżki plików (pole "pliki") - możesz obejrzeć klatki podglądu narzędziem Read.
- open_in_app otwiera treść w aplikacji ReelForge (edytor timeline, podgląd, publikacja).
- Publikacje zaplanowane narzędziem schedule_publication wysyła harmonogram aplikacji ReelForge -
  przypomnij użytkownikowi, że aplikacja musi być uruchomiona o czasie publikacji.
- Lektor: generate_voiceover z voice='auto' używa polskiego głosu offline (Windows) - działa bez internetu.
"""


# --------------------------------------------------------------------------- przygotowanie środowiska


def _prepare() -> None:
    """Te same dane co aplikacja desktopowa (chyba że ustawiono REELFORGE_DATA_DIR - np. tryb serwerowy)."""
    if os.environ.get("REELFORGE_DATA_DIR") and not os.environ.get("REELFORGE_MCP_USE_APP_DATA"):
        return
    from .desktop import _prepare_env, data_home

    _prepare_env(data_home())
    os.environ.pop("REELFORGE_DESKTOP", None)


def _logging() -> None:
    from .config import get_settings

    logs = get_settings().data_dir.parent / "logs" if os.environ.get("REELFORGE_ENV_FILE") else Path("logs")
    try:
        logs.mkdir(parents=True, exist_ok=True)
        h: logging.Handler = logging.FileHandler(logs / "mcp.log", encoding="utf-8")
    except OSError:
        h = logging.StreamHandler(sys.stderr if sys.stderr else io.StringIO())
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(h)


# --------------------------------------------------------------------------- narzędzia dodatkowe (tylko MCP)


def _extra_tools() -> list[dict[str, Any]]:
    return [
        {
            "name": "import_files",
            "description": "Dodaje pliki z dysku (zdjęcia, wideo, muzykę, logo) do biblioteki ReelForge. Ścieżki bezwzględne; folder = wszystkie obsługiwane pliki w środku (bez podfolderów). Zwraca identyfikatory zasobów do użycia w montażu.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "paths": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 200},
                    "description": {"type": "string", "description": "Opis materiału (pomaga dobierać ujęcia)"},
                    "is_logo": {"type": "boolean", "description": "Plik to logo marki"},
                },
                "required": ["paths"],
            },
        },
        {
            "name": "export_content",
            "description": "Kopiuje gotowe pliki treści (mp4/jpg) do wskazanego folderu. Domyślnie: Wideo\\ReelForge użytkownika.",
            "input_schema": {
                "type": "object",
                "properties": {"content_id": {"type": "string"}, "folder": {"type": "string", "description": "Folder docelowy (ścieżka bezwzględna)"}},
                "required": ["content_id"],
            },
        },
        {
            "name": "open_in_app",
            "description": "Otwiera aplikację ReelForge (opcjonalnie od razu treść w edytorze) - do ręcznych poprawek na timeline, podglądu i publikacji.",
            "input_schema": {"type": "object", "properties": {"content_id": {"type": "string"}, "editor": {"type": "boolean"}}},
        },
        {
            "name": "app_status",
            "description": "Stan studia: folder danych, liczba materiałów i treści, głosy offline, model mowy, ffmpeg, połączone konta.",
            "input_schema": {"type": "object", "properties": {}},
        },
    ]


def _import_files(inp: dict[str, Any]) -> dict[str, Any]:
    from .db import session_scope
    from .services.assets import AssetError, detect_kind, ingest

    files: list[Path] = []
    for raw in inp.get("paths", []):
        p = Path(os.path.expandvars(str(raw))).expanduser()
        if p.is_dir():
            files += sorted(f for f in p.iterdir() if f.is_file() and detect_kind(f.name) != "other")
        elif p.is_file():
            files.append(p)
        else:
            raise FileNotFoundError(f"Nie ma takiego pliku ani folderu: {p}")
    if not files:
        raise ValueError("Brak obsługiwanych plików (zdjęcia, wideo, audio)")
    added, errors = [], []
    for f in files[:200]:
        try:
            with session_scope() as s:
                a = ingest(s, f, f.name, description=str(inp.get("description", "")), is_logo=bool(inp.get("is_logo")))
                added.append({"asset_id": a.id, "plik": f.name, "rodzaj": a.kind,
                              "czas_s": round(a.duration, 1) if a.duration else None,
                              "rozmiar": f"{a.width}x{a.height}" if a.width else None})
        except (AssetError, OSError, ValueError) as exc:
            errors.append(f"{f.name}: {exc}")
    return {"dodano": added, "bledy": errors, "next": "Użyj asset_id w montażu (create_video, direct_reel) albo obejrzyj view_asset."}


def _export(inp: dict[str, Any]) -> dict[str, Any]:
    from .config import get_settings
    from .db import ContentItem, session_scope

    with session_scope() as s:
        c = s.get(ContentItem, str(inp["content_id"]))
        if c is None:
            raise ValueError("Nie ma takiej treści")
        if not c.outputs:
            raise ValueError("Treść nie ma jeszcze wyrenderowanych plików")
        outs, title = list(c.outputs), c.title
    folder = Path(os.path.expandvars(str(inp.get("folder") or ""))).expanduser() if inp.get("folder") else Path.home() / "Videos" / "ReelForge"
    folder.mkdir(parents=True, exist_ok=True)
    safe = " ".join("".join(ch for ch in title if ch.isalnum() or ch in " -_").split())[:60] or "ReelForge"
    copied = []
    for i, rel in enumerate(outs):
        src = get_settings().media_dir / rel
        suffix = f" ({i + 1})" if len(outs) > 1 else ""
        dest = folder / f"{safe}{suffix}{src.suffix}"
        n = 2
        while dest.exists():
            dest = folder / f"{safe}{suffix} - {n}{src.suffix}"
            n += 1
        shutil.copy2(src, dest)
        copied.append(str(dest))
    return {"skopiowano": copied}


def _app_url() -> str | None:
    from .desktop import _running_instance, data_home

    try:
        return _running_instance(data_home())
    except Exception:  # noqa: BLE001
        return None


def _open_in_app(inp: dict[str, Any]) -> dict[str, Any]:
    import subprocess
    import webbrowser

    cid = inp.get("content_id")
    path = (f"/content/{cid}/editor" if inp.get("editor") else f"/content/{cid}") if cid else "/"
    url = _app_url()
    if url:
        webbrowser.open(url + path)
        return {"otwarto": url + path}
    exe = Path(sys.executable)
    if getattr(sys, "frozen", False) and exe.name.lower() == "reelforge.exe":
        subprocess.Popen([str(exe)], cwd=str(exe.parent), close_fds=True)
        return {"uruchomiono": "Aplikacja ReelForge startuje", "sciezka_w_aplikacji": path}
    return {"info": "Aplikacja ReelForge nie jest uruchomiona - otwórz ją ze skrótu na pulpicie.", "sciezka_w_aplikacji": path}


def _status(_inp: dict[str, Any] | None = None) -> dict[str, Any]:
    from sqlalchemy import func, select

    from .config import get_settings
    from .db import Account, Asset, ContentItem, session_scope
    from .render import ffmpeg
    from .services import speech, voice

    st = get_settings()
    with session_scope() as s:
        n_assets = s.scalar(select(func.count()).select_from(Asset))
        n_content = s.scalar(select(func.count()).select_from(ContentItem))
        accounts = [f"{a.platform}: {a.name}" for a in s.scalars(select(Account)).all()]
    return {
        "dane": str(st.data_dir.resolve()), "materialy": n_assets, "tresci": n_content, "konta": accounts,
        "tryb_offline": st.offline, "glosy_offline": [v.label for v in voice.offline_voices()],
        "model_mowy": speech.model_status(), "ffmpeg": ffmpeg.version() or "brak",
        "aplikacja": _app_url() or "nie jest uruchomiona",
    }


EXTRA_HANDLERS = {"import_files": _import_files, "export_content": _export, "open_in_app": _open_in_app, "app_status": _status}


# --------------------------------------------------------------------------- konwersja wyników


def _to_mcp_blocks(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for b in blocks:
        if b.get("type") == "image" and isinstance(b.get("source"), dict):
            src = b["source"]
            out.append({"type": "image", "data": src.get("data", ""), "mimeType": src.get("media_type", "image/jpeg")})
        elif b.get("type") == "text":
            out.append({"type": "text", "text": str(b.get("text", ""))})
        else:
            out.append({"type": "text", "text": json.dumps(b, ensure_ascii=False, default=str)[:4000]})
    return out


def _files_block(content_ids: list[str]) -> dict[str, Any] | None:
    from .config import get_settings
    from .db import ContentItem, session_scope

    info = []
    url = _app_url()
    with session_scope() as s:
        for cid in dict.fromkeys(content_ids):
            c = s.get(ContentItem, cid)
            if c is None:
                continue
            item: dict[str, Any] = {"content_id": cid, "status": c.status,
                                    "pliki": [str((get_settings().media_dir / o).resolve()) for o in (c.outputs or [])]}
            if url:
                item["w_aplikacji"] = f"{url}/content/{cid}"
            info.append(item)
    return {"type": "text", "text": json.dumps({"tresci": info}, ensure_ascii=False)} if info else None


# --------------------------------------------------------------------------- serwer


class Server:
    def __init__(self, inp: BinaryIO, out: BinaryIO):
        self.inp, self.out = inp, out
        self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="mcp-tool")
        self._tools: list[dict[str, Any]] | None = None

    # -- wysyłanie
    def send(self, msg: dict[str, Any]) -> None:
        data = (json.dumps(msg, ensure_ascii=False, default=str) + "\n").encode("utf-8")
        with self.lock:
            self.out.write(data)
            self.out.flush()

    def result(self, mid: Any, result: dict[str, Any]) -> None:
        self.send({"jsonrpc": "2.0", "id": mid, "result": result})

    def error(self, mid: Any, code: int, message: str) -> None:
        self.send({"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}})

    # -- MCP
    def instructions(self) -> str:
        from .agent.prompts import SYSTEM, brand_block
        from .brand import load_brand
        from .config import get_settings
        from .db import get_setting, session_scope

        st = get_settings()
        with session_scope() as s:
            brand = load_brand(s)
            autopilot = bool(get_setting(s, "autopilot", st.autopilot))
        return SYSTEM + "\n\n" + CLAUDE_CODE_NOTES + "\n\n" + brand_block(brand, autopilot, st.timezone)

    def tools(self) -> list[dict[str, Any]]:
        if self._tools is None:
            from .agent.tools import tool_definitions

            out = []
            for t in tool_definitions() + _extra_tools():
                tool = {"name": t["name"], "description": t.get("description", ""), "inputSchema": t.get("input_schema", {"type": "object"})}
                if t["name"] in READ_ONLY:
                    tool["annotations"] = {"readOnlyHint": True}
                elif t["name"] == "delete_items":
                    tool["annotations"] = {"readOnlyHint": False, "destructiveHint": True}
                out.append(tool)
            self._tools = out
        return self._tools

    def call_tool(self, mid: Any, params: dict[str, Any]) -> None:
        name = str(params.get("name", ""))
        args = params.get("arguments") or {}
        token = (params.get("_meta") or {}).get("progressToken")
        step = [0]

        def emit(kind: str, data: dict[str, Any]) -> None:
            if token is None or kind not in ("progress", "render_start", "render_done"):
                return
            step[0] += 1
            msg = data.get("message") or {"render_start": "Renderuję…", "render_done": "Render gotowy"}.get(kind, kind)
            self.send({"jsonrpc": "2.0", "method": "notifications/progress",
                       "params": {"progressToken": token, "progress": step[0], "message": str(msg)[:200]}})

        try:
            if name in EXTRA_HANDLERS:
                data = EXTRA_HANDLERS[name](args)
                content = [{"type": "text", "text": json.dumps(data, ensure_ascii=False, default=str, indent=1)}]
                self.result(mid, {"content": content, "isError": False})
                return
            from .agent import tools as agent_tools

            ctx = agent_tools.ToolContext(session_id="claude-code", emit=emit)
            output, is_error = agent_tools.execute(ctx, name, args)
            content = _to_mcp_blocks(output.content)
            ids = ([output.content_id] if output.content_id else []) + ctx.created
            if ids and not is_error:
                extra = _files_block(ids)
                if extra:
                    content.append(extra)
            self.result(mid, {"content": content, "isError": bool(is_error)})
        except Exception as exc:  # noqa: BLE001 - błąd narzędzia wraca do modelu, serwer działa dalej
            log.error("Narzędzie %s: %s\n%s", name, exc, traceback.format_exc())
            self.result(mid, {"content": [{"type": "text", "text": f"Błąd: {type(exc).__name__}: {exc}"}], "isError": True})

    def handle(self, msg: dict[str, Any]) -> None:
        method, mid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
        if method is None:  # odpowiedź klienta (nie wysyłamy zapytań) - ignorujemy
            return
        if mid is None:  # powiadomienie (initialized, cancelled…)
            return
        if method == "initialize":
            from . import __version__

            ver = params.get("protocolVersion")
            self.result(mid, {
                "protocolVersion": ver if ver in SUPPORTED else SUPPORTED[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "reelforge", "title": "ReelForge - studio rolek i postów", "version": __version__},
                "instructions": self.instructions(),
            })
        elif method == "ping":
            self.result(mid, {})
        elif method == "tools/list":
            self.result(mid, {"tools": self.tools()})
        elif method == "tools/call":
            self.pool.submit(self.call_tool, mid, params)
        elif method in ("resources/list", "prompts/list"):
            self.result(mid, {method.split("/")[0]: []})
        else:
            self.error(mid, -32601, f"Nieobsługiwana metoda: {method}")

    def serve(self) -> None:
        log.info("Serwer MCP ReelForge wystartował")
        for raw in self.inp:
            line = raw.strip()
            if not line:
                continue
            try:
                msg = json.loads(line.decode("utf-8-sig"))
            except (ValueError, UnicodeDecodeError):
                self.error(None, -32700, "Nieprawidłowy JSON")
                continue
            for m in msg if isinstance(msg, list) else [msg]:
                try:
                    self.handle(m)
                except Exception as exc:  # noqa: BLE001
                    log.exception("Błąd obsługi %s", m.get("method"))
                    if m.get("id") is not None:
                        self.error(m.get("id"), -32603, f"Błąd serwera: {exc}")
        self.pool.shutdown(wait=True)
        log.info("Serwer MCP zakończony")


def _isolate_stdio() -> tuple[BinaryIO, BinaryIO]:
    """Kanał protokołu na prywatnych deskryptorach; procesy potomne (ffmpeg, PowerShell) dostają pusty stdin
    i piszą na stderr - inaczej ffmpeg czytałby wiadomości klienta z wejścia, a jego wydruki psułyby protokół."""
    sys.stdout.flush()
    proto_in = os.fdopen(os.dup(0), "rb", buffering=0)
    proto_out = os.fdopen(os.dup(1), "wb", buffering=0)
    devnull = os.open(os.devnull, os.O_RDONLY)
    os.dup2(devnull, 0)
    os.close(devnull)
    try:
        os.dup2(2, 1)  # stdout procesów potomnych -> stderr
    except OSError:
        null_out = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null_out, 1)
        os.close(null_out)
    if sys.platform == "win32":  # uchwyty Win32 dziedziczone przez CreateProcess muszą wskazywać nowe deskryptory
        try:
            import ctypes
            import msvcrt

            k32 = ctypes.windll.kernel32
            k32.SetStdHandle(-10, msvcrt.get_osfhandle(0))
            k32.SetStdHandle(-11, msvcrt.get_osfhandle(1))
        except Exception:  # noqa: BLE001
            pass
    sys.stdin = open(os.devnull, encoding="utf-8")  # noqa: SIM115
    sys.stdout = sys.stderr if sys.stderr else open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    return io.BufferedReader(proto_in), proto_out  # type: ignore[arg-type]


def main() -> None:
    _prepare()
    real_in, real_out = _isolate_stdio()
    _logging()
    from .services import voice

    voice.preload()
    Server(real_in, real_out).serve()


if __name__ == "__main__":
    main()
