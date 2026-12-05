"""Component health: API, DB, Redis, workers, queue, AI provider."""
from __future__ import annotations

import time

from sqlalchemy import func, select, text

from voiceguard.core.db import read_session
from voiceguard.core.timeutil import utcnow
from voiceguard.models import Audit, AuditStatus
from voiceguard.workers.queue import queue_depth
from voiceguard.workers.runner import HEARTBEAT_PREFIX


def check(app_state) -> dict:  # noqa: ANN001
    settings = app_state.settings
    components: dict[str, dict] = {"api": {"status": "ok", "uptime_s": round(time.time() - app_state.started_at, 1)}}

    t0 = time.perf_counter()
    try:
        with read_session() as s:
            s.execute(text("SELECT 1"))
            oldest = s.scalar(select(func.min(Audit.created_at)).where(Audit.status == AuditStatus.QUEUED))
        components["database"] = {"status": "ok", "dialect": "sqlite" if settings.is_sqlite else "postgresql",
                                  "latency_ms": round((time.perf_counter() - t0) * 1000, 2)}
        depth = queue_depth()
        components["queue"] = {
            "status": "ok", "backend": "database" + (" + redis wake-up" if settings.redis_url else ""),
            "depth": depth,
            "oldest_queued_age_s": round((utcnow() - oldest).total_seconds(), 1) if oldest else 0,
        }
    except Exception as exc:  # noqa: BLE001
        components["database"] = {"status": "down", "error": f"{exc.__class__.__name__}: {exc}"[:300]}

    redis = app_state.notifier.redis
    if settings.redis_url:
        try:
            t0 = time.perf_counter()
            redis.ping()
            hb = list(redis.scan_iter(match=HEARTBEAT_PREFIX + "*", count=100))
            components["redis"] = {"status": "ok", "latency_ms": round((time.perf_counter() - t0) * 1000, 2)}
            remote_workers = len(hb)
        except Exception as exc:  # noqa: BLE001
            components["redis"] = {"status": "down", "error": f"{exc.__class__.__name__}: {exc}"[:300]}
            remote_workers = 0
    else:
        components["redis"] = {"status": "not_configured", "detail": "default mode: in-process queue wake-up"}
        remote_workers = 0

    pool = app_state.worker_pool
    if pool is not None:
        ws = pool.status()
        components["worker"] = {"status": "ok" if ws["workers"] > 0 else "down", "mode": "in-process", **ws}
    else:
        components["worker"] = {"status": "ok" if remote_workers > 0 else "down", "mode": "external",
                                "workers": remote_workers}

    ai = app_state.llm.status()
    if not ai["enabled"]:
        components["ai_provider"] = {"status": "disabled", "mode": settings.eval_mode,
                                     "detail": "rule_only mode: deterministic rules only" if settings.eval_mode == "rule_only"
                                     else "hybrid mode requested but OPENAI_API_KEY is not set; running rules only"}
    else:
        components["ai_provider"] = {"status": "ok" if ai["circuit"] == "closed" else "degraded", "mode": "hybrid", **ai}

    if components["database"]["status"] != "ok":
        overall = "down"
    elif any(c["status"] in ("down", "degraded") for k, c in components.items() if k != "ai_provider") or \
            components["ai_provider"]["status"] == "degraded":
        overall = "degraded"
    else:
        overall = "ok"
    return {"status": overall, "components": components}
