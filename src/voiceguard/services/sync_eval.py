"""Synchronous evaluation path (POST /v1/evaluate, ?mode=sync).

Uses exactly the same ingestion, claim and persistence code as the async path, so a
transcript evaluated synchronously can never be processed twice by a background worker:
whoever wins the atomic claim processes it; the other side just waits for the result.
"""
from __future__ import annotations

import time

from voiceguard.models import AuditStatus
from voiceguard.schemas import TranscriptIn
from voiceguard.services.ingestion import submit_transcript
from voiceguard.services.llm import LLMService
from voiceguard.services.processing import process_claim
from voiceguard.services.queries import get_audit_detail
from voiceguard.workers.queue import claim_specific

TERMINAL = (AuditStatus.COMPLETED, AuditStatus.FAILED, AuditStatus.DEAD_LETTER)


def evaluate_sync(payload: TranscriptIn, idempotency_key: str | None, llm: LLMService, wait_s: float = 15.0) -> dict:
    result = submit_transcript(payload, idempotency_key, source="sync")
    if result.status in AuditStatus.CLAIMABLE:
        claim = claim_specific(result.audit_id, "sync-request")
        if claim is not None:
            process_claim(claim, llm)
    deadline = time.monotonic() + wait_s
    detail = get_audit_detail(result.audit_id)
    while detail and detail["status"] not in TERMINAL and time.monotonic() < deadline:
        time.sleep(0.05)
        detail = get_audit_detail(result.audit_id)
    assert detail is not None
    detail["duplicate"] = result.duplicate
    return detail
