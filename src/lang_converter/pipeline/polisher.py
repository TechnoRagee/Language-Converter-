"""Stage 6 grammar polishing engine with batching and strict protection rollback."""

from __future__ import annotations

import asyncio
import logging

from lang_converter.config import ALL_LANGUAGES, TargetLanguage
from lang_converter.models import (
    ApprovalStatus,
    AttemptRecord,
    PlaceholderOccurrence,
    PolishResult,
    SentenceTranslation,
    SourceSegment,
    ValidationStatus,
)
from lang_converter.pipeline.validator import ValidationEngine
from lang_converter.providers.base import TranslationProvider

logger = logging.getLogger("lang_converter.polisher")


class GrammarPolisher:
    """Polishes sentence fluency while protecting dictionary replacements."""

    def __init__(
        self,
        provider: TranslationProvider,
        *,
        max_concurrency: int = 2,
        batch_size: int = 15,
    ) -> None:
        self._provider = provider
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._batch_size = max(1, batch_size)

    @staticmethod
    def _apply_polish_result(
        *,
        segment: SourceSegment,
        translation: SentenceTranslation,
        occurrences: list[PlaceholderOccurrence],
        polish_result: PolishResult,
    ) -> SentenceTranslation:
        language = translation.language
        check = ValidationEngine.validate_post_polishing(
            replaced_draft=translation.replaced_draft,
            polish_result=polish_result,
            occurrences=occurrences,
            language=language,
            source_text=segment.raw_text,
        )

        attempt_num = len(translation.attempts) + 1
        translation.attempts.append(
            AttemptRecord(
                attempt_number=attempt_num,
                stage="polishing",
                output_text=polish_result.polished_text,
                validation_status=check.status,
                errors=list(check.errors),
                warnings=list(check.warnings),
            )
        )
        translation.polishing_notes = polish_result.grammar_notes

        if check.status == ValidationStatus.FAIL:
            rollback_warn = (
                "Polished output rejected because it altered protected dictionary values or meaning; "
                "retained pre-polish validated draft for human review."
            )
            translation.warnings = list(
                dict.fromkeys([*translation.warnings, rollback_warn, *check.errors])
            )
            translation.validation_status = ValidationStatus.WARNING
            translation.approval_status = ApprovalStatus.NEEDS_REVIEW
            translation.final_text = translation.replaced_draft
            return translation

        translation.polished_draft = polish_result.polished_text
        translation.final_text = polish_result.polished_text
        combined_warnings = list(dict.fromkeys([*translation.warnings, *check.warnings]))
        translation.warnings = combined_warnings

        if check.status == ValidationStatus.WARNING or combined_warnings:
            translation.validation_status = ValidationStatus.WARNING
            translation.approval_status = ApprovalStatus.NEEDS_REVIEW
        else:
            translation.validation_status = ValidationStatus.PENDING_REVIEW
            translation.approval_status = ApprovalStatus.AI_POLISHED

        return translation

    async def polish_one(
        self,
        *,
        segment: SourceSegment,
        translation: SentenceTranslation,
        occurrences: list[PlaceholderOccurrence],
    ) -> SentenceTranslation:
        """Polish one validated, dictionary-replaced translation; rollback if protection breaks."""
        if translation.validation_status == ValidationStatus.FAIL or not translation.replaced_draft.strip():
            return translation

        language = translation.language
        protected_values = [occ.replacements[language] for occ in occurrences]

        try:
            async with self._semaphore:
                polish_result = await self._provider.polish_sentence(
                    sentence_id=segment.sentence_id,
                    original_english=segment.raw_text,
                    translated_text=translation.replaced_draft,
                    target_lang=language,
                    protected_values=protected_values,
                )
        except Exception as exc:
            warn = f"Grammar polishing skipped due to provider error ({type(exc).__name__}); retained pre-polish draft."
            logger.warning("Polish error sentence=%s lang=%s err=%s", segment.sentence_id, language.value, type(exc).__name__)
            translation.warnings = list(dict.fromkeys([*translation.warnings, warn]))
            translation.validation_status = ValidationStatus.WARNING
            translation.approval_status = ApprovalStatus.NEEDS_REVIEW
            translation.final_text = translation.replaced_draft
            return translation

        return self._apply_polish_result(
            segment=segment,
            translation=translation,
            occurrences=occurrences,
            polish_result=polish_result,
        )

    async def polish_all(
        self,
        *,
        segments: list[SourceSegment],
        translations: dict[tuple[str, TargetLanguage], SentenceTranslation],
        occurrences_by_sentence: dict[str, list[PlaceholderOccurrence]],
        on_progress=None,
    ) -> dict[tuple[str, TargetLanguage], SentenceTranslation]:
        """Polish all eligible `(sentence, language)` items using batching when supported."""
        seg_map = {s.sentence_id: s for s in segments}
        total = len(translations)
        completed = 0

        use_batch = self._batch_size > 1 and hasattr(self._provider, "polish_batch")
        if not use_batch or len(segments) <= 1:
            async def _run(tr: SentenceTranslation):
                nonlocal completed
                res = await self.polish_one(
                    segment=seg_map[tr.sentence_id],
                    translation=tr,
                    occurrences=occurrences_by_sentence.get(tr.sentence_id, []),
                )
                completed += 1
                if on_progress is not None:
                    on_progress(completed, total, tr.sentence_id, tr.language)
                return res

            updated = await asyncio.gather(*[_run(tr) for tr in translations.values()])
            return {(r.sentence_id, r.language): r for r in updated}

        chunks: list[list[SourceSegment]] = [
            segments[i : i + self._batch_size]
            for i in range(0, len(segments), self._batch_size)
        ]

        async def _polish_chunk(chunk: list[SourceSegment], lang: TargetLanguage) -> list[SentenceTranslation]:
            nonlocal completed
            eligible: list[tuple[SourceSegment, SentenceTranslation, list[PlaceholderOccurrence]]] = []
            passthrough: list[SentenceTranslation] = []

            for seg in chunk:
                tr = translations.get((seg.sentence_id, lang))
                if tr is None:
                    continue
                if tr.validation_status == ValidationStatus.FAIL or not tr.replaced_draft.strip():
                    passthrough.append(tr)
                    completed += 1
                    if on_progress is not None:
                        on_progress(completed, total, seg.sentence_id, lang)
                else:
                    eligible.append((seg, tr, occurrences_by_sentence.get(seg.sentence_id, [])))

            if not eligible:
                return passthrough

            payload_items = [
                {
                    "sentence_id": seg.sentence_id,
                    "original_english": seg.raw_text,
                    "translated_text": tr.replaced_draft,
                    "protected_values": [occ.replacements[lang] for occ in occs],
                }
                for seg, tr, occs in eligible
            ]

            batch_results: dict[str, PolishResult] = {}
            batch_err: str | None = None
            try:
                async with self._semaphore:
                    batch_results = await self._provider.polish_batch(  # type: ignore[attr-defined]
                        items=payload_items,
                        target_lang=lang,
                    )
            except Exception as exc:
                batch_err = type(exc).__name__
                logger.warning("Batch polish error lang=%s err=%s", lang.value, batch_err)

            out = list(passthrough)
            for seg, tr, occs in eligible:
                if batch_err is not None or seg.sentence_id not in batch_results:
                    err_label = batch_err or "MissingBatchItem"
                    warn = f"Grammar polishing skipped due to provider error ({err_label}); retained pre-polish draft."
                    tr.warnings = list(dict.fromkeys([*tr.warnings, warn]))
                    tr.validation_status = ValidationStatus.WARNING
                    tr.approval_status = ApprovalStatus.NEEDS_REVIEW
                    tr.final_text = tr.replaced_draft
                    out.append(tr)
                else:
                    out.append(
                        self._apply_polish_result(
                            segment=seg,
                            translation=tr,
                            occurrences=occs,
                            polish_result=batch_results[seg.sentence_id],
                        )
                    )
                completed += 1
                if on_progress is not None:
                    on_progress(completed, total, seg.sentence_id, lang)
            return out

        tasks = [
            _polish_chunk(chunk, lang)
            for chunk in chunks
            for lang in ALL_LANGUAGES
        ]
        nested = await asyncio.gather(*tasks)
        merged: dict[tuple[str, TargetLanguage], SentenceTranslation] = {}
        for group in nested:
            for r in group:
                merged[(r.sentence_id, r.language)] = r
        return merged
