"""Parallel 6-language translation runner with batching and targeted per-sentence retries."""

from __future__ import annotations

import asyncio
import logging

from lang_converter.config import ALL_LANGUAGES, TargetLanguage
from lang_converter.models import (
    ApprovalStatus,
    AttemptRecord,
    SentenceTranslation,
    SourceSegment,
    ValidationStatus,
)
from lang_converter.pipeline.validator import ValidationEngine
from lang_converter.providers.base import TranslationProvider

logger = logging.getLogger("lang_converter.translator")


class TranslationRunner:
    """Runs independent 6-language translation with bounded concurrency, batching, and max-3 retries."""

    def __init__(
        self,
        provider: TranslationProvider,
        *,
        max_concurrency: int = 2,
        max_attempts: int = 3,
        batch_size: int = 15,
    ) -> None:
        self._provider = provider
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._max_attempts = max(1, min(max_attempts, 3))
        self._batch_size = max(1, batch_size)

    async def translate_one(
        self,
        *,
        segment: SourceSegment,
        language: TargetLanguage,
        context_prev: str | None = None,
        context_next: str | None = None,
        prior_attempts: list[AttemptRecord] | None = None,
        initial_feedback: str | None = None,
    ) -> SentenceTranslation:
        """Translate and validate one `(segment, language)` with up to 3 total attempts."""
        attempts: list[AttemptRecord] = list(prior_attempts or [])
        start_attempt = len(attempts) + 1
        retry_feedback: str | None = initial_feedback
        last_output = attempts[-1].output_text if attempts else ""
        last_errors: list[str] = list(attempts[-1].errors) if attempts else []
        last_warnings: list[str] = list(attempts[-1].warnings) if attempts else []

        for attempt_num in range(start_attempt, self._max_attempts + 1):
            try:
                async with self._semaphore:
                    candidate = await self._provider.translate_sentence(
                        sentence_id=segment.sentence_id,
                        protected_text=segment.protected_text,
                        target_lang=language,
                        context_prev=context_prev,
                        context_next=context_next,
                        retry_feedback=retry_feedback,
                    )
            except Exception as exc:
                err_msg = f"Provider error on attempt {attempt_num}: {exc}"
                logger.warning(
                    "Translation error sentence=%s lang=%s attempt=%d err=%s",
                    segment.sentence_id,
                    language.value,
                    attempt_num,
                    type(exc).__name__,
                )
                attempts.append(
                    AttemptRecord(
                        attempt_number=attempt_num,
                        stage="translation",
                        output_text="",
                        validation_status=ValidationStatus.FAIL,
                        errors=[err_msg],
                    )
                )
                last_errors = [err_msg]
                retry_feedback = err_msg
                continue

            check = ValidationEngine.validate_intermediate_translation(
                segment=segment,
                translated_text=candidate,
                language=language,
            )
            attempts.append(
                AttemptRecord(
                    attempt_number=attempt_num,
                    stage="translation",
                    output_text=candidate,
                    validation_status=check.status,
                    errors=list(check.errors),
                    warnings=list(check.warnings),
                )
            )
            last_output = candidate
            last_errors = list(check.errors)
            last_warnings = list(check.warnings)

            if check.status != ValidationStatus.FAIL:
                return SentenceTranslation(
                    sentence_id=segment.sentence_id,
                    language=language,
                    intermediate_draft=candidate,
                    final_text=candidate,
                    validation_status=check.status,
                    approval_status=ApprovalStatus.AI_DRAFT,
                    attempts=attempts,
                    warnings=last_warnings,
                    errors=[],
                )

            retry_feedback = "; ".join(check.errors)
            logger.info(
                "Retrying sentence=%s lang=%s after attempt=%d validation fail",
                segment.sentence_id,
                language.value,
                attempt_num,
            )

        return SentenceTranslation(
            sentence_id=segment.sentence_id,
            language=language,
            intermediate_draft=last_output,
            final_text=last_output,
            validation_status=ValidationStatus.FAIL,
            approval_status=ApprovalStatus.NEEDS_REVIEW,
            attempts=attempts,
            warnings=last_warnings,
            errors=last_errors or ["Translation failed after maximum retry attempts."],
        )

    async def translate_all(
        self,
        segments: list[SourceSegment],
        *,
        languages: tuple[TargetLanguage, ...] = ALL_LANGUAGES,
        on_progress=None,
    ) -> dict[tuple[str, TargetLanguage], SentenceTranslation]:
        """Translate all segments into all 6 languages independently using batching + targeted retries."""
        total = len(segments) * len(languages)
        completed = 0
        seg_index = {seg.sentence_id: idx for idx, seg in enumerate(segments)}

        use_batch = self._batch_size > 1 and hasattr(self._provider, "translate_batch")
        if not use_batch or len(segments) <= 1:
            async def _run_single(idx: int, seg: SourceSegment, lang: TargetLanguage):
                nonlocal completed
                prev_text = segments[idx - 1].raw_text if idx > 0 else None
                next_text = segments[idx + 1].raw_text if idx + 1 < len(segments) else None
                res = await self.translate_one(
                    segment=seg,
                    language=lang,
                    context_prev=prev_text,
                    context_next=next_text,
                )
                completed += 1
                if on_progress is not None:
                    on_progress(completed, total, seg.sentence_id, lang)
                return res

            tasks = [
                _run_single(idx, seg, lang)
                for idx, seg in enumerate(segments)
                for lang in languages
            ]
            results = await asyncio.gather(*tasks)
            return {(r.sentence_id, r.language): r for r in results}

        chunks: list[list[SourceSegment]] = [
            segments[i : i + self._batch_size]
            for i in range(0, len(segments), self._batch_size)
        ]

        async def _run_batch(chunk: list[SourceSegment], lang: TargetLanguage) -> list[SentenceTranslation]:
            nonlocal completed
            batch_map: dict[str, str] = {}
            batch_error: str | None = None
            try:
                async with self._semaphore:
                    batch_map = await self._provider.translate_batch(  # type: ignore[attr-defined]
                        items=[(s.sentence_id, s.protected_text) for s in chunk],
                        target_lang=lang,
                    )
            except Exception as exc:
                batch_error = f"Batch provider error ({type(exc).__name__}): {exc}"
                logger.warning("Batch translation fallback lang=%s err=%s", lang.value, type(exc).__name__)

            out: list[SentenceTranslation] = []
            for seg in chunk:
                idx = seg_index[seg.sentence_id]
                prev_text = segments[idx - 1].raw_text if idx > 0 else None
                next_text = segments[idx + 1].raw_text if idx + 1 < len(segments) else None

                if batch_error is not None:
                    res = await self.translate_one(
                        segment=seg,
                        language=lang,
                        context_prev=prev_text,
                        context_next=next_text,
                    )
                    out.append(res)
                    completed += 1
                    if on_progress is not None:
                        on_progress(completed, total, seg.sentence_id, lang)
                    continue

                candidate = batch_map.get(seg.sentence_id, "").strip()
                if not candidate:
                    prior = [
                        AttemptRecord(
                            attempt_number=1,
                            stage="translation",
                            output_text="",
                            validation_status=ValidationStatus.FAIL,
                            errors=[f"Sentence {seg.sentence_id} missing from batch output."],
                        )
                    ]
                    res = await self.translate_one(
                        segment=seg,
                        language=lang,
                        context_prev=prev_text,
                        context_next=next_text,
                        prior_attempts=prior,
                        initial_feedback=f"Return translation for sentence {seg.sentence_id}.",
                    )
                    out.append(res)
                    completed += 1
                    if on_progress is not None:
                        on_progress(completed, total, seg.sentence_id, lang)
                    continue

                check = ValidationEngine.validate_intermediate_translation(
                    segment=seg,
                    translated_text=candidate,
                    language=lang,
                )
                att1 = AttemptRecord(
                    attempt_number=1,
                    stage="translation",
                    output_text=candidate,
                    validation_status=check.status,
                    errors=list(check.errors),
                    warnings=list(check.warnings),
                )
                if check.status != ValidationStatus.FAIL:
                    out.append(
                        SentenceTranslation(
                            sentence_id=seg.sentence_id,
                            language=lang,
                            intermediate_draft=candidate,
                            final_text=candidate,
                            validation_status=check.status,
                            approval_status=ApprovalStatus.AI_DRAFT,
                            attempts=[att1],
                            warnings=list(check.warnings),
                            errors=[],
                        )
                    )
                else:
                    res = await self.translate_one(
                        segment=seg,
                        language=lang,
                        context_prev=prev_text,
                        context_next=next_text,
                        prior_attempts=[att1],
                        initial_feedback="; ".join(check.errors),
                    )
                    out.append(res)

                completed += 1
                if on_progress is not None:
                    on_progress(completed, total, seg.sentence_id, lang)

            return out

        batch_tasks = [
            _run_batch(chunk, lang)
            for chunk in chunks
            for lang in languages
        ]
        nested = await asyncio.gather(*batch_tasks)
        merged: dict[tuple[str, TargetLanguage], SentenceTranslation] = {}
        for group in nested:
            for r in group:
                merged[(r.sentence_id, r.language)] = r
        return merged
