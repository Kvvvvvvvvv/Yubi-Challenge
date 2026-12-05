from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from voiceguard.api.errors import _clean, error_body
from voiceguard.schemas import BatchItemOut, SubmitOut, TranscriptIn
from voiceguard.services.ingestion import IdempotencyConflict, submit_transcript
from voiceguard.services.sync_eval import evaluate_sync

router = APIRouter(prefix="/v1", tags=["ingestion"])

IDEMPOTENCY_DOC = "Client-chosen key; resubmitting with the same key returns the original audit (never a duplicate)."


def _links(audit_id: str) -> dict[str, str]:
    return {"self": f"/v1/audits/{audit_id}", "retry": f"/v1/audits/{audit_id}/retry"}


@router.post("/transcripts", status_code=202, response_model=None,
             summary="Submit a transcript for audit (async by default)")
async def submit(
    request: Request,
    payload: TranscriptIn,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", description=IDEMPOTENCY_DOC),
    mode: Literal["async", "sync"] = Query(default="async", description="sync = evaluate before responding"),
):
    state = request.app.state
    if mode == "sync":
        detail = await run_in_threadpool(evaluate_sync, payload, idempotency_key, state.llm)
        return JSONResponse(status_code=200, content=detail)
    result = await run_in_threadpool(submit_transcript, payload, idempotency_key)
    if not result.duplicate:
        state.notifier.notify()
    body = SubmitOut(audit_id=result.audit_id, status=result.status, duplicate=result.duplicate,
                     links=_links(str(result.audit_id)))
    return JSONResponse(status_code=200 if result.duplicate else 202, content=body.model_dump(mode="json"))


@router.post("/transcripts/batch", status_code=207, response_model=list[BatchItemOut],
             summary="Submit up to MAX_BATCH_ITEMS transcripts; per-item results")
async def submit_batch(request: Request, raw: dict):
    """Each item is validated and ingested independently (per-item 'error' on rejection), so one bad
    item does not block the rest. Per-item idempotency via the item's ``idempotency_key`` field."""
    items = raw.get("items") if isinstance(raw, dict) else None
    if not isinstance(items, list) or not items:
        return JSONResponse(status_code=422, content=error_body("validation_error", "'items' must be a non-empty list"))
    limit = request.app.state.settings.max_batch_items
    if len(items) > limit:
        return JSONResponse(status_code=422, content=error_body("validation_error", f"batch exceeds {limit} items"))

    def work() -> list[dict]:
        out: list[dict] = []
        for i, item in enumerate(items):
            try:
                payload = TranscriptIn.model_validate(item)
                res = submit_transcript(payload, None, source="batch")
                out.append(BatchItemOut(index=i, audit_id=res.audit_id, status=res.status,
                                        duplicate=res.duplicate).model_dump(mode="json"))
            except ValidationError as exc:
                out.append(BatchItemOut(index=i, error=error_body("validation_error", "item rejected",
                                                                  _clean(exc.errors()))["error"]).model_dump(mode="json"))
            except IdempotencyConflict as exc:
                out.append(BatchItemOut(index=i, error=error_body("idempotency_conflict", str(exc))["error"])
                           .model_dump(mode="json"))
        return out

    results = await run_in_threadpool(work)
    accepted = sum(1 for r in results if r["audit_id"] and not r["duplicate"])
    if accepted:
        request.app.state.notifier.notify(accepted)
    return JSONResponse(status_code=207, content={"accepted": accepted, "results": results})


@router.post("/evaluate", summary="Synchronous evaluation (submit + evaluate + return full result)",
             tags=["evaluation"])
async def evaluate(
    request: Request,
    payload: TranscriptIn,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", description=IDEMPOTENCY_DOC),
):
    detail = await run_in_threadpool(evaluate_sync, payload, idempotency_key, request.app.state.llm)
    return JSONResponse(status_code=200, content=detail)

