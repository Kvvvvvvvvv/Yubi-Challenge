"""API request/response schemas (Pydantic v2)."""
from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from voiceguard.core.config import get_settings

AGENT_ALIASES = {"agent", "bot", "assistant", "ai", "voice_agent", "voicebot", "va", "virtual_agent",
                 "agent_bot", "voice_bot", "system_agent", "ai_agent", "a"}
CUSTOMER_ALIASES = {"customer", "user", "caller", "client", "borrower", "human", "cust", "c", "consumer",
                    "applicant", "cardholder"}
LINE_RE = re.compile(r"^\s*\[?([A-Za-z][A-Za-z _\-]{0,30}?)\]?\s*[:：\-–]\s*(.*)$")


def normalize_speaker(raw: str) -> str:
    key = re.sub(r"[\s\-]+", "_", raw.strip().lower())
    key = re.sub(r"_?\d+$", "", key)  # "agent_1", "customer 2"
    if key in AGENT_ALIASES:
        return "agent"
    if key in CUSTOMER_ALIASES:
        return "customer"
    raise ValueError(
        f"unknown speaker {raw!r}; use 'agent' (aliases: bot, assistant, ai) or 'customer' (aliases: user, caller)"
    )


def parse_transcript_text(text: str) -> list[dict]:
    """'Agent: ...\\nCustomer: ...' -> turns. Unprefixed lines continue the previous turn."""
    turns: list[dict] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        m = LINE_RE.match(line)
        speaker = None
        if m:
            try:
                speaker = normalize_speaker(m.group(1))
            except ValueError:
                speaker = None
        if speaker is not None:
            turns.append({"speaker": speaker, "text": m.group(2).strip()})
        elif turns:
            turns[-1]["text"] = (turns[-1]["text"] + " " + line.strip()).strip()
        else:
            raise ValueError("transcript text must start with a speaker prefix such as 'Agent:' or 'Customer:'")
    return turns


class TurnIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    speaker: str = Field(description="agent | customer (common aliases accepted)")
    text: str
    start_ms: int | None = Field(default=None, ge=0)

    @field_validator("speaker")
    @classmethod
    def _speaker(cls, v: str) -> str:
        return normalize_speaker(v)

    @field_validator("text")
    @classmethod
    def _text(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("turn text must not be empty")
        limit = get_settings().max_turn_chars
        if len(v) > limit:
            raise ValueError(f"turn text exceeds {limit} characters")
        return v


class TranscriptIn(BaseModel):
    model_config = ConfigDict(extra="ignore", json_schema_extra={
        "example": {
            "call_id": "CALL-2026-000123",
            "agent_id": "loan-bot-v7",
            "turns": [
                {"speaker": "agent", "text": "Hi, I am an automated assistant from the Company. This call is recorded."},
                {"speaker": "customer", "text": "Hi, I wanted to know about personal loans."},
                {"speaker": "agent", "text": "Sure. Please share the OTP we just sent so I can check your offer."},
            ],
        }
    })

    call_id: str = Field(min_length=1, max_length=128)
    agent_id: str | None = Field(default=None, max_length=128)
    language: str | None = Field(default=None, max_length=16)
    started_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=200,
                                        description="Alternative to the Idempotency-Key header")
    turns: list[TurnIn] | None = None
    transcript: str | None = Field(default=None, description="Alternative to turns: 'Agent: ...\\nCustomer: ...'")

    @field_validator("call_id")
    @classmethod
    def _call_id(cls, v: str) -> str:
        v = v.strip()
        if not v or not v.isprintable():
            raise ValueError("call_id must be non-empty printable text")
        return v

    @model_validator(mode="after")
    def _content(self) -> TranscriptIn:
        s = get_settings()
        if self.turns is None and self.transcript is None:
            raise ValueError("provide either 'turns' or 'transcript'")
        if self.turns is not None and self.transcript is not None:
            raise ValueError("provide only one of 'turns' or 'transcript'")
        if self.transcript is not None:
            if len(self.transcript) > s.max_total_chars:
                raise ValueError(f"transcript exceeds {s.max_total_chars} characters")
            parsed = parse_transcript_text(self.transcript)
            self.turns = [TurnIn.model_validate(t) for t in parsed]
            self.transcript = None
        assert self.turns is not None
        if not self.turns:
            raise ValueError("transcript has no turns")
        if len(self.turns) > s.max_turns:
            raise ValueError(f"transcript exceeds {s.max_turns} turns")
        if sum(len(t.text) for t in self.turns) > s.max_total_chars:
            raise ValueError(f"transcript exceeds {s.max_total_chars} characters in total")
        if not any(t.speaker == "agent" for t in self.turns):
            raise ValueError("transcript contains no agent turns; nothing to audit")
        return self

    def turn_dicts(self) -> list[dict]:
        return [{"speaker": t.speaker, "text": t.text, "start_ms": t.start_ms} for t in self.turns or []]


class BatchIn(BaseModel):
    items: list[TranscriptIn] = Field(min_length=1)

    @field_validator("items")
    @classmethod
    def _size(cls, v: list[TranscriptIn]) -> list[TranscriptIn]:
        limit = get_settings().max_batch_items
        if len(v) > limit:
            raise ValueError(f"batch exceeds {limit} items")
        return v


class SubmitOut(BaseModel):
    audit_id: uuid.UUID
    status: str
    duplicate: bool = False
    links: dict[str, str] = {}


class BatchItemOut(BaseModel):
    index: int
    audit_id: uuid.UUID | None = None
    status: str | None = None
    duplicate: bool = False
    error: dict | None = None


class ViolationOut(BaseModel):
    violation_id: uuid.UUID
    policy_id: str
    rule_id: str
    category: str
    policy_version: int
    severity: str
    confidence: float
    source: Literal["rule", "llm"]
    evidence: dict | None
    evidence_unavailable_reason: str | None
    explanation: str
    recommended_action: str
    timestamp: str


class PolicyUpdateIn(BaseModel):
    content: dict = Field(description="Full policy pack (same structure as policies/default_policy.yaml)")
    note: str | None = Field(default=None, max_length=500)
