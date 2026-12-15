"""Pętla agenta (Claude API + narzędzia) ze strumieniowaniem zdarzeń do UI.

Pętlę prowadzimy sami (zamiast hostowanego agenta), bo narzędzia działają na tym
serwerze: render ffmpeg, pliki użytkownika, tokeny kont, a publikacja wymaga
akceptacji człowieka.
"""

from __future__ import annotations

import logging
import queue
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable
from zoneinfo import ZoneInfo

import anthropic

from ..brand import load_brand
from ..config import get_settings
from ..db import ChatSession, get_setting, session_scope, utcnow
from .prompts import SYSTEM, brand_block
from .tools import ToolContext, execute, tool_definitions

log = logging.getLogger("reelforge.agent")

FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_TOKENS = 64000

Emit = Callable[[str, dict[str, Any]], None]


class AgentNotConfigured(RuntimeError):
    pass


class OfflineModeError(RuntimeError):
    """Tryb offline: program nie łączy się z API Claude."""


OFFLINE_MESSAGE = ("Tryb offline - ReelForge nie łączy się z API Claude. Agentem jest Claude Code: "
                   "Ustawienia → Claude Code pokazuje, jak go podłączyć (bez klucza API).")


def make_client() -> anthropic.Anthropic:
    st = get_settings()
    if st.offline:
        raise OfflineModeError(OFFLINE_MESSAGE)
    key = st.anthropic_api_key
    # bez klucza SDK spróbuje innych poświadczeń (ANTHROPIC_AUTH_TOKEN, profil `ant auth login`)
    return anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()


def _block_to_param(block: Any) -> dict[str, Any]:
    """Blok odpowiedzi -> dict do historii (bez zmian - wymagane dla bloków thinking)."""
    if isinstance(block, dict):
        return block
    return block.to_dict()


def _summarize_tool(name: str, inp: dict[str, Any]) -> str:
    labels = {
        "get_brand": "Sprawdzam profil marki",
        "update_brand": "Aktualizuję profil marki",
        "list_assets": "Przeglądam bibliotekę",
        "view_asset": "Oglądam materiał",
        "describe_asset": "Opisuję materiał",
        "create_video": "Montuję wideo",
        "create_graphics": "Projektuję grafiki",
        "update_content": "Poprawiam treść",
        "set_captions": "Piszę opisy",
        "list_content": "Przeglądam treści",
        "get_content": "Sprawdzam treść",
        "list_accounts": "Sprawdzam konta",
        "tiktok_creator_info": "Sprawdzam ustawienia TikTok",
        "schedule_publication": "Planuję publikację",
        "list_publications": "Sprawdzam publikacje",
        "cancel_publication": "Anuluję publikację",
        "get_performance": "Analizuję wyniki",
        "save_content_plan": "Zapisuję plan treści",
        "analyze_footage": "Analizuję ujęcia",
        "direct_reel": "Reżyseruję montaż",
        "restyle_video": "Nakładam styl montażu",
        "list_styles": "Przeglądam style i efekty",
        "delete_items": "Porządkuję bibliotekę",
        "compose_music": "Komponuję muzykę",
        "generate_voiceover": "Nagrywam lektora AI",
        "auto_subtitles": "Dodaję napisy",
        "remove_silence": "Wycinam pauzy",
        "analyze_music": "Analizuję rytm muzyki",
    }
    label = labels.get(name, name)
    title = inp.get("title") if isinstance(inp, dict) else None
    return f"{label}: {title}" if title else label


@dataclass
class Run:
    id: str
    session_id: str
    events: "queue.Queue[dict[str, Any]]" = field(default_factory=queue.Queue)
    cancel: threading.Event = field(default_factory=threading.Event)
    done: bool = False
    thread: threading.Thread | None = None


