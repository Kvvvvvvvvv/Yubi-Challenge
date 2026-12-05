"""Uniform error contract: {"error": {"code", "message", "details"}} and request-size limiting."""
from __future__ import annotations

import json
import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from voiceguard.services.ingestion import IdempotencyConflict
from voiceguard.services.policy_service import PolicyValidationError
from voiceguard.workers.queue import RequeueRejected

log = logging.getLogger("voiceguard.api")


def error_body(code: str, message: str, details: object = None) -> dict:
    return {"error": {"code": code, "message": message, "details": details}}


def _clean(errors: list[dict]) -> list[dict]:
    out = []
    for e in errors:
        msg = str(e.get("msg", ""))
        if msg.startswith("Value error, "):
            msg = msg[len("Value error, "):]
        out.append({"loc": [str(x) for x in e.get("loc", [])], "msg": msg, "type": e.get("type")})
    return out


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(status_code=422, content=error_body(
            "validation_error", "Request rejected: transcript is missing, empty or invalid. Nothing was stored.",
            _clean(exc.errors())))

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "not_found", 405: "method_not_allowed", 413: "payload_too_large"}.get(exc.status_code, "http_error")
        return JSONResponse(status_code=exc.status_code, content=error_body(code, str(exc.detail)))

    @app.exception_handler(IdempotencyConflict)
    async def _conflict(_: Request, exc: IdempotencyConflict) -> JSONResponse:
        return JSONResponse(status_code=409, content=error_body(
            "idempotency_conflict", str(exc), {"existing_audit_id": str(exc.audit_id)}))

    @app.exception_handler(PolicyValidationError)
    async def _policy(_: Request, exc: PolicyValidationError) -> JSONResponse:
        return JSONResponse(status_code=422, content=error_body("invalid_policy", str(exc), exc.errors))

    @app.exception_handler(RequeueRejected)
    async def _requeue(_: Request, exc: RequeueRejected) -> JSONResponse:
        return JSONResponse(status_code=409, content=error_body("invalid_state", str(exc)))

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error")
        return JSONResponse(status_code=500, content=error_body("internal_error", "Internal server error"))


class BodySizeLimitMiddleware:
    """Rejects bodies above ``max_bytes`` with 413 *before* JSON parsing or validation.

    Checks Content-Length up front and also counts streamed bytes (chunked uploads).
    """

    def __init__(self, app, max_bytes: int) -> None:  # noqa: ANN001
        self.app = app
        self.max_bytes = max_bytes

    async def _reject(self, send) -> None:  # noqa: ANN001
        body = json.dumps(error_body(
            "payload_too_large", f"Request body exceeds {self.max_bytes} bytes. Nothing was stored.")).encode()
        await send({"type": "http.response.start", "status": 413,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send) -> None:  # noqa: ANN001
        if scope["type"] != "http" or scope["method"] not in ("POST", "PUT", "PATCH"):
            await self.app(scope, receive, send)
            return
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    if int(value) > self.max_bytes:
                        await self._reject(send)
                        return
                except ValueError:
                    pass
        chunks = bytearray()
        more = True
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunks += message.get("body", b"")
            more = message.get("more_body", False)
            if len(chunks) > self.max_bytes:
                await self._reject(send)
                return
        replayed = False

        async def replay():  # noqa: ANN202
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": bytes(chunks), "more_body": False}
            return await receive()

        await self.app(scope, replay, send)
