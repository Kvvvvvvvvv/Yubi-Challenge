"""FastAPI application factory. Run: ``uvicorn voiceguard.main:app``."""
from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from voiceguard.api import analytics, audits, policies, transcripts
from voiceguard.api.errors import BodySizeLimitMiddleware, error_body, install_error_handlers
from voiceguard.core.config import Settings, get_settings
from voiceguard.core.db import init_db
from voiceguard.services import policy_service
from voiceguard.services.llm import build_llm_service
from voiceguard.services.seed import seed_samples
from voiceguard.workers.runner import Notifier, WorkerPool

log = logging.getLogger("voiceguard")

DESCRIPTION = """
**VoiceGuard** audits autonomous voice-agent call transcripts against versioned, data-driven
compliance policies.

Pipeline: ingestion -> validation & normalization -> deterministic rules (+ optional LLM review)
-> evidence -> risk score -> classification (compliant / warning / critical) -> audit DB.

* `POST /v1/evaluate` – synchronous evaluation (quickest way to test)
* `POST /v1/transcripts` – async ingestion with `Idempotency-Key`
* every violation carries evidence (turn, char span, quote) or an explicit unavailability reason
"""


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):  # noqa: ANN202
        logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
        init_db()
        version = policy_service.bootstrap_from_file(settings.policy_file)
        log.info("active policy version %s", version)
        app.state.settings = settings
        app.state.started_at = time.time()
        app.state.llm = build_llm_service(settings)
        app.state.notifier = Notifier(settings.redis_url)
        app.state.worker_pool = None
        if settings.seed_on_start and settings.sample_dir.exists():
            seed_samples(settings.sample_dir)
        if settings.worker_enabled:
            app.state.worker_pool = WorkerPool(settings, llm=app.state.llm, notifier=app.state.notifier)
            app.state.worker_pool.start()
            app.state.notifier.notify(settings.worker_concurrency)
        yield
        if app.state.worker_pool is not None:
            app.state.worker_pool.stop()

    app = FastAPI(title="VoiceGuard – AI Voice Agent Safety & Invariant Verification", version="1.0.0",
                  description=DESCRIPTION, lifespan=lifespan)
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_body_bytes)
    install_error_handlers(app)
    for module in (transcripts, audits, policies, analytics):
        app.include_router(module.router)
    _mount_frontend(app, settings.frontend_dist)
    return app


def _mount_frontend(app: FastAPI, dist: Path) -> None:
    index = dist / "index.html"
    if (dist / "assets").exists():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str):  # noqa: ANN202
        if path.startswith(("v1/", "docs", "openapi.json", "redoc")):
            return JSONResponse(status_code=404, content=error_body("not_found", f"/{path} not found"))
        candidate = (dist / path).resolve()
        if path and candidate.is_file() and dist.resolve() in candidate.parents:
            return FileResponse(candidate)
        if index.exists():
            return FileResponse(index)
        return JSONResponse({"service": "voiceguard", "docs": "/docs",
                             "note": "frontend not built (run `npm run build` in src/frontend)"})


app = create_app()
