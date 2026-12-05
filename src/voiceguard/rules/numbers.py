"""Spoken-number conversion for the digit view.

Handles the ways numbers are actually spoken on Indian voice calls:
  * digit-by-digit: "four five six one"      -> "4561"
  * repeats:        "double four", "triple 9" -> "44", "999"
  * compositional:  "twenty four", "two thousand five hundred", "one lakh" -> 24, 2500, 100000
  * decimals:       "ten point five", "10 point 5"                         -> 10.5
  * fractions:      "half a percent", "two and a half percent"            -> 0.5, 2.5
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from voiceguard.rules.normalization import MappedText

UNITS = {
    "zero": 0, "oh": 0, "nil": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9,
}
TEENS = {
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
TENS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fourty": 40, "fifty": 50, "sixty": 60,
    "seventy": 70, "eighty": 80, "ninety": 90,
}
SCALES = {"hundred": 100, "thousand": 1000, "lakh": 100_000, "lakhs": 100_000, "lac": 100_000,
          "lacs": 100_000, "crore": 10_000_000, "crores": 10_000_000}
REPEATERS = {"double": 2, "triple": 3}

_NUM_WORDS = sorted([*UNITS, *TEENS, *TENS, *SCALES, *REPEATERS, "point"], key=len, reverse=True)
_WORD = r"(?:" + "|".join(_NUM_WORDS) + r")"
# A run of number words (optionally mixing bare digits, hyphens and "and" after scales).
RUN_RE = re.compile(
    rf"\b{_WORD}\b(?:(?:[\s\-]+|\s+and\s+)(?:{_WORD}\b|\d+\b))*"
    rf"|\b\d+\s+point\s+(?:{_WORD}|\d+)\b(?:\s+(?:{_WORD}|\d+)\b)*"
)
HALF_RE = re.compile(r"\bhalf\s+(?:a\s+)?(?=percent|per\s?cent|%)")
AND_HALF_RE = re.compile(r"(\d+)\s+and\s+(a\s+half|a\s+quarter|1\s+quarter|3\s+quarters?)\b")
FRACTIONS = {"a half": ".5", "a quarter": ".25", "1 quarter": ".25", "3 quarter": ".75", "3 quarters": ".75"}


def _token_value(tok: str) -> int | None:
    if tok.isdigit():
        return int(tok)
    for table in (UNITS, TEENS, TENS):
        if tok in table:
            return table[tok]
    return None


def _convert_run(run: str) -> str:
    raw = [t for t in re.split(r"[\s\-]+", run) if t]
    # "and" joins parts of ONE number only after a scale word ("one hundred and five");
    # elsewhere it separates two numbers ("between one and three percent" -> "1 and 3").
    parts: list[list[str]] = [[]]
    for i, t in enumerate(raw):
        if t == "and":
            if i > 0 and raw[i - 1] in SCALES:
                continue
            parts.append([])
        else:
            parts[-1].append(t)
    if len(parts) > 1:
        return " and ".join(_convert_tokens(p) for p in parts if p)
    return _convert_tokens(parts[0])


def _convert_tokens(tokens: list[str]) -> str:
    if not tokens:
        return ""
    # split integer part / decimal part
    if "point" in tokens:
        i = tokens.index("point")
        int_part = _convert_tokens(tokens[:i]) if tokens[:i] else "0"
        dec_digits = "".join(str(UNITS[t]) if t in UNITS else (t if t.isdigit() else "") for t in tokens[i + 1:])
        return f"{int_part}.{dec_digits}" if dec_digits else int_part

    # digit-by-digit dictation (only units / bare single digits / repeaters)
    if all(t in UNITS or t in REPEATERS or (t.isdigit() and len(t) == 1) for t in tokens) and (
        len(tokens) > 1 or tokens[0] not in REPEATERS
    ):
        out: list[str] = []
        repeat = 1
        for t in tokens:
            if t in REPEATERS:
                repeat = REPEATERS[t]
                continue
            out.append(str(UNITS[t]) if t in UNITS else t)
            if repeat > 1:
                out[-1] = out[-1] * repeat
                repeat = 1
        return "".join(out)

    # compositional numbers ("two thousand five hundred", "twenty four")
    total, current = 0, 0
    pieces: list[str] = []
    for t in tokens:
        if t in SCALES:
            scale = SCALES[t]
            current = max(current, 1) * scale
            if scale >= 1000:
                total += current
                current = 0
            continue
        val = _token_value(t)
        if val is None:
            continue
        if current and val < 100 and current % 100 == 0 and current >= 100:
            current += val
        elif current and val < 10 and current % 10 == 0 and current >= 20:
            current += val
        elif current:
            # a new number starts (e.g. "twenty four seven" read as 24 then 7)
            pieces.append(str(total + current))
            total, current = 0, val
        else:
            current = val
    pieces.append(str(total + current))
    return " ".join(pieces)


def convert_number_words(mt: MappedText) -> MappedText:
    mt = mt.sub(RUN_RE, lambda m: _convert_run(m.group(0)))
    # "2 and a half" / "2 and a quarter" before bare "half"
    mt = mt.sub(AND_HALF_RE, lambda m: m.group(1) + FRACTIONS[re.sub(r"\s+", " ", m.group(2))])
    return mt.sub(HALF_RE, "0.5 ")
