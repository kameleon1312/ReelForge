"""Pętla agenta z podstawionym klientem API (bez sieci)."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any

from anthropic.types.beta import BetaMessage

from reelforge import db
from reelforge.agent import tools
from reelforge.agent.runner import Agent


def _msg(content: list[dict[str, Any]], stop_reason: str) -> BetaMessage:
    return BetaMessage.model_validate(
        {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": "test-model",
            "content": content,
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": 100, "output_tokens": 20},
        }
    )


class FakeStream:
    def __init__(self, msg: BetaMessage):
        self.msg = msg

    def __enter__(self) -> "FakeStream":
        return self

    def __exit__(self, *exc: Any) -> None:
        return None

    def __iter__(self):  # type: ignore[no-untyped-def]
        for block in self.msg.content:
            if block.type == "text":
                yield SimpleNamespace(type="text", text=block.text)
            elif block.type == "tool_use":
                yield SimpleNamespace(type="content_block_start", content_block=block)

    def get_final_message(self) -> BetaMessage:
        return self.msg


class FakeClient:
    """Odtwarza zaplanowane odpowiedzi i zapisuje otrzymane zapytania."""

    def __init__(self, replies: list[BetaMessage]):
        self.replies = list(replies)
        self.calls: list[dict[str, Any]] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kwargs: Any) -> FakeStream:
        # kopia historii z chwili wywołania (lista jest dalej modyfikowana przez pętlę)
        self.calls.append({**kwargs, "messages": [dict(m) for m in kwargs["messages"]]})
        return FakeStream(self.replies.pop(0))


GRAPHICS_SPEC = {
    "format": "4:5",
    "theme": "dark",
    "slides": [
        {"layout": "cover", "headline": "3 błędy przy wyborze roweru"},
        {"layout": "list", "headline": "Unikaj", "items": ["Złej ramy", "Złych opon", "Braku przymiarki"]},
        {"layout": "cta", "headline": "Umów przymiarkę", "cta": "Link w bio"},
    ],
}


def _new_chat() -> str:
    with db.session_scope() as s:
        chat = db.ChatSession()
        s.add(chat)
        s.flush()
        return chat.id


def test_agent_runs_tool_and_persists_history() -> None:
    client = FakeClient(
        [
            _msg(
                [
                    {"type": "text", "text": "Tworzę karuzelę."},
                    {"type": "tool_use", "id": "toolu_1", "name": "create_graphics",
                     "input": {"kind": "carousel", "title": "Błędy rowerowe", "spec": GRAPHICS_SPEC}},
                ],
                "tool_use",
            ),
            _msg([{"type": "text", "text": "Gotowe - karuzela czeka w zakładce Treści."}], "end_turn"),
        ]
    )
    sid = _new_chat()
    events: list[tuple[str, dict[str, Any]]] = []
    final = Agent(client).respond(sid, "Zrób karuzelę o błędach przy wyborze roweru", lambda k, d: events.append((k, d)))

    assert final.startswith("Gotowe")
    kinds = [k for k, _ in events]
    assert kinds[0] == "text" and "tool_start" in kinds and "tool_done" in kinds and kinds[-1] == "done"
    done = next(d for k, d in events if k == "tool_done")
    assert done["error"] is False and done["content_id"]

    # drugie zapytanie zawiera wynik narzędzia dla właściwego tool_use_id
    second = client.calls[1]["messages"]
    assert second[-1]["role"] == "user"
    result = second[-1]["content"][0]
    assert result["type"] == "tool_result" and result["tool_use_id"] == "toolu_1" and not result["is_error"]

    # parametry zapytania
    call = client.calls[0]
    assert call["thinking"] == {"type": "adaptive"}
    assert call["cache_control"] == {"type": "ephemeral"}
    assert all(t.get("eager_input_streaming") for t in call["tools"])

    with db.session_scope() as s:
        chat = s.get(db.ChatSession, sid)
        assert chat.title.startswith("Zrób karuzelę")
        assert len(chat.messages) == 4  # user, assistant(tool_use), user(tool_result), assistant
        roles = [e["role"] for e in chat.transcript]
        assert roles == ["user", "assistant", "tool", "assistant"]
        assert chat.usage["input_tokens"] == 200
        item = s.get(db.ContentItem, done["content_id"])
        assert item.status == "ready" and len(item.outputs) == 3 and item.created_by == "agent"


def test_tool_error_is_reported_to_model() -> None:
    bad = {"kind": "carousel", "title": "x", "spec": {"slides": []}}
    client = FakeClient(
        [
            _msg([{"type": "tool_use", "id": "toolu_x", "name": "create_graphics", "input": bad}], "tool_use"),
            _msg([{"type": "text", "text": "Poprawiam."}], "end_turn"),
        ]
    )
    sid = _new_chat()
    Agent(client).respond(sid, "test", lambda *_: None)
    result = client.calls[1]["messages"][-1]["content"][0]
    assert result["is_error"] is True
    assert "slides" in result["content"][0]["text"]


def test_missing_required_field_and_unknown_tool() -> None:
    ctx = tools.ToolContext(session_id="x", emit=lambda *_: None)
    out, err = tools.execute(ctx, "create_graphics", {"kind": "carousel"})
    assert err and "spec" in out.content[0]["text"]
    out, err = tools.execute(ctx, "nie_ma_takiego", {})
    assert err


def test_max_tokens_truncated_tool_call_not_executed() -> None:
    client = FakeClient(
        [
            _msg([{"type": "tool_use", "id": "toolu_cut", "name": "create_graphics", "input": {}}], "max_tokens"),
            _msg([{"type": "text", "text": "OK"}], "end_turn"),
        ]
    )
    sid = _new_chat()
    Agent(client).respond(sid, "test", lambda *_: None)
    result = client.calls[1]["messages"][-1]["content"][0]
    assert result["is_error"] and "INVALID_JSON" in result["content"]
    with db.session_scope() as s:
        assert s.query(db.ContentItem).count() == 0


def test_refusal_stops_loop() -> None:
    client = FakeClient([_msg([], "refusal")])
    sid = _new_chat()
    events: list[str] = []
    Agent(client).respond(sid, "test", lambda k, _d: events.append(k))
    assert len(client.calls) == 1 and events[-1] == "done"


def test_schedule_requires_approval_without_autopilot(make_account, assets) -> None:  # type: ignore[no-untyped-def]
    acc = make_account("facebook")
    ctx = tools.ToolContext(session_id="x", emit=lambda *_: None)
    out, err = tools.execute(ctx, "create_graphics", {"kind": "post", "title": "Post",
                                                      "spec": {"slides": [{"layout": "cover", "headline": "Nowość"}]}})
    assert not err
    cid = out.content_id
    with db.session_scope() as s:
        s.get(db.ContentItem, cid).captions = {"default": "Nowość w ofercie!"}
    out, err = tools.execute(ctx, "schedule_publication", {"content_id": cid, "account_ids": [acc], "publish_at": "2030-01-01T10:00"})
    assert not err, out.content
    with db.session_scope() as s:
        pub = s.query(db.Publication).one()
        assert pub.status == "pending_approval"


def test_cancel_stops_before_next_turn() -> None:
    client = FakeClient([_msg([{"type": "text", "text": "x"}], "end_turn")])
    sid = _new_chat()
    cancel = threading.Event()
    cancel.set()
    Agent(client).respond(sid, "test", lambda *_: None, cancel)
    assert client.calls == []
