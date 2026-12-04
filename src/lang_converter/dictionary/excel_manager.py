"""Central Excel exception dictionary manager (exception_dictionary.xlsx)."""

from __future__ import annotations

import csv
import io
import os
import tempfile
from pathlib import Path

from openpyxl import Workbook, load_workbook

from lang_converter.config import ALL_LANGUAGES, LANGUAGE_SPECS, TargetLanguage
from lang_converter.models import DictionaryEntry, utc_now_iso

DICTIONARY_SHEET = "Dictionary"
INFLECTIONS_SHEET = "Inflection_Rules"

DICTIONARY_HEADERS = [
    "English Word/Phrase",
    "Hindi",
    "Tamil",
    "Malayalam",
    "Telugu",
    "Bengali",
    "Marathi",
]
INFLECTION_HEADERS = ["English Word/Phrase", "Allowed Inflections"]

SAMPLE_ROWS: list[tuple[str, dict[TargetLanguage, str], list[str]]] = [
    (
        "Company",
        {
            TargetLanguage.HINDI: "कंपनी",
            TargetLanguage.TAMIL: "கம்பெனி",
            TargetLanguage.MALAYALAM: "കമ്പനി",
            TargetLanguage.TELUGU: "కంపెనీ",
            TargetLanguage.BENGALI: "কোম্পানি",
            TargetLanguage.MARATHI: "कंपनी",
        },
        [],
    ),
    (
        "Budget",
        {
            TargetLanguage.HINDI: "बजट",
            TargetLanguage.TAMIL: "பட்ஜெட்",
            TargetLanguage.MALAYALAM: "ബജറ്റ്",
            TargetLanguage.TELUGU: "బడ్జెట్",
            TargetLanguage.BENGALI: "बजेट".replace("बजेट", "বাজেট"),
            TargetLanguage.MARATHI: "अर्थसंकल्प",
        },
        [],
    ),
]


class MissingTranslationsError(ValueError):
    """Raised when a dictionary entry is missing one or more target languages."""

    def __init__(self, english_term: str, missing: list[TargetLanguage]) -> None:
        self.english_term = english_term
        self.missing = missing
        names = ", ".join(LANGUAGE_SPECS[lang].name for lang in missing)
        super().__init__(
            f"Dictionary entry '{english_term}' requires all six languages before saving. "
            f"Missing: {names}."
        )


class DuplicateEntryError(ValueError):
    """Raised when adding an English word/phrase that already exists."""

    def __init__(self, english_term: str, existing_entry: DictionaryEntry) -> None:
        self.english_term = english_term
        self.existing_entry = existing_entry
        super().__init__(
            f"'{english_term}' already exists in the dictionary as "
            f"'{existing_entry.english_term}'. Edit the existing record instead."
        )


class DictionaryFormatError(ValueError):
    """Raised when the Excel workbook violates the required 7-column schema."""


def _normalize_key(term: str) -> str:
    return " ".join(term.strip().split()).casefold()


