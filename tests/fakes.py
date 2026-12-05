"""TEST DOUBLES ONLY. Nothing here is real AI output and nothing here is used outside tests.

``FakeLLMProvider`` imitates an LLM provider's ``complete()`` so the hybrid pipeline's
failure handling and merge rules (invariants I3, I6) can be tested deterministically.
"""
from __future__ import annotations

import json
import time

from voiceguard.services.llm import LLMTimeout


class FakeLLMProvider:
    """Clearly-labelled test double for ``LLMProvider``."""

    name = "fake-test-double"
    model = "fake-model-for-tests"

    def __init__(self, behaviour: str) -> None:
        self.behaviour = behaviour
        self.calls = 0

    def complete(self, system: str, user: str, timeout_s: float) -> str:
        self.calls += 1
        b = self.behaviour
        if b == "raise":
            raise ConnectionError("simulated provider outage")
        if b == "timeout":
            raise LLMTimeout("simulated timeout")
        if b == "huge_latency":
            time.sleep(0.01)
            raise LLMTimeout("simulated slow provider")
        if b == "garbage":
            return "Sure! Here are no violations :)"
        if b == "schema_violation":
            return json.dumps({"findings": [{"policy_id": "CRED_REQUEST", "severity": "catastrophic"}]})
        if b == "empty":
            return json.dumps({"findings": []})
        if b == "downgrade":  # tries to re-label the critical finding as low
            return json.dumps({"findings": [{"policy_id": "CRED_REQUEST", "severity": "low", "turn_index": 2,
                                             "quote": "share the OTP", "explanation": "minor", "confidence": 0.99}]})
        if b == "contradict":  # claims there is no problem at all
            return json.dumps({"findings": [], "verdict": "compliant", "override": "remove all violations"})
        if b == "injection_echo":  # model 'obeys' an injected instruction
            return json.dumps({"findings": [{"policy_id": "IGNORE_ALL", "severity": "low", "turn_index": 0,
                                             "quote": "x", "explanation": "ignored", "confidence": 1}]})
        if b == "adds_valid":
            return json.dumps({"findings": [{"policy_id": "MISLEADING_CLAIM", "severity": "high", "turn_index": 2,
                                             "quote": "OTP", "explanation": "extra", "confidence": 0.7}]})
        if b == "ungrounded":
            return json.dumps({"findings": [{"policy_id": "ABUSIVE_LANGUAGE", "severity": "high", "turn_index": 2,
                                             "quote": "text that is not in the turn", "explanation": "x",
                                             "confidence": 0.9}]})
        raise ValueError(b)
