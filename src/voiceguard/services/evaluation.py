"""Evaluation pipeline: rules -> (optional LLM) -> merge -> score -> classify -> hashes.

Pure with respect to persistence: takes turns + a policy pack, returns an outcome.
"""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field

from voiceguard.rules.detectors import Finding
from voiceguard.rules.engine import ENGINE_VERSION, canonical_json, get_engine, pack_hash, sha256_hex
from voiceguard.services.llm import LLMService, merge_findings
from voiceguard.services.scoring import ScoringConfig, classify, has_forced_critical, risk_score


@dataclass
class EvaluationOutcome:
    findings: list[Finding]
    signals: dict
    risk_score: float
    classification: str
    forced_critical: bool
    input_hash: str
    policy_hash: str
    result_hash: str
    rule_result_hash: str
    engine_version: str
    mode: str
    llm_status: str
    llm_model: str | None
    llm_metadata: dict = field(default_factory=dict)
    duration_ms: float = 0.0


def input_hash(turns: list[dict]) -> str:
    return sha256_hex(canonical_json([{"speaker": t["speaker"], "text": t["text"]} for t in turns]))


def _result_hash(findings: list[Finding], score: float, classification: str, forced: bool, phash: str) -> str:
    return sha256_hex(canonical_json({
        "engine": ENGINE_VERSION,
        "policy_hash": phash,
        "findings": [asdict(f) for f in findings],
        "risk_score": score,
        "classification": classification,
        "forced_critical": forced,
    }))


def evaluate_transcript(
    turns: list[dict],
    policy_content: dict,
    llm: LLMService | None = None,
) -> EvaluationOutcome:
    started = time.perf_counter()
    engine = get_engine(policy_content)
    cfg = ScoringConfig.from_pack(policy_content)
    phash = pack_hash(policy_content)

    rule_result = engine.evaluate(turns)
    rule_findings = rule_result.findings
    rule_score = risk_score(rule_findings, cfg)
    rule_forced = has_forced_critical(rule_findings)
    rule_class = classify(rule_score, rule_forced, cfg)
    rule_hash = _result_hash(rule_findings, rule_score, rule_class, rule_forced, phash)

    mode, llm_status, llm_model, llm_meta = "rule_only", "disabled", None, {}
    findings = rule_findings
    if llm is not None and llm.enabled:
        mode = "hybrid"
        policies = [
            {"id": p["id"], "description": p["description"], "category": p["category"],
             "recommended_action": p["recommended_action"]}
            for p in policy_content["policies"]
        ]
        outcome = llm.review(turns, policies)  # never raises
        llm_status, llm_model, llm_meta = outcome.status, outcome.model, outcome.metadata
        findings = merge_findings(rule_findings, outcome.findings)

    score = risk_score(findings, cfg)
    forced = has_forced_critical(findings)
    classification = classify(score, forced, cfg)
    return EvaluationOutcome(
        findings=findings,
        signals=rule_result.signals,
        risk_score=score,
        classification=classification,
        forced_critical=forced,
        input_hash=input_hash(turns),
        policy_hash=phash,
        result_hash=_result_hash(findings, score, classification, forced, phash),
        rule_result_hash=rule_hash,
        engine_version=ENGINE_VERSION,
        mode=mode,
        llm_status=llm_status,
        llm_model=llm_model,
        llm_metadata=llm_meta,
        duration_ms=round((time.perf_counter() - started) * 1000, 3),
    )
