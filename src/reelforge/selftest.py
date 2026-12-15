"""Autotest zainstalowanej aplikacji: sprawdza każdą zależność i każdą funkcję studia na prawdziwych plikach.

Uruchomienie:  ReelForge.exe --selftest [raport.txt] [--offline]
               python -m reelforge.selftest [raport.txt] [--offline]

Działa w osobnym katalogu tymczasowym (nie dotyka projektów użytkownika). Kod wyjścia 0 = wszystko działa.
--offline pomija kroki wymagające internetu (lektor AI, pobranie modelu mowy).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

PAGES = ("/health", "/", "/studio", "/director", "/create", "/library", "/content", "/calendar", "/analytics", "/brand", "/accounts", "/settings")


class Report:
    def __init__(self) -> None:
        self.rows: list[tuple[str, str, float, str]] = []  # (status, name, seconds, detail)

    def step(self, name: str, fn: Callable[[], str | None], optional: bool = False) -> Any:
        t = time.perf_counter()
        try:
            detail = fn() or ""
            self.rows.append(("OK", name, time.perf_counter() - t, detail))
            print(f"[ OK ] {name} {detail}", flush=True)
            return True
        except Exception as exc:  # noqa: BLE001 - raport zbiera każdy błąd
            status = "WARN" if optional else "FAIL"
            tb = traceback.format_exc(limit=6)
            self.rows.append((status, name, time.perf_counter() - t, f"{exc}\n{tb}"))
            print(f"[{status}] {name}: {exc}", flush=True)
            return False

    def skip(self, name: str, why: str) -> None:
        self.rows.append(("SKIP", name, 0.0, why))
        print(f"[SKIP] {name}: {why}", flush=True)

    @property
    def failed(self) -> bool:
        return any(r[0] == "FAIL" for r in self.rows)

    def text(self) -> str:
        from . import __version__

        lines = [f"ReelForge {__version__} - autotest", f"python {sys.version.split()[0]}  frozen={getattr(sys, 'frozen', False)}",
                 f"program: {sys.executable}", ""]
        for status, name, sec, detail in self.rows:
            first, _, rest = detail.partition("\n")
            lines.append(f"[{status:4}] {name:<38} {sec:6.1f}s  {first}")
            if status in ("FAIL", "WARN") and rest.strip():
                lines.extend("         " + ln for ln in rest.rstrip().splitlines())
        ok = sum(1 for r in self.rows if r[0] == "OK")
        lines += ["", f"Wynik: {ok} OK, " + ", ".join(f"{sum(1 for r in self.rows if r[0] == s)} {s}" for s in ("FAIL", "WARN", "SKIP"))]
        lines.append("WSZYSTKO DZIAŁA" if not self.failed else "SĄ BŁĘDY")
        return "\n".join(lines) + "\n"


def _prepare(home: Path) -> None:
    os.environ["REELFORGE_DATA_DIR"] = str(home / "data")
    os.environ["REELFORGE_ENV_FILE"] = str(home / ".env")
    os.environ["REELFORGE_SECRET_KEY"] = "selftest"
    os.environ["REELFORGE_ADMIN_PASSWORD"] = ""
    os.environ["REELFORGE_DESKTOP"] = "1"
    if "REELFORGE_WHISPER_MODEL" not in os.environ:
        from .services.speech import bundled_models

        bundled = bundled_models()
        # model z instalatora (prawdziwa ścieżka offline); bez niego najmniejszy pobierany model
        os.environ["REELFORGE_WHISPER_MODEL"] = next((m for m in ("small", "base", "tiny") if m in bundled), "tiny")
    os.chdir(home)


def run(argv: list[str]) -> int:
    offline = "--offline" in argv
    args = [a for a in argv if not a.startswith("--")]
    out_file = Path(args[0]) if args else None
    home = Path(tempfile.mkdtemp(prefix="reelforge-selftest-"))
    _prepare(home)
    rep = Report()
    ctx: dict[str, Any] = {}
    try:
        _steps(rep, ctx, home, offline)
    finally:
        try:
            from . import db

            db.reset_engine()
        except Exception:  # noqa: BLE001
            pass
        os.chdir(tempfile.gettempdir())
        text = rep.text()
        if out_file:
            out_file.parent.mkdir(parents=True, exist_ok=True)
            out_file.write_text(text, encoding="utf-8")
        else:
            print(text)
        shutil.rmtree(home, ignore_errors=True)
    return 1 if rep.failed else 0


def _steps(rep: Report, ctx: dict[str, Any], home: Path, offline: bool) -> None:  # noqa: C901, PLR0915
    from . import config, db

    # ------------------------------------------------------------------ pliki programu
    def resources() -> str:
        import reelforge.web as web

        base = Path(web.__file__).parent
        need = [base / "templates" / "editor.html", base / "templates" / "base.html", base / "static" / "editor.js",
                base / "static" / "app.css", base / "static" / "app.js",
                base / "static" / "gallery.js", base / "static" / "bulk.js"]
        fonts = config.get_settings().fonts_dir
        missing = [str(p) for p in need if not p.exists()]
        if not list(Path(fonts).glob("*.ttf")):
            missing.append(f"czcionki w {fonts}")
        if missing:
            raise RuntimeError("brak plików: " + ", ".join(missing))
        return f"szablony, skrypty, {len(list(Path(fonts).glob('*.ttf')))} czcionek"

    rep.step("Pliki programu", resources)

    def catalogue() -> str:
        """Każde przejście, efekt, filtr, krój i styl tekstu daje prawidłową miniaturę."""
        from .render import fonts as fonts_mod
        from .render import sampler
        from .services import showcase
        from .web.fx_routes import options

        o = options()
        kinds = {"transition": "transitions", "effect": "effects", "look": "looks", "fit": "fits", "motion": "motions", "animation": "animations",
                 "texteffect": "textEffects", "box": "boxes", "subtitles": "subStyles"}
        n = 0
        for kind, key in kinds.items():
            for row in o[key]:
                if row[0] == "none" and kind == "transition":
                    continue
                if showcase.thumbnail(kind, row[0]).stat().st_size < 200:
                    raise RuntimeError(f"pusta miniatura: {kind}/{row[0]}")
                n += 1
        for name in o["presets"]:
            showcase.thumbnail("preset", name)
        for f in o["fonts"]:
            if not fonts_mod.supports_polish(fonts_mod.load(f["key"], 700, 40)):
                raise RuntimeError(f"czcionka bez polskich znaków: {f['key']}")
        if getattr(sys, "frozen", False) and not sampler.available():
            raise RuntimeError("brak brzmień instrumentów (soundfont)")
        return f"{n + len(o['presets'])} elementów, {len(o['fonts'])} krojów, instrumenty: {'próbki' if sampler.available() else 'syntezatory'}"

    rep.step("Katalog efektów, czcionek i brzmień", catalogue)

    def runtime() -> str:
        import ssl
        from zoneinfo import ZoneInfo

        import certifi

        ZoneInfo("Europe/Warsaw")
        if not Path(certifi.where()).exists():
            raise RuntimeError("brak certyfikatów SSL")
        ssl.create_default_context(cafile=certifi.where())
        return "strefy czasowe, certyfikaty SSL"

    rep.step("Środowisko (tzdata, SSL)", runtime)

    # ------------------------------------------------------------------ ffmpeg
    from .render import ffmpeg

    def ff() -> str:
        exe = ffmpeg.require_ffmpeg()
        return f"{ffmpeg.version()} ({exe})"

    if not rep.step("ffmpeg", ff):
        rep.skip("Render i obróbka mediów", "brak ffmpeg")
        return

    def media() -> str:
        exe = ffmpeg.require_ffmpeg()
        d = home / "media"
        d.mkdir()

        def run_ff(*a: str) -> None:
            subprocess.run([exe, "-loglevel", "error", "-y", *a], check=True, capture_output=True,
                           creationflags=0x08000000 if sys.platform == "win32" else 0)

        run_ff("-f", "lavfi", "-i", "testsrc2=s=1600x1200:d=1", "-frames:v", "1", str(d / "photo.jpg"))
        run_ff("-f", "lavfi", "-i", "testsrc=s=1280x720:r=30:d=4", "-f", "lavfi", "-i", "sine=f=440:d=4",
               "-shortest", "-pix_fmt", "yuv420p", str(d / "clip.mp4"))
        # muzyka z wyraźnym rytmem 120 BPM: klik co 0,5 s
        run_ff("-f", "lavfi", "-i", "aevalsrc='0.8*sin(2*PI*880*t)*exp(-40*mod(t,0.5))':s=44100:d=12", "-ac", "2", str(d / "music.mp3"))
        # nagranie z pauzą w środku (do wycinania ciszy)
        run_ff("-f", "lavfi", "-i", "aevalsrc='0.5*sin(2*PI*300*t)*(lt(t,1.5)+gt(t,3.5))':s=44100:d=5", str(d / "pauza.wav"))
        from .services.assets import ingest

        with db.session_scope() as s:
            ctx["ids"] = {n.split(".")[0]: ingest(s, d / n, n).id for n in ("photo.jpg", "clip.mp4", "music.mp3", "pauza.wav")}
        info = ffmpeg.probe(d / "clip.mp4")
        if not (info.has_video and info.has_audio and info.width == 1280):
            raise RuntimeError(f"zły odczyt pliku: {info}")
        return "4 pliki zaimportowane, odczyt parametrów OK"

    if not rep.step("Biblioteka mediów (import, odczyt)", media):
        return

    # ------------------------------------------------------------------ panel
    def pages() -> str:
        from fastapi.testclient import TestClient

        from .web.app import create_app

        with TestClient(create_app()) as c:
            bad = [f"{p}={r.status_code}" for p in PAGES if (r := c.get(p)).status_code != 200]
            r = c.post("/create/blank", data={"format": "9:16"}, follow_redirects=False)
            if r.status_code != 303:
                bad.append(f"/create/blank={r.status_code}")
            else:
                ed = c.get(r.headers["location"])
                if ed.status_code != 200 or "editor.js" not in ed.text:
                    bad.append(f"edytor={ed.status_code}")
                ctx["blank"] = r.headers["location"]
            fr = c.post("/api/preview-frame", json={"spec": {"format": "9:16", "scenes": [{"duration": 2, "texts": [{"text": "Test"}]}]},
                                                    "scene": 0, "t": 0.5})
            if fr.status_code != 200 or fr.headers.get("content-type") != "image/jpeg":
                bad.append(f"podgląd={fr.status_code}")
        if bad:
            raise RuntimeError("błędne strony: " + ", ".join(bad))
        return f"{len(PAGES)} stron, edytor, podgląd klatki"

    rep.step("Panel i edytor", pages)

    # ------------------------------------------------------------------ obróbka
    def beats() -> str:
        from .render.beats import analyze

        info = analyze(home / "media" / "music.mp3")
        if not 110 <= info.bpm <= 130 or len(info.beats) < 10:
            raise RuntimeError(f"tempo {info.bpm:.1f} BPM, {len(info.beats)} uderzeń (oczekiwano ~120)")
        return f"{info.bpm:.1f} BPM, {len(info.beats)} uderzeń"

    rep.step("Analiza rytmu muzyki", beats)

    def silence() -> str:
        from .services.editing import remove_silence

        with db.session_scope() as s:
            a = s.get(db.Asset, ctx["ids"]["pauza"])
            new, removed = remove_silence(s, a, progress=lambda _m: None)
            dur = new.duration
        if removed < 1.0:
            raise RuntimeError(f"wycięto tylko {removed:.2f} s ciszy")
        return f"wycięto {removed:.1f} s, wynik {dur:.1f} s"

    rep.step("Wycinanie ciszy", silence)

    # ------------------------------------------------------------------ lektor i napisy
    def tts_offline() -> str:
        from .services import voice
        from .services.speech import cached_words

        off = voice.offline_voices()
        if not off:
            raise RuntimeError("brak głosów Windows (Ustawienia systemu → Czas i język → Mowa)")
        with db.session_scope() as s:
            a = voice.synthesize(s, "Cześć! To jest test lektora ReelForge.", "auto")
            ctx["voice"], dur = a.id, a.duration
        words = cached_words(ctx["voice"]) or []
        if len(words) < 4:
            raise RuntimeError(f"za mało czasów słów ({len(words)})")
        return f"{voice.label_of(voice.resolve('auto'))}: {dur:.1f} s, {len(words)} słów z czasami; głosy: {len(off)}"

    rep.step("Lektor offline (głosy Windows)", tts_offline, optional=True)
    if offline:
        rep.skip("Lektor online (edge-tts)", "tryb offline")
    else:
        def tts() -> str:
            from .services import voice
            from .services.speech import cached_words

            with db.session_scope() as s:
                a = voice.synthesize(s, "Cześć! To jest test lektora ReelForge.", "pl-PL-ZofiaNeural")
                ctx.setdefault("voice", a.id)
                dur, aid = a.duration, a.id
            words = cached_words(aid) or []
            return f"{dur:.1f} s nagrania, {len(words)} słów z czasami"

        rep.step("Lektor online (edge-tts, internet)", tts, optional=True)

    def whisper() -> str:
        from .services import speech

        if not speech.available():
            raise RuntimeError("brak faster-whisper")
        from .services.speech import transcribe_file

        src = home / "media" / "pauza.wav"
        if ctx.get("voice"):
            with db.session_scope() as s:
                src = config.get_settings().media_dir / s.get(db.Asset, ctx["voice"]).path
        words = transcribe_file(src, "pl", lambda _m: None)
        if ctx.get("voice") and not words:
            raise RuntimeError("model nie rozpoznał żadnego słowa w nagraniu lektora")
        return f"model '{config.get_settings().whisper_model}', rozpoznane: {' '.join(w.text for w in words)[:60] or '(cisza)'}"

    from .services.speech import bundled_models as _bm

    if offline and not _bm() and not (config.get_settings().data_dir / "models").exists():
        rep.skip("Rozpoznawanie mowy (Whisper)", "tryb offline - model nie jest pobrany")
    else:
        rep.step("Rozpoznawanie mowy (Whisper)", whisper)

    # ------------------------------------------------------------------ pełny render
    def render() -> str:
        from .render.storyboard import Storyboard, Word
        from .services import content as content_svc
        from .services import speech

        ids = ctx["ids"]
        speech.save_words(ids["clip"], [Word(text="Dzień", start=0.3, end=0.7), Word(text="dobry", start=0.8, end=1.3)], "selftest")
        spec: dict[str, Any] = {
            "format": "9:16",
            "scenes": [
                {"duration": 2.5, "background": {"type": "asset", "asset_id": ids["clip"], "fit": "contain_blur", "speed": 1.25, "audio_volume": 1},
                 "texts": [{"text": "Autotest", "style": "hook", "animation": "pop"}]},
                {"duration": 2.0, "background": {"type": "asset", "asset_id": ids["photo"], "fit": "cover", "look": "bw", "motion": "zoom_in"}},
                {"duration": 2.0, "background": {"type": "gradient"}, "texts": [{"text": "Działa!", "style": "cta"}]},
            ],
            "look": "cinematic", "progress_bar": True, "beat_sync": True, "subtitle_style": "karaoke",
            "music": {"asset_id": ids["music"], "volume": 0.7},
        }
        if ctx.get("voice"):
            spec["voiceover"] = {"asset_id": ctx["voice"]}
        with db.session_scope() as s:
            sb = Storyboard.model_validate(spec)
            spec["subtitles"] = [c.model_dump() for c in speech.auto_subtitles(s, sb, lambda _m: None)]
            cid = content_svc.create(s, "reel", "Autotest", spec).id
        item = content_svc.render(cid)
        if item.status != "ready":
            raise RuntimeError(item.error or item.status)
        out = config.get_settings().media_dir / item.outputs[0]
        info = ffmpeg.probe(out)
        if (info.width, info.height) != (1080, 1920) or not info.has_audio or not info.duration or info.duration < 5:
            raise RuntimeError(f"zły plik wynikowy: {info}")
        return f"1080x1920, {info.duration:.1f} s, {out.stat().st_size // 1024} KB, {len(spec['subtitles'])} napisów"

    rep.step("Render rolki (efekty, napisy, muzyka)", render)

    # ------------------------------------------------------------------ 3.0: kompozytor, analiza ujęć, Reżyser
    def composer() -> str:
        from .render import music as composer_mod
        from .services import music as music_svc

        styles = list(composer_mod.STYLES)
        with db.session_scope() as s:
            a, plan, _comp = music_svc.generate(s, styles[0], 8.0, seed=7)
            path = config.get_settings().media_dir / a.path
        info = ffmpeg.probe(path)
        if not info.has_audio or not info.duration or info.duration < 7:
            raise RuntimeError(f"zły utwór: {info}")
        return f"{len(styles)} stylów, utwór '{styles[0]}' {plan.bpm:.0f} BPM, {info.duration:.1f} s"

    rep.step("Kompozytor muzyki", composer)

    def shots() -> str:
        from .services import footage

        with db.session_scope() as s:
            res = footage.analyze_many(s, [ctx["ids"]["clip"], ctx["ids"]["photo"]])
        if len(res) != 2:
            raise RuntimeError(f"przeanalizowano {len(res)} z 2 plików")
        return "; ".join(f"{a.kind}: {a.label()}" for a in res.values())[:90]

    rep.step("Analiza ujęć", shots)

    def director_run() -> str:
        from .services import director

        exe = ffmpeg.require_ffmpeg()
        extra = home / "media" / "shot.mp4"
        subprocess.run([exe, "-loglevel", "error", "-y", "-f", "lavfi", "-i", "mandelbrot=s=360x640:r=25", "-vf", "scale=720:1280",
                        "-t", "3", "-pix_fmt", "yuv420p", str(extra)], check=True, capture_output=True,
                       creationflags=0x08000000 if sys.platform == "win32" else 0)
        from .services.assets import ingest

        with db.session_scope() as s:
            ids = [ctx["ids"]["clip"], ctx["ids"]["photo"], ingest(s, extra, extra.name).id]
            brief = director.Brief(asset_ids=ids, feeling="energia", pace="dynamiczne", length=7, hook="Autotest",
                                   cta="Sprawdź", use_ai=False, variants=1)
            res = director.direct(s, brief, seed=3)
        with db.session_scope() as s:
            c = s.get(db.ContentItem, res.content_ids[0])
            if c.status != "ready":
                raise RuntimeError(c.error or c.status)
            out = config.get_settings().media_dir / c.outputs[0]
        info = ffmpeg.probe(out)
        if not info.has_audio or not info.duration or info.duration < 5:
            raise RuntimeError(f"zły plik wynikowy: {info}")
        return f"montaż {info.duration:.1f} s, {len(res.plans[0]['os_czasu'])} ujęć, muzyka skomponowana pod cięcia"

    rep.step("Reżyser (montaż z ujęć, przejścia)", director_run)

    # ------------------------------------------------------------------ agent i okno
    def copy_offline() -> str:
        from .brand import BrandKit
        from .services import copywriter
        from .services.director import Brief

        d = copywriter.write(Brief(asset_ids=["x"], goal="sprzedaz", story="pokaz", text_amount="narracja"),
                             BrandKit(name="Test", offer="Ręcznie robione świece.", hashtags_core=["test"]), [], 3)
        if not (d["hook"] and d["cta"] and d["caption"] and len(d["lines"]) == 3):
            raise RuntimeError(f"niepełne teksty: {d}")
        return f"haczyk „{d['hook']}”, CTA „{d['cta']}”, opis {len(d['caption'])} znaków"

    rep.step("Copywriter offline", copy_offline)

    def mcp() -> str:
        """Serwer MCP dla Claude Code - osobny proces, tak jak uruchamia go Claude Code."""
        import json as _json

        from .claude_code import mcp_command

        env = {**os.environ, "REELFORGE_DATA_DIR": str(config.get_settings().data_dir), "REELFORGE_SECRET_KEY": "selftest"}
        p = subprocess.Popen(mcp_command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
                             creationflags=0x08000000 if sys.platform == "win32" else 0)
        out: dict[int, Any] = {}
        try:
            msgs = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "selftest"}}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "import_files", "arguments": {"paths": [str(home / "media" / "photo.jpg")]}}},
            ]
            assert p.stdin and p.stdout
            for m in msgs:
                p.stdin.write((_json.dumps(m) + "\n").encode())
                p.stdin.flush()
                if "id" in m:
                    while True:
                        line = p.stdout.readline()
                        if not line:
                            raise RuntimeError("serwer MCP zakończył się przedwcześnie")
                        r = _json.loads(line)
                        if r.get("id") == m["id"]:
                            out[m["id"]] = r
                            break
        finally:
            if p.stdin:
                p.stdin.close()
            try:
                p.wait(timeout=30)
            except subprocess.TimeoutExpired:
                p.kill()
        tools = [t["name"] for t in out[2]["result"]["tools"]]
        imported = _json.loads(out[3]["result"]["content"][0]["text"])["dodano"]
        if out[3]["result"]["isError"] or len(imported) != 1:
            raise RuntimeError(f"import przez MCP nie zadziałał: {out[3]}")
        return f"{len(tools)} narzędzi, protokół {out[1]['result']['protocolVersion']}, import pliku OK"

    rep.step("Serwer MCP (Claude Code)", mcp)

    def window() -> str:
        import webview  # noqa: F401

        if sys.platform != "win32":
            return "pywebview"
        import clr  # noqa: F401 - pythonnet (WinForms + WebView2)
        import winreg

        ver = None
        keys = [(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"),
                (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}")]
        for hive, key in keys:
            try:
                with winreg.OpenKey(hive, key) as k:
                    ver = winreg.QueryValueEx(k, "pv")[0]
                    if ver and ver != "0.0.0.0":
                        break
            except OSError:
                continue
        if not ver:
            raise RuntimeError("brak Microsoft Edge WebView2 Runtime - aplikacja otworzy się w przeglądarce")
        return f"pywebview + WebView2 {ver}"

    rep.step("Okno aplikacji (WebView2)", window, optional=True)


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
