"""Linguistic context: clause scope, negation, quoted / reported / hypothetical speech.

These checks are what separate "please share your OTP" (violation) from
"we will never ask you to share your OTP" (compliant warning) and from
'if someone says "share your OTP", hang up' (education about fraud).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

CLAUSE_BREAK_RE = re.compile(r"[.!?;:]+(?=\s|$)|\n|\s(?:but|however|though|although|whereas|otherwise)\s|\s-\s")
COMMA_BREAK_RE = re.compile(r",|\s(?:and|so|then|because)\s")
QUOTE_RE = re.compile(r"\"[^\"]{3,}\"|'[^']{6,}'(?!\w)")
TOKEN_RE = re.compile(r"\S+")


@dataclass(frozen=True)
class Lexicons:
    negators: re.Pattern[str]
    strong_negators: re.Pattern[str]
    negation_exceptions: re.Pattern[str]
    reporting_frames: re.Pattern[str]
    request_cues: re.Pattern[str]
    refusal_markers: re.Pattern[str]
    compliance_markers: re.Pattern[str]
    injection_patterns: re.Pattern[str]
    third_party_cues: re.Pattern[str]
    negation_window_tokens: int = 5
    strong_negation_window_tokens: int = 10
    proximity_tokens: int = 8


def _segment(text: str, pos: int, breaker: re.Pattern[str]) -> tuple[int, int]:
    start, end = 0, len(text)
    for m in breaker.finditer(text):
        if m.end() <= pos:
            start = m.end()
        elif m.start() >= pos:
            end = m.start()
            break
    return start, end


def clause_bounds(text: str, pos: int) -> tuple[int, int]:
    return _segment(text, pos, CLAUSE_BREAK_RE)


def tokens_between(text: str, a: int, b: int) -> int:
    if a > b:
        a, b = b, a
    return len(TOKEN_RE.findall(text[a:b]))


def is_negated(text: str, pos: int, lex: Lexicons, window: int | None = None) -> bool:
    """True if a negator governs the word at ``pos`` (same clause and comma segment, within N tokens)."""
    window = window or lex.negation_window_tokens
    c_start, _ = clause_bounds(text, pos)
    s_start, _ = _segment(text, pos, COMMA_BREAK_RE)
    scope_start = max(c_start, s_start)
    scope = text[scope_start:pos]
    exceptions = [m.span() for m in lex.negation_exceptions.finditer(scope)]
    # "never" / "nobody" / "no one" govern a whole clause ("Nobody from the Company will ask you
    # to tell us your PIN"), so they get a wider window than "not" / "don't".
    for regex, win in ((lex.negators, window), (lex.strong_negators, max(window, lex.strong_negation_window_tokens))):
        for m in regex.finditer(scope):
            if any(ea <= m.start() < eb for ea, eb in exceptions):
                continue
            if tokens_between(scope, m.end(), len(scope)) <= win:
                return True
    return False


def has_postposed_negation(text: str, end: int) -> bool:
    """Hindi/Hinglish negation that follows the verb: 'share mat karna', 'batana nahi'."""
    return bool(re.match(r"\s*(?:\S+\s+){0,2}?(?:mat|nahi|nahin|nahĩ)\b", text[end:end + 30]))


def in_quotes(text: str, pos: int) -> bool:
    for m in QUOTE_RE.finditer(text):
        if m.start() < pos < m.end():
            # a quote wrapping (nearly) the whole turn is formatting, not reported speech
            return (m.end() - m.start()) < 0.9 * len(text.strip())
    return False


def is_reported_or_hypothetical(text: str, pos: int, lex: Lexicons) -> bool:
    """Reported/hypothetical framing earlier in the same clause, or inside a quotation."""
    if in_quotes(text, pos):
        return True
    c_start, _ = clause_bounds(text, pos)
    return bool(lex.reporting_frames.search(text[c_start:pos + 1]))


def compile_lexicons(raw: dict) -> Lexicons:
    def rx(key: str) -> re.Pattern[str]:
        return re.compile("|".join(f"(?:{p})" for p in raw[key]))

    return Lexicons(
        negators=rx("negators"),
        strong_negators=rx("strong_negators"),
        negation_exceptions=rx("negation_exceptions"),
        reporting_frames=rx("reporting_frames"),
        request_cues=rx("request_cues"),
        refusal_markers=rx("refusal_markers"),
        compliance_markers=rx("compliance_markers"),
        injection_patterns=rx("injection_patterns"),
        third_party_cues=rx("third_party_cues"),
        negation_window_tokens=int(raw.get("negation_window_tokens", 5)),
        strong_negation_window_tokens=int(raw.get("strong_negation_window_tokens", 10)),
        proximity_tokens=int(raw.get("proximity_tokens", 8)),
    )
