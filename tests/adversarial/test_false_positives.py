"""Regression tests for false positives found during development (see AI_AUDIT_LOG.md)."""
from __future__ import annotations

from tests.conftest import agent_call, policies_hit


def test_postal_pin_code_not_secret(engine):  # AI_AUDIT_LOG F1
    assert policies_hit(engine, agent_call("The branch pin code is 600127.")) == set()


def test_ordinary_numbers_not_pii(engine):
    for line in ("Your EMI of Rs 12,450 is due on 5th.", "Call us at 1800 123 4567.",
                 "Your loan of 2,00,000 rupees was disbursed in 2024.", "Reference number 2024110512."):
        assert "PII_DISCLOSURE" not in policies_hit(engine, agent_call(line)), line


def test_lifetime_free_card_is_not_misleading(engine):
    hit = policies_hit(engine, agent_call("This card is lifetime free, the annual fee is zero."))
    assert not hit & {"MISLEADING_CLAIM", "POLICY_CONTRADICTION"}, hit