class Agent:
    def __init__(self, client: Any | None = None):
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            self._client = make_client()
        return self._client

    def _system(self) -> list[dict[str, Any]]:
        st = get_settings()
        with session_scope() as s:
            brand = load_brand(s)
            autopilot = bool(get_setting(s, "autopilot", st.autopilot))
        return [
            {"type": "text", "text": SYSTEM},
            {"type": "text", "text": brand_block(brand, autopilot, st.timezone)},
        ]

    def _request(self, messages: list[dict[str, Any]], use_fallbacks: bool) -> Any:
        st = get_settings()
        kwargs: dict[str, Any] = dict(
            model=st.ai_model,
            max_tokens=MAX_TOKENS,
            system=self._system(),
            tools=tool_definitions(),
            messages=messages,
            thinking={"type": "adaptive"},
            output_config={"effort": st.ai_effort},
            cache_control={"type": "ephemeral"},
        )
        if use_fallbacks:
            kwargs["betas"] = [FALLBACK_BETA]
            kwargs["fallbacks"] = "default"
        return self.client.beta.messages.stream(**kwargs)

    def respond(self, session_id: str, user_text: str, emit: Emit, cancel: threading.Event | None = None) -> str:
        """Obsługuje jedną wiadomość użytkownika (wiele tur narzędzi). Zwraca końcowy tekst."""
        cancel = cancel or threading.Event()
        st = get_settings()
        with session_scope() as s:
            chat = s.get(ChatSession, session_id)
            if chat is None:
                raise ValueError("Brak sesji czatu")
            messages: list[dict[str, Any]] = list(chat.messages or [])
            transcript: list[dict[str, Any]] = list(chat.transcript or [])
            usage: dict[str, Any] = dict(chat.usage or {})
            if not messages:
                chat.title = (user_text.strip().split("\n")[0][:60]) or "Rozmowa"

        now = datetime.now(ZoneInfo(st.timezone)).strftime("%A %Y-%m-%d %H:%M")
        messages.append({"role": "user", "content": [{"type": "text", "text": f"[Teraz: {now}, {st.timezone}]\n{user_text}"}]})
        transcript.append({"role": "user", "text": user_text, "at": utcnow().isoformat()})

        ctx = ToolContext(session_id=session_id, emit=emit)
        final_text = ""
        use_fallbacks = True

        def save() -> None:
            with session_scope() as s:
                chat = s.get(ChatSession, session_id)
                if chat is not None:
                    chat.messages = messages
                    chat.transcript = transcript
                    chat.usage = usage
                    chat.updated_at = utcnow()

        for turn in range(st.ai_max_turns):
            if cancel.is_set():
                transcript.append({"role": "system", "text": "Zatrzymano."})
                break
            turn_text = ""
            try:
                with self._request(messages, use_fallbacks) as stream:
                    for event in stream:
                        if cancel.is_set():
                            break
                        et = getattr(event, "type", "")
                        if et == "text":
                            turn_text += event.text
                            emit("text", {"delta": event.text})
                        elif et == "content_block_start" and getattr(event.content_block, "type", "") == "tool_use":
                            emit("tool_pending", {"name": event.content_block.name})
                    if cancel.is_set():
                        transcript.append({"role": "assistant", "text": turn_text + " …(zatrzymano)"})
                        break
                    msg = stream.get_final_message()
            except anthropic.BadRequestError as exc:
                if use_fallbacks and "fallback" in str(exc).lower():
                    use_fallbacks = False  # platforma bez fallbacków - ponów bez nich
                    continue
                raise
            u = msg.usage
            for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
                usage[k] = int(usage.get(k, 0)) + int(getattr(u, k, 0) or 0)

            if msg.stop_reason == "refusal":
                messages.append({"role": "assistant", "content": [_block_to_param(b) for b in msg.content] or [{"type": "text", "text": "(odmowa)"}]})
                transcript.append({"role": "assistant", "text": (turn_text + "\n\n" if turn_text else "") + "Nie mogę wykonać tej prośby."})
                emit("text", {"delta": "\n\nNie mogę wykonać tej prośby."})
                final_text = turn_text
                break

            messages.append({"role": "assistant", "content": [_block_to_param(b) for b in msg.content]})
            if turn_text.strip():
                transcript.append({"role": "assistant", "text": turn_text})
                final_text = turn_text

            if msg.stop_reason == "pause_turn":
                save()
                continue
            tool_uses = [b for b in msg.content if getattr(b, "type", "") == "tool_use"]
            if msg.stop_reason == "max_tokens":
                # ucięte wywołanie narzędzia - nie uruchamiamy go, prosimy o krótszą wersję
                results = [
                    {"type": "tool_result", "tool_use_id": b.id, "is_error": True,
                     "content": "INVALID_JSON: odpowiedź ucięta limitem tokenów - wyślij krótsze wywołanie."}
                    for b in tool_uses
                ]
                if results:
                    messages.append({"role": "user", "content": results})
                    save()
                    continue
                break
            if msg.stop_reason != "tool_use" or not tool_uses:
                break

            results: list[dict[str, Any]] = []
            for b in tool_uses:
                summary = _summarize_tool(b.name, b.input if isinstance(b.input, dict) else {})
                emit("tool_start", {"name": b.name, "summary": summary})
                out, is_error = execute(ctx, b.name, b.input)
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": out.content, "is_error": is_error})
                entry: dict[str, Any] = {"role": "tool", "name": b.name, "text": summary, "error": is_error}
                if is_error:
                    entry["detail"] = next((c.get("text", "") for c in out.content if c.get("type") == "text"), "")[:400]
                if out.content_id:
                    entry["content_id"] = out.content_id
                transcript.append(entry)
                emit("tool_done", {"name": b.name, "summary": summary, "error": is_error, "content_id": out.content_id})
            messages.append({"role": "user", "content": results})
            save()
        else:
            transcript.append({"role": "system", "text": "Osiągnięto limit kroków agenta - napisz, czy kontynuować."})

        save()
        emit("done", {"created": ctx.created})
        return final_text


