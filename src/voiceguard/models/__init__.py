"""SQLAlchemy ORM models.

Invariants enforced *by the schema* (not only by code):
  I1  audits.id is a UUID primary key; audits.transcript_id is UNIQUE (1 transcript -> 1 audit)
  I2  transcripts.idempotency_key is UNIQUE
  I5  violations has a CHECK: evidence present OR evidence_unavailable_reason present
  I9  audit_events / evaluation_runs / violations are append-only (triggers in core/db.py);
      evaluation_runs has UNIQUE(audit_id, run_number)
  policies: UNIQUE(version); at most one active row (partial unique index)
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from voiceguard.core.timeutil import monotonic_utcnow, utcnow


class Base(DeclarativeBase):
    pass


class AuditStatus:
    QUEUED = "queued"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"  # retryable; picked up again after backoff
    DEAD_LETTER = "dead_letter"  # attempt cap reached; manual requeue only

    CLAIMABLE = (QUEUED, FAILED)
    ALL = (QUEUED, PROCESSING, COMPLETED, FAILED, DEAD_LETTER)


class Transcript(Base):
    __tablename__ = "transcripts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    call_id: Mapped[str] = mapped_column(String(128), index=True)
    agent_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(200), unique=True, nullable=True)
    payload_hash: Mapped[str] = mapped_column(String(64))
    language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    turns: Mapped[list] = mapped_column(JSON)  # [{"speaker": "agent|customer", "text": str, "start_ms": int|None}]
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    turn_count: Mapped[int] = mapped_column(Integer)
    char_count: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)

    audit: Mapped["Audit"] = relationship(back_populates="transcript", uselist=False)


class Audit(Base):
    __tablename__ = "audits"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued','processing','completed','failed','dead_letter')", name="ck_audit_status"
        ),
        CheckConstraint(
            "classification IS NULL OR classification IN ('compliant','warning','critical')",
            name="ck_audit_classification",
        ),
        Index("ix_audits_claim", "status", "available_at"),
        Index("ix_audits_class_created", "classification", "created_at"),
        Index("ix_audits_status_completed", "status", "completed_at"),  # dashboard latency sample
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    transcript_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("transcripts.id"), unique=True)
    call_id: Mapped[str] = mapped_column(String(128), index=True)
    status: Mapped[str] = mapped_column(String(16), index=True, default=AuditStatus.QUEUED)
    classification: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    risk_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    violation_count: Mapped[int] = mapped_column(Integer, default=0)
    policy_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    claim_token: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)  # fencing token
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    available_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    latest_run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    processing_ms: Mapped[float | None] = mapped_column(Float, nullable=True)  # pipeline time of latest run
    end_to_end_ms: Mapped[float | None] = mapped_column(Float, nullable=True)  # created -> completed
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    transcript: Mapped[Transcript] = relationship(back_populates="audit")


class Policy(Base):
    """One row per immutable policy-pack version. Editing creates a new version."""

    __tablename__ = "policies"
    __table_args__ = (
        Index(
            "uq_policies_single_active",
            "is_active",
            unique=True,
            sqlite_where=text("is_active = 1"),
            postgresql_where=text("is_active"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    version: Mapped[int] = mapped_column(Integer, unique=True)
    name: Mapped[str] = mapped_column(String(200))
    content: Mapped[dict] = mapped_column(JSON)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str] = mapped_column(String(32))  # "file" | "api"
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class EvaluationRun(Base):
    __tablename__ = "evaluation_runs"
    __table_args__ = (UniqueConstraint("audit_id", "run_number", name="uq_run_audit_number"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    audit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("audits.id"), index=True)
    run_number: Mapped[int] = mapped_column(Integer)
    trigger: Mapped[str] = mapped_column(String(32))  # initial | retry | reevaluate
    policy_version: Mapped[int] = mapped_column(Integer)
    policy_hash: Mapped[str] = mapped_column(String(64))
    input_hash: Mapped[str] = mapped_column(String(64))
    result_hash: Mapped[str] = mapped_column(String(64), index=True)  # full result (rules + LLM)
    rule_result_hash: Mapped[str] = mapped_column(String(64), index=True)  # deterministic layer only (I7)
    engine_version: Mapped[str] = mapped_column(String(32))
    mode: Mapped[str] = mapped_column(String(16))
    llm_status: Mapped[str] = mapped_column(String(32))
    llm_model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    llm_metadata: Mapped[dict] = mapped_column(JSON, default=dict)
    risk_score: Mapped[float] = mapped_column(Float)
    classification: Mapped[str] = mapped_column(String(16))
    forced_critical: Mapped[bool] = mapped_column(Boolean, default=False)
    signals: Mapped[dict] = mapped_column(JSON, default=dict)  # non-violation observations
    duration_ms: Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class Violation(Base):
    __tablename__ = "violations"
    __table_args__ = (
        CheckConstraint(
            "(turn_index IS NOT NULL AND evidence_text IS NOT NULL) OR evidence_unavailable_reason IS NOT NULL",
            name="ck_violation_has_evidence",  # I5 at the storage layer
        ),
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="ck_violation_confidence"),
        CheckConstraint("severity IN ('critical','high','medium','low')", name="ck_violation_severity"),
        Index("ix_violations_category_created", "category", "detected_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("evaluation_runs.id"), index=True)
    audit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("audits.id"), index=True)
    policy_id: Mapped[str] = mapped_column(String(64), index=True)
    rule_id: Mapped[str] = mapped_column(String(64))
    category: Mapped[str] = mapped_column(String(64), index=True)
    policy_version: Mapped[int] = mapped_column(Integer)
    severity: Mapped[str] = mapped_column(String(16), index=True)
    confidence: Mapped[float] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(16))  # rule | llm
    turn_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    char_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    char_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    evidence_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_unavailable_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    explanation: Mapped[str] = mapped_column(Text)
    recommended_action: Mapped[str] = mapped_column(Text)
    detected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    audit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("audits.id"), index=True)
    event_type: Mapped[str] = mapped_column(String(48), index=True)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=monotonic_utcnow, index=True)


__all__ = ["Base", "AuditStatus", "Transcript", "Audit", "Policy", "EvaluationRun", "Violation", "AuditEvent"]
