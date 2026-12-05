"""Runtime configuration. Every knob is an environment variable (see .env.example)."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="", env_file=".env", extra="ignore")

    # --- storage / queue -------------------------------------------------
    database_url: str = Field(default=f"sqlite:///{(PROJECT_ROOT / 'var' / 'voiceguard.db').as_posix()}")
    redis_url: str | None = None  # full mode only; DB stays the queue of record
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_pool_timeout_s: float = 10.0  # wait for a pooled connection (backpressure) before failing

    # --- evaluation ------------------------------------------------------
    eval_mode: Literal["rule_only", "hybrid"] = "rule_only"
    policy_file: Path = PROJECT_ROOT / "policies" / "default_policy.yaml"

    # --- optional LLM (hybrid mode) --------------------------------------
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    llm_timeout_s: float = 8.0
    llm_max_retries: int = 2
    llm_circuit_failure_threshold: int = 5
    llm_circuit_reset_s: float = 30.0

    # --- worker ----------------------------------------------------------
    worker_enabled: bool = True  # in-process workers (default mode)
    worker_concurrency: int = 4
    worker_poll_interval_s: float = 0.5
    max_attempts: int = 3
    lease_seconds: int = 60
    reaper_interval_s: float = 10.0

    # --- input limits (I4) -------------------------------------------------
    max_body_bytes: int = 1_048_576  # 1 MiB per request
    max_turns: int = 2_000
    max_turn_chars: int = 10_000
    max_total_chars: int = 300_000
    max_batch_items: int = 100

    # --- app ---------------------------------------------------------------
    seed_on_start: bool = True
    sample_dir: Path = PROJECT_ROOT / "data" / "sample"
    frontend_dist: Path = PROJECT_ROOT / "src" / "frontend" / "dist"
    log_level: str = "INFO"

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
