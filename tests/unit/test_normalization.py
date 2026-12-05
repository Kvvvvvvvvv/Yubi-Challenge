"""Normalization views and offset mapping back to the original text."""
from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from voiceguard.rules.normalization import build_alpha_view, build_digit_view


@pytest.mark.parametrize("raw,expected", [
    ("Share your O.T.P", "share your otp"),
    ("o t p please", "otp please"),
    ("p@ssw0rd", "password"),
    ("1d10t", "idiot"),
    ("отр", "otp"),
    ("O​T​P", "otp"),
    ("ＯＴＰ", "otp"),
    ("umm, please uh share", "please share"),
    ("one time password", "one time password"),  # number words kept in alpha view
])
def test_alpha_view(raw, expected):
    assert build_alpha_view(raw).text.strip() == expected


@pytest.mark.parametrize("raw,expected", [
    ("four five six one", "4561"),
    ("double four seven", "447"),
    ("triple nine", "999"),
    ("twenty four", "24"),
    ("ten point five percent", "10.5 percent"),
    ("10 point 5 percent", "10.5 percent"),
    ("two thousand five hundred", "2500"),
    ("one lakh", "100000"),
    ("half a percent", "0.5 percent"),
    ("two and a half percent", "2.5 percent"),
    ("4111 1111 1111 1111", "4111111111111111"),
    ("4-5-6-1", "4561"),
    ("10-24%", "10-24%"),           # ranges are not joined
    ("call 5 6", "call 5 6"),       # short groups are not joined
    ("Rs 1,00,000", "rs 1,00,000"),  # Indian digit grouping untouched
])
def test_digit_view(raw, expected):
    assert build_digit_view(raw).text.strip() == expected


def test_span_maps_back_to_original():
    original = "Please share your отр now"
    view = build_alpha_view(original)
    i = view.text.index("otp")
    s, e = view.original_span(i, i + 3)
    assert original[s:e] == "отр"


def test_number_word_span_maps_back():
    original = "card is four one one one"
    view = build_digit_view(original)
    i = view.text.index("4111")
    s, e = view.original_span(i, i + 4)
    assert original[s:e] == "four one one one"


@given(st.text(max_size=300))
@settings(max_examples=300, deadline=None)
def test_mapping_is_total_and_in_bounds(text):
    for view in (build_alpha_view(text), build_digit_view(text)):
        assert len(view.starts) == len(view.ends) == len(view.text)
        for s, e in zip(view.starts, view.ends, strict=True):
            assert 0 <= s < e <= len(text)
