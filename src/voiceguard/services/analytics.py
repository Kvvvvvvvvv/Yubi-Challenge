"""Aggregations for the dashboard. Counts are SQL aggregates; latency percentiles are
computed over the most recent N completed audits (bounded work per request)."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select

from voiceguard.core.db import read_session
from voiceguard.core.timeutil import utcnow
from voiceguard.models import Audit, AuditStatus, Violation

LATENCY_SAMPLE = 5000


def _pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    vs = sorted(values)
    k = (len(vs) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(vs) - 1)
    return round(vs[lo] + (vs[hi] - vs[lo]) * (k - lo), 3)


def summary() -> dict:
    with read_session() as s:
        by_status = dict(s.execute(select(Audit.status, func.count()).group_by(Audit.status)).all())
        by_class = dict(s.execute(
            select(Audit.classification, func.count()).where(Audit.status == AuditStatus.COMPLETED)
            .group_by(Audit.classification)).all())
        recent = s.execute(
            select(Audit.processing_ms, Audit.end_to_end_ms).where(Audit.status == AuditStatus.COMPLETED)
            .order_by(Audit.completed_at.desc()).limit(LATENCY_SAMPLE)).all()
    completed = by_status.get(AuditStatus.COMPLETED, 0)
    compliant = by_class.get("compliant", 0)
    proc = [r[0] for r in recent if r[0] is not None]
    e2e = [r[1] for r in recent if r[1] is not None]
    return {
        "total_received": sum(by_status.values()),
        "total_analyzed": completed,
        "compliant": compliant,
        "warning": by_class.get("warning", 0),
        "critical": by_class.get("critical", 0),
        "flagged": by_class.get("warning", 0) + by_class.get("critical", 0),
        "compliance_rate_pct": round(100.0 * compliant / completed, 2) if completed else None,
        "status_counts": {st: by_status.get(st, 0) for st in AuditStatus.ALL},
        "latency_ms": {
            "sample_size": len(proc),
            "pipeline_avg": round(sum(proc) / len(proc), 3) if proc else None,
            "pipeline_p50": _pct(proc, 0.5), "pipeline_p95": _pct(proc, 0.95), "pipeline_p99": _pct(proc, 0.99),
            "end_to_end_avg": round(sum(e2e) / len(e2e), 3) if e2e else None,
            "end_to_end_p50": _pct(e2e, 0.5), "end_to_end_p95": _pct(e2e, 0.95), "end_to_end_p99": _pct(e2e, 0.99),
        },
    }


def violations_breakdown() -> dict:
    """Breakdown over the latest evaluation run of each audit (re-evaluations are not double counted)."""
    with read_session() as s:
        latest = select(Audit.latest_run_id).where(Audit.latest_run_id.is_not(None)).scalar_subquery()
        base = select(Violation).where(Violation.run_id.in_(latest)).subquery()
        by_cat = s.execute(select(base.c.category, base.c.severity, func.count())
                           .group_by(base.c.category, base.c.severity)).all()
        by_policy = s.execute(select(base.c.policy_id, func.count(), func.count(func.distinct(base.c.audit_id)))
                              .group_by(base.c.policy_id)).all()
        by_source = dict(s.execute(select(base.c.source, func.count()).group_by(base.c.source)).all())
    categories: dict[str, dict] = {}
    for cat, sev, n in by_cat:
        c = categories.setdefault(cat, {"category": cat, "total": 0, "by_severity": {}})
        c["total"] += n
        c["by_severity"][sev] = n
    return {
        "by_category": sorted(categories.values(), key=lambda c: -c["total"]),
        "by_policy": [{"policy_id": p, "violations": n, "audits": a} for p, n, a in sorted(by_policy)],
        "by_source": by_source,
    }


def trend(days: int = 14, bucket: str = "day") -> dict:
    since = utcnow() - timedelta(days=days)
    with read_session() as s:
        dialect = s.get_bind().dialect.name
        if bucket == "hour":
            key = (func.strftime("%Y-%m-%d %H:00", Audit.created_at) if dialect == "sqlite"
                   else func.to_char(func.date_trunc("hour", Audit.created_at), "YYYY-MM-DD HH24:00"))
        else:
            key = (func.strftime("%Y-%m-%d", Audit.created_at) if dialect == "sqlite"
                   else func.to_char(func.date_trunc("day", Audit.created_at), "YYYY-MM-DD"))
        rows = s.execute(
            select(key.label("b"), Audit.classification, func.count(), func.avg(Audit.processing_ms),
                   func.avg(Audit.end_to_end_ms))
            .where(Audit.created_at >= since, Audit.status == AuditStatus.COMPLETED)
            .group_by("b", Audit.classification).order_by("b")).all()
    buckets: dict[str, dict] = {}
    for b, cls, n, avg_proc, avg_e2e in rows:
        e = buckets.setdefault(b, {"bucket": b, "compliant": 0, "warning": 0, "critical": 0, "total": 0,
                                   "_proc": [], "_e2e": []})
        e[cls] = n
        e["total"] += n
        e["_proc"].append((avg_proc or 0) * n)
        e["_e2e"].append((avg_e2e or 0) * n)
    out = []
    for e in buckets.values():
        tot = e["total"] or 1
        out.append({
            "bucket": e["bucket"], "compliant": e["compliant"], "warning": e["warning"], "critical": e["critical"],
            "total": e["total"], "compliance_rate_pct": round(100 * e["compliant"] / tot, 2),
            "avg_pipeline_ms": round(sum(e["_proc"]) / tot, 3), "avg_end_to_end_ms": round(sum(e["_e2e"]) / tot, 3),
        })
    return {"bucket": bucket, "days": days, "series": out}
