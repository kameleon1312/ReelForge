"""Konfiguracja aplikacji (zmienne środowiskowe / plik .env)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_DIR = PACKAGE_DIR.parent.parent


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
    fonts_dir: Path = Field(default=PROJECT_DIR / "assets" / "fonts", alias="REELFORGE_FONTS_DIR")

    # --- Model AI ---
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
    s = Settings()
    s.ensure_dirs()
    return s


def reset_settings_cache() -> None:
    get_settings.cache_clear()
