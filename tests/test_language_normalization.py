"""Tests for the shared Zolai language-code normalization helper.

``ctd`` is the canonical ISO 639-3 code for Tedim (Tedim Zolai / Zomi).
Every other accepted Zolai spelling is an alias that normalizes to ``ctd``;
non-Zolai codes are preserved as-is.
"""
from __future__ import annotations

import pytest

from zolai.shared.utils import LANGUAGE_ALIASES, ZOLAI_LANGUAGE_CODES, normalize_language


@pytest.mark.parametrize(
    "alias",
    ["zolai", "tedim", "ted", "zomi", "zo", "pau", "zom", "ctd"],
)
def test_zolai_aliases_normalize_to_ctd(alias):
    assert normalize_language(alias) == "ctd"


def test_zolai_aliases_are_case_insensitive():
    assert normalize_language("Zolai") == "ctd"
    assert normalize_language("TEDIM") == "ctd"
    assert normalize_language("TedIm") == "ctd"


def test_empty_and_none_fall_back_to_ctd():
    assert normalize_language("") == "ctd"
    assert normalize_language(None) == "ctd"
    assert normalize_language(None, default="en") == "en"


def test_non_zolai_codes_are_preserved():
    assert normalize_language("en") == "en"
    assert normalize_language("my") == "my"
    assert normalize_language("fra") == "fra"


def test_language_aliases_mapping():
    assert LANGUAGE_ALIASES["zolai"] == "ctd"
    assert LANGUAGE_ALIASES["tedim"] == "ctd"
    assert "en" not in LANGUAGE_ALIASES


def test_zolai_language_codes_set():
    assert "zolai" in ZOLAI_LANGUAGE_CODES
    assert "tedim" in ZOLAI_LANGUAGE_CODES
    assert "ctd" in ZOLAI_LANGUAGE_CODES
    assert "en" not in ZOLAI_LANGUAGE_CODES
