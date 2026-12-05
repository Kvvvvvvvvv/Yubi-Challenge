from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from voiceguard.services import analytics, health

router = APIRouter(prefix="/v1", tags=["analytics & health"])


@router.get("/analytics/summary", summary="Totals, classification counts, compliance %, latency percentiles")
async def analytics_summary():
    return await run_in_threadpool(analytics.summary)


@router.get("/analytics/violations", summary="Violation distribution by category / severity / policy / source")
async def analytics_violations():
    return await run_in_threadpool(analytics.violations_breakdown)


@router.get("/analytics/trend", summary="Compliance and latency trend per day or hour")
async def analytics_trend(days: int = Query(default=14, ge=1, le=90),
                          bucket: Literal["day", "hour"] = "hour"):
    return await run_in_threadpool(analytics.trend, days, bucket)


@router.get("/health", summary="API, worker, Redis, DB and AI-provider status")
async def get_health(request: Request):
    result = await run_in_threadpool(health.check, request.app.state)
    return JSONResponse(status_code=503 if result["status"] == "down" else 200, content=result)
