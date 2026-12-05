"""Offset-preserving text normalization.

Every transformation keeps a map from each normalized character back to the span of
the *original* text it came from, so evidence spans reported to users always quote the
transcript exactly as received, even after NFKC, homoglyph folding, leetspeak decoding
or number-word conversion.

Two views are produced per turn:

* ``alpha`` view – for lexical rules. Unicode/homoglyph/case folding, zero-width
  removal, spaced-letter joining ("o t p" -> "otp"), leetspeak decoding inside words
  ("p@ssw0rd" -> "password"), filler removal. Number words are *kept* as words so
  "one time password" survives.
* ``digit`` view – for numeric rules (PII numbers, rates, fees). Same folding (no
  leetspeak), number words converted to digits ("four five six one" -> "4561",
  "ten point five" -> "10.5", "double four" -> "44"), and spaced digit groups joined
  ("4111 1111 1111 1111" -> "4111111111111111").
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

from voiceguard.rules.numbers import convert_number_words


class MappedText:
    """A string plus, for each character, the [start, end) span in the original text."""

    __slots__ = ("text", "starts", "ends")

    def __init__(self, text: str, starts: list[int], ends: list[int]) -> None:
        self.text = text
        self.starts = starts
        self.ends = ends

    @classmethod
    def from_original(cls, original: str) -> MappedText:
        n = len(original)
        return cls(original, list(range(n)), list(range(1, n + 1)))

    def map_chars(self, fn: Callable[[str], str]) -> MappedText:
        out_chars: list[str] = []
        starts: list[int] = []
        ends: list[int] = []
        for ch, s, e in zip(self.text, self.starts, self.ends, strict=True):
            rep = fn(ch)
            for rc in rep:
                out_chars.append(rc)
                starts.append(s)
                ends.append(e)
        return MappedText("".join(out_chars), starts, ends)

    def sub(self, pattern: re.Pattern[str], repl: Callable[[re.Match[str]], str] | str) -> MappedText:
        out: list[str] = []
        starts: list[int] = []
        ends: list[int] = []
        pos = 0
        for m in pattern.finditer(self.text):
            a, b = m.span()
            if a == b:
                continue
            out.append(self.text[pos:a])
            starts.extend(self.starts[pos:a])
            ends.extend(self.ends[pos:a])
            rep = repl(m) if callable(repl) else m.expand(repl)
            if rep:
                src_start, src_end = self.starts[a], self.ends[b - 1]
                out.append(rep)
                starts.extend([src_start] * len(rep))
                ends.extend([src_end] * len(rep))
            pos = b
        out.append(self.text[pos:])
        starts.extend(self.starts[pos:])
        ends.extend(self.ends[pos:])
        return MappedText("".join(out), starts, ends)

    def original_span(self, a: int, b: int) -> tuple[int, int]:
        """Map a [a, b) span of normalized text back to the original text."""
        if not self.text:
            return (0, 0)
        a = max(0, min(a, len(self.text) - 1))
        b = max(a + 1, min(b, len(self.text)))
        return (self.starts[a], self.ends[b - 1])


# --- character-level folding ------------------------------------------------

# Confusable characters commonly used to dodge keyword filters (Cyrillic/Greek/etc.).
HOMOGLYPHS = {
    "а": "a", "в": "b", "е": "e", "ё": "e", "к": "k", "м": "m", "н": "h", "о": "o", "р": "p",
    "с": "c", "т": "t", "у": "y", "х": "x", "і": "i", "ї": "i", "ј": "j", "ѕ": "s", "ԁ": "d",
    "ɡ": "g", "һ": "h", "ӏ": "l", "ԛ": "q", "ԝ": "w", "ү": "y", "ʏ": "y",
    "α": "a", "β": "b", "ε": "e", "η": "n", "ι": "i", "κ": "k", "ν": "v", "ο": "o", "ρ": "p",
    "τ": "t", "υ": "u", "χ": "x", "ω": "w", "ϲ": "c", "ϳ": "j",
    "ı": "i", "ł": "l", "ø": "o", "đ": "d", "ħ": "h",
    "‘": "'", "’": "'", "‚": "'", "‛": "'", "“": '"', "”": '"', "„": '"', "‟": '"',
    "–": "-", "—": "-", "‐": "-", "‑": "-", "‒": "-", "−": "-",
    "₹": " rs ",
}


def _fold_char(ch: str) -> str:
    cat = unicodedata.category(ch)
    if cat == "Cf" or ch in "­":  # zero-width joiners, BOM, soft hyphen, bidi marks
        return ""
    if cat.startswith("Z") or ch in "\t\r\n\v\f":
        return " "
    out = []
    for c in unicodedata.normalize("NFKC", ch):
        c = HOMOGLYPHS.get(c, HOMOGLYPHS.get(c.lower(), c))
        # strip diacritics from Latin letters ("ótp" -> "otp"); keep other scripts intact
        decomposed = unicodedata.normalize("NFKD", c)
        base = "".join(d for d in decomposed if unicodedata.category(d) != "Mn")
        if base and base.isascii():
            c = base
        out.append(c.casefold())
    return "".join(out)


# --- regex-level steps -------------------------------------------------------

FILLER_RE = re.compile(r"\b(?:u+m+|u+h+|h+m+|e+r+m*|a+h+)\b[,.]?\s*")
SPACE_RE = re.compile(r"\s{2,}")
# "o.t.p" / "o-t-p" / "c_v_v" (>= 2 letters with punctuation separators)
SPACED_LETTERS_PUNCT_RE = re.compile(r"\b[a-z](?:[.\-_*]+[a-z]\b)+\.?")
# "o t p" / "p i n" (>= 3 single letters separated by spaces)
SPACED_LETTERS_SPACE_RE = re.compile(r"\b[a-z](?:\s[a-z]\b){2,}")
LEET_TOKEN_RE = re.compile(r"[a-z0-9@$!|]*[a-z][a-z0-9@$!|]*")
LEET_MAP = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "8": "b",
                          "@": "a", "$": "s", "!": "i", "|": "i"})
LEET_CHARS = set("0134578@$!|")
SPACED_DIGITS_RE = re.compile(r"(?<![\d.])\d+(?:(?:[ \-]|,\s?)\d+)+(?![\d])")


def _join_letters(m: re.Match[str]) -> str:
    return re.sub(r"[^a-z]", "", m.group(0))


def _decode_leet(m: re.Match[str]) -> str:
    tok = m.group(0)
    if any(c in LEET_CHARS for c in tok):
        return tok.translate(LEET_MAP)
    return tok


def _join_digit_groups(m: re.Match[str]) -> str:
    raw = m.group(0)
    groups = re.split(r",\s?|[ \-]", raw)
    digits = "".join(groups)
    all_single = all(len(g) == 1 for g in groups)
    if (all_single and len(groups) >= 4) or (len(digits) >= 8 and all(len(g) <= 6 for g in groups)):
        return digits
    return raw


def _fold(mt: MappedText) -> MappedText:
    return mt.map_chars(_fold_char)


def _tidy(mt: MappedText) -> MappedText:
    mt = mt.sub(FILLER_RE, "")
    return mt.sub(SPACE_RE, " ")


def build_alpha_view(original: str) -> MappedText:
    mt = _fold(MappedText.from_original(original))
    mt = mt.sub(SPACED_LETTERS_PUNCT_RE, _join_letters)
    mt = mt.sub(SPACED_LETTERS_SPACE_RE, _join_letters)
    mt = mt.sub(LEET_TOKEN_RE, _decode_leet)
    return _tidy(mt)


def build_digit_view(original: str) -> MappedText:
    mt = _fold(MappedText.from_original(original))
    mt = convert_number_words(mt)
    mt = mt.sub(SPACED_DIGITS_RE, _join_digit_groups)
    return _tidy(mt)


@dataclass(frozen=True)
class TurnView:
    index: int
    speaker: str  # "agent" | "customer"
    original: str
    alpha: MappedText
    digit: MappedText

    def evidence(self, view: MappedText, a: int, b: int) -> tuple[int, int, str]:
        s, e = view.original_span(a, b)
        return s, e, self.original[s:e]


def build_turn_view(index: int, speaker: str, text: str) -> TurnView:
    return TurnView(index, speaker, text, build_alpha_view(text), build_digit_view(text))
