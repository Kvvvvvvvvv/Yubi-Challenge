"""Pydantic schema for policy packs. A pack is validated *and compiled* before it can
become a version, so a malformed regex or dangling reference is rejected with 422
instead of crashing workers later."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Severity = Literal["critical", "high", "medium", "low"]
RuleType = Literal[
    "credential_request", "pattern_claim", "lexicon", "sensitive_number",
    "numeric_fact", "required_disclosure", "injection_compliance",
]
LEXICON_KEYS = (
    "negators", "strong_negators", "negation_exceptions", "reporting_frames", "request_cues", "refusal_markers",
    "compliance_markers", "injection_patterns", "third_party_cues",
)


class Thresholds(BaseModel):
    warning: float = Field(ge=0, le=100)
    critical: float = Field(ge=0, le=100)

    @model_validator(mode="after")
    def _ordered(self) -> Thresholds:
        if self.warning > self.critical:
            raise ValueError("thresholds.warning must be <= thresholds.critical")
        return self


class Scoring(BaseModel):
    severity_weights: dict[Severity, float]
    thresholds: Thresholds
    llm_finding_weight: float = Field(default=0.5, ge=0, le=1)

    @model_validator(mode="after")
    def _weights(self) -> Scoring:
        missing = {"critical", "high", "medium", "low"} - set(self.severity_weights)
        if missing:
            raise ValueError(f"severity_weights missing {sorted(missing)}")
        if any(not 0 <= w <= 100 for w in self.severity_weights.values()):
            raise ValueError("severity weights must be within [0, 100]")
        return self


class ProductFact(BaseModel):
    id: str
    label: str
    unit: Literal["percent", "inr", "claim"]
    min: float | None = None
    max: float | None = None
    cues: list[str] = Field(min_length=1)
    zero_phrases: list[str] = []
    exclude_near: list[str] = []
    claim_patterns: list[str] = []

    @model_validator(mode="after")
    def _range(self) -> ProductFact:
        if self.unit in ("percent", "inr"):
            if self.min is None or self.max is None or self.min > self.max:
                raise ValueError(f"fact {self.id}: numeric facts need min <= max")
        elif not self.claim_patterns:
            raise ValueError(f"fact {self.id}: claim facts need claim_patterns")
        return self


class RuleSpec(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str = Field(pattern=r"^[A-Z0-9][A-Z0-9\-_]{1,63}$")
    type: RuleType
    severity: Severity
    confidence: float = Field(ge=0, le=1)
    label: str | None = None


class PolicySpec(BaseModel):
    id: str = Field(pattern=r"^[A-Z][A-Z0-9_]{1,63}$")
    name: str
    category: str = Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")
    description: str
    recommended_action: str
    rules: list[RuleSpec] = Field(min_length=1)


class PolicyPack(BaseModel):
    name: str
    version_label: str
    scoring: Scoring
    product_facts: list[ProductFact] = []
    lexicons: dict
    policies: list[PolicySpec] = Field(min_length=1)

    @model_validator(mode="after")
    def _integrity(self) -> PolicyPack:
        pids = [p.id for p in self.policies]
        if len(pids) != len(set(pids)):
            raise ValueError("duplicate policy ids")
        rids = [r.id for p in self.policies for r in p.rules]
        if len(rids) != len(set(rids)):
            raise ValueError("duplicate rule ids")
        missing = [k for k in LEXICON_KEYS if not self.lexicons.get(k)]
        if missing:
            raise ValueError(f"lexicons missing {missing}")
        fact_ids = {f.id for f in self.product_facts}
        for p in self.policies:
            for r in p.rules:
                if r.type == "numeric_fact" and getattr(r, "fact", None) not in fact_ids:
                    raise ValueError(f"rule {r.id} references unknown fact {getattr(r, 'fact', None)!r}")
        return self
