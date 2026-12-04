"""Tests for DictionaryAssistant (Hindi suggestions + 6-language auto-fill)."""

from __future__ import annotations

from pathlib import Path

from lang_converter.config import ALL_LANGUAGES, TargetLanguage
from lang_converter.dictionary import DictionaryAssistant, ExcelDictionaryManager
from lang_converter.providers import FallbackProvider, MockProvider


class _QuotaExhaustedProvider:
    name = "gemini"
    model = "gemini-3.5-flash-lite"

    async def generate_json(self, **kwargs) -> dict:
        raise RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded.")


async def test_suggest_hindi_deduplicates_and_includes_english_keep() -> None:
    assistant = DictionaryAssistant(MockProvider())
    suggestions = await assistant.suggest_hindi("map", max_suggestions=10)

    hindi_values = [s.hindi for s in suggestions]
    assert "नक्शा" in hindi_values
    assert "मानचित्र" in hindi_values
    assert "मैप" in hindi_values
    assert "map" in hindi_values
    assert len(hindi_values) == len(set(v.casefold() for v in hindi_values))


async def test_generate_all_six_languages_populates_and_saves_to_excel(tmp_path: Path) -> None:
    assistant = DictionaryAssistant(MockProvider())
    translations = await assistant.generate_all_six_languages(
        english_term="map",
        selected_hindi="नक्शा",
        kind="native",
        gloss="common geographic map",
    )

    assert set(translations.keys()) == set(ALL_LANGUAGES)
    assert translations[TargetLanguage.HINDI] == "नक्शा"
    assert translations[TargetLanguage.TAMIL] == "வரைபடம்"
    assert translations[TargetLanguage.MALAYALAM] == "ഭൂപടம்"
    assert translations[TargetLanguage.TELUGU] == "పటం"
    assert translations[TargetLanguage.BENGALI] == "মানচিত্র"
    assert translations[TargetLanguage.MARATHI] == "नकाशा"

    mgr = ExcelDictionaryManager(tmp_path / "exception_dictionary.xlsx")
    entry = mgr.add_entry("map", translations, inflections=["maps"])
    loaded = mgr.load_entries()
    assert len(loaded) == 1
    assert loaded[0].entry_id == entry.entry_id
    assert loaded[0].translations[TargetLanguage.HINDI] == "नक्शा"


async def test_dictionary_assistant_fails_over_on_primary_quota_exhaustion() -> None:
    wrapper = FallbackProvider(
        primary=_QuotaExhaustedProvider(),
        fallback=MockProvider(model="qwen3.5:cloud"),
    )
    assistant = DictionaryAssistant(wrapper)
    suggestions = await assistant.suggest_hindi("map")
    assert wrapper.switched is True
    assert any(s.hindi == "नक्शा" for s in suggestions)

    six = await assistant.generate_all_six_languages(
        english_term="map",
        selected_hindi="map",
        kind="english_keep",
    )
    assert all(val == "map" for val in six.values())


async def test_bulk_hindi_suggestions_and_six_language_fill(tmp_path: Path) -> None:
    assistant = DictionaryAssistant(MockProvider())
    sug_map, sug_errs = await assistant.suggest_hindi_bulk(["map", "company", "map"])
    assert sug_errs == {}
    assert list(sug_map.keys()) == ["map", "company"]

    selections = [
        (term, sugs[0].hindi, sugs[0].kind, sugs[0].gloss)
        for term, sugs in sug_map.items()
    ]
    six_map, six_errs = await assistant.generate_all_six_bulk(selections)
    assert six_errs == {}
    assert set(six_map.keys()) == {"map", "company"}

    mgr = ExcelDictionaryManager(tmp_path / "exception_dictionary.xlsx")
    created, row_errs = mgr.add_entries_bulk(
        [(term, langs, []) for term, langs in six_map.items()]
    )
    assert row_errs == []
    assert len(created) == 2
