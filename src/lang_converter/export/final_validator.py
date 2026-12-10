"""Section 15 final pre-export and post-DOCX validation checks."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from docx import Document

from lang_converter.config import ALL_LANGUAGES, LANGUAGE_SPECS, TargetLanguage
from lang_converter.export.docx_exporter import DocxExporter
from lang_converter.models import (
    ApprovalStatus,
    InputFormat,
    PlaceholderOccurrence,
    ValidationStatus,
)
from lang_converter.pipeline.validator import ValidationEngine
from lang_converter.storage import SQLiteStore

_LEFTOVER_TAG_RE = re.compile(r"\[\[W\d{4,}\]\]|\[\[/?FMT_\d+\]\]")


@dataclass
class FinalValidationResult:
    passed: bool
    translation_ok: bool
    dictionary_ok: bool
    grammar_ok: bool
    approval_ok: bool
    docx_ok: bool | None = None
    issues: list[str] = field(default_factory=list)


class FinalValidator:
    """Runs Section 15 mandatory checks before and after file export."""

    def __init__(self, store: SQLiteStore) -> None:
        self.store = store

    def validate_before_export(self, job_id: str) -> FinalValidationResult:
        job = self.store.get_job(job_id)
        if job is None:
            return FinalValidationResult(
                passed=False,
                translation_ok=False,
                dictionary_ok=False,
                grammar_ok=False,
                approval_ok=False,
                issues=[f"Job '{job_id}' not found."],
            )

        segments = self.store.get_segments(job_id)
        translations = self.store.get_translations(job_id)
        occurrences = self.store.get_occurrences(job_id)

        tr_map = {(t.sentence_id, t.language): t for t in translations}
        occ_by_sentence: dict[str, list[PlaceholderOccurrence]] = defaultdict(list)
        for occ in occurrences:
            occ_by_sentence[occ.sentence_id].append(occ)

        issues: list[str] = []
        translation_ok = True
        dictionary_ok = True
        grammar_ok = True
        approval_ok = True

        if not segments:
            return FinalValidationResult(
                passed=False,
                translation_ok=False,
                dictionary_ok=False,
                grammar_ok=False,
                approval_ok=False,
                issues=["No source sentences found."],
            )

        target_langs = job.target_languages or list(ALL_LANGUAGES)
        for seg in segments:
            seg_occs = occ_by_sentence.get(seg.sentence_id, [])
            for lang in target_langs:
                lang_label = LANGUAGE_SPECS[lang].name
                tr = tr_map.get((seg.sentence_id, lang))
                if tr is None:
                    translation_ok = False
                    approval_ok = False
                    issues.append(f"{seg.sentence_id} ({lang_label}): missing translation.")
                    continue

                if not tr.final_text.strip():
                    translation_ok = False
                    issues.append(f"{seg.sentence_id} ({lang_label}): final translation is empty.")

                if tr.validation_status == ValidationStatus.FAIL or tr.errors:
                    translation_ok = False
                    issues.append(
                        f"{seg.sentence_id} ({lang_label}): unresolved validation error."
                    )

                # Dictionary compliance check
                rep_check = ValidationEngine.validate_post_replacement(
                    replaced_text=tr.final_text,
                    occurrences=seg_occs,
                    language=lang,
                )
                if rep_check.status == ValidationStatus.FAIL:
                    dictionary_ok = False
                    issues.extend(
                        f"{seg.sentence_id} ({lang_label}): {err}" for err in rep_check.errors
                    )

                # Grammar/polishing status check (note: human edit may supersede AI polish)
                if tr.approval_status == ApprovalStatus.REJECTED:
                    approval_ok = False
                    issues.append(f"{seg.sentence_id} ({lang_label}): translation was rejected.")
                elif tr.approval_status != ApprovalStatus.APPROVED_FINAL:
                    approval_ok = False
                    issues.append(
                        f"{seg.sentence_id} ({lang_label}): status is {tr.approval_status.value}, not APPROVED_FINAL."
                    )

                if any("modified or dropped protected dictionary value" in w for w in tr.warnings) and not tr.human_edited:
                    grammar_ok = False

        passed = translation_ok and dictionary_ok and grammar_ok and approval_ok
        return FinalValidationResult(
            passed=passed,
            translation_ok=translation_ok,
            dictionary_ok=dictionary_ok,
            grammar_ok=grammar_ok,
            approval_ok=approval_ok,
            docx_ok=None if job.input_format == InputFormat.PLAIN_TEXT else None,
            issues=issues,
        )

    @staticmethod
    def validate_exported_docx(
        *,
        source_copy_path: Path,
        output_paths: dict[TargetLanguage, Path],
        original_filename: str,
        target_languages: list[TargetLanguage] | None = None,
    ) -> tuple[bool, list[str]]:
        """Section 15 DOCX verification: open exported files, verify structure and zero leftover tags."""
        issues: list[str] = []
        langs = target_languages or list(ALL_LANGUAGES)
        expected_names = DocxExporter.expected_filenames(original_filename, langs)

        try:
            src_doc = Document(str(source_copy_path))
            src_para_count = len(src_doc.paragraphs)
            src_table_count = len(src_doc.tables)
        except Exception as exc:
            return False, [f"Failed to reopen source copy for comparison: {exc}"]

        for lang in langs:
            lang_name = LANGUAGE_SPECS[lang].name
            out_path = output_paths.get(lang)
            if out_path is None or not out_path.exists():
                issues.append(f"{lang_name}: exported DOCX file does not exist.")
                continue
            if out_path.name != expected_names[lang]:
                issues.append(
                    f"{lang_name}: expected filename '{expected_names[lang]}', got '{out_path.name}'."
                )

            try:
                doc = Document(str(out_path))
            except Exception as exc:
                issues.append(f"{lang_name}: failed to open exported DOCX ({exc}).")
                continue

            if len(doc.paragraphs) != src_para_count:
                issues.append(
                    f"{lang_name}: paragraph count mismatch ({len(doc.paragraphs)} vs source {src_para_count})."
                )
            if len(doc.tables) != src_table_count:
                issues.append(
                    f"{lang_name}: table count mismatch ({len(doc.tables)} vs source {src_table_count})."
                )

            # Ensure no [[Wxxxx]] or [[FMT_n]] markers remain anywhere in body, tables, headers, footers
            all_texts: list[str] = [p.text for p in doc.paragraphs]
            for tbl in doc.tables:
                for row in tbl.rows:
                    for cell in row.cells:
                        all_texts.extend(p.text for p in cell.paragraphs)
            for sec in doc.sections:
                for hf in (
                    sec.header,
                    sec.first_page_header,
                    sec.even_page_header,
                    sec.footer,
                    sec.first_page_footer,
                    sec.even_page_footer,
                ):
                    if hf is not None:
                        all_texts.extend(p.text for p in hf.paragraphs)

            joined = "\n".join(all_texts)
            leftovers = _LEFTOVER_TAG_RE.findall(joined)
            if leftovers:
                issues.append(
                    f"{lang_name}: leftover internal tags found in DOCX: {', '.join(sorted(set(leftovers)))}."
                )
            if not joined.strip():
                issues.append(f"{lang_name}: exported DOCX contains no readable text.")

        return len(issues) == 0, issues
