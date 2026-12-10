"""Pydantic v2 domain models for the Multilingual Language Converter pipeline."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field

from lang_converter.config import ALL_LANGUAGES, TargetLanguage


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp string."""
    return datetime.now(UTC).isoformat()


class InputFormat(StrEnum):
    PLAIN_TEXT = "plain_text"
    DOCX = "docx"


class ValidationStatus(StrEnum):
    PASS = "PASS"
    WARNING = "WARNING"
    FAIL = "FAIL"
    PENDING_REVIEW = "PENDING_REVIEW"


class ApprovalStatus(StrEnum):
    AI_DRAFT = "AI_DRAFT"
    AI_POLISHED = "AI_POLISHED"
    HUMAN_EDITED = "HUMAN_EDITED"
    APPROVED_FINAL = "APPROVED_FINAL"
    REJECTED = "REJECTED"
    NEEDS_REVIEW = "NEEDS_REVIEW"


class JobStatus(StrEnum):
    INGESTED = "INGESTED"
    TRANSLATED = "TRANSLATED"
    IN_REVIEW = "IN_REVIEW"
    APPROVED = "APPROVED"
    EXPORTED = "EXPORTED"
    FAILED = "FAILED"


class DictionaryEntry(BaseModel):
    """One row from exception_dictionary.xlsx plus optional explicit inflections."""

    entry_id: str
    english_term: str
    translations: dict[TargetLanguage, str]
    inflections: list[str] = Field(default_factory=list)
    updated_at: str = Field(default_factory=utc_now_iso)

    def missing_languages(self) -> list[TargetLanguage]:
        """Return target languages whose replacement value is empty or missing."""
        missing: list[TargetLanguage] = []
        for lang in ALL_LANGUAGES:
            val = self.translations.get(lang, "")
            if not isinstance(val, str) or not val.strip():
                missing.append(lang)
        return missing


class RunSpan(BaseModel):
    """Inline formatting span inside a DOCX paragraph or table cell."""

    span_id: str
    text: str
    bold: bool | None = None
    italic: bool | None = None
    underline: bool | None = None
    font_name: str | None = None
    font_size_pt: float | None = None
    color_rgb: str | None = None
    hyperlink_url: str | None = None


class LocationMetadata(BaseModel):
    """Exact structural origin of a block or sentence within a DOCX or text input."""

    container_type: Literal[
        "plain_text",
        "paragraph",
        "heading",
        "table_cell",
        "list_item",
        "header",
        "footer",
    ] = "plain_text"
    block_index: int = 0
    paragraph_index: int | None = None
    table_index: int | None = None
    row_index: int | None = None
    col_index: int | None = None
    section_index: int | None = None
    header_footer_kind: str | None = None
    style_name: str | None = None
    alignment: str | None = None
    is_list_item: bool = False
    has_mixed_runs: bool = False
    has_page_break: bool = False
    unsupported_elements: list[str] = Field(default_factory=list)


class SourceBlock(BaseModel):
    """A paragraph, heading, list item, table cell, header, or footer block."""

    block_id: str
    order_index: int
    raw_text: str
    tagged_text: str
    location: LocationMetadata
    run_spans: list[RunSpan] = Field(default_factory=list)
    sentence_ids: list[str] = Field(default_factory=list)


class SourceSegment(BaseModel):
    """One segmented sentence (S001, S002, ...) linked to its source block."""

    sentence_id: str
    block_id: str
    order_index: int
    raw_text: str
    tagged_text: str
    protected_text: str
    location: LocationMetadata
    expected_placeholders: list[str] = Field(default_factory=list)
    expected_format_tags: list[str] = Field(default_factory=list)
    run_spans: list[RunSpan] = Field(default_factory=list)


class PlaceholderOccurrence(BaseModel):
    """Auditable mapping for one unique [[Wxxxx]] dictionary occurrence."""

    placeholder_id: str
    entry_id: str
    sentence_id: str
    matched_text: str
    english_term: str
    start_char: int
    end_char: int
    location: LocationMetadata
    replacements: dict[TargetLanguage, str]


class AttemptRecord(BaseModel):
    """Single translation or polishing execution attempt record."""

    attempt_number: int
    stage: Literal["translation", "polishing"]
    output_text: str
    validation_status: ValidationStatus
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    timestamp: str = Field(default_factory=utc_now_iso)


class PolishResult(BaseModel):
    """Structured response from grammar polishing."""

    polished_text: str
    meaning_preserved: bool = True
    uncertainty_flag: bool = False
    grammar_notes: str = ""


class SentenceTranslation(BaseModel):
    """Per-(sentence_id, language) translation lifecycle record."""

    sentence_id: str
    language: TargetLanguage
    intermediate_draft: str = ""
    replaced_draft: str = ""
    polished_draft: str = ""
    final_text: str = ""
    validation_status: ValidationStatus = ValidationStatus.PENDING_REVIEW
    approval_status: ApprovalStatus = ApprovalStatus.AI_DRAFT
    attempts: list[AttemptRecord] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    polishing_notes: str = ""
    human_edited: bool = False
    updated_at: str = Field(default_factory=utc_now_iso)


class JobRecord(BaseModel):
    """Top-level persistent translation job."""

    job_id: str
    source_name: str
    input_format: InputFormat
    source_copy_path: str | None = None
    provider: str
    model: str
    target_languages: list[TargetLanguage] = Field(default_factory=lambda: list(ALL_LANGUAGES))
    status: JobStatus = JobStatus.INGESTED
    docx_warnings: list[str] = Field(default_factory=list)
    total_paragraphs: int = 0
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


class ValidationCheckResult(BaseModel):
    """Result returned by deterministic validation checks."""

    status: ValidationStatus
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class LanguageReportRow(BaseModel):
    """Per-language summary counts for the Processing Report."""

    language: TargetLanguage
    language_name: str
    code: str
    translated: int
    failed: int
    warnings: int
    human_approved: int


class ErrorReportRow(BaseModel):
    """Per-error/flagged item detail for the Processing Report."""

    sentence_id: str
    original_english: str
    target_language: TargetLanguage
    error_description: str
    attempts: int
    current_status: str
    suggested_action: str


class ProcessingReport(BaseModel):
    """Section 16 complete Processing Report."""

    job_id: str
    original_filename: str
    input_format: InputFormat
    total_paragraphs: int
    total_sentences: int
    total_dictionary_matches: int
    total_protected_occurrences: int
    total_translated_sentences: int
    total_failed_sentences: int
    total_sentences_requiring_review: int
    total_approved_sentences: int
    processing_status: JobStatus
    language_rows: list[LanguageReportRow] = Field(default_factory=list)
    error_rows: list[ErrorReportRow] = Field(default_factory=list)
    formatting_notices: list[str] = Field(default_factory=list)
    export_files: list[str] = Field(default_factory=list)
