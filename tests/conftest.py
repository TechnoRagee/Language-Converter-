"""Shared pytest fixtures for Language Converter tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from lang_converter.config import Settings, TargetLanguage
from lang_converter.dictionary import ExcelDictionaryManager


SAMPLE_TRANSLATIONS_COMPANY = {
    TargetLanguage.HINDI: "कंपनी",
    TargetLanguage.TAMIL: "கம்பெனி",
    TargetLanguage.MALAYALAM: "കമ്പനി",
    TargetLanguage.TELUGU: "కంపెనీ",
    TargetLanguage.BENGALI: "কোম্পানি",
    TargetLanguage.MARATHI: "कंपनी",
}

SAMPLE_TRANSLATIONS_BUDGET = {
    TargetLanguage.HINDI: "बजट",
    TargetLanguage.TAMIL: "பட்ஜெட்",
    TargetLanguage.MALAYALAM: "ബജറ്റ്",
    TargetLanguage.TELUGU: "బడ్జెట్",
    TargetLanguage.BENGALI: "বাজেট",
    TargetLanguage.MARATHI: "अर्थसंकल्प",
}


@pytest.fixture
def tmp_settings(tmp_path: Path) -> Settings:
    return Settings(
        provider="mock",
        model="mock-deterministic-v1",
        dictionary_path=tmp_path / "exception_dictionary.xlsx",
        db_path=tmp_path / "data" / "converter.db",
        jobs_dir=tmp_path / "jobs",
        max_concurrency=4,
        max_attempts=3,
    )


@pytest.fixture
def seeded_dict(tmp_settings: Settings) -> ExcelDictionaryManager:
    mgr = ExcelDictionaryManager(tmp_settings.dictionary_path)
    mgr.add_entry("Company", SAMPLE_TRANSLATIONS_COMPANY)
    mgr.add_entry("Budget", SAMPLE_TRANSLATIONS_BUDGET)
    return mgr