class ExcelDictionaryManager:
    """Persistent CRUD and validation manager for exception_dictionary.xlsx."""

    def __init__(self, xlsx_path: Path) -> None:
        self.xlsx_path = Path(xlsx_path)

    def ensure_workbook(self) -> None:
        """Create exception_dictionary.xlsx with required headers if missing."""
        if self.xlsx_path.exists():
            wb = load_workbook(self.xlsx_path)
            modified = False
            if DICTIONARY_SHEET not in wb.sheetnames:
                ws = wb.create_sheet(DICTIONARY_SHEET, index=0)
                ws.append(DICTIONARY_HEADERS)
                modified = True
            if INFLECTIONS_SHEET not in wb.sheetnames:
                ws_inf = wb.create_sheet(INFLECTIONS_SHEET)
                ws_inf.append(INFLECTION_HEADERS)
                modified = True
            if modified:
                self._save_workbook(wb)
            return

        self.xlsx_path.parent.mkdir(parents=True, exist_ok=True)
        wb = Workbook()
        ws = wb.active
        ws.title = DICTIONARY_SHEET
        ws.append(DICTIONARY_HEADERS)
        ws_inf = wb.create_sheet(INFLECTIONS_SHEET)
        ws_inf.append(INFLECTION_HEADERS)
        self._save_workbook(wb)

    def _save_workbook(self, wb: Workbook) -> None:
        self.xlsx_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self.xlsx_path.parent), prefix=".dict_tmp_", suffix=".xlsx"
        )
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            wb.save(tmp_path)
            os.replace(tmp_path, self.xlsx_path)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

    def load_entries(self, *, strict: bool = True) -> list[DictionaryEntry]:
        """Load and validate all dictionary entries and inflection rules."""
        self.ensure_workbook()
        wb = load_workbook(self.xlsx_path, data_only=True)
        ws = wb[DICTIONARY_SHEET]

        header_row = [str(cell).strip() if cell is not None else "" for cell in next(ws.iter_rows(min_row=1, max_row=1, values_only=True), [])]
        if header_row[: len(DICTIONARY_HEADERS)] != DICTIONARY_HEADERS:
            raise DictionaryFormatError(
                f"Expected columns {DICTIONARY_HEADERS} in '{DICTIONARY_SHEET}', found {header_row}."
            )

        inflections_map: dict[str, list[str]] = {}
        if INFLECTIONS_SHEET in wb.sheetnames:
            ws_inf = wb[INFLECTIONS_SHEET]
            for row in ws_inf.iter_rows(min_row=2, values_only=True):
                if not row or row[0] is None or not str(row[0]).strip():
                    continue
                key = _normalize_key(str(row[0]))
                raw_inf = str(row[1]) if len(row) > 1 and row[1] is not None else ""
                variants = [v.strip() for v in raw_inf.split(",") if v.strip()]
                inflections_map[key] = variants

        entries: list[DictionaryEntry] = []
        seen_keys: set[str] = set()
        for idx, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=1):
            if not row or all(cell is None or not str(cell).strip() for cell in row[:7]):
                continue

            english_term = str(row[0]).strip() if row[0] is not None else ""
            if not english_term:
                if strict:
                    raise DictionaryFormatError(f"Row {idx + 1} is missing 'English Word/Phrase'.")
                continue

            norm_key = _normalize_key(english_term)
            if norm_key in seen_keys and strict:
                raise DictionaryFormatError(
                    f"Duplicate dictionary entry detected for '{english_term}'."
                )
            seen_keys.add(norm_key)

            translations: dict[TargetLanguage, str] = {}
            for col_offset, lang in enumerate(ALL_LANGUAGES, start=1):
                cell_val = row[col_offset] if len(row) > col_offset else None
                translations[lang] = str(cell_val).strip() if cell_val is not None else ""

            entry = DictionaryEntry(
                entry_id=f"D{idx:04d}",
                english_term=english_term,
                translations=translations,
                inflections=inflections_map.get(norm_key, []),
            )
            missing = entry.missing_languages()
            if missing and strict:
                raise MissingTranslationsError(english_term, missing)
            entries.append(entry)

        return entries

    def _validate_entry_inputs(
        self, english_term: str, translations: dict[TargetLanguage, str]
    ) -> tuple[str, dict[TargetLanguage, str]]:
        cleaned_term = " ".join(english_term.strip().split())
        if not cleaned_term:
            raise ValueError("English Word/Phrase cannot be empty.")

        cleaned_translations: dict[TargetLanguage, str] = {}
        missing: list[TargetLanguage] = []
        for lang in ALL_LANGUAGES:
            val = str(translations.get(lang, "")).strip()
            if not val:
                missing.append(lang)
            cleaned_translations[lang] = val

        if missing:
            raise MissingTranslationsError(cleaned_term, missing)
        return cleaned_term, cleaned_translations

    def _write_entries(self, entries: list[DictionaryEntry]) -> None:
        self.ensure_workbook()
        wb = Workbook()
        ws = wb.active
        ws.title = DICTIONARY_SHEET
        ws.append(DICTIONARY_HEADERS)

        ws_inf = wb.create_sheet(INFLECTIONS_SHEET)
        ws_inf.append(INFLECTION_HEADERS)

        for entry in entries:
            ws.append(
                [
                    entry.english_term,
                    *[entry.translations[lang] for lang in ALL_LANGUAGES],
                ]
            )
            if entry.inflections:
                ws_inf.append([entry.english_term, ", ".join(entry.inflections)])

        self._save_workbook(wb)

    def add_entry(
        self,
        english_term: str,
        translations: dict[TargetLanguage, str],
        inflections: list[str] | None = None,
    ) -> DictionaryEntry:
        """Add a new dictionary entry after enforcing all 6 languages and uniqueness."""
        cleaned_term, cleaned_translations = self._validate_entry_inputs(
            english_term, translations
        )
        entries = self.load_entries(strict=False)
        norm_new = _normalize_key(cleaned_term)
        for existing in entries:
            if _normalize_key(existing.english_term) == norm_new:
                raise DuplicateEntryError(cleaned_term, existing)

        cleaned_inflections = list(
            dict.fromkeys(v.strip() for v in (inflections or []) if v and v.strip())
        )
        new_entry = DictionaryEntry(
            entry_id=f"D{len(entries) + 1:04d}",
            english_term=cleaned_term,
            translations=cleaned_translations,
            inflections=cleaned_inflections,
            updated_at=utc_now_iso(),
        )
        entries.append(new_entry)
        self._write_entries(entries)
        return new_entry

    def add_entries_bulk(
        self,
        items: list[tuple[str, dict[TargetLanguage, str], list[str] | None]],
    ) -> tuple[list[DictionaryEntry], list[str]]:
        """Validate and save multiple entries in one atomic workbook write.

        Returns `(created_entries, row_errors)`. Duplicate or incomplete rows are skipped
        and reported in `row_errors` without discarding valid rows.
        """
        entries = self.load_entries(strict=False)
        seen_keys = {_normalize_key(e.english_term) for e in entries}
        created: list[DictionaryEntry] = []
        row_errors: list[str] = []

        for idx, (english_term, translations, inflections) in enumerate(items, start=1):
            try:
                cleaned_term, cleaned_translations = self._validate_entry_inputs(
                    english_term, translations
                )
            except (MissingTranslationsError, ValueError) as exc:
                row_errors.append(f"Row {idx} ({english_term.strip() or 'blank'}): {exc}")
                continue

            norm_key = _normalize_key(cleaned_term)
            if norm_key in seen_keys:
                row_errors.append(
                    f"Row {idx} ('{cleaned_term}'): skipped duplicate English Word/Phrase."
                )
                continue

            seen_keys.add(norm_key)
            cleaned_inflections = list(
                dict.fromkeys(v.strip() for v in (inflections or []) if v and v.strip())
            )
            new_entry = DictionaryEntry(
                entry_id=f"D{len(entries) + 1:04d}",
                english_term=cleaned_term,
                translations=cleaned_translations,
                inflections=cleaned_inflections,
                updated_at=utc_now_iso(),
            )
            entries.append(new_entry)
            created.append(new_entry)

        if created:
            self._write_entries(entries)
        return created, row_errors

    def update_entry(
        self,
        existing_english_term: str,
        new_english_term: str,
        translations: dict[TargetLanguage, str],
        inflections: list[str] | None = None,
    ) -> DictionaryEntry:
        """Edit an existing dictionary entry without creating duplicates."""
        cleaned_term, cleaned_translations = self._validate_entry_inputs(
            new_english_term, translations
        )
        entries = self.load_entries(strict=False)
        target_norm = _normalize_key(existing_english_term)
        new_norm = _normalize_key(cleaned_term)

        target_index: int | None = None
        for idx, entry in enumerate(entries):
            entry_norm = _normalize_key(entry.english_term)
            if entry_norm == target_norm:
                target_index = idx
            elif entry_norm == new_norm:
                raise DuplicateEntryError(cleaned_term, entry)

        if target_index is None:
            raise KeyError(f"Dictionary entry '{existing_english_term}' not found.")

        cleaned_inflections = list(
            dict.fromkeys(v.strip() for v in (inflections or []) if v and v.strip())
        )
        updated = DictionaryEntry(
            entry_id=entries[target_index].entry_id,
            english_term=cleaned_term,
            translations=cleaned_translations,
            inflections=cleaned_inflections,
            updated_at=utc_now_iso(),
        )
        entries[target_index] = updated
        self._write_entries(entries)
        return updated

    def delete_entry(self, english_term: str) -> bool:
        """Delete an entry by English Word/Phrase. Returns True if removed."""
        entries = self.load_entries(strict=False)
        target_norm = _normalize_key(english_term)
        remaining = [e for e in entries if _normalize_key(e.english_term) != target_norm]
        if len(remaining) == len(entries):
            return False
        self._write_entries(remaining)
        return True

    def search_entries(self, query: str) -> list[DictionaryEntry]:
        """Search dictionary entries across English terms, inflections, and translations."""
        q = query.strip().casefold()
        entries = self.load_entries(strict=False)
        if not q:
            return entries
        results: list[DictionaryEntry] = []
        for entry in entries:
            if q in entry.english_term.casefold():
                results.append(entry)
                continue
            if any(q in inf.casefold() for inf in entry.inflections):
                results.append(entry)
                continue
            if any(q in val.casefold() for val in entry.translations.values()):
                results.append(entry)
        return results

    def load_sample_entries(self) -> int:
        """Optionally seed the illustrative sample rows if not already present."""
        added = 0
        for english_term, translations, inflections in SAMPLE_ROWS:
            try:
                self.add_entry(english_term, translations, inflections)
                added += 1
            except DuplicateEntryError:
                continue
        return added

    @staticmethod
    def parse_bulk_spreadsheet(
        file_bytes: bytes, filename: str
    ) -> list[tuple[str, dict[TargetLanguage, str], list[str]]]:
        """Parse an uploaded .csv or .xlsx bulk dictionary file into candidate row tuples."""
        suffix = Path(filename).suffix.lower()
        raw_rows: list[list[str]] = []

        if suffix == ".csv":
            text = file_bytes.decode("utf-8-sig")
            reader = csv.reader(io.StringIO(text))
            raw_rows = [[str(c).strip() for c in row] for row in reader]
        elif suffix == ".xlsx":
            wb = load_workbook(io.BytesIO(file_bytes), data_only=True)
            ws = wb[DICTIONARY_SHEET] if DICTIONARY_SHEET in wb.sheetnames else wb.active
            for row in ws.iter_rows(values_only=True):
                raw_rows.append([str(c).strip() if c is not None else "" for c in row])
        else:
            raise ValueError("Unsupported bulk file format. Upload .xlsx or .csv.")

        if not raw_rows:
            return []

        header = [h.casefold() for h in raw_rows[0]]
        if header and header[0] in {"english word/phrase", "english", "english_term"}:
            data_rows = raw_rows[1:]
        else:
            data_rows = raw_rows

        parsed: list[tuple[str, dict[TargetLanguage, str], list[str]]] = []
        for row in data_rows:
            if not row or all(not c for c in row):
                continue
            eng = row[0] if len(row) > 0 else ""
            translations = {
                lang: (row[idx] if len(row) > idx else "")
                for idx, lang in enumerate(ALL_LANGUAGES, start=1)
            }
            inf_raw = row[7] if len(row) > 7 else ""
            inflections = [v.strip() for v in inf_raw.split(",") if v.strip()]
            parsed.append((eng, translations, inflections))
        return parsed
