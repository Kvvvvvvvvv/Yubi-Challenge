"""Worker pool.

Default mode: N daemon threads inside the API process, woken by an in-process event.
Full mode:    the same loop runs in a separate container (``python -m voiceguard.workers.main``),
              woken by a Redis list (BRPOP). Redis carries *no* job state: a lost or duplicated
              wake-up costs at most one poll interval, never a lost or duplicated audit.
"""
from __future__ import annotations

import logging
import os
import socket
import threading
import time

from voiceguard.core.config import Settings, get_settings
from voiceguard.services.llm import LLMService, build_llm_service
from voiceguard.services.processing import process_claim
from voiceguard.workers.queue import claim_next, reap_expired_leases

log = logging.getLogger("voiceguard.worker")

WAKE_KEY = "vg:wake"
HEARTBEAT_PREFIX = "vg:worker:"


class Notifier:
    """Wake-up channel: threading.Event locally, Redis list when REDIS_URL is set."""

    def __init__(self, redis_url: str | None) -> None:
        self._event = threading.Event()
        self._redis = None
        if redis_url:
            import redis

            self._redis = redis.Redis.from_url(redis_url, socket_timeout=5, socket_connect_timeout=3)

    @property
    def redis(self):  # noqa: ANN201
        return self._redis

    def notify(self, n: int = 1) -> None:
        self._event.set()
        if self._redis is not None:
            try:
                self._redis.lpush(WAKE_KEY, *(["1"] * max(1, min(n, 100))))
                self._redis.ltrim(WAKE_KEY, 0, 999)
            except Exception as exc:  # noqa: BLE001 - wake-up is best effort; polling covers it
                log.warning("redis notify failed: %s", exc)

    def wait(self, timeout: float) -> None:
        if self._redis is not None:
            try:
                self._redis.brpop([WAKE_KEY], timeout=max(1, int(timeout)))
                return
            except Exception:  # noqa: BLE001
                time.sleep(timeout)
                return
        self._event.wait(timeout)
        self._event.clear()

    def heartbeat(self, worker_id: str, ttl: int = 15) -> None:
        if self._redis is not None:
            try:
                self._redis.set(HEARTBEAT_PREFIX + worker_id, str(time.time()), ex=ttl)
            except Exception:  # noqa: BLE001
                pass


class WorkerPool:
    def __init__(self, settings: Settings | None = None, llm: LLMService | None = None,
                 notifier: Notifier | None = None) -> None:
        self.settings = settings or get_settings()
        self.llm = llm if llm is not None else build_llm_service(self.settings)
        self.notifier = notifier or Notifier(self.settings.redis_url)
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self.heartbeats: dict[str, float] = {}
        self.processed = 0
        self.failed = 0
        self._counter_lock = threading.Lock()
        self.prefix = f"{socket.gethostname()}-{os.getpid()}"

    def start(self) -> None:
        for i in range(self.settings.worker_concurrency):
            wid = f"{self.prefix}-w{i}"
            t = threading.Thread(target=self._loop, args=(wid,), name=wid, daemon=True)
            t.start()
            self._threads.append(t)
        r = threading.Thread(target=self._reaper_loop, name=f"{self.prefix}-reaper", daemon=True)
        r.start()
        self._threads.append(r)
        log.info("worker pool started: %d workers", self.settings.worker_concurrency)

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self.notifier.notify(len(self._threads))
        for t in self._threads:
            t.join(timeout)

    def _beat(self, wid: str) -> None:
        self.heartbeats[wid] = time.time()
        self.notifier.heartbeat(wid)

    def _loop(self, wid: str) -> None:
        while not self._stop.is_set():
            self._beat(wid)
            try:
                claim = claim_next(wid)
            except Exception as exc:  # noqa: BLE001 - DB hiccup: back off, never die
                log.warning("claim failed: %s", exc)
                time.sleep(self.settings.worker_poll_interval_s)
                continue
            if claim is None:
                self.notifier.wait(self.settings.worker_poll_interval_s)
                continue
            status = process_claim(claim, self.llm)
            with self._counter_lock:
                if status == "completed":
                    self.processed += 1
                else:
                    self.failed += 1

    def _reaper_loop(self) -> None:
        while not self._stop.wait(self.settings.reaper_interval_s):
            try:
                n = reap_expired_leases()
                if n:
                    log.warning("reaper returned %d expired job(s) to the retry path", n)
                    self.notifier.notify(n)
            except Exception as exc:  # noqa: BLE001
                log.warning("reaper failed: %s", exc)

    def status(self) -> dict:
        now = time.time()
        alive = {w: round(now - ts, 2) for w, ts in self.heartbeats.items()}
        return {
            "workers": len([1 for age in alive.values() if age < 15]),
            "configured": self.settings.worker_concurrency,
            "heartbeat_age_s": alive,
            "processed": self.processed,
            "failed": self.failed,
        }
