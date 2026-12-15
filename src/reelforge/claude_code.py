"""Integracja z Claude Code: polecenie serwera MCP, rejestracja i folder roboczy z instrukcjami."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

SERVER_NAME = "reelforge"
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

CLAUDE_MD = """# ReelForge - studio rolek, postów i filmów sprzedażowych

Pracujesz jako producent treści social media w ReelForge. Narzędzia `mcp__reelforge__*` to pełne studio:
montaż wideo, napisy, lektor offline, kompozytor muzyki, Reżyser montażu, grafiki/karuzele i publikacja
na Instagram, TikTok i Facebook. Wszystko działa lokalnie, bez klucza API.

## Foldery
- `materialy/` - tu użytkownik wrzuca zdjęcia, filmy, muzykę i logo. Zanim zaczniesz montaż, dodaj je
  do biblioteki: `import_files` z bezwzględną ścieżką tego folderu (albo konkretnych plików).
- `eksport/` - gotowe filmy i grafiki kopiuj tutaj: `export_content` z `folder` = bezwzględna ścieżka `eksport`.

## Jak pracować
1. Na początku: `app_status` i `get_brand`. Jeśli profil marki jest pusty - dopytaj o ofertę, odbiorców
   i ton, zapisz przez `update_brand`.
2. Materiał: `import_files`, potem `analyze_footage` (energia, ostrość, ruch kamery) albo `view_asset`.
3. Montaż:
   - z wielu ujęć: `direct_reel` (Reżyser - haczyk, kulminacja na dropie, cięcia na beat, muzyka komponowana pod montaż);
     klimat ustawia `edit_style` (viral, cinematic, luxury, product, street, retro… - opisy: `list_styles`),
   - gotowy film w innym stylu: `restyle_video` (`as_copy: true` = druga wersja do porównania),
   - precyzyjnie: `create_video` ze scenariuszem (sceny, teksty, przejścia, efekty, napisy, muzyka; klucze: `list_styles`),
   - posty i karuzele: `create_graphics`.
4. Głos i napisy: `generate_voiceover` (voice `auto` = polski głos offline), `auto_subtitles` (viral/karaoke/bold…),
   `remove_silence` dla nagrań mówionych, `compose_music` dla oryginalnej muzyki.
5. Oceń podgląd (obraz w wyniku narzędzia, pliki w polu `pliki` możesz obejrzeć narzędziem Read),
   popraw przez `update_content`. Teksty, haczyki i opisy piszesz sam - konkretnie, bez klisz.
6. Opis posta: `set_captions`. Publikacja tylko na wyraźną prośbę: `schedule_publication`
   (wysyła ją aplikacja ReelForge - musi być uruchomiona o czasie publikacji).
7. Ręczne poprawki na timeline: `open_in_app` z `editor: true`.
8. Usuwanie z biblioteki i treści: `delete_items` - tylko na prośbę użytkownika, najpierw lista, potem `confirm: true`.
"""


def mcp_command() -> list[str]:
    """Polecenie uruchamiające serwer MCP tej instalacji."""
    exe = Path(sys.executable)
    if getattr(sys, "frozen", False):
        return [str(exe), "--mcp"]
    py = exe.with_name("python.exe") if exe.name.lower() == "pythonw.exe" else exe
    return [str(py), "-m", "reelforge.mcp_server"]


def _quote(arg: str) -> str:
    return f'"{arg}"' if (" " in arg or "\\" in arg) else arg


def add_command() -> str:
    """Polecenie do wklejenia w terminalu (rejestracja dla wszystkich projektów użytkownika)."""
    return f"claude mcp add --scope user {SERVER_NAME} -- " + " ".join(_quote(a) for a in mcp_command())


def claude_cli() -> str | None:
    found = shutil.which("claude")
    if found:
        return found
    if sys.platform == "win32":
        for cand in (Path(os.environ.get("APPDATA", "")) / "npm" / "claude.cmd", Path.home() / ".local" / "bin" / "claude.exe",
                     Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "claude" / "claude.exe"):
            if cand.exists():
                return str(cand)
        # Claude Code z rozszerzenia VS Code (najnowsza wersja)
        exts = sorted((Path.home() / ".vscode" / "extensions").glob("anthropic.claude-code-*/resources/native-binary/claude.exe"),
                      key=lambda p: p.stat().st_mtime, reverse=True)
        if exts:
            return str(exts[0])
    return None


def registered() -> dict[str, Any] | None:
    """Wpis serwera w konfiguracji użytkownika Claude Code (~/.claude.json), jeśli istnieje."""
    cfg = Path.home() / ".claude.json"
    try:
        data = json.loads(cfg.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    entry = (data.get("mcpServers") or {}).get(SERVER_NAME)
    return entry if isinstance(entry, dict) else None


def register() -> str:
    """Rejestruje serwer przez `claude mcp add --scope user` (zastępuje poprzedni wpis tej nazwy)."""
    cli = claude_cli()
    if not cli:
        raise RuntimeError("Nie znaleziono Claude Code (polecenie `claude`). Zainstaluj Claude Code albo wklej polecenie ręcznie.")
    run = lambda args: subprocess.run([cli, *args], capture_output=True, text=True, encoding="utf-8", errors="replace",  # noqa: E731
                                      timeout=60, creationflags=NO_WINDOW, stdin=subprocess.DEVNULL)
    if registered():
        run(["mcp", "remove", "--scope", "user", SERVER_NAME])
    r = run(["mcp", "add", "--scope", "user", SERVER_NAME, "--", *mcp_command()])
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[:400] or "claude mcp add zakończone błędem")
    return (r.stdout or "").strip()


def default_workspace() -> Path:
    docs = Path.home() / "Documents"
    return (docs if docs.exists() else Path.home()) / "ReelForge Claude Code"


def create_workspace(path: Path | None = None) -> Path:
    """Folder do pracy z Claude Code: .mcp.json (serwer ReelForge), CLAUDE.md (instrukcje), materialy/, eksport/."""
    ws = path or default_workspace()
    (ws / "materialy").mkdir(parents=True, exist_ok=True)
    (ws / "eksport").mkdir(exist_ok=True)
    cmd = mcp_command()
    mcp = {"mcpServers": {SERVER_NAME: {"type": "stdio", "command": cmd[0], "args": cmd[1:], "env": {}}}}
    (ws / ".mcp.json").write_text(json.dumps(mcp, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md = ws / "CLAUDE.md"
    if not md.exists() or "ReelForge" in md.read_text(encoding="utf-8", errors="replace")[:200]:
        md.write_text(CLAUDE_MD, encoding="utf-8")
    return ws


def info() -> dict[str, Any]:
    ws = default_workspace()
    return {"command": add_command(), "cli": claude_cli(), "registered": registered() is not None,
            "workspace": str(ws), "workspace_exists": (ws / ".mcp.json").exists()}
