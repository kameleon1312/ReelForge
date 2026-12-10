from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from reelforge import config, db


@pytest.fixture(autouse=True)
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Każdy test: osobny katalog danych, świeża baza i ustawienia."""
    monkeypatch.setenv("REELFORGE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("REELFORGE_SECRET_KEY", "test-secret")
    monkeypatch.setenv("REELFORGE_ADMIN_PASSWORD", "")
    monkeypatch.setenv("REELFORGE_PUBLIC_BASE_URL", "https://rf.example.com")
    monkeypatch.setenv("META_APP_ID", "app")
    monkeypatch.setenv("META_APP_SECRET", "secret")
    monkeypatch.setenv("TIKTOK_CLIENT_KEY", "ck")
    monkeypatch.setenv("TIKTOK_CLIENT_SECRET", "cs")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    monkeypatch.chdir(tmp_path)  # bez wpływu lokalnego .env
    config.reset_settings_cache()
    db.reset_engine()
    from reelforge.render import text

    text.font.cache_clear()
    yield tmp_path
    db.reset_engine()
    config.reset_settings_cache()


@pytest.fixture
def no_sleep(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("reelforge.platforms.base.time.sleep", lambda _s: None)


@pytest.fixture(scope="session")
def media_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Przykładowe pliki: zdjęcie, klip wideo, muzyka."""
    from reelforge.render import ffmpeg as rf_ffmpeg

    exe = rf_ffmpeg.ffmpeg_bin()
    if exe is None:
        pytest.skip("ffmpeg niedostępny - testy renderu pominięte")
    d = tmp_path_factory.mktemp("media")

    def ff(*args: str) -> None:
        subprocess.run([exe, "-loglevel", "error", "-y", *args], check=True)

    ff("-f", "lavfi", "-i", "testsrc2=s=1600x1200:d=1", "-frames:v", "1", str(d / "photo.jpg"))
    ff("-f", "lavfi", "-i", "testsrc2=s=900x1600:d=1", "-frames:v", "1", str(d / "portrait.png"))
    ff("-f", "lavfi", "-i", "testsrc=s=1280x720:r=30:d=3", "-f", "lavfi", "-i", "sine=f=440:d=3", "-shortest", str(d / "clip.mp4"))
    ff("-f", "lavfi", "-i", "sine=f=330:d=12", "-ac", "2", str(d / "music.mp3"))
    ff("-f", "lavfi", "-i", "sine=f=600:d=4", "-ac", "1", str(d / "voice.wav"))
    return d


@pytest.fixture
def assets(media_dir: Path) -> dict[str, str]:
    """Importuje przykładowe pliki do biblioteki; zwraca {nazwa: asset_id}."""
    from reelforge.services.assets import ingest

    ids = {}
    with db.session_scope() as s:
        for name in ("photo.jpg", "portrait.png", "clip.mp4", "music.mp3", "voice.wav"):
            ids[name.split(".")[0]] = ingest(s, media_dir / name, name).id
    return ids


@pytest.fixture
def make_account():
    from reelforge.storage import encrypt

    def make(platform: str, external_id: str = "123", token: str = "tok", **kw) -> str:  # type: ignore[no-untyped-def]
        with db.session_scope() as s:
            acc = db.Account(platform=platform, external_id=external_id, name=f"{platform}-acc", access_token_enc=encrypt(token), **kw)
            s.add(acc)
            s.flush()
            return acc.id

    return make
