"""Database-backed job queue (the DB is the queue of record; Redis is only a wake-up signal).

Claim protocol (I8):
  * A claim is ONE atomic statement: UPDATE ... WHERE id = (SELECT ... LIMIT 1 [FOR UPDATE
    SKIP LOCKED]) AND status IN (claimable) RETURNING id. On SQLite the write transaction
    starts with BEGIN IMMEDIATE, so claims are serialised; on PostgreSQL SKIP LOCKED lets
    concurrent workers claim different rows without blocking.
  * Each claim gets a fresh ``claim_token`` (fencing token) and a lease. Completion and
    failure only apply ``WHERE claim_token = :token``: a worker whose lease expired and
    whose job was re-claimed cannot write its stale result (zero rows updated -> rollback).
  * ``UNIQUE(audit_id, run_number)`` on evaluation_runs is a last line of defence.

Failure protocol (I10):
  * Exception -> status 'failed', error recorded, event, retried after exponential backoff;
    after ``max_attempts`` -> 'dead_letter' (manual requeue endpoint only).
  * Reaper: 'processing' rows whose lease expired (crashed worker) -> failed/dead_letter.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import DateTime, Integer, Uuid, bindparam, select, text

from voiceguard.core.config import get_settings
from voiceguard.core.db import get_write_engine, write_session
from voiceguard.core.timeutil import utcnow
from voiceguard.models import Audit, AuditStatus
from voiceguard.services.audit_log import record_event


@dataclass(frozen=True)
class Claim:
    audit_id: uuid.UUID
    token: uuid.UUID
    attempt: int


def _typed(sql: str):  # noqa: ANN202
    """Bind/result types so UUIDs and datetimes are encoded identically to the ORM on every dialect."""
    params = [bindparam("token", type_=Uuid), bindparam("now", type_=DateTime), bindparam("lease", type_=DateTime)]
    if ":id" in sql:
        params.append(bindparam("id", type_=Uuid))
    return text(sql).bindparams(*params).columns(id=Uuid, attempts=Integer)


def claim_next(worker_id: str) -> Claim | None:
    settings = get_settings()
    now = utcnow()
    token = uuid.uuid4()
    skip_locked = " FOR UPDATE SKIP LOCKED" if get_write_engine().dialect.name == "postgresql" else ""
    sql = _typed(
        f"""
        UPDATE audits
           SET status = 'processing', attempts = attempts + 1, claim_token = :token,
               lease_expires_at = :lease, updated_at = :now
         WHERE id = (SELECT id FROM audits
                      WHERE status IN ('queued', 'failed') AND available_at <= :now
                      ORDER BY available_at, created_at
                      LIMIT 1{skip_locked})
           AND status IN ('queued', 'failed')
        RETURNING id, attempts
        """
    )
    with write_session() as s:
        row = s.execute(sql, {"token": token, "now": now,
                              "lease": now + timedelta(seconds=settings.lease_seconds)}).first()
        if row is None:
            return None
        audit_id = row[0]
        record_event(s, audit_id, "claimed", worker=worker_id, attempt=row[1])
        return Claim(audit_id, token, row[1])


def claim_specific(audit_id: uuid.UUID, worker_id: str, from_statuses: tuple[str, ...] = AuditStatus.CLAIMABLE) -> Claim | None:
    """Claim one particular audit (sync evaluate / re-evaluation). Same atomicity as claim_next."""
    settings = get_settings()
    now = utcnow()
    token = uuid.uuid4()
    statuses = ", ".join(f"'{st}'" for st in from_statuses if st in AuditStatus.ALL)
    sql = _typed(
        f"""
        UPDATE audits
           SET status = 'processing', attempts = attempts + 1, claim_token = :token,
               lease_expires_at = :lease, updated_at = :now
         WHERE id = :id AND status IN ({statuses})
        RETURNING id, attempts
        """
    )
    with write_session() as s:
        row = s.execute(sql, {"token": token, "now": now, "id": audit_id,
                              "lease": now + timedelta(seconds=settings.lease_seconds)}).first()
        if row is None:
            return None
        record_event(s, audit_id, "claimed", worker=worker_id, attempt=row[1])
        return Claim(audit_id, token, row[1])


def fail_claim(claim: Claim, error: str) -> str | None:
    """Record a processing failure. Returns the new status, or None if the claim was lost."""
    now = utcnow()
    with write_session() as s:
        audit = s.scalar(select(Audit).where(Audit.id == claim.audit_id, Audit.claim_token == claim.token))
        if audit is None or audit.status != AuditStatus.PROCESSING:
            return None
        dead = audit.attempts >= audit.max_attempts
        audit.status = AuditStatus.DEAD_LETTER if dead else AuditStatus.FAILED
        audit.last_error = error[:2000]
        audit.claim_token = None
        audit.lease_expires_at = None
        audit.available_at = now + timedelta(seconds=min(60, 2 ** audit.attempts))
        record_event(s, audit.id, "dead_lettered" if dead else "processing_failed",
                     attempt=audit.attempts, error=error[:500])
        return audit.status


def reap_expired_leases() -> int:
    """Return expired 'processing' jobs (crashed/stalled worker) to the retry path."""
    now = utcnow()
    reaped = 0
    with write_session() as s:
        stuck = list(s.scalars(
            select(Audit).where(Audit.status == AuditStatus.PROCESSING, Audit.lease_expires_at < now).limit(200)
        ))
        for audit in stuck:
            dead = audit.attempts >= audit.max_attempts
            audit.status = AuditStatus.DEAD_LETTER if dead else AuditStatus.FAILED
            audit.last_error = "lease expired: worker crashed or stalled"
            audit.claim_token = None  # fences out the stale worker
            audit.lease_expires_at = None
            audit.available_at = now
            record_event(s, audit.id, "lease_expired", attempt=audit.attempts,
                         new_status=audit.status)
            reaped += 1
    return reaped


class RequeueRejected(Exception):
    pass


def requeue(audit_id: uuid.UUID, reason: str, reset_attempts: bool = True) -> str:
    """Manual recovery: failed / dead_letter -> queued."""
    with write_session() as s:
        audit = s.get(Audit, audit_id)
        if audit is None:
            raise LookupError(str(audit_id))
        if audit.status not in (AuditStatus.FAILED, AuditStatus.DEAD_LETTER):
            raise RequeueRejected(f"audit is '{audit.status}'; only failed or dead_letter audits can be retried")
        previous = audit.status
        audit.status = AuditStatus.QUEUED
        audit.available_at = utcnow()
        if reset_attempts:
            audit.attempts = 0
        record_event(s, audit.id, "requeued", previous_status=previous, reason=reason)
        return audit.status


def queue_depth() -> dict[str, int]:
    from sqlalchemy import func

    from voiceguard.core.db import read_session

    with read_session() as s:
        rows = s.execute(select(Audit.status, func.count()).group_by(Audit.status)).all()
    out = {st: 0 for st in AuditStatus.ALL}
    out.update({st: n for st, n in rows})
    return out
