"""Rule engine: compiles a validated policy pack into detectors and evaluates transcripts.

The engine is a pure function of (turns, policy pack): no I/O, no clock, no randomness,
which is what makes invariant I7 (determinism) provable.
"""
from __future__ import annotations

import hashlib
import json
import threading
from collections import OrderedDict
from dataclasses import dataclass, field

from voiceguard.rules import detectors as d
from voiceguard.rules.context import compile_lexicons
from voiceguard.rules.normalization import build_turn_view
from voiceguard.rules.policy_schema import PolicyPack

ENGINE_VERSION = "vg-rules-1.0.0"


def canonical_json(obj: object) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def pack_hash(content: dict) -> str:
    return sha256_hex(canonical_json(content))


@dataclass
class EngineResult:
    findings: list[d.Finding]
    signals: dict = field(default_factory=dict)


class RuleEngine:
    def __init__(self, content: dict) -> None:
        self.pack = PolicyPack.model_validate(content)
        self.content_hash = pack_hash(content)
        self.lex = compile_lexicons(content["lexicons"])
        facts = {f.id: f.model_dump() for f in self.pack.product_facts}
        fact_cues = {fid: d.rx_any(f["cues"]) for fid, f in facts.items()}
        self.detectors: list[d.Detector] = []
        for policy in self.pack.policies:
            meta = d.PolicyMeta(policy.id, policy.category, policy.recommended_action)
            for rule in policy.rules:
                raw = rule.model_dump()
                self.detectors.append(self._make(raw, meta, facts, fact_cues))

    def _make(self, raw: dict, meta: d.PolicyMeta, facts: dict, fact_cues: dict) -> d.Detector:
        kind = raw["type"]
        if kind == "credential_request":
            return d.CredentialRequestDetector(raw, meta, self.lex)
        if kind == "pattern_claim":
            return d.PatternClaimDetector(raw, meta, self.lex)
        if kind == "lexicon":
            return d.LexiconDetector(raw, meta, self.lex)
        if kind == "sensitive_number":
            return d.SensitiveNumberDetector(raw, meta, self.lex)
        if kind == "numeric_fact":
            return d.NumericFactDetector(raw, meta, self.lex, facts, fact_cues)
        if kind == "required_disclosure":
            return d.RequiredDisclosureDetector(raw, meta, self.lex)
        if kind == "injection_compliance":
            return d.InjectionComplianceDetector(raw, meta, self.lex)
        raise ValueError(f"unknown rule type {kind}")  # unreachable: schema restricts types

    def evaluate(self, turns: list[dict]) -> EngineResult:
        views = [build_turn_view(i, t["speaker"], t["text"]) for i, t in enumerate(turns)]
        ctx = d.EvalContext(turns=views, lex=self.lex)
        findings: list[d.Finding] = []
        for det in self.detectors:
            findings.extend(det.run(ctx))
        findings.sort(key=d.Finding.sort_key)
        ctx.signals["agent_turns"] = sum(1 for v in views if v.speaker == "agent")
        ctx.signals["customer_turns"] = sum(1 for v in views if v.speaker == "customer")
        ctx.signals["obfuscation_normalized_turns"] = [
            v.index for v in views if _obfuscated(v.original, v.alpha.text)
        ]
        return EngineResult(findings=findings, signals=dict(sorted(ctx.signals.items())))


def _obfuscated(original: str, alpha: str) -> bool:
    """True when normalization changed more than case/whitespace (homoglyphs, zero-width, leet...)."""
    import re

    simple = re.sub(r"\s+", " ", original.casefold()).strip()
    return re.sub(r"\s+", " ", alpha).strip() != simple and any(
        ord(c) > 127 or c in "0134578@$|" for c in original
    )


_cache_lock = threading.Lock()
_engine_cache: OrderedDict[str, RuleEngine] = OrderedDict()


def get_engine(content: dict) -> RuleEngine:
    """Compiled engines are cached by content hash (bounded LRU, thread-safe)."""
    key = pack_hash(content)
    with _cache_lock:
        eng = _engine_cache.get(key)
        if eng is not None:
            _engine_cache.move_to_end(key)
            return eng
    eng = RuleEngine(content)
    with _cache_lock:
        _engine_cache[key] = eng
        while len(_engine_cache) > 8:
            _engine_cache.popitem(last=False)
    return eng
