"""End-to-end orchestrator running Stages 1 through 6 and persisting state."""

from __future__ import annotations

import logging
import uuid
from collections import defaultdict
from pathlib import Path

from lang_converter.config import ALL_LANGUAGES, Settings, TargetLanguage
from lang_converter.dictionary import (
    DictionaryMatcher,
    ExcelDictionaryManager,
    PlaceholderReplacer,
    PlaceholderTagger,
)
from lang_converter.ingestion import DocxParser, PlainTextProcessor
from lang_converter.models import (
    ApprovalStatus,
    InputFormat,
    JobRecord,
    JobStatus,
    PlaceholderOccurrence,
    SentenceTranslation,
    SourceBlock,
    SourceSegment,
    ValidationStatus,
)
from lang_converter.pipeline.polisher import GrammarPolisher
from lang_converter.pipeline.translator import TranslationRunner
from lang_converter.pipeline.validator import ValidationEngine
from lang_converter.providers import TranslationProvider, create_provider_with_fallback
from lang_converter.review import ReviewManager
from lang_converter.storage import SQLiteStore

logger = logging.getLogger("lang_converter.orchestrator")


class TranslationOrchestrator:
    """Coordinates ingestion, dictionary protection, translation, replacement, and polishing."""

    def __init__(
        self,
        *,
        settings: Settings,
        store: SQLiteStore,
        dictionary_manager: ExcelDictionaryManager,
        provider: TranslationProvider | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.dictionary_manager = dictionary_manager
        self._provider = provider

    def _get_provider(
        self,
        provider_name: str | None = None,
        model_name: str | None = None,
        *,
        enable_fallback: bool | None = None,
        fallback_model_name: str | None = None,
        on_stage=None,
    ) -> TranslationProvider:
        if self._provider is not None and provider_name is None and model_name is None:
            return self._provider
        return create_provider_with_fallback(
            provider_name or self.settings.provider,
            model_name or self.settings.model,
            self.settings,
            enable_fallback=enable_fallback,
            fallback_model_name=fallback_model_name,
            on_fallback=on_stage,
        )

    async def run_text_job(
        self,
        text: str,
        *,
        source_name: str = "plain_text_input.txt",
        provider_name: str | None = None,
        model_name: str | None = None,
        run_polishing: bool = True,
        polish_dictionary_only: bool = False,
        target_languages: list[TargetLanguage] | None = None,
        auto_approve_passed: bool | None = None,
        enable_fallback: bool | None = None,
        fallback_model_name: str | None = None,
        on_stage=None,
    ) -> str:
        """Execute Stages 1–6 on plain English text and return `job_id`."""
        if not text or not text.strip():
            raise ValueError("Input English text cannot be empty.")

        chosen_langs = list(dict.fromkeys(target_languages)) if target_languages else list(ALL_LANGUAGES)
        if not chosen_langs:
            raise ValueError("Select at least one target language.")

        job_id = uuid.uuid4().hex[:12]
        provider = self._get_provider(
            provider_name,
            model_name,
            enable_fallback=enable_fallback,
            fallback_model_name=fallback_model_name,
            on_stage=on_stage,
        )

        if on_stage:
            on_stage("Stage 1: Segmenting English text...")
        blocks, segments = PlainTextProcessor().process(text)
        job = JobRecord(
            job_id=job_id,
            source_name=source_name,
            input_format=InputFormat.PLAIN_TEXT,
            provider=provider.name,
            model=provider.model,
            target_languages=chosen_langs,
            status=JobStatus.INGESTED,
            total_paragraphs=len(blocks),
        )
        return await self._execute_pipeline(
            job=job,
            blocks=blocks,
            segments=segments,
            provider=provider,
            run_polishing=run_polishing,
            polish_dictionary_only=polish_dictionary_only,
            auto_approve_passed=(
                self.settings.auto_approve_passed
                if auto_approve_passed is None
                else auto_approve_passed
            ),
            on_stage=on_stage,
        )

    async def run_docx_job(
        self,
        docx_path: Path,
        *,
        provider_name: str | None = None,
        model_name: str | None = None,
        run_polishing: bool = True,
        polish_dictionary_only: bool = False,
        target_languages: list[TargetLanguage] | None = None,
        auto_approve_passed: bool | None = None,
        enable_fallback: bool | None = None,
        fallback_model_name: str | None = None,
        on_stage=None,
    ) -> str:
        """Execute Stages 1–6 on a .docx document (copying source first) and return `job_id`."""
        docx_path = Path(docx_path)
        if not docx_path.exists():
            raise FileNotFoundError(f"DOCX file not found: {docx_path}")

        chosen_langs = list(dict.fromkeys(target_languages)) if target_languages else list(ALL_LANGUAGES)
        if not chosen_langs:
            raise ValueError("Select at least one target language.")

        job_id = uuid.uuid4().hex[:12]
        provider = self._get_provider(
            provider_name,
            model_name,
            enable_fallback=enable_fallback,
            fallback_model_name=fallback_model_name,
            on_stage=on_stage,
        )

        if on_stage:
            on_stage("Stage 1: Copying source DOCX and parsing document structure...")
        source_copy = DocxParser.copy_source_document(
            docx_path, self.settings.jobs_dir / job_id / "source"
        )
        blocks, segments, docx_warnings, total_paragraphs = DocxParser().parse(source_copy)
        if not segments:
            raise ValueError("No translatable text segments were found in the uploaded DOCX.")

        job = JobRecord(
            job_id=job_id,
            source_name=docx_path.name,
            input_format=InputFormat.DOCX,
            source_copy_path=str(source_copy),
            provider=provider.name,
            model=provider.model,
            target_languages=chosen_langs,
            status=JobStatus.INGESTED,
            docx_warnings=docx_warnings,
            total_paragraphs=total_paragraphs,
        )
        return await self._execute_pipeline(
            job=job,
            blocks=blocks,
            segments=segments,
            provider=provider,
            run_polishing=run_polishing,
            polish_dictionary_only=polish_dictionary_only,
            auto_approve_passed=(
                self.settings.auto_approve_passed
                if auto_approve_passed is None
                else auto_approve_passed
            ),
            on_stage=on_stage,
        )

    async def _execute_pipeline(
        self,
        *,
        job: JobRecord,
        blocks: list[SourceBlock],
        segments: list[SourceSegment],
        provider: TranslationProvider,
        run_polishing: bool,
        polish_dictionary_only: bool = False,
        auto_approve_passed: bool = False,
        on_stage=None,
    ) -> str:
        self.store.save_job(job)
        self.store.save_blocks(job.job_id, blocks)
        self.store.log_audit_event(
            job.job_id,
            "INGESTED",
            "system",
            {"format": job.input_format.value, "sentences": len(segments)},
        )

        # Stage 2 — Dictionary matching & placeholder tagging
        if on_stage:
            on_stage("Stage 2: Matching exception dictionary and tagging placeholders...")
        entries = self.dictionary_manager.load_entries(strict=True)
        matcher = DictionaryMatcher(entries)
        tagger = PlaceholderTagger()

        all_occurrences: list[PlaceholderOccurrence] = []
        occ_by_sentence: dict[str, list[PlaceholderOccurrence]] = defaultdict(list)
        tagging_warnings: list[str] = []

        for seg in segments:
            protected_text, seg_occs, tag_warns = tagger.tag_sentence(
                sentence_id=seg.sentence_id,
                raw_text=seg.raw_text,
                tagged_text=seg.tagged_text,
                location=seg.location,
                matcher=matcher,
            )
            seg.protected_text = protected_text
            seg.expected_placeholders = [occ.placeholder_id for occ in seg_occs]
            all_occurrences.extend(seg_occs)
            occ_by_sentence[seg.sentence_id].extend(seg_occs)
            tagging_warnings.extend(tag_warns)

        if tagging_warnings:
            job.docx_warnings = list(dict.fromkeys([*job.docx_warnings, *tagging_warnings]))
            self.store.save_job(job)

        self.store.save_segments(job.job_id, segments)
        self.store.save_occurrences(job.job_id, all_occurrences)

        # Stage 3 & 4 — Parallel translation + placeholder validation + targeted retries
        target_langs = tuple(job.target_languages or ALL_LANGUAGES)
        if on_stage:
            on_stage(
                f"Stages 3–4: Translating {len(segments)} sentence(s) into {len(target_langs)} "
                f"language(s) in batches of {self.settings.batch_size}..."
            )
        runner = TranslationRunner(
            provider,
            max_concurrency=self.settings.max_concurrency,
            max_attempts=self.settings.max_attempts,
            batch_size=self.settings.batch_size,
        )
        def _tr_prog(done: int, total: int, sid: str, lang: TargetLanguage) -> None:
            if on_stage and (done == total or done % 15 == 0):
                on_stage(f"Stages 3–4 progress: {done}/{total} sentence translations validated...")

        translations = await runner.translate_all(
            segments, languages=target_langs, on_progress=_tr_prog
        )

        # Stage 5 — Deterministic dictionary replacement & validation
        if on_stage:
            on_stage("Stage 5: Performing deterministic dictionary replacement...")
        seg_by_id = {s.sentence_id: s for s in segments}
        for key, tr in translations.items():
            seg_occs = occ_by_sentence.get(tr.sentence_id, [])
            if tr.validation_status == ValidationStatus.FAIL:
                # Best-effort replacement for reviewer display while keeping FAIL status
                if tr.intermediate_draft.strip() and seg_occs:
                    try:
                        preview, _ = PlaceholderReplacer.replace(
                            tr.intermediate_draft, seg_occs, tr.language
                        )
                        tr.replaced_draft = preview
                        tr.final_text = preview
                    except Exception:
                        pass
                continue
            seg_obj = seg_by_id[tr.sentence_id]
            try:
                replaced, _ = PlaceholderReplacer.replace(
                    tr.intermediate_draft, seg_occs, tr.language
                )
            except Exception as exc:
                tr.validation_status = ValidationStatus.FAIL
                tr.approval_status = ApprovalStatus.NEEDS_REVIEW
                tr.errors.append(f"Replacement failed: {exc}")
                continue

            post_rep_check = ValidationEngine.validate_post_replacement(
                replaced_text=replaced,
                occurrences=seg_occs,
                language=tr.language,
                source_text=seg_obj.raw_text,
            )
            tr.replaced_draft = replaced
            tr.final_text = replaced
            if post_rep_check.status == ValidationStatus.FAIL:
                tr.validation_status = ValidationStatus.FAIL
                tr.approval_status = ApprovalStatus.NEEDS_REVIEW
                tr.errors.extend(post_rep_check.errors)
            elif post_rep_check.status == ValidationStatus.WARNING:
                tr.validation_status = ValidationStatus.WARNING
                tr.approval_status = ApprovalStatus.NEEDS_REVIEW
                tr.warnings.extend(post_rep_check.warnings)

        # Stage 6 — Grammar polishing + revalidation
        if run_polishing:
            polish_segments = (
                [s for s in segments if occ_by_sentence.get(s.sentence_id)]
                if polish_dictionary_only
                else segments
            )
            if polish_segments:
                if on_stage:
                    on_stage(
                        f"Stage 6: Polishing grammar for {len(polish_segments)} sentence(s) and revalidating protected words..."
                    )
                polisher = GrammarPolisher(
                    provider,
                    max_concurrency=self.settings.max_concurrency,
                    batch_size=self.settings.batch_size,
                )

                def _pol_prog(done: int, total: int, sid: str, lang: TargetLanguage) -> None:
                    if on_stage and (done == total or done % 15 == 0):
                        on_stage(f"Stage 6 progress: {done}/{total} sentences polished & revalidated...")

                eligible_ids = {s.sentence_id for s in polish_segments}
                to_polish = {k: v for k, v in translations.items() if k[0] in eligible_ids}
                polished_map = await polisher.polish_all(
                    segments=polish_segments,
                    translations=to_polish,
                    occurrences_by_sentence=occ_by_sentence,
                    on_progress=_pol_prog,
                )
                translations.update(polished_map)
            for tr in translations.values():
                if tr.validation_status == ValidationStatus.PASS and tr.approval_status == ApprovalStatus.AI_DRAFT:
                    tr.validation_status = ValidationStatus.PENDING_REVIEW
        else:
            for tr in translations.values():
                if tr.validation_status == ValidationStatus.PASS:
                    tr.validation_status = ValidationStatus.PENDING_REVIEW

        # Persist all sentence translations in one transaction
        self.store.upsert_translations_bulk(job.job_id, list(translations.values()))

        if getattr(provider, "switched", False):
            job.provider = provider.name
            job.model = provider.model
            reason = getattr(provider, "fallback_reason", None)
            if reason:
                job.docx_warnings = list(dict.fromkeys([*job.docx_warnings, reason]))
            self.store.log_audit_event(
                job.job_id,
                "PROVIDER_FAILOVER",
                "system",
                {"active_provider": provider.name, "active_model": provider.model},
            )

        job.status = JobStatus.IN_REVIEW
        self.store.save_job(job)

        if auto_approve_passed:
            if on_stage:
                on_stage("Stage 7: Checking completeness and auto-approving fully validated lines...")
            review_mgr = ReviewManager(self.store)
            auto_count, remaining = review_mgr.auto_approve_verified(
                job.job_id, actor="auto_validator"
            )
            can_export, _ = review_mgr.can_export(job.job_id)
            if can_export:
                job.status = JobStatus.APPROVED
                self.store.save_job(job)
            self.store.log_audit_event(
                job.job_id,
                "AUTO_APPROVE_EVALUATED",
                "auto_validator",
                {
                    "auto_approved": auto_count,
                    "remaining_flagged": remaining,
                    "all_approved": can_export,
                },
            )

        self.store.log_audit_event(
            job.job_id,
            "PIPELINE_COMPLETED",
            "system",
            {"total_items": len(translations)},
        )
        return job.job_id

    async def retranslate_cell(
        self,
        *,
        job_id: str,
        sentence_id: str,
        language: TargetLanguage,
        run_polishing: bool = True,
    ) -> SentenceTranslation:
        """Retranslate a single `(sentence_id, language)` item on reviewer request."""
        job = self.store.get_job(job_id)
        if job is None:
            raise KeyError(f"Job '{job_id}' not found.")

        segments = self.store.get_segments(job_id)
        seg_idx = next((i for i, s in enumerate(segments) if s.sentence_id == sentence_id), None)
        if seg_idx is None:
            raise KeyError(f"Sentence '{sentence_id}' not found in job '{job_id}'.")

        seg = segments[seg_idx]
        prev_text = segments[seg_idx - 1].raw_text if seg_idx > 0 else None
        next_text = segments[seg_idx + 1].raw_text if seg_idx + 1 < len(segments) else None

        occurrences = [
            occ for occ in self.store.get_occurrences(job_id) if occ.sentence_id == sentence_id
        ]
        provider = self._get_provider(job.provider, job.model)
        runner = TranslationRunner(
            provider,
            max_concurrency=1,
            max_attempts=self.settings.max_attempts,
        )
        tr = await runner.translate_one(
            segment=seg,
            language=language,
            context_prev=prev_text,
            context_next=next_text,
        )

        if tr.validation_status != ValidationStatus.FAIL:
            replaced, _ = PlaceholderReplacer.replace(tr.intermediate_draft, occurrences, language)
            post_rep_check = ValidationEngine.validate_post_replacement(
                replaced_text=replaced,
                occurrences=occurrences,
                language=language,
                source_text=seg.raw_text,
            )
            tr.replaced_draft = replaced
            tr.final_text = replaced
            if post_rep_check.status == ValidationStatus.FAIL:
                tr.validation_status = ValidationStatus.FAIL
                tr.approval_status = ApprovalStatus.NEEDS_REVIEW
                tr.errors.extend(post_rep_check.errors)
            elif post_rep_check.status == ValidationStatus.WARNING:
                tr.validation_status = ValidationStatus.WARNING
                tr.approval_status = ApprovalStatus.NEEDS_REVIEW
                tr.warnings.extend(post_rep_check.warnings)
            elif run_polishing:
                polisher = GrammarPolisher(provider, max_concurrency=1)
                tr = await polisher.polish_one(
                    segment=seg,
                    translation=tr,
                    occurrences=occurrences,
                )
            elif tr.validation_status == ValidationStatus.PASS:
                tr.validation_status = ValidationStatus.PENDING_REVIEW

        self.store.upsert_translation(job_id, tr)
        self.store.log_audit_event(
            job_id,
            "CELL_RETRANSLATED",
            "human_reviewer",
            {"sentence_id": sentence_id, "language": language.value},
        )
        return tr
