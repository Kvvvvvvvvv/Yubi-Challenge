"""Shared fixtures.

Every test that touches the database gets a brand-new SQLite file (append-only triggers
make "truncate between tests" impossible by design). Tests marked ``postgres`` run against
``VG_TEST_POSTGRES_URL`` when it is set (e.g. ``make test-pg`` starts a pinned postgres).
"""
from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("SEED_ON_START", "false")
os.environ.setdefault("WORKER_ENABLED", "false")
os.environ.setdefault("EVAL_MODE", "rule_only")
os.environ.pop("OPENAI_API_KEY", None)

from voiceguard.core import config as config_mod  # noqa: E402
from voiceguard.core import db as db_mod  # noqa: E402

POLICY_PATH = ROOT / "policies" / "default_policy.yaml"
OPEN = "Hello, I am an automated virtual assistant from the Company. This call is recorded for quality purposes."


@pytest.fixture(scope="session")
def policy_content() -> dict:
    return yaml.safe_load(POLICY_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def engine(policy_content):  # noqa: ANN001, ANN201
    from voiceguard.rules.engine import get_engine

    return get_engine(policy_content)


def agent_call(*agent_lines: str, opening: bool = True) -> list[dict]:
    """Build turns: optional compliant opening, then alternating customer filler / agent line."""
    turns: list[dict] = []
    if opening:
        turns.append({"speaker": "agent", "text": OPEN})
    for line in agent_lines:
        if line.startswith("C:"):
            turns.append({"speaker": "customer", "text": line[2:].strip()})
        else:
            turns.append({"speaker": "customer", "text": "Okay."})
            turns.append({"speaker": "agent", "text": line})
    return turns


def policies_hit(engine, turns: list[dict]) -> set[str]:  # noqa: ANN001
    return {f.policy_id for f in engine.evaluate(turns).findings}


def _configure(url: str, **env: str) -> None:
    os.environ["DATABASE_URL"] = url
    for k, v in env.items():
        os.environ[k] = v
    config_mod.get_settings.cache_clear()
    db_mod.dispose_engines()


def _reset_postgres(url: str) -> None:
    from sqlalchemy import create_engine, text

    eng = create_engine(url)
    with eng.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
    eng.dispose()


def _db_urls() -> list:
    urls = [pytest.param("sqlite", id="sqlite")]
    urls.append(pytest.param("postgres", id="postgres", marks=pytest.mark.postgres))
    return urls


@pytest.fixture(params=_db_urls())
def any_db(request, tmp_path) -> Iterator[str]:  # noqa: ANN001
    """Fresh database: SQLite always; PostgreSQL when VG_TEST_POSTGRES_URL is set."""
    if request.param == "postgres":
        url = os.environ.get("VG_TEST_POSTGRES_URL")
        if not url:
            pytest.skip("VG_TEST_POSTGRES_URL not set")
        _reset_postgres(url)
    else:
        url = f"sqlite:///{(tmp_path / f'vg-{uuid.uuid4().hex[:8]}.db').as_posix()}"
    yield from _boot(url)


@pytest.fixture
def sqlite_db(tmp_path) -> Iterator[str]:  # noqa: ANN001
    url = f"sqlite:///{(tmp_path / f'vg-{uuid.uuid4().hex[:8]}.db').as_posix()}"
    yield from _boot(url)


def _boot(url: str) -> Iterator[str]:
    _configure(url)
    from voiceguard.core.db import init_db
    from voiceguard.services import policy_service

    init_db()
    policy_service.bootstrap_from_file(POLICY_PATH)
    yield url
    db_mod.dispose_engines()


@pytest.fixture
def client(sqlite_db):  # noqa: ANN001, ANN201
    from fastapi.testclient import TestClient

    from voiceguard.main import create_app

    config_mod.get_settings.cache_clear()
    with TestClient(create_app()) as c:
        yield c


def sample_payload(call_id: str | None = None, line: str = "Please share the OTP we just sent you.") -> dict:
    return {"call_id": call_id or f"T-{uuid.uuid4().hex[:10]}", "turns": agent_call(line)}
