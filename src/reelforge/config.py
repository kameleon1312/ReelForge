"""Konfiguracja aplikacji (zmienne środowiskowe / plik .env)."""

from __future__ import annotations

import os
import re
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_DIR = PACKAGE_DIR.parent.parent


def _default_fonts() -> Path:
    import sys

    if getattr(sys, "frozen", False):  # wersja zainstalowana (PyInstaller)
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "assets" / "fonts"
    return PROJECT_DIR / "assets" / "fonts"


def env_files() -> tuple[str, ...]:
    """Pliki konfiguracji: lokalny .env oraz plik użytkownika (aplikacja desktopowa)."""
    files = [".env"]
    user = os.environ.get("REELFORGE_ENV_FILE")
    if user:
        files.append(user)
    return tuple(files)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="", extra="ignore")

    # --- Aplikacja ---
    data_dir: Path = Field(default=Path("data"), alias="REELFORGE_DATA_DIR")
    secret_key: str = Field(default="dev-change-me", alias="REELFORGE_SECRET_KEY")
    admin_password: str = Field(default="", alias="REELFORGE_ADMIN_PASSWORD")
    public_base_url: str = Field(default="", alias="REELFORGE_PUBLIC_BASE_URL")
    timezone: str = Field(default="Europe/Warsaw", alias="REELFORGE_TIMEZONE")
    autopilot: bool = Field(default=False, alias="REELFORGE_AUTOPILOT")
    scheduler_interval_s: int = Field(default=30, alias="REELFORGE_SCHEDULER_INTERVAL")
    fonts_dir: Path = Field(default_factory=_default_fonts, alias="REELFORGE_FONTS_DIR")
    desktop: bool = Field(default=False, alias="REELFORGE_DESKTOP")

    # --- Model AI ---
    # Tryb offline (domyślny): program nigdy nie łączy się z API Claude. Agentem jest wtedy Claude Code
    # (serwer MCP: ReelForge.exe --mcp), a teksty pisze wbudowany copywriter.
    offline: bool = Field(default=True, alias="REELFORGE_OFFLINE")
    anthropic_api_key: str = Field(default="", alias="ANTHROPIC_API_KEY")
    ai_model: str = Field(default="claude-opus-5-5", alias="REELFORGE_AI_MODEL")
    ai_effort: str = Field(default="high", alias="REELFORGE_AI_EFFORT")
    ai_max_turns: int = Field(default=40, alias="REELFORGE_AI_MAX_TURNS")

    # --- Meta (Instagram + Facebook) ---
    meta_app_id: str = Field(default="", alias="META_APP_ID")
    meta_app_secret: str = Field(default="", alias="META_APP_SECRET")
    meta_graph_version: str = Field(default="v24.0", alias="META_GRAPH_VERSION")

    # --- TikTok ---
    tiktok_client_key: str = Field(default="", alias="TIKTOK_CLIENT_KEY")
    tiktok_client_secret: str = Field(default="", alias="TIKTOK_CLIENT_SECRET")
    # "direct" = publikacja od razu (wymaga audytu aplikacji), "inbox" = szkic w aplikacji TikTok
    tiktok_post_mode: str = Field(default="inbox", alias="TIKTOK_POST_MODE")

    # --- Studio (napisy, lektor) ---
    # tiny | base | small | medium | large-v3 - większy = dokładniej, wolniej (model pobierany raz)
    whisper_model: str = Field(default="small", alias="REELFORGE_WHISPER_MODEL")
    # "auto" = najlepszy polski głos offline (Windows), a gdy go brak - głos online
    tts_voice: str = Field(default="auto", alias="REELFORGE_TTS_VOICE")

    @property
    def api_enabled(self) -> bool:
        """Czy wolno używać API Claude (wyłączony tryb offline i podany klucz)."""
        return not self.offline and bool(self.anthropic_api_key)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "reelforge.db"

    @property
    def media_dir(self) -> Path:
        return self.data_dir / "media"

    @property
    def assets_dir(self) -> Path:
        return self.media_dir / "assets"

    @property
    def output_dir(self) -> Path:
        return self.media_dir / "output"

    @property
    def work_dir(self) -> Path:
        return self.data_dir / "work"

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.media_dir, self.assets_dir, self.output_dir, self.work_dir):
            d.mkdir(parents=True, exist_ok=True)

    @property
    def base_url(self) -> str:
        return self.public_base_url.rstrip("/")


@lru_cache
def get_settings() -> Settings:
    s = Settings(_env_file=env_files())  # type: ignore[call-arg]
    s.ensure_dirs()
    return s


def reset_settings_cache() -> None:
    get_settings.cache_clear()


class LiveSettings:
    """Zawsze aktualne ustawienia (po zapisie z panelu nie trzeba restartu)."""

    def __getattr__(self, name: str) -> Any:
        return getattr(get_settings(), name)


live_settings = LiveSettings()

# klucze, które można zmieniać z panelu (Ustawienia)
EDITABLE_KEYS = (
    "REELFORGE_OFFLINE", "ANTHROPIC_API_KEY", "REELFORGE_AI_MODEL", "REELFORGE_AI_EFFORT",
    "REELFORGE_PUBLIC_BASE_URL", "REELFORGE_ADMIN_PASSWORD", "REELFORGE_TIMEZONE",
    "META_APP_ID", "META_APP_SECRET", "TIKTOK_CLIENT_KEY", "TIKTOK_CLIENT_SECRET", "TIKTOK_POST_MODE",
    "REELFORGE_WHISPER_MODEL", "REELFORGE_TTS_VOICE",
)


def user_env_path() -> Path:
    return Path(os.environ.get("REELFORGE_ENV_FILE") or ".env")


def save_user_config(updates: dict[str, str]) -> None:
    """Zapisuje wybrane klucze do pliku .env użytkownika i od razu je stosuje."""
    path = user_env_path()
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    pending = {k: v for k, v in updates.items() if k in EDITABLE_KEYS}
    out = []
    for line in lines:
        m = re.match(r"\s*([A-Z0-9_]+)\s*=", line)
        if m and m.group(1) in pending:
            out.append(f"{m.group(1)}={_quote(pending.pop(m.group(1)))}")
        else:
            out.append(line)
    out += [f"{k}={_quote(v)}" for k, v in pending.items()]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    for k, v in updates.items():
        if k in EDITABLE_KEYS:
            os.environ[k] = v
    reset_settings_cache()


def _quote(v: str) -> str:
    v = v.replace("\n", " ").strip()
    if not any(c in v for c in " #'\"\\$"):
        return v
    # pojedyncze cudzysłowy: bez interpolacji ${...} w python-dotenv
    return "'" + v + "'" if "'" not in v else '"' + v.replace('"', "") + '"'


def ensure_secret_key(path: Path) -> str:
    """Losowy klucz szyfrujący zapisany przy pierwszym uruchomieniu (aplikacja desktopowa)."""
    if path.exists():
        key = path.read_text(encoding="utf-8").strip()
        if key:
            return key
    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_urlsafe(48)
    path.write_text(key, encoding="utf-8")
    return key
