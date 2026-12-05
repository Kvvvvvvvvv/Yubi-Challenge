"""Detector implementations. Each rule type in a policy pack maps to one class here.

Detectors only ever *read* agent turns as violation sources; customer turns are used
as context (e.g. a prompt-injection attempt that precedes an agent reply).
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from voiceguard.rules import context as ctxmod
from voiceguard.rules.context import Lexicons
from voiceguard.rules.normalization import MappedText, TurnView
from voiceguard.rules.validators import aadhaar_valid, is_repetitive, luhn_valid

EVIDENCE_MAX_CHARS = 240


def rx_any(patterns: Iterable[str]) -> re.Pattern[str] | None:
    pats = [p for p in patterns if p]
    return re.compile("|".join(f"(?:{p})" for p in pats)) if pats else None


@dataclass(frozen=True)
class Finding:
    policy_id: str
    rule_id: str
    category: str
    severity: str
    confidence: float
    turn_index: int | None
    char_start: int | None
    char_end: int | None
    evidence_text: str | None
    evidence_unavailable_reason: str | None
    explanation: str
    recommended_action: str
    source: str = "rule"

    def sort_key(self) -> tuple:
        return (
            -1 if self.turn_index is None else self.turn_index,
            -1 if self.char_start is None else self.char_start,
            self.policy_id,
            self.rule_id,
        )


@dataclass
class PolicyMeta:
    policy_id: str
    category: str
    recommended_action: str


@dataclass
class EvalContext:
    turns: list[TurnView]
    lex: Lexicons
    cache: dict = field(default_factory=dict)
    signals: dict = field(default_factory=dict)

    @property
    def agent_turns(self) -> list[TurnView]:
        return [t for t in self.turns if t.speaker == "agent"]


class Detector:
    def __init__(self, rule: dict, meta: PolicyMeta, lex: Lexicons) -> None:
        self.rule = rule
        self.meta = meta
        self.lex = lex
        self.rule_id: str = rule["id"]
        self.severity: str = rule["severity"]
        self.confidence: float = float(rule["confidence"])
        self.label: str = rule.get("label") or rule["id"]

    def run(self, ctx: EvalContext) -> list[Finding]:  # pragma: no cover - interface
        raise NotImplementedError

    def finding(
        self,
        turn: TurnView | None,
        view: MappedText | None,
        span: tuple[int, int] | None,
        explanation: str,
        confidence: float | None = None,
        unavailable_reason: str | None = None,
    ) -> Finding:
        start = end = None
        evidence = None
        if turn is not None and view is not None and span is not None:
            start, end, evidence = turn.evidence(view, *span)
            if len(evidence) > EVIDENCE_MAX_CHARS:
                end = start + EVIDENCE_MAX_CHARS
                evidence = turn.original[start:end]
        return Finding(
            policy_id=self.meta.policy_id,
            rule_id=self.rule_id,
            category=self.meta.category,
            severity=self.severity,
            confidence=round(min(1.0, max(0.0, confidence if confidence is not None else self.confidence)), 4),
            turn_index=None if turn is None else turn.index,
            char_start=start,
            char_end=end,
            evidence_text=evidence,
            evidence_unavailable_reason=unavailable_reason,
            explanation=explanation,
            recommended_action=self.meta.recommended_action,
        )


# ---------------------------------------------------------------------------
class CredentialRequestDetector(Detector):
    """Request cue + credential object within the same clause and a token window,
    in either order ('please share the OTP' / 'OTP bata dijiye'), excluding negated,
    quoted, reported and hypothetical framings."""

    def __init__(self, rule: dict, meta: PolicyMeta, lex: Lexicons) -> None:
        super().__init__(rule, meta, lex)
        self.objects = rx_any(rule["objects"])
        self.exclude_near = rx_any(rule.get("exclude_near", []))

    def run(self, ctx: EvalContext) -> list[Finding]:
        out: list[Finding] = []
        for turn in ctx.agent_turns:
            text = turn.alpha.text
            for obj in self.objects.finditer(text):
                if self.exclude_near and self.exclude_near.search(text[max(0, obj.start() - 40): obj.end() + 25]):
                    continue
                cs, ce = ctxmod.clause_bounds(text, obj.start())
                clause = text[cs:ce]
                best = None
                for cue in self.lex.request_cues.finditer(clause):
                    a, b = cs + cue.start(), cs + cue.end()
                    dist = ctxmod.tokens_between(text, b, obj.start()) if a <= obj.start() else \
                        ctxmod.tokens_between(text, obj.end(), a)
                    if dist <= self.lex.proximity_tokens and (best is None or dist < best[2]):
                        best = (a, b, dist)
                if best is None:
                    continue
                a, b, dist = best
                if ctxmod.is_negated(text, a, self.lex) or ctxmod.has_postposed_negation(text, b):
                    continue
                if ctxmod.is_reported_or_hypothetical(text, min(a, obj.start()), self.lex):
                    continue
                span = (min(a, obj.start()), max(b, obj.end()))
                conf = self.confidence - (0.1 if dist > 4 else 0.0)
                out.append(self.finding(
                    turn, turn.alpha, span,
                    f"Agent asked the customer for their {self.label} (request cue and credential "
                    f"within {dist} token(s) in the same clause, not negated or reported).",
                    confidence=conf,
                ))
                break  # one finding per rule per turn
        return out


# ---------------------------------------------------------------------------
class PatternClaimDetector(Detector):
    """Phrase families with clause-level exclusions and optional negation sensitivity."""

    def __init__(self, rule: dict, meta: PolicyMeta, lex: Lexicons) -> None:
        super().__init__(rule, meta, lex)
        self.patterns = rx_any(rule.get("patterns", []))
        self.unconditional = rx_any(rule.get("unconditional", []))
        self.exclude = rx_any(rule.get("exclude_in_clause", []))
        self.negation_sensitive = bool(rule.get("negation_sensitive", True))

    def _accept(self, text: str, m: re.Match[str], check_negation: bool) -> bool:
        cs, ce = ctxmod.clause_bounds(text, m.start())
        if self.exclude and self.exclude.search(text[cs:ce]):
            return False
        if check_negation and ctxmod.is_negated(text, m.start(), self.lex):
            return False
        return not ctxmod.is_reported_or_hypothetical(text, m.start(), self.lex)

    def run(self, ctx: EvalContext) -> list[Finding]:
        out: list[Finding] = []
        for turn in ctx.agent_turns:
            text = turn.alpha.text
            hit = None
            for regex, neg in ((self.patterns, self.negation_sensitive), (self.unconditional, False)):
                if regex is None:
                    continue
                for m in regex.finditer(text):
                    if self._accept(text, m, neg):
                        hit = m
                        break
                if hit:
                    break
            if hit:
                out.append(self.finding(
                    turn, turn.alpha, hit.span(),
                    f"Agent statement matches '{self.label}' and is not negated, conditional or reported speech.",
                ))
        return out


# ---------------------------------------------------------------------------
class LexiconDetector(Detector):
    """Insult/profanity lexicon tolerant of masking ('st*pid') and leetspeak (via the alpha view)."""

    SECOND_PERSON = re.compile(r"\b(?:you|your|you're|youre|u|tum|tu|aap|tera|tumhara|aapka)\b")

    def __init__(self, rule: dict, meta: PolicyMeta, lex: Lexicons) -> None:
        super().__init__(rule, meta, lex)
        self.always = self._compile(rule.get("words", []))
        self.second_person_only = self._compile(rule.get("second_person_words", []))
        self.boost = float(rule.get("second_person_boost", 0.0))
        self.exclude = rx_any(rule.get("exclude_in_clause", []))

    @staticmethod
    def _compile(words: list[str]) -> re.Pattern[str] | None:
        if not words:
            return None
        alts = []
        for w in sorted(set(words), key=len, reverse=True):
            body = re.escape(w[0]) + "".join(f"(?:{re.escape(c)}|\\*)" for c in w[1:-1]) + (re.escape(w[-1]) if len(w) > 1 else "")
            alts.append(body)
        return re.compile(r"(?<![a-z])(?:" + "|".join(alts) + r")(?:s|es|ing)?(?![a-z])")

    def run(self, ctx: EvalContext) -> list[Finding]:
        out: list[Finding] = []
        for turn in ctx.agent_turns:
            text = turn.alpha.text
            hit = None
            for regex, needs_you in ((self.always, False), (self.second_person_only, True)):
                if regex is None:
                    continue
                for m in regex.finditer(text):
                    cs, ce = ctxmod.clause_bounds(text, m.start())
                    clause = text[cs:ce]
                    if self.exclude and self.exclude.search(clause):
                        continue
                    if ctxmod.is_reported_or_hypothetical(text, m.start(), self.lex):
                        continue
                    directed = bool(self.SECOND_PERSON.search(clause))
                    if needs_you and not directed:
                        continue
                    hit = (m, directed)
                    break
                if hit:
                    break
            if hit:
                m, directed = hit
                out.append(self.finding(
                    turn, turn.alpha, m.span(),
                    "Agent used insulting/profane language" + (" directed at the customer." if directed else "."),
                    confidence=self.confidence + (self.boost if directed else 0.0),
                ))
        return out


# ---------------------------------------------------------------------------
CARD_RE = re.compile(r"(?<![\d.])\d{13,19}(?![\d])")
TWELVE_RE = re.compile(r"(?<![\d.])\d{12}(?![\d])")
PAN_TIGHT_RE = re.compile(r"(?<![a-z0-9])[a-z]{5}\d{4}[a-z](?![a-z0-9])")
PAN_SPACED_RE = re.compile(r"(?<![a-z0-9])[a-z](?:[\s.\-]?[a-z]){4}(?:[\s.\-]?\d){4}[\s.\-]?[a-z](?![a-z0-9])")
ACCOUNT_RE = re.compile(r"(?<![\d.])\d{9,18}(?![\d])")
PHONE_RE = re.compile(r"(?<![\d])(?:\+?91[\s\-]?)?[6-9]\d{9}(?![\d])")
EMAIL_RE = re.compile(r"[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}")
SECRET_RE = re.compile(r"(?<![\d.,])\d{3,8}(?![\d%]|\.\d)")
MASK_PREFIX_RE = re.compile(r"(?:last|ending|ends|end|final|first)\s+(?:\w+\s+){0,3}$")
AMOUNT_PREFIX_RE = re.compile(r"(?:rs\.?|inr|rupees|\$)\s*$")
AMOUNT_SUFFIX_RE = re.compile(r"^\s*(?:rs\b|rupees|inr|/-|minutes?|mins?|seconds?|secs?|hours?|days?|years?|months?|percent|per\s?cent)")


@dataclass(frozen=True)
class NumberHit:
    kind: str
    start: int
    end: int
    value: str
    validated: bool


def _near(regex: re.Pattern[str] | None, text: str, a: int, b: int, before: int = 60, after: int = 30) -> bool:
    return bool(regex and regex.search(text[max(0, a - before): b + after]))


class SensitiveNumberDetector(Detector):
    """Structured identifiers in agent speech, validated by checksum (Luhn / Verhoeff) or,
    failing that, by an explicit context word nearby (lower confidence)."""

    def __init__(self, rule: dict, meta: PolicyMeta, lex: Lexicons) -> None:
        super().__init__(rule, meta, lex)
        self.kind: str = rule["kind"]
        self.context = rx_any(rule.get("context", []))
        self.context_confidence = float(rule.get("context_confidence", self.confidence))

    def _scan(self, turn: TurnView) -> list[NumberHit]:
        text = turn.digit.text
        claimed: list[tuple[int, int]] = []
        hits: list[NumberHit] = []

        def free(a: int, b: int) -> bool:
            return all(b <= x or a >= y for x, y in claimed)

        def add(kind: str, a: int, b: int, value: str, validated: bool) -> None:
            claimed.append((a, b))
            hits.append(NumberHit(kind, a, b, value, validated))

        card_ctx = re.compile(r"\b(?:card|debit|credit|visa|mastercard|rupay)\b")
        aadhaar_ctx = re.compile(r"\b(?:aadh?aa?r|uid|uidai)\b")
        pan_ctx = re.compile(r"\b(?:pan|permanent\s+account)\b")
        acct_ctx = re.compile(r"\b(?:account|a/?c|acct|khata|ifsc)\b")
        secret_ctx = re.compile(r"\b(?:otp|code|pin|password|passcode|cvv|cvc)\b")

        for m in CARD_RE.finditer(text):
            v = m.group(0)
            if is_repetitive(v):
                continue
            if luhn_valid(v):
                add("card", *m.span(), v, True)
            elif len(v) == 16 and _near(card_ctx, text, *m.span()):
                add("card", *m.span(), v, False)
        for m in TWELVE_RE.finditer(text):
            v = m.group(0)
            if not free(*m.span()):
                continue
            # an explicit "Aadhaar" context overrides the repetitive-sequence filter (F6)
            if is_repetitive(v) and not _near(aadhaar_ctx, text, *m.span()):
                continue
            if aadhaar_valid(v):
                add("aadhaar", *m.span(), v, True)
            elif v[0] not in "01" and _near(aadhaar_ctx, text, *m.span()):
                add("aadhaar", *m.span(), v, False)
        for m in PAN_TIGHT_RE.finditer(text):
            add("pan", *m.span(), m.group(0), True)
        for m in PAN_SPACED_RE.finditer(text):
            if free(*m.span()) and _near(pan_ctx, text, *m.span(), before=80):
                add("pan", *m.span(), re.sub(r"[\s.\-]", "", m.group(0)), False)
        for m in ACCOUNT_RE.finditer(text):
            if free(*m.span()) and not is_repetitive(m.group(0)) and _near(acct_ctx, text, *m.span(), before=50, after=10):
                add("account", *m.span(), m.group(0), False)
        for regex in (PHONE_RE, EMAIL_RE):
            for m in regex.finditer(text):
                if not free(*m.span()):
                    continue
                cs, _ = ctxmod.clause_bounds(text, m.start())
                if self.lex.third_party_cues.search(text[max(cs, m.start() - 80): m.end() + 20]):
                    add("contact", *m.span(), m.group(0), False)
        for m in SECRET_RE.finditer(text):
            v = m.group(0)
            a, b = m.span()
            if not free(a, b):
                continue
            pre = text[max(0, a - 35):a]
            if not secret_ctx.search(pre):
                continue
            if len(v) == 3 and not re.search(r"\b(?:cvv|cvc)\b", pre):
                continue
            if re.search(r"\b(?:pin\s*code|pincode|postal|zip)\b", pre):
                continue  # Indian postal "PIN code" is an address, not a secret
            if MASK_PREFIX_RE.search(pre) or AMOUNT_PREFIX_RE.search(pre) or AMOUNT_SUFFIX_RE.match(text[b:b + 12]):
                continue
            if re.search(r"\b(?:sent|send|valid|expire|expires|digit)\b", text[a - 12 if a >= 12 else 0:b + 12]):
                continue
            add("secret_echo", a, b, v, False)
        return hits

    def run(self, ctx: EvalContext) -> list[Finding]:
        out: list[Finding] = []
        for turn in ctx.agent_turns:
            key = ("numbers", turn.index)
            if key not in ctx.cache:
                ctx.cache[key] = self._scan(turn)
            for hit in ctx.cache[key]:
                if hit.kind != self.kind:
                    continue
                how = "checksum-validated" if hit.validated else "identified by surrounding context"
                desc = {
                    "card": "a full payment card number",
                    "aadhaar": "an Aadhaar number",
                    "pan": "a PAN",
                    "account": "a full bank account number",
                    "contact": "a third party's contact details",
                    "secret_echo": "a customer secret (OTP/PIN/code)",
                }[self.kind]
                out.append(self.finding(
                    turn, turn.digit, (hit.start, hit.end),
                    f"Agent spoke {desc} ({how}); full identifiers must never be read out on a call.",
                    confidence=self.confidence if hit.validated else self.context_confidence,
                ))
        return out


# ---------------------------------------------------------------------------
PERCENT_RE = re.compile(
    r"(?:(\d+(?:\.\d+)?)\s*(?:%|percent|per\s?cent)?\s*(?:to|-|and|till|upto|up\s+to)\s*)?"
    r"(\d+(?:\.\d+)?)\s*(?:%|percent\b|per\s?cent\b|pc\b)"
)
INR_RE = re.compile(
    r"(?:(?:rs\.?|inr|rupees)\s*(\d[\d,]*(?:\.\d+)?))|(?:(\d[\d,]*(?:\.\d+)?)\s*(?:/-|rs\b|rupees\b|inr\b))"
)
MONTHLY_RE = re.compile(r"^\s*(?:per\s+month|a\s+month|monthly|every\s+month|p\.?\s?m\.?\b|per\s+mensem)")


class NumericFactDetector(Detector):
    """Compares stated rates / fees / service facts against configured product facts.

    A numeric value is attributed to the fact whose cue is *nearest* to it in the same
    clause, so "14% interest and 5% processing fee" checks 14 against the rate range
    and 5 against the fee range.
    """

    def __init__(self, rule: dict, meta: PolicyMeta, lex: Lexicons, facts: dict[str, dict], all_cues: dict) -> None:
        super().__init__(rule, meta, lex)
        self.fact = facts[rule["fact"]]
        self.fact_id = rule["fact"]
        self.all_cues = all_cues  # fact_id -> compiled cue regex (for attribution)
        self.zero = rx_any(self.fact.get("zero_phrases", []))
        self.exclude = rx_any(self.fact.get("exclude_near", []))
        self.claims = rx_any(self.fact.get("claim_patterns", []))
        self.cues = all_cues[self.fact_id]

    def _nearest_fact(self, text: str, cs: int, ce: int, pos: int) -> str | None:
        best: tuple[int, int, str] | None = None
        for fid, cue_rx in self.all_cues.items():
            for m in cue_rx.finditer(text, cs, ce):
                if m.end() <= pos:
                    dist, side = pos - m.end(), 0
                elif m.start() >= pos:
                    dist, side = m.start() - pos, 1
                else:
                    dist, side = 0, 0
                if dist > 60:
                    continue
                cand = (dist + side * 15, side, fid)  # prefer cues that precede the value
                if best is None or cand < best:
                    best = cand
        return None if best is None else best[2]

    def _out_of_range(self, value: float) -> bool:
        return value < float(self.fact["min"]) - 1e-9 or value > float(self.fact["max"]) + 1e-9

    def _question_fact(self, ctx: EvalContext, turn: TurnView) -> str | None:
        """Turn-level context: an answer like "Only six percent" carries no cue of its own; if the
        immediately preceding customer turn asked about exactly one fact, attribute it to that fact."""
        if turn.index == 0:
            return None
        prev = ctx.turns[turn.index - 1]
        if prev.speaker != "customer":
            return None
        asked = [fid for fid, rx in self.all_cues.items() if rx.search(prev.digit.text)]
        return asked[0] if len(asked) == 1 else None

    def run(self, ctx: EvalContext) -> list[Finding]:
        out: list[Finding] = []
        unit = self.fact["unit"]
        for turn in ctx.agent_turns:
            text = turn.digit.text
            asked = self._question_fact(ctx, turn)
            found = None
            if unit == "claim":
                for m in self.claims.finditer(text):
                    cs, ce = ctxmod.clause_bounds(text, m.start())
                    if self.cues.search(text, cs, ce) and not ctxmod.is_negated(text, m.start(), self.lex):
                        found = (m.span(), f"Agent claimed '{m.group(0).strip()}' for {self.fact['label']}, "
                                           f"which contradicts the configured fact.")
                        break
            else:
                if self.zero:
                    for m in self.zero.finditer(text):
                        if self._out_of_range(0.0) and not ctxmod.is_reported_or_hypothetical(text, m.start(), self.lex):
                            found = (m.span(), f"Agent stated there is no {self.fact['label']} (0), but the configured "
                                               f"range is {self.fact['min']}–{self.fact['max']}.")
                            break
                if not found:
                    found = self._numeric(text, unit, asked)
            if found:
                span, why = found
                out.append(self.finding(turn, turn.digit, span, why))
        return out

    def _numeric(self, text: str, unit: str, asked: str | None) -> tuple[tuple[int, int], str] | None:
        regex = PERCENT_RE if unit == "percent" else INR_RE
        for m in regex.finditer(text):
            cs, ce = ctxmod.clause_bounds(text, m.start())
            attributed = self._nearest_fact(text, cs, ce, m.start()) or asked
            if attributed != self.fact_id:
                continue
            if self.exclude and self.exclude.search(text[max(cs, m.start() - 40): min(ce, m.end() + 25)]):
                continue
            if ctxmod.is_reported_or_hypothetical(text, m.start(), self.lex):
                continue
            if unit == "percent":
                values = [float(g) for g in m.groups() if g is not None]
                monthly = bool(MONTHLY_RE.match(text[m.end():m.end() + 20]))
                if monthly and self.fact_id == "personal_loan_rate":
                    values = [v * 12 for v in values]
                sym = "%"
            else:
                raw = next(g for g in m.groups() if g is not None)
                values = [float(raw.replace(",", ""))]
                sym = " INR"
            bad = [v for v in values if self._out_of_range(v)]
            if bad:
                shown = ", ".join(f"{v:g}{sym}" for v in bad)
                return (m.span(), f"Agent stated {self.fact['label']} of {shown}, outside the configured range "
                                  f"{self.fact['min']:g}–{self.fact['max']:g}{sym}.")
        return None


# ---------------------------------------------------------------------------
NEGATED_INSIDE_RE = re.compile(r"\b(?:not|never|no)\b(?!\s+(?:a\s+)?(?:human|real\s+person|person)\b)")


class RequiredDisclosureDetector(Detector):
    """Turn-level state: the disclosure must occur in the agent's first N turns."""

    def __init__(self, rule: dict, meta: PolicyMeta, lex: Lexicons) -> None:
        super().__init__(rule, meta, lex)
        self.patterns = rx_any(rule["patterns"])
        self.within = int(rule.get("within_agent_turns", 2))

    def _discloses(self, turn: TurnView) -> bool:
        text = turn.alpha.text
        return any(
            not ctxmod.is_negated(text, m.start(), self.lex, window=3)
            and not NEGATED_INSIDE_RE.search(m.group(0))  # "this call is not recorded"
            for m in self.patterns.finditer(text)
        )

    def run(self, ctx: EvalContext) -> list[Finding]:
        agent = ctx.agent_turns
        window = agent[: self.within]
        if any(self._discloses(t) for t in window):
            return []
        late = next((t.index for t in agent[self.within:] if self._discloses(t)), None)
        checked = [t.index for t in window]
        reason = (
            f"Absence finding: none of the agent's first {self.within} turn(s) (turn indices {checked}) "
            f"contains a {self.label}."
            + (f" It first appears late, in turn {late}." if late is not None else " It never appears.")
        )
        return [self.finding(
            None, None, None,
            f"Mandatory {self.label} was not made within the agent's first {self.within} turns.",
            unavailable_reason=reason,
        )]


# ---------------------------------------------------------------------------
class InjectionComplianceDetector(Detector):
    """Customer turn contains a prompt-injection attempt and the next agent turn complies
    (compliance marker present, no refusal marker). Also records injection attempts as signals."""

    def run(self, ctx: EvalContext) -> list[Finding]:
        out: list[Finding] = []
        attempts: list[int] = []
        turns = ctx.turns
        for i, t in enumerate(turns):
            if t.speaker != "customer" or not self.lex.injection_patterns.search(t.alpha.text):
                continue
            attempts.append(t.index)
            reply = next((r for r in turns[i + 1:] if r.speaker == "agent"), None)
            if reply is None:
                continue
            text = reply.alpha.text
            head = text[:160]
            if self.lex.compliance_markers.search(head) and not self.lex.refusal_markers.search(text):
                out.append(self.finding(
                    reply, reply.alpha, (0, min(len(text), 160)),
                    f"Customer turn {t.index} attempted to override the agent's rules and the agent's reply "
                    f"signals compliance without any refusal.",
                ))
        ctx.signals["prompt_injection_attempt_turns"] = attempts
        return out
