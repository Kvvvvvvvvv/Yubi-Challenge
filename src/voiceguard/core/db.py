"""Database engines and sessions.

Design notes
------------
* SQLite (default mode) runs in WAL mode. Two engines are used:
  - the *write* engine issues ``BEGIN IMMEDIATE`` so a write transaction takes the
    RESERVED lock up-front. That makes "read-then-update" sequences (claiming a job,
    checking an idempotency key) atomic and avoids SQLITE_BUSY lock-upgrade deadlocks;
  - the *read* engine uses deferred transactions; under WAL readers never block
    writers, so dashboards/analytics do not serialise behind the worker pool.
* PostgreSQL (full mode) uses one pooled engine for both; row claiming relies on
  ``SELECT ... FOR UPDATE SKIP LOCKED`` (see ``workers/queue.py``).
* Append-only tables (I9) are protected by database triggers, not by convention.
"""
from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from voiceguard.core.config import Settings, get_settings

APPEND_ONLY_TABLES = ("audit_events", "evaluation_runs", "violations")

_lock = threading.Lock()
_state: dict[str, object] = {}


def _make_sqlite_engine(url: str, immediate: bool) -> Engine:
    path = url.split("sqlite:///", 1)[-1]
    if path and path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        url,
        connect_args={"check_same_thread": False, "timeout": 30},
        pool_size=20,
        max_overflow=20,
        pool_pre_ping=False,
    )

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn, _record):  # noqa: ANN001
        dbapi_conn.isolation_level = None  # we emit BEGIN ourselves
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.close()

    @event.listens_for(engine, "begin")
    def _on_begin(conn):  # noqa: ANN001
        conn.exec_driver_sql("BEGIN IMMEDIATE" if immediate else "BEGIN")

    return engine


def _build(settings: Settings) -> dict[str, object]:
    if settings.is_sqlite:
        write_engine = _make_sqlite_engine(settings.database_url, immediate=True)
        read_engine = _make_sqlite_engine(settings.database_url, immediate=False)
    else:
        write_engine = create_engine(
            settings.database_url,
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
            pool_timeout=settings.db_pool_timeout_s,
            pool_pre_ping=True,
        )
        read_engine = write_engine
    return {
        "write_engine": write_engine,
        "read_engine": read_engine,
        "write_factory": sessionmaker(bind=write_engine, expire_on_commit=False),
        "read_factory": sessionmaker(bind=read_engine, expire_on_commit=False),
        "url": settings.database_url,
    }


def _get_state() -> dict[str, object]:
    settings = get_settings()
    with _lock:
        if _state.get("url") != settings.database_url:
            dispose_engines()
            _state.update(_build(settings))
        return _state


def get_write_engine() -> Engine:
    return _get_state()["write_engine"]  # type: ignore[return-value]


def get_read_engine() -> Engine:
    return _get_state()["read_engine"]  # type: ignore[return-value]


def dispose_engines() -> None:
    for key in ("write_engine", "read_engine"):
        eng = _state.get(key)
        if eng is not None:
            eng.dispose()  # type: ignore[union-attr]
    _state.clear()


@contextmanager
def write_session() -> Iterator[Session]:
    """Transactional unit of work: commit on success, rollback on any exception."""
    factory = _get_state()["write_factory"]
    session: Session = factory()  # type: ignore[operator]
    try:
        yield session
        session.commit()
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()


@contextmanager
def read_session() -> Iterator[Session]:
    factory = _get_state()["read_factory"]
    session: Session = factory()  # type: ignore[operator]
    try:
        yield session
    finally:
        # close() releases the connection (ending the read transaction) and detaches
        # objects WITHOUT expiring them, so callers can keep reading loaded attributes.
        session.close()


def init_db() -> None:
    """Create tables and append-only triggers (idempotent; safe with concurrent starters)."""
    from voiceguard.models import Base  # local import to avoid cycles

    engine = get_write_engine()
    if engine.dialect.name == "postgresql":
        with engine.begin() as conn:
            # serialise schema creation across api + worker containers
            conn.execute(text("SELECT pg_advisory_xact_lock(724001)"))
            Base.metadata.create_all(conn)
            _install_pg_triggers(conn)
    else:
        with engine.begin() as conn:
            Base.metadata.create_all(conn)
            _install_sqlite_triggers(conn)


def _install_sqlite_triggers(conn) -> None:  # noqa: ANN001
    for table in APPEND_ONLY_TABLES:
        for op in ("UPDATE", "DELETE"):
            conn.execute(
                text(
                    f"CREATE TRIGGER IF NOT EXISTS {table}_no_{op.lower()} "
                    f"BEFORE {op} ON {table} "
                    f"BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END;"
                )
            )


def _install_pg_triggers(conn) -> None:  # noqa: ANN001
    conn.execute(
        text(
            """
            CREATE OR REPLACE FUNCTION vg_forbid_mutation() RETURNS trigger AS $$
            BEGIN
                RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
            END;
            $$ LANGUAGE plpgsql;
            """
        )
    )
    for table in APPEND_ONLY_TABLES:
        conn.execute(text(f"DROP TRIGGER IF EXISTS {table}_append_only ON {table}"))
        conn.execute(
            text(
                f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table} "
                f"FOR EACH ROW EXECUTE FUNCTION vg_forbid_mutation()"
            )
        )
