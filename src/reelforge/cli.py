"""Wiersz poleceń: reelforge serve | chat | render | tick | import."""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

import typer

from .config import get_settings

app = typer.Typer(help="ReelForge - agent AI do rolek, postów i filmów sprzedażowych", no_args_is_help=True, add_completion=False)


def _logging(verbose: bool = False) -> None:
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", help="Adres nasłuchu (0.0.0.0 = dostęp z sieci)"),
    port: int = typer.Option(8000, help="Port"),
    reload: bool = typer.Option(False, help="Automatyczne przeładowanie (tryb deweloperski)"),
) -> None:
    """Uruchamia panel webowy wraz z harmonogramem publikacji."""
    import uvicorn

    _logging()
    st = get_settings()
    if host != "127.0.0.1" and not st.admin_password:
        typer.secho("UWAGA: panel dostępny z sieci bez hasła - ustaw REELFORGE_ADMIN_PASSWORD.", fg="yellow")
    if st.secret_key == "dev-change-me":
        typer.secho("UWAGA: ustaw REELFORGE_SECRET_KEY (szyfruje tokeny kont).", fg="yellow")
    typer.secho(f"ReelForge: http://{'localhost' if host in ('127.0.0.1', '0.0.0.0') else host}:{port}", fg="green")
    uvicorn.run("reelforge.web.app:create_app", factory=True, host=host, port=port, reload=reload, proxy_headers=True, forwarded_allow_ips="*")


@app.command()
def chat(session: str = typer.Option("", help="ID istniejącej rozmowy")) -> None:
    """Rozmowa z agentem w terminalu."""
    from .agent.runner import Agent
    from .db import ChatSession, session_scope

    _logging()
    logging.getLogger("httpx").setLevel(logging.WARNING)
    with session_scope() as s:
        chat_s = s.get(ChatSession, session) if session else None
        if chat_s is None:
            chat_s = ChatSession(title="Terminal")
            s.add(chat_s)
            s.flush()
        sid = chat_s.id
    typer.secho(f"Rozmowa {sid}. Pusta linia lub Ctrl+C kończy.", fg="cyan")
    agent = Agent()

    def emit(kind: str, data: dict) -> None:  # type: ignore[type-arg]
        if kind == "text":
            sys.stdout.write(data["delta"])
            sys.stdout.flush()
        elif kind == "tool_start":
            typer.secho(f"\n  ⚙ {data['summary']}…", fg="bright_black")
        elif kind == "tool_done" and data.get("error"):
            typer.secho("  ✗ błąd narzędzia (agent spróbuje naprawić)", fg="yellow")
        elif kind == "progress":
            typer.secho(f"    {data['message']}", fg="bright_black")

    while True:
        try:
            text = typer.prompt("\nTy", default="", show_default=False)
        except (KeyboardInterrupt, EOFError):
            break
        if not text.strip():
            break
        typer.secho("Agent: ", fg="magenta", nl=False)
        try:
            agent.respond(sid, text, emit)
        except KeyboardInterrupt:
            typer.secho("\n(przerwano)", fg="yellow")
        print()


@app.command()
def render(
    spec_file: Path = typer.Argument(..., exists=True, help="Plik JSON: {kind, title, spec}"),
) -> None:
    """Renderuje treść ze scenariusza JSON (bez AI)."""
    from .db import session_scope
    from .services import content

    _logging()
    data = json.loads(spec_file.read_text(encoding="utf-8"))
    with session_scope() as s:
        item = content.create(s, data.get("kind", "reel"), data.get("title", spec_file.stem), data.get("spec") or data.get("storyboard"))
        cid = item.id
    item = content.render(cid, progress=lambda m: typer.echo(f"  {m}"))
    typer.secho(f"Gotowe: {item.id} -> {[str(get_settings().media_dir / o) for o in item.outputs]}", fg="green")


@app.command("import")
def import_assets(paths: list[Path] = typer.Argument(..., exists=True), description: str = "") -> None:
    """Importuje pliki (zdjęcia, wideo, muzykę) do biblioteki."""
    from .db import session_scope
    from .services.assets import AssetError, ingest

    files = [f for p in paths for f in (sorted(p.rglob("*")) if p.is_dir() else [p]) if f.is_file()]
    for f in files:
        try:
            with session_scope() as s:
                a = ingest(s, f, f.name, description=description)
                typer.echo(f"+ {a.id} {a.kind:5} {f.name}")
        except AssetError as exc:
            typer.secho(f"- {f.name}: {exc}", fg="yellow")


@app.command()
def tick() -> None:
    """Jednorazowy przebieg harmonogramu (np. z crona zamiast wątku w tle)."""
    from .services.scheduler import tick as run_tick

    _logging()
    typer.echo(json.dumps(run_tick()))


@app.command()
def mcp() -> None:
    """Serwer MCP dla Claude Code (stdio): `claude mcp add reelforge -- reelforge mcp`."""
    from .mcp_server import main as mcp_main

    mcp_main()


if __name__ == "__main__":
    app()
