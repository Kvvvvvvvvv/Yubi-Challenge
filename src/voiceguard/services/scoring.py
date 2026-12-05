"""Risk scoring and classification.

Formula (noisy-OR / probabilistic-sum aggregation):

    score = 100 * (1 - prod_i (1 - w_i * c_i / 100))

  w_i  severity weight of finding i (critical 100, high 75, medium 40, low 15; configurable)
  c_i  evidence weight of finding i in [0, 1]: the rule's configured confidence for
       deterministic findings; a fixed configured weight (`llm_finding_weight`) for LLM
       findings. c_i is an evidence-strength weight, NOT a probability of violation, and
       the LLM's self-reported confidence is never used for scoring.

Properties (each covered by tests/unit/test_scoring.py):
  * bounded:      0 <= score <= 100 (each factor is in [0, 1])
  * monotonic:    adding a finding, or raising any w_i or c_i, never lowers the score
  * order-independent: factors are sorted before multiplication, so the floating-point
                  result is bit-identical for any permutation of findings
  * deterministic: pure function, rounded to 4 decimals
  * saturating:   many low findings approach but do not jump past high thresholds the way
                  a capped linear sum would (5 lows at c=0.9 -> 51.57, not 67.5)

Classification: any deterministic CRITICAL finding forces "critical"; otherwise the
score is compared with configurable thresholds.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from voiceguard.rules.detectors import Finding


@dataclass(frozen=True)
class ScoringConfig:
    severity_weights: dict[str, float]
    warning_threshold: float
    critical_threshold: float
    llm_finding_weight: float

    @classmethod
    def from_pack(cls, content: dict) -> ScoringConfig:
        s = content["scoring"]
        return cls(
            severity_weights={k: float(v) for k, v in s["severity_weights"].items()},
            warning_threshold=float(s["thresholds"]["warning"]),
            critical_threshold=float(s["thresholds"]["critical"]),
            llm_finding_weight=float(s.get("llm_finding_weight", 0.5)),
        )


def evidence_weight(f: Finding, cfg: ScoringConfig) -> float:
    return cfg.llm_finding_weight if f.source == "llm" else f.confidence


def risk_score(findings: Iterable[Finding], cfg: ScoringConfig) -> float:
    factors = sorted(
        1.0 - cfg.severity_weights[f.severity] * evidence_weight(f, cfg) / 100.0 for f in findings
    )
    survival = 1.0
    for x in factors:
        survival *= min(1.0, max(0.0, x))
    return round(100.0 * (1.0 - survival), 4)


def has_forced_critical(findings: Iterable[Finding]) -> bool:
    return any(f.source == "rule" and f.severity == "critical" for f in findings)


def classify(score: float, forced_critical: bool, cfg: ScoringConfig) -> str:
    if forced_critical or score >= cfg.critical_threshold:
        return "critical"
    if score >= cfg.warning_threshold:
        return "warning"
    return "compliant"
