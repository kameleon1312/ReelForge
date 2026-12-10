"""Pliki multimedialne, szyfrowanie tokenów i podpisane publiczne adresy URL."""

from __future__ import annotations

import base64
import hashlib
import hmac
import mimetypes
import re
import shutil
import unicodedata
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from .config import get_settings

# --------------------------------------------------------------------------- szyfrowanie tokenów


def _fernet() -> Fernet:
    digest = hashlib.sha256(("reelforge-tokens:" + get_settings().secret_key).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt(value: str) -> str:
    if not value:
        return ""
    return _fernet().encrypt(value.encode()).decode()


def decrypt(value: str) -> str:
    if not value:
        return ""
    try:
        return _fernet().decrypt(value.encode()).decode()
    except InvalidToken as exc:  # klucz zmieniony
        raise RuntimeError(
            "Nie można odszyfrować tokenu - zmieniono REELFORGE_SECRET_KEY. Połącz konto ponownie."
        ) from exc


# --------------------------------------------------------------------------- ścieżki


def slugify(text: str, max_len: int = 60) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return (text or "plik")[:max_len]


def rel_media(path: Path | str) -> str:
    """Ścieżka względna wobec katalogu media (to ją trzymamy w bazie)."""
    p = Path(path).resolve()
    return p.relative_to(get_settings().media_dir.resolve()).as_posix()


def abs_media(rel: str) -> Path:
    base = get_settings().media_dir.resolve()
    p = (base / rel).resolve()
    if base not in p.parents and p != base:
        raise ValueError("Niedozwolona ścieżka")
    return p


def safe_filename(name: str) -> str:
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    ext = re.sub(r"[^a-zA-Z0-9]", "", ext).lower()[:8]
    return slugify(stem) + (f".{ext}" if ext else "")


def guess_mime(path: Path | str) -> str:
    return mimetypes.guess_type(str(path))[0] or "application/octet-stream"


def copy_into(src: Path, dest_dir: Path, name: str | None = None) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / safe_filename(name or src.name)
    shutil.copyfile(src, dest)
    return dest


# --------------------------------------------------------------------------- podpisane URL-e


def _sign(rel: str) -> str:
    key = get_settings().secret_key.encode()
    return hmac.new(key, ("media:" + rel).encode(), hashlib.sha256).hexdigest()[:32]


def verify_signature(rel: str, sig: str) -> bool:
    return hmac.compare_digest(_sign(rel), sig)


def public_url(rel: str) -> str:
    """Publiczny URL pliku (Instagram i TikTok pobierają z niego grafiki).

    Wymaga REELFORGE_PUBLIC_BASE_URL dostępnego z internetu (HTTPS).
    """
    base = get_settings().base_url
    if not base:
        raise RuntimeError(
            "Brak REELFORGE_PUBLIC_BASE_URL. Instagram (zdjęcia/karuzele) i TikTok (zdjęcia) pobierają "
            "pliki z publicznego adresu HTTPS - ustaw go w .env (np. domena serwera lub tunel)."
        )
    return f"{base}/public/{_sign(rel)}/{rel}"
