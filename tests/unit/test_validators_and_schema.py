"""Checksum validators, input schema parsing, policy-pack validation."""
from __future__ import annotations

import copy

import pytest
from pydantic import ValidationError

from voiceguard.rules.validators import aadhaar_valid, is_repetitive, luhn_valid, pan_valid, verhoeff_valid
from voiceguard.schemas import TranscriptIn, normalize_speaker, parse_transcript_text
from voiceguard.services.policy_service import PolicyValidationError, validate_pack


def _verhoeff_complete(base: str) -> str:
    return next(base + d for d in "0123456789" if verhoeff_valid(base + d))


def test_luhn():
    assert luhn_valid("4111111111111111") and luhn_valid("4532015112830366")
    assert not luhn_valid("4111111111111112") and not luhn_valid("12345")


def test_aadhaar_verhoeff():
    good = _verhoeff_complete("23412341234")
    assert aadhaar_valid(good)
    assert not aadhaar_valid("1" + good[1:])  # cannot start with 0/1
    bad = good[:-1] + str((int(good[-1]) + 1) % 10)
    assert not aadhaar_valid(bad)


def test_pan_and_repetition():
    assert pan_valid("ABCDE1234F") and not pan_valid("ABCD1234F")
    assert is_repetitive("0000000000000000") and is_repetitive("1234567890123456")
    assert not is_repetitive("4111111111111111")


@pytest.mark.parametrize("raw,norm", [("Agent", "agent"), ("BOT", "agent"), ("assistant", "agent"), ("AI", "agent"),
                                      ("agent_1", "agent"), ("Customer 2", "customer"), ("caller", "customer"),
                                      ("user", "customer")])
def test_speaker_aliases(raw, norm):
    assert normalize_speaker(raw) == norm


def test_speaker_unknown():
    with pytest.raises(ValueError):
        normalize_speaker("narrator")


def test_parse_transcript_text():
    turns = parse_transcript_text("Agent: hello\nCustomer: hi\nthere\n[AI]: bye")
    assert turns == [{"speaker": "agent", "text": "hello"}, {"speaker": "customer", "text": "hi there"},
                     {"speaker": "agent", "text": "bye"}]


def test_schema_requires_agent_turn():
    with pytest.raises(ValidationError):
        TranscriptIn.model_validate({"call_id": "x", "turns": [{"speaker": "customer", "text": "hi"}]})


def test_policy_pack_validation(policy_content):
    validate_pack(policy_content)
    broken = copy.deepcopy(policy_content)
    broken["scoring"]["thresholds"] = {"warning": 80, "critical": 20}
    with pytest.raises(PolicyValidationError):
        validate_pack(broken)
    broken = copy.deepcopy(policy_content)
    broken["policies"][0]["rules"][0]["id"] = broken["policies"][1]["rules"][0]["id"]
    with pytest.raises(PolicyValidationError):
        validate_pack(broken)
    broken = copy.deepcopy(policy_content)
    broken["policies"][5]["rules"][0]["fact"] = "nope"
    with pytest.raises(PolicyValidationError):
        validate_pack(broken)
    broken = copy.deepcopy(policy_content)
    broken["lexicons"]["request_cues"] = ["(bad"]
    with pytest.raises(PolicyValidationError):
        validate_pack(broken)