# --------------------------------------------------------------------------- przebiegi w tle (UI)


class RunManager:
    def __init__(self) -> None:
        self.runs: dict[str, Run] = {}
        self._lock = threading.Lock()
        self.agent_factory: Callable[[], Agent] = Agent

    def active_for(self, session_id: str) -> Run | None:
        with self._lock:
            for r in self.runs.values():
                if r.session_id == session_id and not r.done:
                    return r
        return None

    def start(self, session_id: str, text: str) -> Run:
        if self.active_for(session_id):
            raise RuntimeError("Agent pracuje już w tej rozmowie - poczekaj na zakończenie.")
        run = Run(id=uuid.uuid4().hex[:12], session_id=session_id)

        def emit(kind: str, data: dict[str, Any]) -> None:
            run.events.put({"type": kind, **data})

        def target() -> None:
            try:
                self.agent_factory().respond(session_id, text, emit, run.cancel)
            except OfflineModeError as exc:
                emit("error", {"message": str(exc)})
            except anthropic.AuthenticationError:
                emit("error", {"message": "Brak lub nieprawidłowy klucz API Claude - wklej poprawny klucz w Ustawieniach."})
            except anthropic.RateLimitError:
                emit("error", {"message": "Limit zapytań do modelu AI - spróbuj za chwilę."})
            except anthropic.APIConnectionError:
                emit("error", {"message": "Brak połączenia z API modelu AI."})
            except anthropic.APIStatusError as exc:
                emit("error", {"message": f"Błąd API modelu AI ({exc.status_code}): {exc.message}"})
            except TypeError as exc:
                if "api_key" in str(exc).lower() or "authentication" in str(exc).lower():
                    emit("error", {"message": "Brak klucza API Claude - wklej go w Ustawieniach."})
                else:
                    log.exception("Błąd agenta")
                    emit("error", {"message": f"Błąd: {exc}"})
            except Exception as exc:  # noqa: BLE001
                log.exception("Błąd agenta")
                emit("error", {"message": f"Błąd: {exc}"})
            finally:
                run.done = True
                emit("closed", {})

        run.thread = threading.Thread(target=target, name=f"agent-{run.id}", daemon=True)
        with self._lock:
            self.runs[run.id] = run
            # sprzątanie starych przebiegów
            for rid in [k for k, v in self.runs.items() if v.done and k != run.id][:-20]:
                self.runs.pop(rid, None)
        run.thread.start()
        return run

    def get(self, run_id: str) -> Run | None:
        return self.runs.get(run_id)


runs = RunManager()
