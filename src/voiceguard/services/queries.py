"""Read models for the audit API (all through the non-blocking read engine)."""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import and_, exists, func, select

from voiceguard.core.db import read_session
from voiceguard.core.timeutil import iso
from voiceguard.models import Audit, AuditEvent, EvaluationRun, Transcript, Violation


def violation_dict(v: Violation) -> dict:
    evidence = None
    if v.turn_index is not None and v.evidence_text is not None:
        evidence = {"turn_index": v.turn_index, "char_start": v.char_start, "char_end": v.char_end,
                    "quote": v.evidence_text}
    return {
        "violation_id": str(v.id), "policy_id": v.policy_id, "rule_id": v.rule_id, "category": v.category,
        "policy_version": v.policy_version, "severity": v.severity, "confidence": v.confidence,
        "source": v.source, "evidence": evidence, "evidence_unavailable_reason": v.evidence_unavailable_reason,
        "explanation": v.explanation, "recommended_action": v.recommended_action, "timestamp": iso(v.detected_at),
    }


def audit_summary(a: Audit) -> dict:
    return {
        "audit_id": str(a.id), "call_id": a.call_id, "status": a.status, "classification": a.classification,
        "risk_score": a.risk_score, "violation_count": a.violation_count, "policy_version": a.policy_version,
        "attempts": a.attempts, "last_error": a.last_error, "processing_ms": a.processing_ms,
        "end_to_end_ms": a.end_to_end_ms, "created_at": iso(a.created_at), "completed_at": iso(a.completed_at),
    }


def list_audits(
    *, call_id: str | None, classification: str | None, status: str | None, category: str | None,
    severity: str | None, date_from: datetime | None, date_to: datetime | None, limit: int, offset: int,
) -> dict:
    conds = []
    if call_id:
        conds.append(Audit.call_id.contains(call_id) if "*" not in call_id else
                     Audit.call_id.like(call_id.replace("*", "%")))
    if classification:
        conds.append(Audit.classification == classification)
    if status:
        conds.append(Audit.status == status)
    if date_from:
        conds.append(Audit.created_at >= date_from)
    if date_to:
        conds.append(Audit.created_at <= date_to)
    if category or severity:
        vconds = [Violation.audit_id == Audit.id, Violation.run_id == Audit.latest_run_id]
        if category:
            vconds.append(Violation.category == category)
        if severity:
            vconds.append(Violation.severity == severity)
        conds.append(exists().where(and_(*vconds)))
    where = and_(*conds) if conds else True
    with read_session() as s:
        total = s.scalar(select(func.count()).select_from(Audit).where(where))
        rows = s.scalars(
            select(Audit).where(where).order_by(Audit.created_at.desc(), Audit.id).limit(limit).offset(offset)
        ).all()
    return {"total": total, "limit": limit, "offset": offset, "items": [audit_summary(a) for a in rows]}


def get_audit_detail(audit_id: uuid.UUID) -> dict | None:
    with read_session() as s:
        audit = s.get(Audit, audit_id)
        if audit is None:
            return None
        transcript = s.get(Transcript, audit.transcript_id)
        runs = s.scalars(select(EvaluationRun).where(EvaluationRun.audit_id == audit_id)
                         .order_by(EvaluationRun.run_number)).all()
        violations = []
        if audit.latest_run_id:
            violations = s.scalars(select(Violation).where(Violation.run_id == audit.latest_run_id)
                                   .order_by(Violation.turn_index, Violation.char_start, Violation.policy_id)).all()
        events = s.scalars(select(AuditEvent).where(AuditEvent.audit_id == audit_id)
                           .order_by(AuditEvent.created_at, AuditEvent.id)).all()
    latest = next((r for r in runs if r.id == audit.latest_run_id), None)
    return {
        **audit_summary(audit),
        "transcript": {
            "transcript_id": str(transcript.id), "agent_id": transcript.agent_id, "language": transcript.language,
            "turns": transcript.turns, "metadata": transcript.metadata_json,
            "idempotency_key": transcript.idempotency_key, "payload_hash": transcript.payload_hash,
        },
        "latest_run": _run_dict(latest) if latest else None,
        "violations": [violation_dict(v) for v in violations],
        "runs": [_run_dict(r) for r in runs],
        "events": [{"event_type": e.event_type, "detail": e.detail, "created_at": iso(e.created_at)} for e in events],
    }


def _run_dict(r: EvaluationRun) -> dict:
    return {
        "run_id": str(r.id), "run_number": r.run_number, "trigger": r.trigger, "policy_version": r.policy_version,
        "policy_hash": r.policy_hash, "input_hash": r.input_hash, "result_hash": r.result_hash,
        "rule_result_hash": r.rule_result_hash, "engine_version": r.engine_version, "mode": r.mode,
        "llm_status": r.llm_status, "llm_model": r.llm_model, "llm_metadata": r.llm_metadata,
        "risk_score": r.risk_score, "classification": r.classification, "forced_critical": r.forced_critical,
        "signals": r.signals, "duration_ms": r.duration_ms, "created_at": iso(r.created_at),
    }
