"""Harmonogram: w tle wysyła zaplanowane publikacje, dokańcza przetwarzanie i zbiera statystyki."""

from __future__ import annotations

import logging
import threading

from ..config import get_settings
from . import content, publisher

log = logging.getLogger("reelforge.scheduler")


def tick() -> dict[str, int]:
    """Jeden przebieg harmonogramu (używany też w testach i CLI)."""
    due = publisher.due_publications()
    sent = 0
    for pid in due["send"]:
        if publisher.claim(pid):
            publisher.run_publication(pid)
            sent += 1
    for pid in due["processing"]:
        publisher.check_processing(pid)
    for pid in due["metrics"]:
        publisher.refresh_metrics(pid)
    return {"sent": sent, "processing": len(due["processing"]), "metrics": len(due["metrics"])}


class Scheduler:
    def __init__(self, interval: int | None = None):
        self.interval = interval or get_settings().scheduler_interval_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_error = ""

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        n = publisher.recover_stuck()
        if n:
            log.warning("Przywrócono %d przerwanych publikacji", n)
        n = content.recover_stuck()
        if n:
            log.warning("Przerwane rendery: %d", n)
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="reelforge-scheduler", daemon=True)
        self._thread.start()
        log.info("Harmonogram uruchomiony (co %ss)", self.interval)

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                res = tick()
                self.last_error = ""
                if res["sent"]:
                    log.info("Harmonogram: wysłano %d publikacji", res["sent"])
            except Exception as exc:  # noqa: BLE001 - pętla nie może umrzeć
                self.last_error = str(exc)
                log.exception("Błąd harmonogramu")
            self._stop.wait(self.interval)
