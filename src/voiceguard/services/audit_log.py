"""Append-only audit trail (I9). Rows are only ever inserted; DB triggers reject UPDATE/DELETE."""
from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from voiceguard.models import AuditEvent


def record_event(session: Session, audit_id: uuid.UUID, event_type: str, **detail: object) -> None:
    session.add(AuditEvent(audit_id=audit_id, event_type=event_type, detail=detail))
