"""Ingestion: persist a validated transcript and its audit atomically (I1, I2, I4).

Idempotency protocol
--------------------
1. Inside one write transaction: look up the key; if absent insert transcript + audit +
   'received' event.
2. The UNIQUE constraint on transcripts.idempotency_key is the real guard. If two
   requests race past step 1 (possible on PostgreSQL; SQLite's BEGIN IMMEDIATE already
   serialises writers), the loser gets IntegrityError, rolls back, re-reads the winner's
   row and returns *that* audit id with duplicate=True.
3. Same key with a different payload is a client error -> IdempotencyConflict (409).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from voiceguard.core.config import get_settings
from voiceguard.core.db import read_session, write_session
from voiceguard.models import Audit, AuditStatus, Transcript
from voiceguard.rules.engine import canonical_json, sha256_hex
from voiceguard.schemas import TranscriptIn
from voiceguard.services.audit_log import record_event


class IdempotencyConflict(Exception):
    def __init__(self, key: str, audit_id: uuid.UUID) -> None:
        super().__init__(f"idempotency key {key!r} was already used with a different payload")
        self.key = key
        self.audit_id = audit_id


@dataclass(frozen=True)
class SubmitResult:
    audit_id: uuid.UUID
    status: str
    duplicate: bool


def payload_hash(payload: TranscriptIn) -> str:
    return sha256_hex(canonical_json({
        "call_id": payload.call_id,
        "agent_id": payload.agent_id,
        "turns": [{"speaker": t.speaker, "text": t.text} for t in payload.turns or []],
    }))


def _existing(key: str, phash: str) -> SubmitResult | None:
    with read_session() as s:
        row = s.execute(
            select(Audit.id, Audit.status, Transcript.payload_hash)
            .join(Transcript, Transcript.id == Audit.transcript_id)
            .where(Transcript.idempotency_key == key)
        ).first()
    if row is None:
        return None
    audit_id, status, existing_hash = row
    if existing_hash != phash:
        raise IdempotencyConflict(key, audit_id)
    return SubmitResult(audit_id, status, True)


def submit_transcript(payload: TranscriptIn, idempotency_key: str | None, source: str = "api") -> SubmitResult:
    key = idempotency_key or payload.idempotency_key
    phash = payload_hash(payload)
    if key:
        found = _existing(key, phash)
        if found:
            return found
    turns = payload.turn_dicts()
    settings = get_settings()
    try:
        with write_session() as s:
            if key:
                # re-check inside the write transaction (serialised on SQLite)
                dup = s.execute(
                    select(Audit.id, Audit.status, Transcript.payload_hash)
                    .join(Transcript, Transcript.id == Audit.transcript_id)
                    .where(Transcript.idempotency_key == key)
                ).first()
                if dup is not None:
                    if dup[2] != phash:
                        raise IdempotencyConflict(key, dup[0])
                    return SubmitResult(dup[0], dup[1], True)
            transcript = Transcript(
                call_id=payload.call_id,
                agent_id=payload.agent_id,
                idempotency_key=key,
                payload_hash=phash,
                language=payload.language,
                turns=turns,
                metadata_json=payload.metadata,
                turn_count=len(turns),
                char_count=sum(len(t["text"]) for t in turns),
            )
            s.add(transcript)
            s.flush()
            audit = Audit(
                transcript_id=transcript.id,
                call_id=payload.call_id,
                status=AuditStatus.QUEUED,
                max_attempts=settings.max_attempts,
            )
            s.add(audit)
            s.flush()
            record_event(s, audit.id, "received", source=source, idempotency_key=key,
                         turns=len(turns), payload_hash=phash)
            return SubmitResult(audit.id, AuditStatus.QUEUED, False)
    except IntegrityError:
        if not key:
            raise
        found = _existing(key, phash)
        if found is None:  # pragma: no cover - constraint violated by something else
            raise
        return found
