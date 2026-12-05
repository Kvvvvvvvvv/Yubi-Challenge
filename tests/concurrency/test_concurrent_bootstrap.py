"""Concurrency: several processes (API + N workers in full mode) bootstrap the policy file at once.

Exactly one version may be created for one pack; the others must reuse it, and exactly one
version stays active. (Other concurrency properties - duplicate submissions, competing workers,
lease expiry - are invariant tests I2/I7/I8 in tests/invariants.)
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import yaml
from sqlalchemy import func, select

from tests.conftest import POLICY_PATH
from voiceguard.core.db import read_session
from voiceguard.models import Policy
from voiceguard.rules.engine import pack_hash
from voiceguard.services import policy_service


def test_concurrent_bootstrap_creates_exactly_one_version(any_db, tmp_path):  # noqa: ANN001
    content = yaml.safe_load(POLICY_PATH.read_text(encoding="utf-8"))
    content["name"] = "concurrency-variant"  # new content hash -> must be inserted once
    path = tmp_path / "variant.yaml"
    path.write_text(yaml.safe_dump(content), encoding="utf-8")

    n = 8
    barrier = Barrier(n)

    def boot() -> int:
        barrier.wait()
        return policy_service.bootstrap_from_file(path)

    with ThreadPoolExecutor(n) as ex:
        versions = list(ex.map(lambda _: boot(), range(n)))

    with read_session() as s:
        same = s.scalars(select(Policy.version).where(Policy.content_hash == pack_hash(content))).all()
        active = s.scalars(select(Policy.version).where(Policy.is_active.is_(True))).all()
        total = s.scalar(select(func.count()).select_from(Policy))
    assert len(same) == 1, f"duplicate versions for one pack: {same}"
    assert set(versions) == {same[0]}
    assert active == [same[0]]
    assert total == 2  # the fixture's default pack + this one


def test_restart_does_not_override_newer_api_version(any_db):  # noqa: ANN001
    content = yaml.safe_load(POLICY_PATH.read_text(encoding="utf-8"))
    content["name"] = "api-edit"
    v_api = policy_service.create_policy_version(content, "edited via API").version
    assert policy_service.bootstrap_from_file(POLICY_PATH) == v_api  # restart keeps API version
    with read_session() as s:
        assert s.scalar(select(func.count()).select_from(Policy)) == 2
