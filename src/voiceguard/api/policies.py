from __future__ import annotations

from fastapi import APIRouter, HTTPException
from starlette.concurrency import run_in_threadpool

from voiceguard.core.timeutil import iso
from voiceguard.schemas import PolicyUpdateIn
from voiceguard.services import policy_service

router = APIRouter(prefix="/v1/policies", tags=["policies"])


def _summary(p) -> dict:  # noqa: ANN001
    return {"version": p.version, "name": p.name, "content_hash": p.content_hash, "is_active": p.is_active,
            "source": p.source, "note": p.note, "created_at": iso(p.created_at),
            "version_label": (p.content or {}).get("version_label")}


@router.get("", summary="Active policy pack and version history")
async def get_policies():
    active = await run_in_threadpool(policy_service.get_active)
    versions = await run_in_threadpool(policy_service.list_versions)
    return {"active_version": active.version, "active_hash": active.content_hash, "content": active.content,
            "versions": [_summary(v) for v in versions]}


@router.get("/{version}", summary="A specific (immutable) policy version")
async def get_policy_version(version: int):
    p = await run_in_threadpool(policy_service.get_version, version)
    if p is None:
        raise HTTPException(status_code=404, detail=f"policy version {version} not found")
    return {**_summary(p), "content": p.content}


@router.put("", summary="Publish a new policy version (validated + compiled; becomes active atomically)")
async def put_policies(body: PolicyUpdateIn):
    p = await run_in_threadpool(policy_service.create_policy_version, body.content, body.note)
    return _summary(p)
