"""Tests for ExcelDictionaryManager (Section 4 rules)."""

from __future__ import annotations

from pathlib import Path

import pytest
from openpyxl import load_workbook

from lang_converter.config import TargetLanguage
from lang_converter.dictionary import (
    DuplicateEntryError,
    ExcelDictionaryManager,
    MissingTranslationsError,
)
from lang_converter.dictionary.excel_manager import DICTIONARY_HEADERS, DICTIONARY_SHEET
from tests.conftest import SAMPLE_TRANSLATIONS_COMPANY


def test_workbook_created_with_exact_7_headers(tmp_path: Path) -> None:
    xlsx = tmp_path / "exception_dictionary.xlsx"
    mgr = ExcelDictionaryManager(xlsx)
    entries = mgr.load_entries()
    assert entries == []
    wb = load_workbook(xlsx)
    ws = wb[DICTIONARY_SHEET]
    headers = [cell for cell in next(ws.iter_rows(min_row=1, max_row=1, values_only=True))]
    assert headers == DICTIONARY_HEADERS


def test_missing_language_rejected(tmp_path: Path) -> None:
    mgr = ExcelDictionaryManager(tmp_path / "exception_dictionary.xlsx")
    incomplete = dict(SAMPLE_TRANSLATIONS_COMPANY)
    incomplete[TargetLanguage.BENGALI] = ""
    with pytest.raises(MissingTranslationsError) as exc_info:
        mgr.add_entry("Company", incomplete)
    assert TargetLanguage.BENGALI in exc_info.value.missing


def test_explicit_english_spelling_accepted(tmp_path: Path) -> None:
    mgr = ExcelDictionaryManager(tmp_path / "exception_dictionary.xlsx")
    translations = dict(SAMPLE_TRANSLATIONS_COMPANY)
    translations[TargetLanguage.TAMIL] = "Company"
    entry = mgr.add_entry("Company", translations)
    assert entry.translations[TargetLanguage.TAMIL] == "Company"


def test_duplicate_prevention_and_update_delete(tmp_path: Path) -> None:
    mgr = ExcelDictionaryManager(tmp_path / "exception_dictionary.xlsx")
    mgr.add_entry("Company", SAMPLE_TRANSLATIONS_COMPANY, inflections=["Companies"])

    with pytest.raises(DuplicateEntryError):
        mgr.add_entry("  company ", SAMPLE_TRANSLATIONS_COMPANY)

    updated_map = dict(SAMPLE_TRANSLATIONS_COMPANY)
    updated_map[TargetLanguage.HINDI] = "Company"
    updated = mgr.update_entry("company", "Company", updated_map, inflections=["Companies", "Company's"])
    assert updated.translations[TargetLanguage.HINDI] == "Company"
    assert updated.inflections == ["Companies", "Company's"]

    assert len(mgr.search_entries("Companies")) == 1
    assert mgr.delete_entry("COMPANY") is True
    assert mgr.load_entries() == []


def test_bulk_add_and_csv_parse_enforces_six_languages_and_dedup(tmp_path: Path) -> None:
    mgr = ExcelDictionaryManager(tmp_path / "exception_dictionary.xlsx")
    mgr.add_entry("Company", SAMPLE_TRANSLATIONS_COMPANY)

    csv_bytes = (
        "English Word/Phrase,Hindi,Tamil,Malayalam,Telugu,Bengali,Marathi,Allowed Inflections\n"
        "Company,कंपनी,கம்பெனி,കമ്പനി,కంపెనీ,কোম্পানি,कंपनी,\n"
        "Map,नक्शा,வரைபடம்,ഭൂപടம்,పటం,মানচিত্র,नकाशा,\"maps, mapped\"\n"
        "Incomplete,अधूरा,,,,,\n"
        "Map,नक्शा,வரைபடம்,ഭൂപടம்,పటం,মানচিত্র,नकाशा,\n"
    ).encode("utf-8")

    parsed = mgr.parse_bulk_spreadsheet(csv_bytes, "bulk.csv")
    assert len(parsed) == 4
    created, errs = mgr.add_entries_bulk(parsed)
    assert len(created) == 1
    assert created[0].english_term == "Map"
    assert created[0].inflections == ["maps", "mapped"]
    assert len(errs) == 3  # 1 existing duplicate + 1 missing langs + 1 in-batch duplicate
    assert len(mgr.load_entries()) == 2
