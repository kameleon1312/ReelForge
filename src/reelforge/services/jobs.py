"""Zadania w tle (transkrypcja, lektor, wycinanie ciszy) ze statusem dla UI."""

from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

log = logging.getLogger("reelforge.jobs")

Progress = Callable[[str], None]


@dataclass
class Job:
    id: str
    kind: str
    status: str = "running"  # running | done | error
    message: str = "Start…"
    result: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    created: float = field(default_factory=time.time)

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "status": self.status, "message": self.message,
                "result": self.result, "error": self.error}


_jobs: dict[str, Job] = {}
_lock = threading.Lock()


def start(kind: str, fn: Callable[[Progress], dict[str, Any]]) -> Job:
    job = Job(id=uuid.uuid4().hex[:12], kind=kind)

    def progress(msg: str) -> None:
        job.message = msg

    def run() -> None:
        try:
            job.result = fn(progress) or {}
            job.status = "done"
            job.message = job.result.get("message", "Gotowe")
        except Exception as exc:  # noqa: BLE001 - błąd pokazujemy w UI
            log.exception("Zadanie %s nie powiodło się", kind)
            job.status = "error"
            job.error = str(exc)[:1500]
            job.message = "Błąd"

    with _lock:
        _jobs[job.id] = job
        old = sorted((j for j in _jobs.values() if j.status != "running"), key=lambda j: j.created)[:-50]
        for j in old:
            _jobs.pop(j.id, None)
    threading.Thread(target=run, name=f"job-{kind}-{job.id}", daemon=True).start()
    return job


def get(job_id: str) -> Job | None:
    return _jobs.get(job_id)


def wait(job: Job, timeout: float = 3600) -> Job:
    end = time.time() + timeout
    while job.status == "running" and time.time() < end:
        time.sleep(0.2)
    return job
