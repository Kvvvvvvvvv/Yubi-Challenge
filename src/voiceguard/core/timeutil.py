"""All persisted timestamps are naive UTC (portable across SQLite and PostgreSQL)."""
from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def iso(dt: datetime | None) -> str | None:
    return None if dt is None else dt.isoformat(timespec="milliseconds") + "Z"


_mono_lock = threading.Lock()
_last_event_ts = datetime.min


def monotonic_utcnow() -> datetime:
    """Strictly increasing (per process) naive-UTC timestamp.

    Used for append-only event rows so that the history of one audit has a total order
    even when several events are written within the same clock tick.
    """
    global _last_event_ts
    with _mono_lock:
        now = utcnow()
        if now <= _last_event_ts:
            now = _last_event_ts + timedelta(microseconds=1)
        _last_event_ts = now
        return now
