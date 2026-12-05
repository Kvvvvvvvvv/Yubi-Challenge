"""Standalone worker process for full mode: ``python -m voiceguard.workers.main``."""
from __future__ import annotations

import logging
import signal
import threading

from voiceguard.core.config import get_settings
from voiceguard.core.db import init_db
from voiceguard.services import policy_service
from voiceguard.workers.runner import WorkerPool


def main() -> None:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    init_db()
    policy_service.bootstrap_from_file(settings.policy_file)
    pool = WorkerPool(settings)
    pool.start()
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    stop.wait()
    pool.stop()


if __name__ == "__main__":
    main()
