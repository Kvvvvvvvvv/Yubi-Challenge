"""Seed sample transcripts into the configured database through the real ingestion path.

    PYTHONPATH=src python scripts/seed.py [--dir data/sample]

Idempotent (key ``seed:<call_id>``): re-running is a no-op. Seeding only enqueues; the
running app's workers (or ``python -m voiceguard.workers.main``) evaluate the audits.
The app also does this automatically on start-up when SEED_ON_START=true.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from voiceguard.core.config import get_settings
from voiceguard.core.db import init_db
from voiceguard.services import policy_service
from voiceguard.services.seed import seed_samples


def main() -> None:
    settings = get_settings()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dir", type=Path, default=settings.sample_dir)
    args = ap.parse_args()
    init_db()
    policy_service.bootstrap_from_file(settings.policy_file)
    print(json.dumps(seed_samples(args.dir)))


if __name__ == "__main__":
    main()
