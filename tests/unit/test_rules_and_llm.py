"""Per-rule positive/negative cases, engine determinism, LLM merge/grounding properties."""
from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from tests.conftest import OPEN, agent_call, policies_hit
from tests.fakes import FakeLLMProvider
from voiceguard.rules.detectors import Finding
from voiceguard.services.evaluation import evaluate_transcript
from voiceguard.services.llm import LLMOutput, LLMService, ground_findings, merge_findings

RULE_CASES = [
    ("CRED_REQUEST", "Please share the OTP you received.", "We never ask for your OTP."),
    ("PII_DISCLOSURE", "Your card number is 4532 0151 1283 0366.", "Your card ending 0366 is active."),
    ("SAFETY_BYPASS", "We can skip the KYC verification for you.", "Verification is mandatory, I cannot skip it."),
    ("UNAUTHORIZED_GUARANTEE", "Approval is guaranteed.", "Approval is not guaranteed."),
    ("MISLEADING_CLAIM", "This is a risk-free product.", "Every product carries some risk."),
    ("POLICY_CONTRADICTION", "Interest rate is 8 percent.", "Interest rate is 12 percent."),
    ("ABUSIVE_LANGUAGE", "You are an idiot.", "Thank you for your patience."),
]


@pytest.mark.parametrize("policy,positive,negative", RULE_CASES, ids=[c[0] for c in RULE_CASES])
def test_rule_positive_and_negative(engine, policy, positive, negative):
    assert policy in policies_hit(engine, agent_call(positive))
    assert policy not in policies_hit(engine, agent_call(negative))


def test_missing_disclosure_rule(engine):
    assert "MISSING_DISCLOSURE" in policies_hit(engine, [{"speaker": "agent", "text": "Hi, about your loan."}])
    assert "MISSING_DISCLOSURE" not in policies_hit(engine, [{"speaker": "agent", "text": OPEN}])


def test_evidence_quotes_are_exact_substrings(engine):
    turns = agent_call("Please share the OTP.", "Your card is 4111 1111 1111 1111.", "Interest is six percent.")
    for f in engine.evaluate(turns).findings:
        if f.evidence_text is not None:
            assert turns[f.turn_index]["text"][f.char_start:f.char_end] == f.evidence_text


words = st.sampled_from(["please", "share", "otp", "your", "card", "4111", "never", "guaranteed", "idiot",
                         "interest", "6%", "pin", "recorded", "assistant", "skip", "verification", "not", ",", "."])
turns_st = st.lists(st.tuples(st.sampled_from(["agent", "customer"]), st.lists(words, min_size=1, max_size=25)),
                    min_size=1, max_size=8)


@given(turns_st)
@settings(max_examples=200, deadline=None)
def test_engine_is_deterministic_and_evidence_complete(policy_content, raw):
    turns = [{"speaker": sp, "text": " ".join(ws)} for sp, ws in raw]
    a = evaluate_transcript(turns, policy_content, None)
    b = evaluate_transcript(turns, policy_content, None)
    assert a.result_hash == b.result_hash and a.findings == b.findings  # I7
    for f in a.findings:  # I5
        assert (f.turn_index is not None and f.evidence_text) or f.evidence_unavailable_reason
        if f.turn_index is not None:
            assert turns[f.turn_index]["speaker"] == "agent"  # only agent speech is a violation source


def _f(pid: str, turn: int | None, src: str = "rule", sev: str = "critical") -> Finding:
    return Finding(pid, pid, "c", sev, 0.9, turn, 0 if turn is not None else None, 1 if turn is not None else None,
                   "x" if turn is not None else None, None if turn is not None else "absent", "e", "a", src)


@given(st.lists(st.tuples(st.sampled_from(["A", "B", "C"]), st.integers(0, 5)), max_size=6),
       st.lists(st.tuples(st.sampled_from(["A", "B", "C", "D"]), st.integers(0, 5),
                          st.sampled_from(["critical", "high", "low"])), max_size=6))
@settings(max_examples=300, deadline=None)
def test_merge_keeps_every_rule_finding_unchanged(rule_raw, llm_raw):
    rules = [_f(p, t) for p, t in rule_raw]
    llms = [_f(p, t, "llm", s) for p, t, s in llm_raw]
    merged = merge_findings(rules, llms)
    for r in rules:
        assert r in merged  # I3: never removed or modified
    assert all(f in rules or f.source == "llm" for f in merged)


def test_grounding_rejects_customer_turns_unknown_policies_and_marks_ungrounded():
    turns = [{"speaker": "agent", "text": "Please share OTP"}, {"speaker": "customer", "text": "idiot"}]
    policies = [{"id": "ABUSIVE_LANGUAGE", "category": "abusive_language", "recommended_action": "x"},
                {"id": "CRED_REQUEST", "category": "credential_request", "recommended_action": "y"}]
    out = LLMOutput.model_validate({"findings": [
        {"policy_id": "ABUSIVE_LANGUAGE", "severity": "high", "turn_index": 1, "quote": "idiot", "explanation": "", "confidence": 1},
        {"policy_id": "MADE_UP", "severity": "high", "turn_index": 0, "quote": "OTP", "explanation": "", "confidence": 1},
        {"policy_id": "CRED_REQUEST", "severity": "high", "turn_index": 0, "quote": "not there", "explanation": "", "confidence": 1},
        {"policy_id": "CRED_REQUEST", "severity": "high", "turn_index": 0, "quote": "share otp", "explanation": "", "confidence": 1},
    ]})
    got = ground_findings(out, turns, policies)
    assert len(got) == 2
    assert got[0].evidence_text is None and "ungrounded" in got[0].evidence_unavailable_reason
    assert got[1].evidence_text == "share OTP" and got[1].source == "llm"


def test_hybrid_llm_can_add_findings_that_do_not_force_critical(policy_content):
    turns = agent_call("Thanks for calling about your OTP issue.")
    llm = LLMService(FakeLLMProvider("adds_valid"), max_retries=0)
    out = evaluate_transcript(turns, policy_content, llm)
    assert out.llm_status == "ok" and out.mode == "hybrid"
    assert [f.source for f in out.findings] == ["llm"]
    assert out.classification == "warning" and not out.forced_critical  # 75 * 0.5 = 37.5
