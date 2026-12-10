"""Mandatory Human Review and Approval manager (Stage 7)."""

from __future__ import annotations

from collections import defaultdict

from lang_converter.config import ALL_LANGUAGES, LANGUAGE_SPECS, TargetLanguage
from lang_converter.models import (
    ApprovalStatus,
    JobStatus,
    PlaceholderOccurrence,
    SentenceTranslation,
    ValidationStatus,
)
from lang_converter.pipeline.validator import ValidationEngine
from lang_converter.storage import SQLiteStore


class ReviewGateError(RuntimeError):
    """Raised when attempting an action blocked by mandatory validation/approval rules."""


class ReviewManager:
    """Enforces human approval, edit revalidation, bulk approvals, and export gating."""

    def __init__(self, store: SQLiteStore) -> None:
        self.store = store

    def _occurrences_for(self, job_id: str, sentence_id: str) -> list[PlaceholderOccurrence]:
        return [
            occ for occ in self.store.get_occurrences(job_id) if occ.sentence_id == sentence_id
        ]

    @staticmethod
    def _has_protected_conflict(tr: SentenceTranslation, occurrences: list[PlaceholderOccurrence]) -> bool:
        check = ValidationEngine.validate_human_edit(
            edited_text=tr.final_text,
            occurrences=occurrences,
            language=tr.language,
        )
        return check.status != ValidationStatus.PASS

    def edit_cell(
        self,
        *,
        job_id: str,
        sentence_id: str,
        language: TargetLanguage,
        new_text: str,
    ) -> SentenceTranslation:
        """Save a human edit and immediately revalidate against dictionary protection."""
        tr = self.store.get_translation(job_id, sentence_id, language)
        if tr is None:
            raise KeyError(f"Translation not found for ({sentence_id}, {language.value}).")

        occurrences = self._occurrences_for(job_id, sentence_id)
        seg = next((s for s in self.store.get_segments(job_id) if s.sentence_id == sentence_id), None)
        cleaned = new_text.strip()
        check = ValidationEngine.validate_human_edit(
            edited_text=cleaned,
            occurrences=occurrences,
            language=language,
            source_text=seg.raw_text if seg else None,
        )

        tr.final_text = cleaned
        tr.human_edited = True
        tr.errors = list(check.errors)
        tr.warnings = list(check.warnings)

        if check.status == ValidationStatus.FAIL:
            tr.validation_status = ValidationStatus.FAIL
            tr.approval_status = ApprovalStatus.NEEDS_REVIEW
        elif check.status == ValidationStatus.WARNING:
            tr.validation_status = ValidationStatus.WARNING
            tr.approval_status = ApprovalStatus.NEEDS_REVIEW
        else:
            tr.validation_status = ValidationStatus.PENDING_REVIEW
            tr.approval_status = ApprovalStatus.HUMAN_EDITED

        self.store.upsert_translation(job_id, tr)
        self.store.log_audit_event(
            job_id,
            "HUMAN_EDIT",
            "human_reviewer",
            {
                "sentence_id": sentence_id,
                "language": language.value,
                "validation_status": tr.validation_status.value,
            },
        )
        return tr

    def approve_cell(
        self,
        *,
        job_id: str,
        sentence_id: str,
        language: TargetLanguage,
    ) -> SentenceTranslation:
        """Approve a single `(sentence_id, language)` translation as APPROVED_FINAL."""
        tr = self.store.get_translation(job_id, sentence_id, language)
        if tr is None:
            raise KeyError(f"Translation not found for ({sentence_id}, {language.value}).")

        occurrences = self._occurrences_for(job_id, sentence_id)
        edit_check = ValidationEngine.validate_human_edit(
            edited_text=tr.final_text,
            occurrences=occurrences,
            language=language,
        )
        if edit_check.status == ValidationStatus.FAIL:
            raise ReviewGateError(
                f"Cannot approve {sentence_id} ({language.value}): " + "; ".join(edit_check.errors)
            )
        if edit_check.status == ValidationStatus.WARNING:
            raise ReviewGateError(
                f"Cannot approve {sentence_id} ({language.value}) until protected dictionary conflict is resolved: "
                + "; ".join(edit_check.warnings)
            )

        tr.validation_status = ValidationStatus.PASS
        tr.approval_status = ApprovalStatus.APPROVED_FINAL
        tr.errors = []
        self.store.upsert_translation(job_id, tr)
        self.store.log_audit_event(
            job_id,
            "CELL_APPROVED",
            "human_reviewer",
            {"sentence_id": sentence_id, "language": language.value},
        )
        self._sync_job_approval_status(job_id)
        return tr

    def reject_cell(
        self,
        *,
        job_id: str,
        sentence_id: str,
        language: TargetLanguage,
        reason: str = "Rejected by human reviewer.",
    ) -> SentenceTranslation:
        """Mark a translation as REJECTED so it cannot be exported."""
        tr = self.store.get_translation(job_id, sentence_id, language)
        if tr is None:
            raise KeyError(f"Translation not found for ({sentence_id}, {language.value}).")

        tr.approval_status = ApprovalStatus.REJECTED
        if reason.strip():
            tr.warnings = list(dict.fromkeys([*tr.warnings, reason.strip()]))
        self.store.upsert_translation(job_id, tr)
        self.store.log_audit_event(
            job_id,
            "CELL_REJECTED",
            "human_reviewer",
            {"sentence_id": sentence_id, "language": language.value},
        )
        self._sync_job_approval_status(job_id)
        return tr

    def approve_all_unflagged(self, job_id: str, *, actor: str = "human_reviewer") -> int:
        """Bulk-approve every sentence-language item that passes all checks with zero warnings."""
        translations = self.store.get_translations(job_id)
        seg_by_id = {s.sentence_id: s for s in self.store.get_segments(job_id)}
        occ_by_sentence: dict[str, list[PlaceholderOccurrence]] = defaultdict(list)
        for occ in self.store.get_occurrences(job_id):
            occ_by_sentence[occ.sentence_id].append(occ)

        approved_count = 0
        dirty: list[SentenceTranslation] = []
        for tr in translations:
            if tr.approval_status in {ApprovalStatus.APPROVED_FINAL, ApprovalStatus.REJECTED}:
                continue
            if tr.validation_status in {ValidationStatus.FAIL, ValidationStatus.WARNING}:
                continue
            if tr.errors or tr.warnings:
                continue

            seg = seg_by_id.get(tr.sentence_id)
            check = ValidationEngine.validate_human_edit(
                edited_text=tr.final_text,
                occurrences=occ_by_sentence.get(tr.sentence_id, []),
                language=tr.language,
                source_text=seg.raw_text if seg else None,
            )
            if check.status != ValidationStatus.PASS:
                if check.warnings:
                    tr.warnings = list(dict.fromkeys([*tr.warnings, *check.warnings]))
                    tr.validation_status = ValidationStatus.WARNING
                    tr.approval_status = ApprovalStatus.NEEDS_REVIEW
                    dirty.append(tr)
                continue

            tr.validation_status = ValidationStatus.PASS
            tr.approval_status = ApprovalStatus.APPROVED_FINAL
            dirty.append(tr)
            approved_count += 1

        self.store.upsert_translations_bulk(job_id, dirty)

        self.store.log_audit_event(
            job_id,
            "BULK_APPROVE_UNFLAGGED",
            actor,
            {"approved_count": approved_count},
        )
        self._sync_job_approval_status(job_id)
        return approved_count

    def auto_approve_verified(
        self, job_id: str, *, actor: str = "auto_validator"
    ) -> tuple[int, int]:
        """Auto-approve every line that passes dictionary, placeholder, and completeness checks.

        Lines with provider-skipped optional polishing are approved if the retained
        pre-polish draft passes all dictionary and full-translation completeness checks.
        Lines with errors, polishing rollbacks, uncertainty flags, or untranslated words
        remain flagged for human review.
        Returns `(newly_approved_count, remaining_unapproved_count)`.
        """
        translations = self.store.get_translations(job_id)
        seg_by_id = {s.sentence_id: s for s in self.store.get_segments(job_id)}
        occ_by_sentence: dict[str, list[PlaceholderOccurrence]] = defaultdict(list)
        for occ in self.store.get_occurrences(job_id):
            occ_by_sentence[occ.sentence_id].append(occ)

        blocking_warning_markers = (
            "rejected",
            "uncertainty",
            "altered",
            "diverged",
            "unconverted",
            "untranslated",
            "incomplete",
            "format",
        )

        approved_count = 0
        dirty: list[SentenceTranslation] = []
        for tr in translations:
            if tr.approval_status == ApprovalStatus.APPROVED_FINAL:
                continue
            if tr.approval_status == ApprovalStatus.REJECTED:
                continue
            if tr.validation_status == ValidationStatus.FAIL or tr.errors:
                continue

            has_blocking_warning = any(
                any(marker in w.lower() for marker in blocking_warning_markers)
                for w in tr.warnings
            )
            if has_blocking_warning:
                continue

            seg = seg_by_id.get(tr.sentence_id)
            check = ValidationEngine.validate_human_edit(
                edited_text=tr.final_text,
                occurrences=occ_by_sentence.get(tr.sentence_id, []),
                language=tr.language,
                source_text=seg.raw_text if seg else None,
            )
            if check.status != ValidationStatus.PASS:
                if check.errors or check.warnings:
                    tr.errors = list(dict.fromkeys([*tr.errors, *check.errors]))
                    tr.warnings = list(dict.fromkeys([*tr.warnings, *check.warnings]))
                    tr.validation_status = (
                        ValidationStatus.FAIL if check.errors else ValidationStatus.WARNING
                    )
                    tr.approval_status = ApprovalStatus.NEEDS_REVIEW
                    dirty.append(tr)
                continue

            tr.validation_status = ValidationStatus.PASS
            tr.approval_status = ApprovalStatus.APPROVED_FINAL
            tr.warnings = []
            dirty.append(tr)
            approved_count += 1

        self.store.upsert_translations_bulk(job_id, dirty)

        self.store.log_audit_event(
            job_id,
            "AUTO_APPROVE_VERIFIED",
            actor,
            {"approved_count": approved_count},
        )
        self._sync_job_approval_status(job_id)

        updated_translations = self.store.get_translations(job_id)
        remaining = sum(
            1 for t in updated_translations if t.approval_status != ApprovalStatus.APPROVED_FINAL
        )
        return approved_count, remaining

    def approve_document(self, job_id: str) -> None:
        """Mark the complete document APPROVED if every required item is resolved."""
        ok, reasons = self.can_export(job_id)
        if not ok:
            raise ReviewGateError(
                "Document cannot receive final approval yet:\n- " + "\n- ".join(reasons[:10])
            )
        job = self.store.get_job(job_id)
        if job is not None:
            job.status = JobStatus.APPROVED
            self.store.save_job(job)
            self.store.log_audit_event(job_id, "DOCUMENT_APPROVED", "human_reviewer")

    def can_export(self, job_id: str) -> tuple[bool, list[str]]:
        """Return `(allowed, blocking_reasons)` for final export."""
        job = self.store.get_job(job_id)
        target_langs = (job.target_languages if job and job.target_languages else list(ALL_LANGUAGES))
        segments = self.store.get_segments(job_id)
        if not segments:
            return False, ["Job has no source segments."]

        translations = self.store.get_translations(job_id)
        tr_map = {(t.sentence_id, t.language): t for t in translations}
        occ_by_sentence: dict[str, list[PlaceholderOccurrence]] = defaultdict(list)
        for occ in self.store.get_occurrences(job_id):
            occ_by_sentence[occ.sentence_id].append(occ)

        reasons: list[str] = []
        for seg in segments:
            for lang in target_langs:
                tr = tr_map.get((seg.sentence_id, lang))
                lang_name = LANGUAGE_SPECS[lang].name
                if tr is None:
                    reasons.append(f"{seg.sentence_id} ({lang_name}): missing translation.")
                    continue
                if tr.validation_status == ValidationStatus.FAIL or tr.errors:
                    reasons.append(
                        f"{seg.sentence_id} ({lang_name}): failed validation ({'; '.join(tr.errors)})."
                    )
                    continue
                if tr.approval_status != ApprovalStatus.APPROVED_FINAL:
                    reasons.append(
                        f"{seg.sentence_id} ({lang_name}): status is {tr.approval_status.value}, requires APPROVED_FINAL."
                    )
                    continue
                check = ValidationEngine.validate_human_edit(
                    edited_text=tr.final_text,
                    occurrences=occ_by_sentence.get(seg.sentence_id, []),
                    language=lang,
                )
                if check.status != ValidationStatus.PASS:
                    reasons.append(
                        f"{seg.sentence_id} ({lang_name}): protected-term check failed ({'; '.join(check.errors + check.warnings)})."
                    )

        return len(reasons) == 0, reasons

    def _sync_job_approval_status(self, job_id: str) -> None:
        ok, _ = self.can_export(job_id)
        job = self.store.get_job(job_id)
        if job is None:
            return
        if ok and job.status != JobStatus.EXPORTED:
            job.status = JobStatus.APPROVED
        elif not ok and job.status == JobStatus.APPROVED:
            job.status = JobStatus.IN_REVIEW
        self.store.save_job(job)
