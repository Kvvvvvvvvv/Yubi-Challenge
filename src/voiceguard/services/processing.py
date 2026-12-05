"""Process a claimed audit: load -> evaluate -> persist run + violations, fenced by claim token."""
from __future__ import annotations

import logging
import uuid
from collections.abc import Callable

from sqlalchemy import func, select, update

from voiceguard.core.db import read_session, write_session
from voiceguard.core.timeutil import utcnow
from voiceguard.models import Audit, AuditStatus, EvaluationRun, Transcript, Violation
from voiceguard.services import policy_service
from voiceguard.services.audit_log import record_event
from voiceguard.services.evaluation import EvaluationOutcome, evaluate_transcript
from voiceguard.services.llm import LLMService
from voiceguard.workers.queue import Claim, fail_claim

log = logging.getLogger("voiceguard.processing")


class LostClaim(Exception):
    """Our lease expired and the job was reclaimed; our result must not be written."""


# Seam for fault-injection tests (I10); production code never reassigns it.
Evaluator = Callable[[list[dict], dict, LLMService | None], EvaluationOutcome]
_evaluator: Evaluator = evaluate_transcript


def process_claim(claim: Claim, llm: LLMService | None, trigger: str = "initial") -> str:
    """Run the pipeline for a claimed audit. Returns the final status. Never raises for
    evaluation errors: they are recorded (status=failed/dead_letter, error, audit_event)."""
    try:
        with read_session() as s:
            row = s.execute(
                select(Transcript.turns, Audit.created_at)
                .join(Audit, Audit.transcript_id == Transcript.id)
                .where(Audit.id == claim.audit_id)
            ).first()
        if row is None:
            raise LookupError(f"audit {claim.audit_id} has no transcript")
        turns, created_at = row
        policy = policy_service.get_active()
        outcome = _evaluator(turns, policy.content, llm)
        _persist(claim, outcome, policy.version, trigger, created_at)
        return AuditStatus.COMPLETED
    except LostClaim:
        log.warning("claim lost for audit %s (lease expired); result discarded", claim.audit_id)
        return "lost"
    except Exception as exc:  # noqa: BLE001 - every failure must be observable, never crash the worker
        log.exception("processing failed for audit %s", claim.audit_id)
        status = fail_claim(claim, f"{exc.__class__.__name__}: {exc}")
        return status or "lost"


def _persist(claim: Claim, outcome: EvaluationOutcome, policy_version: int, trigger: str, created_at) -> None:  # noqa: ANN001
    now = utcnow()
    with write_session() as s:
        result = s.execute(
            update(Audit)
            .where(Audit.id == claim.audit_id, Audit.claim_token == claim.token,
                   Audit.status == AuditStatus.PROCESSING)
            .values(
                status=AuditStatus.COMPLETED,
                classification=outcome.classification,
                risk_score=outcome.risk_score,
                violation_count=len(outcome.findings),
                policy_version=policy_version,
                claim_token=None,
                lease_expires_at=None,
                last_error=None,
                processing_ms=outcome.duration_ms,
                end_to_end_ms=round((now - created_at).total_seconds() * 1000, 3),
                completed_at=now,
                updated_at=now,
            )
        )
        if result.rowcount != 1:
            raise LostClaim()
        run_number = (s.scalar(select(func.max(EvaluationRun.run_number))
                               .where(EvaluationRun.audit_id == claim.audit_id)) or 0) + 1
        run = EvaluationRun(
            id=uuid.uuid4(),
            audit_id=claim.audit_id,
            run_number=run_number,
            trigger=trigger,
            policy_version=policy_version,
            policy_hash=outcome.policy_hash,
            input_hash=outcome.input_hash,
            result_hash=outcome.result_hash,
            rule_result_hash=outcome.rule_result_hash,
            engine_version=outcome.engine_version,
            mode=outcome.mode,
            llm_status=outcome.llm_status,
            llm_model=outcome.llm_model,
            llm_metadata=outcome.llm_metadata,
            risk_score=outcome.risk_score,
            classification=outcome.classification,
            forced_critical=outcome.forced_critical,
            signals=outcome.signals,
            duration_ms=outcome.duration_ms,
        )
        s.add(run)
        s.flush()
        for f in outcome.findings:
            s.add(Violation(
                run_id=run.id, audit_id=claim.audit_id, policy_id=f.policy_id, rule_id=f.rule_id,
                category=f.category, policy_version=policy_version, severity=f.severity,
                confidence=f.confidence, source=f.source, turn_index=f.turn_index,
                char_start=f.char_start, char_end=f.char_end, evidence_text=f.evidence_text,
                evidence_unavailable_reason=f.evidence_unavailable_reason, explanation=f.explanation,
                recommended_action=f.recommended_action, detected_at=now,
            ))
        s.execute(update(Audit).where(Audit.id == claim.audit_id).values(latest_run_id=run.id))
        record_event(
            s, claim.audit_id, "evaluated", run_id=str(run.id), run_number=run_number, trigger=trigger,
            classification=outcome.classification, risk_score=outcome.risk_score,
            violations=len(outcome.findings), policy_version=policy_version, llm_status=outcome.llm_status,
        )
