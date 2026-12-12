"""Certyfikaty HTTPS z systemu operacyjnego zamiast wbudowanej listy Pythona.

Antywirusy (Avast, AVG, ESET, Kaspersky…), firmowe proxy i filtry rodzicielskie podmieniają certyfikaty
połączeń HTTPS na własne, zaufane tylko w magazynie Windows/macOS. Bez tego połączenia z Claude API,
Meta, TikTok i lektorem AI kończą się błędem CERTIFICATE_VERIFY_FAILED. `truststore` weryfikuje
certyfikaty tak samo jak przeglądarka. Wyłączenie: REELFORGE_SYSTEM_CERTS=0.
"""

from __future__ import annotations

import os

_done = False


def use_system_certificates() -> bool:
    global _done
    if _done:
        return True
    if os.environ.get("REELFORGE_SYSTEM_CERTS", "1").strip().lower() in ("0", "false", "no", "off"):
        return False
    try:
        import truststore

        truststore.inject_into_ssl()
    except Exception:  # noqa: BLE001 - brak pakietu lub nieobsługiwany system: zostaje certifi
        return False
    _done = True
    return True
