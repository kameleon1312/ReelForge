"""Baza danych (SQLite + SQLAlchemy 2)."""

from __future__ import annotations

import enum
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from sqlalchemy import (
    JSON,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
    event,
    select,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker

from .config import get_settings


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return uuid.uuid4().hex[:12]


class UTCDateTime(DateTime):
    """SQLite nie przechowuje strefy - zawsze zapisujemy i oddajemy UTC."""

    cache_ok = True


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON}


# --------------------------------------------------------------------------- enums


class AssetKind(str, enum.Enum):
    image = "image"
    video = "video"
    audio = "audio"


class ContentKind(str, enum.Enum):
    reel = "reel"              # rolka 9:16
    sales_video = "sales_video"  # krótki film sprzedażowy 9:16
    story = "story"            # relacja 9:16 (obraz lub wideo)
    post = "post"              # pojedyncza grafika 4:5
    carousel = "carousel"      # karuzela 4:5
    idea = "idea"              # pomysł w planie treści (bez renderu)

    @property
    def is_video(self) -> bool:
        return self in (ContentKind.reel, ContentKind.sales_video)


class ContentStatus(str, enum.Enum):
    idea = "idea"
    rendering = "rendering"
    ready = "ready"
    failed = "failed"
    archived = "archived"


class Platform(str, enum.Enum):
    instagram = "instagram"
    facebook = "facebook"
    tiktok = "tiktok"


class PublicationStatus(str, enum.Enum):
    pending_approval = "pending_approval"
    scheduled = "scheduled"
    publishing = "publishing"
    processing = "processing"   # wysłane, platforma jeszcze przetwarza
    published = "published"
    failed = "failed"
    cancelled = "cancelled"


# --------------------------------------------------------------------------- models


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON)


class Asset(Base):
    __tablename__ = "assets"
    id: Mapped[str] = mapped_column(String(12), primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(16))
    filename: Mapped[str] = mapped_column(String(255))
    path: Mapped[str] = mapped_column(String(1024))
    mime: Mapped[str] = mapped_column(String(64), default="")
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration: Mapped[float | None] = mapped_column(Float, nullable=True)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    description: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list[Any]] = mapped_column(JSON, default=list)
    is_logo: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ContentItem(Base):
    __tablename__ = "content"
    id: Mapped[str] = mapped_column(String(12), primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(255), default="")
    status: Mapped[str] = mapped_column(String(16), default=ContentStatus.idea.value)
    brief: Mapped[str] = mapped_column(Text, default="")
    spec: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    outputs: Mapped[list[Any]] = mapped_column(JSON, default=list)  # ścieżki plików (wzgl. media_dir)
    cover: Mapped[str] = mapped_column(String(1024), default="")
    duration: Mapped[float | None] = mapped_column(Float, nullable=True)
    captions: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # {platform: tekst}
    hashtags: Mapped[list[Any]] = mapped_column(JSON, default=list)
    planned_for: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    error: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(16), default="user")  # user | agent
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)

    publications: Mapped[list["Publication"]] = relationship(
        back_populates="content", cascade="all, delete-orphan", order_by="Publication.scheduled_at"
    )


class Account(Base):
    __tablename__ = "accounts"
    id: Mapped[str] = mapped_column(String(12), primary_key=True, default=new_id)
    platform: Mapped[str] = mapped_column(String(16))
    external_id: Mapped[str] = mapped_column(String(128))
    name: Mapped[str] = mapped_column(String(255), default="")
    username: Mapped[str] = mapped_column(String(255), default="")
    access_token_enc: Mapped[str] = mapped_column(Text, default="")
    refresh_token_enc: Mapped[str] = mapped_column(Text, default="")
    token_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    refresh_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    meta: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    active: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class Publication(Base):
    __tablename__ = "publications"
    id: Mapped[str] = mapped_column(String(12), primary_key=True, default=new_id)
    content_id: Mapped[str] = mapped_column(ForeignKey("content.id", ondelete="CASCADE"))
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    platform: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(24), default=PublicationStatus.pending_approval.value)
    scheduled_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    caption: Mapped[str] = mapped_column(Text, default="")
    options: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    remote_id: Mapped[str] = mapped_column(String(255), default="")
    remote_state: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # np. container_id, publish_id
    permalink: Mapped[str] = mapped_column(String(1024), default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(Text, default="")
    next_attempt_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    metrics_updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_by: Mapped[str] = mapped_column(String(16), default="user")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    content: Mapped[ContentItem] = relationship(back_populates="publications")
    account: Mapped[Account] = relationship()


class ChatSession(Base):
    __tablename__ = "chat_sessions"
    id: Mapped[str] = mapped_column(String(12), primary_key=True, default=new_id)
    title: Mapped[str] = mapped_column(String(255), default="Nowa rozmowa")
    messages: Mapped[list[Any]] = mapped_column(JSON, default=list)  # surowa historia API
    transcript: Mapped[list[Any]] = mapped_column(JSON, default=list)  # widok dla UI
    usage: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


# --------------------------------------------------------------------------- engine

_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


@event.listens_for(Base, "load", propagate=True)
def _on_load(target: Any, _ctx: Any) -> None:  # noqa: ANN401
    """SQLite gubi tzinfo - przywracamy UTC na wszystkich polach datetime."""
    for col in target.__table__.columns:
        if isinstance(col.type, DateTime):
            val = getattr(target, col.key, None)
            if isinstance(val, datetime) and val.tzinfo is None:
                target.__dict__[col.key] = val.replace(tzinfo=timezone.utc)


def get_engine() -> Engine:
    global _engine, _SessionLocal
    if _engine is None:
        settings = get_settings()
        _engine = create_engine(
            f"sqlite:///{settings.db_path}",
            connect_args={"check_same_thread": False, "timeout": 30},
        )

        @event.listens_for(_engine, "connect")
        def _pragma(dbapi_conn, _rec):  # type: ignore[no-untyped-def]
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

        Base.metadata.create_all(_engine)
        _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def reset_engine() -> None:
    global _engine, _SessionLocal
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _SessionLocal = None


@contextmanager
def session_scope() -> Iterator[Session]:
    get_engine()
    assert _SessionLocal is not None
    s = _SessionLocal()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


# --------------------------------------------------------------------------- key/value settings


def get_setting(s: Session, key: str, default: Any = None) -> Any:
    row = s.get(Setting, key)
    return default if row is None else row.value


def set_setting(s: Session, key: str, value: Any) -> None:
    row = s.get(Setting, key)
    if row is None:
        s.add(Setting(key=key, value=value))
    else:
        row.value = value


__all__ = [
    "Account",
    "Asset",
    "AssetKind",
    "Base",
    "ChatSession",
    "ContentItem",
    "ContentKind",
    "ContentStatus",
    "Platform",
    "Publication",
    "PublicationStatus",
    "get_engine",
    "get_setting",
    "new_id",
    "reset_engine",
    "select",
    "session_scope",
    "set_setting",
    "utcnow",
]
