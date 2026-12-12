"""Tryb offline: wbudowany copywriter, głosy offline, model mowy w instalatorze, serwer MCP dla Claude Code."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from reelforge import config, db
from reelforge.brand import BrandKit

# --------------------------------------------------------------------------- copywriter


def _brief(**kw):  # type: ignore[no-untyped-def]
    from reelforge.services.director import Brief

    return Brief(asset_ids=["a"], **kw)


BRAND = BrandKit(name="Kawiarnia Ziarno", industry="kawiarnia specialty", offer="Kawa z własnej palarni. Śniadania codziennie.",
                 cta_default="Wpadnij na kawę", hashtags_core=["ziarnokawa"], banned_words=["tani"])


@pytest.mark.parametrize("goal", ["sprzedaz", "zasieg", "marka", "edukacja", "wydarzenie", "opinie"])
@pytest.mark.parametrize("story", ["auto", "problem_rozwiazanie", "przed_po", "lista", "zapowiedz"])
def test_copywriter_every_goal_and_story(goal: str, story: str) -> None:
    from reelforge.services import copywriter as cw

    d = cw.write(_brief(goal=goal, story=story, text_amount="narracja"), BRAND, ["latte art"], 4, seed=7)
    assert set(d) >= {"hooks", "hook", "message", "lines", "cta", "caption", "title"}
    assert d["hook"] and len(d["hook"].split()) <= 7 and d["cta"] and len(d["cta"].split()) <= 4
    assert len(d["hooks"]) == 3 and len(set(d["hooks"])) == 3
    text = " ".join([d["hook"], d["message"], d["cta"], d["caption"], *d["lines"]]).lower()
    assert not any(c in text for c in cw.CLICHES)
    assert "#ziarnokawa" in d["caption"]
    assert d == cw.write(_brief(goal=goal, story=story, text_amount="narracja"), BRAND, ["latte art"], 4, seed=7)  # powtarzalnie


def test_copywriter_respects_creator_text_and_banned_words() -> None:
    from reelforge.services import copywriter as cw

    d = cw.write(_brief(goal="sprzedaz", hook="3 minuty do idealnej pianki", message="Nowy młynek", cta="Zamów dziś"), BRAND, [], 0)
    assert d["hook"] == "3 minuty do idealnej pianki" and d["message"] == "Nowy młynek" and d["cta"] == "Zamów dziś"
    assert d["lines"] == []  # bez narracji
    assert cw.hooks(BRAND, own="Tani i dobry") and "Tani i dobry" not in cw.hooks(BRAND, own="Tani i dobry")
    tags = cw.hashtags(BrandKit(industry="Studio fitness & joga!", hashtags_core=["#Moje Studio"]), "edukacja")
    assert tags[0] == "#mojestudio" and all(t.startswith("#") and " " not in t for t in tags) and len(tags) <= 5


def test_caption_for_content_kinds() -> None:
    from reelforge.services import copywriter as cw

    sales = cw.caption_for(BRAND, "Promocja", ["Nowy młynek", "Mieli równo", "Cichy", "Zamów dziś"], kind="sales_video")
    assert sales.startswith("Nowy młynek") and "✔ Mieli równo" in sales and "👉 Zamów dziś" in sales
    car = cw.caption_for(BRAND, "Poradnik", ["5 błędów przy parzeniu"], kind="carousel")
    assert "Przesuń" in car and "#ziarnokawa" in car
    spec = {"slides": [{"headline": "Okładka", "items": ["a", "b"]}, {"body": "Tekst\nDruga linia", "cta": "Zapisz"}]}
    assert cw.texts_from_spec(spec) == ["Okładka", "a", "b", "Tekst", "Zapisz"]


def test_director_uses_offline_copy_without_api(monkeypatch: pytest.MonkeyPatch) -> None:
    from reelforge.services import director

    assert config.get_settings().offline and not config.get_settings().api_enabled
    monkeypatch.setattr("reelforge.agent.runner.make_client", lambda: (_ for _ in ()).throw(AssertionError("API użyte w trybie offline")))
    data = director.ai_copy(_brief(goal="edukacja", story="lista", text_amount="narracja"), BRAND, [], 3)
    assert data["source"] == "offline" and data["hook"] and len(data["lines"]) == 3
    with db.session_scope() as s:
        assert len(director.suggest_hooks(s, _brief(goal="zasieg"))) == 5


# --------------------------------------------------------------------------- brak API w trybie offline


def test_api_client_blocked_in_offline_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    from reelforge.agent import runner

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    config.reset_settings_cache()
    assert config.get_settings().offline and not config.get_settings().api_enabled
    with pytest.raises(runner.OfflineModeError):
        runner.make_client()
    monkeypatch.setenv("REELFORGE_OFFLINE", "0")
    config.reset_settings_cache()
    assert config.get_settings().api_enabled


def test_agent_run_reports_offline_mode() -> None:
    from reelforge.agent.runner import runs

    with db.session_scope() as s:
        cs = db.ChatSession(title="t")
        s.add(cs)
        s.flush()
        sid = cs.id
    run = runs.start(sid, "Zrób rolkę")
    events = []
    while True:
        ev = run.events.get(timeout=30)
        events.append(ev)
        if ev["type"] in ("done", "error", "end"):
            break
    assert any(e["type"] == "error" and "Claude Code" in e.get("message", "") for e in events)


# --------------------------------------------------------------------------- głosy


def _fake_wav(path: Path, seconds: float = 1.0) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x01" * int(16000 * seconds))


def test_voice_options_and_resolve(monkeypatch: pytest.MonkeyPatch) -> None:
    from reelforge.services import voice

    offline = [voice.OfflineVoice("win:Microsoft Adam", "Microsoft Adam", "pl-PL", "Male"),
               voice.OfflineVoice("sapi:Microsoft Zira Desktop", "Microsoft Zira Desktop", "en-US", "Female")]
    monkeypatch.setattr(voice, "offline_voices", lambda: offline)
    opts = dict(voice.voice_options())
    assert opts["auto"].startswith("Automatycznie - Adam") and opts["win:Microsoft Adam"].endswith("offline")
    assert opts["pl-PL-ZofiaNeural"].endswith("online")
    assert voice.resolve("auto") == "win:Microsoft Adam" and voice.resolve("auto", "en") == "sapi:Microsoft Zira Desktop"
    monkeypatch.setattr(voice, "offline_voices", lambda: [])
    assert voice.resolve("auto") == "pl-PL-ZofiaNeural"


def test_online_voice_falls_back_to_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    from reelforge.services import speech, voice

    monkeypatch.setattr(voice, "offline_voices", lambda: [voice.OfflineVoice("win:Microsoft Paulina", "Microsoft Paulina", "pl-PL", "Female")])

    async def no_network(*_a, **_k):  # type: ignore[no-untyped-def]
        raise OSError("brak sieci")

    def offline_synth(text: str, v: str, rate: int, pitch: int, dest: Path):  # type: ignore[no-untyped-def]
        assert v == "win:Microsoft Paulina"
        _fake_wav(dest, 1.5)
        return voice._words_from_cues(text, [{"t": "Cześć", "s": 0.1, "d": 0.4}, {"t": "świecie", "s": 0.6, "d": 0}], 1.5)

    monkeypatch.setattr(voice, "_synth", no_network)
    monkeypatch.setattr(voice, "_synth_offline", offline_synth)
    msgs: list[str] = []
    with db.session_scope() as s:
        a = voice.synthesize(s, "Cześć świecie", "pl-PL-ZofiaNeural", progress=msgs.append)
        assert a.kind == "audio" and a.filename.endswith(".wav") and "Paulina" in a.filename
        words = speech.cached_words(a.id)
    assert [w.text for w in words] == ["Cześć", "świecie"] and words[0].end == 0.5 and 0.6 < words[1].end <= 1.5
    assert any("offline" in m for m in msgs)
    with pytest.raises(voice.VoiceError):
        with db.session_scope() as s:
            voice.synthesize(s, "x", "xx-XX-Nieznany")


@pytest.mark.skipif(sys.platform != "win32", reason="głosy Windows")
def test_real_offline_voice_if_installed() -> None:
    from reelforge.services import speech, voice

    voice._offline_cached.cache_clear()
    if not voice.offline_voices():
        pytest.skip("brak głosów Windows na tym komputerze")
    with db.session_scope() as s:
        a = voice.synthesize(s, "Test lektora offline.", "auto")
        assert a.duration and a.duration > 0.5
        assert len(speech.cached_words(a.id) or []) >= 2


# --------------------------------------------------------------------------- model mowy


def test_bundled_whisper_model_detection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from reelforge.services import speech

    root = tmp_path / "models" / "faster-whisper-base"
    root.mkdir(parents=True)
    (root / "model.bin").write_bytes(b"x")
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert speech.bundled_models()["base"] == root
    st = speech.model_status()
    assert "base" in st["bundled"] and st["offline_ready"]


# --------------------------------------------------------------------------- Claude Code


def test_claude_code_workspace_and_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from reelforge import claude_code

    cmd = claude_code.mcp_command()
    assert cmd[-2:] == ["-m", "reelforge.mcp_server"] and Path(cmd[0]).exists()
    assert claude_code.add_command().startswith("claude mcp add --scope user reelforge -- ")
    ws = claude_code.create_workspace(tmp_path / "WS")
    mcp = json.loads((ws / ".mcp.json").read_text(encoding="utf-8"))
    assert mcp["mcpServers"]["reelforge"]["command"] == cmd[0] and mcp["mcpServers"]["reelforge"]["args"] == cmd[1:]
    assert (ws / "materialy").is_dir() and (ws / "eksport").is_dir() and "import_files" in (ws / "CLAUDE.md").read_text(encoding="utf-8")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert claude_code.registered() is None
    (tmp_path / ".claude.json").write_text(json.dumps({"mcpServers": {"reelforge": {"command": "x"}}}), encoding="utf-8")
    assert claude_code.registered() == {"command": "x"}


# --------------------------------------------------------------------------- serwer MCP


def _mcp_session(msgs: list[dict]) -> dict:  # type: ignore[type-arg]
    from reelforge.mcp_server import Server

    inp = io.BytesIO(b"".join((json.dumps(m) + "\n").encode() for m in msgs) + b"not json\n")
    out = io.BytesIO()
    Server(inp, out).serve()
    replies = [json.loads(x) for x in out.getvalue().decode().splitlines()]
    return {r.get("id"): r for r in replies if "id" in r}


def test_mcp_protocol_in_process() -> None:
    by_id = _mcp_session([
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "t"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "get_brand", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "app_status", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "create_video", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 6, "method": "nope"},
        {"jsonrpc": "2.0", "id": 7, "method": "ping"},
    ])
    init = by_id[1]["result"]
    assert init["protocolVersion"] == "2024-11-05" and init["serverInfo"]["name"] == "reelforge"
    assert "Claude Code" in init["instructions"] and "# Marka" in init["instructions"]
    tools = {t["name"]: t for t in by_id[2]["result"]["tools"]}
    assert {"create_video", "direct_reel", "generate_voiceover", "import_files", "export_content", "open_in_app"} <= set(tools)
    assert all("inputSchema" in t and t["inputSchema"]["type"] == "object" for t in tools.values())
    assert tools["list_content"]["annotations"]["readOnlyHint"] is True
    assert by_id[3]["result"]["isError"] is False and "brand" in by_id[3]["result"]["content"][0]["text"]
    status = json.loads(by_id[4]["result"]["content"][0]["text"])
    assert status["tryb_offline"] is True and "model_mowy" in status
    assert by_id[5]["result"]["isError"] is True  # brak wymaganych pól -> błąd dla modelu, serwer działa dalej
    assert by_id[6]["error"]["code"] == -32601 and by_id[7]["result"] == {}
    assert by_id[None]["error"]["code"] == -32700


def test_mcp_import_render_export_over_stdio(media_dir: Path, tmp_path: Path) -> None:
    """Prawdziwy proces serwera: ffmpeg i PowerShell nie mogą czytać wejścia protokołu ani pisać na jego wyjście."""
    env = {**os.environ, "REELFORGE_DATA_DIR": str(tmp_path / "data"), "REELFORGE_SECRET_KEY": "t", "PYTHONIOENCODING": "utf-8"}
    p = subprocess.Popen([sys.executable, "-m", "reelforge.mcp_server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, env=env, cwd=tmp_path)

    def rpc(i: int, method: str, params: dict | None = None) -> dict:  # type: ignore[type-arg]
        assert p.stdin and p.stdout
        p.stdin.write((json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}) + "\n").encode())
        p.stdin.flush()
        while True:
            line = p.stdout.readline()
            assert line, "serwer zakończył się"
            msg = json.loads(line)  # każda linia musi być poprawnym JSON-RPC
            if msg.get("id") == i:
                return msg

    try:
        rpc(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}})
        r = rpc(2, "tools/call", {"name": "import_files", "arguments": {"paths": [str(media_dir / "photo.jpg"), str(media_dir / "clip.mp4")]}})
        added = json.loads(r["result"]["content"][0]["text"])["dodano"]
        assert len(added) == 2
        spec = {"format": "9:16", "scenes": [{"duration": 4, "background": {"type": "asset", "asset_id": added[0]["asset_id"]},
                                              "texts": [{"text": "MCP", "style": "hook"}]}]}
        r = rpc(3, "tools/call", {"name": "create_video", "arguments": {"title": "Z Claude Code", "kind": "reel", "storyboard": spec},
                                  "_meta": {"progressToken": "p"}})
        assert r["result"]["isError"] is False, r["result"]["content"]
        files = json.loads(r["result"]["content"][-1]["text"])["tresci"][0]
        assert files["status"] == "ready" and Path(files["pliki"][0]).exists()
        r = rpc(4, "tools/call", {"name": "export_content", "arguments": {"content_id": files["content_id"], "folder": str(tmp_path / "out")}})
        assert Path(json.loads(r["result"]["content"][0]["text"])["skopiowano"][0]).exists()
    finally:
        if p.stdin:
            p.stdin.close()
        p.wait(timeout=60)
    assert p.returncode == 0


# --------------------------------------------------------------------------- panel


@pytest.fixture
def client():  # type: ignore[no-untyped-def]
    from reelforge.web.app import create_app

    return TestClient(create_app(start_scheduler=False), follow_redirects=False)


def test_panel_in_offline_mode(client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    page = client.get("/studio").text
    assert "Claude Code" in page and "claude mcp add --scope user reelforge" in page and "Folder roboczy" in page
    assert "/director" in client.get("/").text
    settings_page = client.get("/settings").text
    assert 'name="REELFORGE_OFFLINE"' in settings_page and "Połącz z Claude Code" in settings_page
    r = client.post("/settings/claude-code/workspace")
    assert r.status_code == 303 and (tmp_path / "ReelForge Claude Code" / ".mcp.json").exists()
    with db.session_scope() as s:
        from reelforge.services import content as content_svc

        cid = content_svc.create(s, "reel", "Promocja", {"format": "9:16", "scenes": [{"duration": 4, "texts": [{"text": "Nowość"}, {"text": "Zamów dziś"}]}]}).id
    cap = client.post(f"/api/content/{cid}/caption-suggest").json()["caption"]
    assert cap.startswith("Nowość") and "👉 Zamów dziś" in cap
    assert client.post("/api/content/nie-ma/caption-suggest").status_code == 404


def test_settings_switch_to_api_mode(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REELFORGE_ENV_FILE", str(tmp_path / "u.env"))
    client.post("/settings/config", data={"REELFORGE_OFFLINE": "0", "ANTHROPIC_API_KEY": "sk-ant-x"})
    assert config.get_settings().api_enabled
    assert "Co dziś tworzymy" in client.get("/studio").text  # czat z agentem API
    client.post("/settings/config", data={"REELFORGE_OFFLINE": "1"})
    assert not config.get_settings().api_enabled and "mcp add" in client.get("/studio").text
    client.post("/settings/config", data={"REELFORGE_OFFLINE": "tak"})
    assert config.get_settings().offline
