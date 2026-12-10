"""Generates Section 16 Processing Reports from actual persisted SQLite state."""

from __future__ import annotations

from lang_converter.config import ALL_LANGUAGES, LANGUAGE_SPECS
from lang_converter.models import (
    ApprovalStatus,
    ErrorReportRow,
    LanguageReportRow,
    ProcessingReport,
    ValidationStatus,
)
from lang_converter.storage import SQLiteStore


class ReportBuilder:
    """Constructs accurate, non-fabricated ProcessingReport instances."""

    def __init__(self, store: SQLiteStore) -> None:
        self.store = store

    def build(
        self,
        job_id: str,
        *,
        formatting_notices: list[str] | None = None,
        export_files: list[str] | None = None,
    ) -> ProcessingReport:
        job = self.store.get_job(job_id)
        if job is None:
            raise KeyError(f"Job '{job_id}' not found.")

        segments = self.store.get_segments(job_id)
        seg_by_id = {s.sentence_id: s for s in segments}
        occurrences = self.store.get_occurrences(job_id)
        translations = self.store.get_translations(job_id)

        distinct_dict_entries = {occ.entry_id for occ in occurrences}

        target_langs = job.target_languages or list(ALL_LANGUAGES)

        # Sentence-level rollup across selected target languages
        sentence_trs: dict[str, list] = {s.sentence_id: [] for s in segments}
        for tr in translations:
            sentence_trs.setdefault(tr.sentence_id, []).append(tr)

        total_translated_sentences = sum(
            1
            for s in segments
            if len(sentence_trs.get(s.sentence_id, [])) >= len(target_langs)
            and all(t.final_text.strip() for t in sentence_trs[s.sentence_id])
        )
        total_failed_sentences = sum(
            1
            for s in segments
            if any(t.validation_status == ValidationStatus.FAIL for t in sentence_trs.get(s.sentence_id, []))
        )
        total_requiring_review = sum(
            1
            for s in segments
            if any(
                t.approval_status != ApprovalStatus.APPROVED_FINAL
                for t in sentence_trs.get(s.sentence_id, [])
            )
        )
        total_approved_sentences = sum(
            1
            for s in segments
            if len(sentence_trs.get(s.sentence_id, [])) >= len(target_langs)
            and all(t.approval_status == ApprovalStatus.APPROVED_FINAL for t in sentence_trs[s.sentence_id])
        )

        # Language-wise report
        language_rows: list[LanguageReportRow] = []
        error_rows: list[ErrorReportRow] = []
        for lang in target_langs:
            spec = LANGUAGE_SPECS[lang]
            lang_trs = [t for t in translations if t.language == lang]
            translated_count = sum(
                1 for t in lang_trs if t.final_text.strip() and t.validation_status != ValidationStatus.FAIL
            )
            failed_count = sum(1 for t in lang_trs if t.validation_status == ValidationStatus.FAIL)
            warning_count = sum(
                1 for t in lang_trs if t.validation_status == ValidationStatus.WARNING or bool(t.warnings)
            )
            approved_count = sum(
                1 for t in lang_trs if t.approval_status == ApprovalStatus.APPROVED_FINAL
            )
            language_rows.append(
                LanguageReportRow(
                    language=lang,
                    language_name=spec.name,
                    code=spec.code.value,
                    translated=translated_count,
                    failed=failed_count,
                    warnings=warning_count,
                    human_approved=approved_count,
                )
            )

            for t in lang_trs:
                if t.validation_status == ValidationStatus.FAIL or t.errors:
                    seg = seg_by_id.get(t.sentence_id)
                    error_rows.append(
                        ErrorReportRow(
                            sentence_id=t.sentence_id,
                            original_english=seg.raw_text if seg else "",
                            target_language=lang,
                            error_description="; ".join(t.errors) or "Validation failed.",
                            attempts=len(t.attempts),
                            current_status=f"{t.validation_status.value} / {t.approval_status.value}",
                            suggested_action="Edit manually in Human Review or trigger single-cell retranslation.",
                        )
                    )

        combined_notices = list(dict.fromkeys([*job.docx_warnings, *(formatting_notices or [])]))

        return ProcessingReport(
            job_id=job.job_id,
            original_filename=job.source_name,
            input_format=job.input_format,
            total_paragraphs=job.total_paragraphs,
            total_sentences=len(segments),
            total_dictionary_matches=len(distinct_dict_entries),
            total_protected_occurrences=len(occurrences),
            total_translated_sentences=total_translated_sentences,
            total_failed_sentences=total_failed_sentences,
            total_sentences_requiring_review=total_requiring_review,
            total_approved_sentences=total_approved_sentences,
            processing_status=job.status,
            language_rows=language_rows,
            error_rows=error_rows,
            formatting_notices=combined_notices,
            export_files=export_files or [],
        )

    @staticmethod
    def to_markdown(report: ProcessingReport) -> str:
        """Format ProcessingReport as a clean Markdown document matching Section 16."""
        lines = [
            f"# Processing Report — {report.original_filename}",
            "",
            "## General Information",
            f"- **Job ID**: `{report.job_id}`",
            f"- **Original filename**: `{report.original_filename}`",
            f"- **Input format**: `{report.input_format.value}`",
            f"- **Total paragraphs**: {report.total_paragraphs}",
            f"- **Total sentences**: {report.total_sentences}",
            f"- **Total dictionary matches (unique entries)**: {report.total_dictionary_matches}",
            f"- **Total protected occurrences**: {report.total_protected_occurrences}",
            f"- **Total translated sentences (all 6 languages)**: {report.total_translated_sentences}",
            f"- **Total failed sentences**: {report.total_failed_sentences}",
            f"- **Total sentences requiring review**: {report.total_sentences_requiring_review}",
            f"- **Total approved sentences**: {report.total_approved_sentences}",
            f"- **Processing status**: `{report.processing_status.value}`",
            "",
            "## Language-wise Report",
            "| Language | Code | Translated | Failed | Warnings | Human Approved |",
            "|---|---|---:|---:|---:|---:|",
        ]
        for row in report.language_rows:
            lines.append(
                f"| {row.language_name} | {row.code} | {row.translated} | {row.failed} | "
                f"{row.warnings} | {row.human_approved} |"
            )

        lines.append("")
        lines.append("## Error Report")
        if not report.error_rows:
            lines.append("No failed sentences.")
        else:
            for err in report.error_rows:
                lines.extend(
                    [
                        f"- **{err.sentence_id} ({LANGUAGE_SPECS[err.target_language].name})**: {err.error_description}",
                        f"  - Original English: {err.original_english}",
                        f"  - Attempts: {err.attempts} | Status: `{err.current_status}`",
                        f"  - Suggested Action: {err.suggested_action}",
                    ]
                )

        if report.formatting_notices:
            lines.append("")
            lines.append("## Formatting & Structural Notices")
            for notice in report.formatting_notices:
                lines.append(f"- {notice}")

        if report.export_files:
            lines.append("")
            lines.append("## Generated Output Files")
            for f in report.export_files:
                lines.append(f"- `{f}`")

        return "\n".join(lines)
