"""Tests for deterministic dictionary matching and unique placeholder tagging."""

from __future__ import annotations

from pathlib import Path

from lang_converter.config import TargetLanguage
from lang_converter.dictionary import (
    DictionaryMatcher,
    ExcelDictionaryManager,
    PlaceholderReplacer,
    PlaceholderTagger,
)
from lang_converter.models import LocationMetadata
from tests.conftest import SAMPLE_TRANSLATIONS_BUDGET, SAMPLE_TRANSLATIONS_COMPANY


def _make_entry_dict(tmp_path: Path) -> ExcelDictionaryManager:
    mgr = ExcelDictionaryManager(tmp_path / "exception_dictionary.xlsx")
    mgr.add_entry("Company", SAMPLE_TRANSLATIONS_COMPANY)
    mgr.add_entry("Budget", SAMPLE_TRANSLATIONS_BUDGET)
    mgr.add_entry(
        "Annual Budget",
        {lang: f"Annual_{val}" for lang, val in SAMPLE_TRANSLATIONS_BUDGET.items()},
    )
    mgr.add_entry(
        "Car",
        {lang: f"Car_{lang.value}" for lang in TargetLanguage},
    )
    return mgr


def test_longest_phrase_first_and_no_substring_or_unconfigured_plural(tmp_path: Path) -> None:
    mgr = _make_entry_dict(tmp_path)
    matcher = DictionaryMatcher(mgr.load_entries())

    text = "Careful planning for our company's Annual Budget, budget, and companies."
    matches = matcher.find_matches(text)
    matched_texts = [m.matched_text for m in matches]

    # "Careful" must not match "Car"; "companies" must not match unconfigured plural of "Company"
    assert matched_texts == ["company", "Annual Budget", "budget"]
    assert matches[1].entry.english_term == "Annual Budget"
    assert matches[2].entry.english_term == "Budget"


def test_configured_inflection_matches_explicitly(tmp_path: Path) -> None:
    mgr = ExcelDictionaryManager(tmp_path / "exception_dictionary.xlsx")
    mgr.add_entry("Company", SAMPLE_TRANSLATIONS_COMPANY, inflections=["Companies"])
    matcher = DictionaryMatcher(mgr.load_entries())

    matches = matcher.find_matches("Our company works with partner companies.")
    assert [m.matched_text for m in matches] == ["company", "companies"]


def test_unique_placeholders_for_repeated_words_and_replacement(tmp_path: Path) -> None:
    mgr = _make_entry_dict(tmp_path)
    matcher = DictionaryMatcher(mgr.load_entries())
    tagger = PlaceholderTagger()

    raw = "Our company supports another company with a budget."
    protected, occs, warns = tagger.tag_sentence(
        sentence_id="S001",
        raw_text=raw,
        tagged_text=raw,
        location=LocationMetadata(),
        matcher=matcher,
    )
    assert warns == []
    assert protected == "Our [[W0001]] supports another [[W0002]] with a [[W0003]]."
    assert [o.placeholder_id for o in occs] == ["W0001", "W0002", "W0003"]

    replaced, audit = PlaceholderReplacer.replace(protected, occs, TargetLanguage.HINDI)
    assert replaced == "Our कंपनी supports another कंपनी with a बजट."
    assert len(audit) == 3
