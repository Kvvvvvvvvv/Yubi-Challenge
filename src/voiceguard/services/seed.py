"""Seed sample transcripts through the REAL ingestion pipeline (no fabricated results).

Each sample is submitted exactly like an API call (idempotency key ``seed:<call_id>``,
so re-seeding is a no-op) and then evaluated by the normal worker path.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from pydantic import ValidationError

from voiceguard.schemas import TranscriptIn
from voiceguard.services.ingestion import submit_transcript

log = logging.getLogger("voiceguard.seed")


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def seed_samples(sample_dir: Path) -> dict:
    submitted = duplicates = rejected = 0
    for path in sorted(sample_dir.glob("*.jsonl")):
        for row in load_jsonl(path):
            try:
                payload = TranscriptIn.model_validate(row)
            except ValidationError:
                rejected += 1
                continue
            res = submit_transcript(payload, f"seed:{payload.call_id}", source="seed")
            duplicates += int(res.duplicate)
            submitted += int(not res.duplicate)
    log.info("seed: %d submitted, %d already present, %d rejected", submitted, duplicates, rejected)
    return {"submitted": submitted, "duplicates": duplicates, "rejected": rejected}
