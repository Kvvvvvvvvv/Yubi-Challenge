from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from voiceguard.models import AuditStatus
from voiceguard.services.processing import process_claim
from voiceguard.services.queries import get_audit_detail, list_audits
from voiceguard.workers.queue import claim_specific, requeue

router = APIRouter(prefix="/v1/audits", tags=["audits"])


@router.get("", summary="List audits (filters + pagination)")
async def audits(
    call_id: str | None = Query(default=None, max_length=128, description="substring match, or * wildcard"),
    classification: Literal["compliant", "warning", "critical"] | None = Query(default=None,
                                                                               description="audit severity class"),
    severity: Literal["critical", "high", "medium", "low"] | None = Query(default=None,
                                                                         description="has a violation of this severity"),
    status: Literal["queued", "processing", "completed", "failed", "dead_letter"] | None = None,
    category: str | None = Query(default=None, max_length=64, description="has a violation in this category"),
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=1_000_000),
):
    def strip(dt: datetime | None) -> datetime | None:  # stored timestamps are naive UTC
        if dt is None or dt.tzinfo is None:
            return dt
        return dt.astimezone(UTC).replace(tzinfo=None)

    return await run_in_threadpool(
        list_audits, call_id=call_id, classification=classification, status=status, category=category,
        severity=severity, date_from=strip(date_from), date_to=strip(date_to), limit=limit, offset=offset)


@router.get("/{audit_id}", summary="Full audit: transcript, violations with evidence, runs, event history")
async def audit_detail(audit_id: uuid.UUID):
    detail = await run_in_threadpool(get_audit_detail, audit_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"audit {audit_id} not found")
    return detail


@router.post("/{audit_id}/retry", status_code=202, summary="Manually requeue a failed / dead-lettered audit")
async def retry(request: Request, audit_id: uuid.UUID):
    try:
        status = await run_in_threadpool(requeue, audit_id, "manual retry via API")
    except LookupError:
        raise HTTPException(status_code=404, detail=f"audit {audit_id} not found") from None
    request.app.state.notifier.notify()
    return {"audit_id": str(audit_id), "status": status}


@router.post("/{audit_id}/reevaluate", summary="Re-evaluate with the current active policy (creates a new run)")
async def reevaluate(request: Request, audit_id: uuid.UUID):
    def work() -> dict | None:
        claim = claim_specific(audit_id, "reevaluate-request", from_statuses=(AuditStatus.COMPLETED,))
        if claim is None:
            return None
        process_claim(claim, request.app.state.llm, trigger="reevaluate")
        return get_audit_detail(audit_id)

    detail = await run_in_threadpool(work)
    if detail is None:
        exists = await run_in_threadpool(get_audit_detail, audit_id)
        if exists is None:
            raise HTTPException(status_code=404, detail=f"audit {audit_id} not found")
        return JSONResponse(status_code=409, content={"error": {
            "code": "invalid_state", "message": f"audit is '{exists['status']}'; only completed audits can be re-evaluated",
            "details": None}})
    return detail
