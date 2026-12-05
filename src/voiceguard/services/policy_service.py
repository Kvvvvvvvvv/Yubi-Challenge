"""Policy management: immutable, versioned policy packs.

* A pack is validated and *compiled* (every regex) before it is stored.
* Updating creates a new version and atomically switches the active pointer; old
  versions remain so every past evaluation can be reproduced from (input, version).
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from voiceguard.core.db import read_session, write_session
from voiceguard.models import Policy
from voiceguard.rules.engine import RuleEngine, pack_hash


class PolicyValidationError(ValueError):
    def __init__(self, errors: list[dict]) -> None:
        super().__init__("invalid policy pack")
        self.errors = errors


@dataclass(frozen=True)
class ActivePolicy:
    version: int
    content_hash: str
    content: dict
    name: str


_cache_lock = threading.Lock()
_content_cache: dict[str, dict] = {}


def validate_pack(content: dict) -> None:
    try:
        RuleEngine(content)  # schema validation + regex compilation of every rule
    except ValidationError as exc:
        raise PolicyValidationError(
            [{"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors(include_url=False)]
        ) from exc
    except re.error as exc:
        raise PolicyValidationError([{"loc": ["pattern"], "msg": f"invalid regex: {exc}"}]) from exc
    except (KeyError, TypeError, ValueError) as exc:
        raise PolicyValidationError([{"loc": [], "msg": str(exc)}]) from exc


def _create_version(content: dict, source: str, note: str | None, dedupe: bool = False) -> Policy:
    """Insert a new active version. With ``dedupe`` (startup bootstrap) an identical pack that
    already exists is reused instead - checked inside the retry loop, so when several processes
    (API + workers) bootstrap concurrently the losers of the UNIQUE(version) race re-read and
    return the winner's row rather than inserting a duplicate version."""
    validate_pack(content)
    chash = pack_hash(content)
    for attempt in range(3):
        try:
            with write_session() as s:
                if dedupe:
                    existing = s.scalar(select(Policy).where(Policy.content_hash == chash)
                                        .order_by(Policy.version.desc()).limit(1))
                    if existing is not None:
                        if s.scalar(select(func.count()).where(Policy.is_active.is_(True))) == 0:
                            existing.is_active = True
                            s.flush()
                        return existing
                next_version = (s.scalar(select(func.max(Policy.version))) or 0) + 1
                s.execute(update(Policy).where(Policy.is_active.is_(True)).values(is_active=False))
                s.flush()
                row = Policy(
                    version=next_version, name=content.get("name", "policy"), content=content,
                    content_hash=chash, is_active=True, source=source, note=note,
                )
                s.add(row)
                s.flush()
                return row
        except IntegrityError:
            if attempt == 2:
                raise
    raise RuntimeError("unreachable")


def bootstrap_from_file(path: Path) -> int:
    """Load the policy file as a new version unless that exact content already exists.

    An identical pack is never re-inserted, and a newer API-created version is never
    overridden by a restart.
    """
    content = yaml.safe_load(path.read_text(encoding="utf-8"))
    chash = pack_hash(content)
    with read_session() as s:
        existing = s.scalar(select(Policy.version).where(Policy.content_hash == chash))
        active = s.scalar(select(Policy.version).where(Policy.is_active.is_(True)))
    if existing is not None and active is not None:
        return active
    return _create_version(content, "file", f"loaded from {path.name}", dedupe=True).version


def create_policy_version(content: dict, note: str | None) -> Policy:
    return _create_version(content, "api", note)


def get_active() -> ActivePolicy:
    with read_session() as s:
        row = s.execute(
            select(Policy.version, Policy.content_hash, Policy.name).where(Policy.is_active.is_(True))
        ).first()
        if row is None:
            raise LookupError("no active policy")
        version, chash, name = row
        with _cache_lock:
            content = _content_cache.get(chash)
        if content is None:
            content = s.scalar(select(Policy.content).where(Policy.version == version))
            with _cache_lock:
                _content_cache[chash] = content
    return ActivePolicy(version=version, content_hash=chash, content=content, name=name)


def get_version(version: int) -> Policy | None:
    with read_session() as s:
        return s.scalar(select(Policy).where(Policy.version == version))


def list_versions() -> list[Policy]:
    with read_session() as s:
        return list(s.scalars(select(Policy).order_by(Policy.version.desc())))
