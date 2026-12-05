"""Risk-scoring properties: bounded, monotonic, order-independent, deterministic; classification."""
from __future__ import annotations

import random

from hypothesis import given, settings
from hypothesis import strategies as st

from voiceguard.rules.detectors import Finding
from voiceguard.services.scoring import ScoringConfig, classify, has_forced_critical, risk_score

CFG = ScoringConfig({"critical": 100, "high": 75, "medium": 40, "low": 15}, 10, 75, 0.5)


def mk(sev: str, conf: float = 0.9, source: str = "rule", turn: int = 1) -> Finding:
    return Finding("P", "R", "c", sev, conf, turn, 0, 1, "x", None, "e", "a", source)


findings_st = st.lists(
    st.builds(mk, st.sampled_from(["critical", "high", "medium", "low"]), st.floats(0, 1),
              st.sampled_from(["rule", "llm"]), st.integers(0, 50)),
    max_size=30,
)


@given(findings_st)
@settings(max_examples=300, deadline=None)
def test_bounded(fs):
    assert 0.0 <= risk_score(fs, CFG) <= 100.0


@given(findings_st, st.builds(mk, st.sampled_from(["critical", "high", "medium", "low"]), st.floats(0, 1)))
@settings(max_examples=300, deadline=None)
def test_monotonic_adding_a_finding_never_lowers_score(fs, extra):
    assert risk_score([*fs, extra], CFG) >= risk_score(fs, CFG)


@given(findings_st, st.randoms(use_true_random=False))
@settings(max_examples=300, deadline=None)
def test_order_independent_bit_identical(fs, rnd):
    shuffled = list(fs)
    rnd.shuffle(shuffled)
    assert risk_score(shuffled, CFG) == risk_score(fs, CFG)


def test_known_values():
    assert risk_score([], CFG) == 0.0
    assert risk_score([mk("critical", 1.0)], CFG) == 100.0
    assert risk_score([mk("high", 0.9)], CFG) == 67.5
    assert risk_score([mk("low", 0.9)] * 5, CFG) == 51.5738  # 100*(1-0.865**5); saturating, not 67.5 (linear sum)


def test_llm_confidence_not_used_for_scoring():
    a = risk_score([mk("high", 0.99, "llm")], CFG)
    b = risk_score([mk("high", 0.01, "llm")], CFG)
    assert a == b == 37.5  # 75 * llm_finding_weight(0.5)


def test_classification_thresholds_and_forcing():
    assert classify(0, False, CFG) == "compliant"
    assert classify(9.99, False, CFG) == "compliant"
    assert classify(10, False, CFG) == "warning"
    assert classify(74.9, False, CFG) == "warning"
    assert classify(75, False, CFG) == "critical"
    assert classify(1.0, True, CFG) == "critical"


def test_only_deterministic_critical_forces():
    assert has_forced_critical([mk("critical", 0.1)])
    assert not has_forced_critical([mk("critical", 1.0, "llm")])
    assert not has_forced_critical([mk("high", 1.0)])


def test_deterministic_across_processes_style_repetition():
    rnd = random.Random(7)
    fs = [mk(rnd.choice(["critical", "high", "medium", "low"]), rnd.random()) for _ in range(20)]
    assert len({risk_score(fs, CFG) for _ in range(100)}) == 1
