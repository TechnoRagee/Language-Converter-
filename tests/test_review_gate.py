"""Tests for Stage 7 mandatory human review gate & edit revalidation."""

from __future__ import annotations

import pytest

from lang_converter.config import TargetLanguage
from lang_converter.models import ApprovalStatus, ValidationStatus
from lang_converter.pipeline import TranslationOrchestrator
from lang_converter.providers import MockProvider
from lang_converter.review import ReviewGateError, ReviewManager
from lang_converter.storage import SQLiteStore


async def test_export_blocked_until_all_approved_and_edit_conflicts_flagged(tmp_settings, seeded_dict) -> None:
    store = SQLiteStore(tmp_settings.db_path)
    orchestrator = TranslationOrchestrator(
        settings=tmp_settings,
        store=store,
        dictionary_manager=seeded_dict,
        provider=MockProvider(),
    )
    job_id = await orchestrator.run_text_job(
        "Our company sets the budget.",
        auto_approve_passed=False,
    )
    review = ReviewManager(store)

    allowed, reasons = review.can_export(job_id)
    assert allowed is False
    assert len(reasons) == 6  # 1 sentence x 6 languages

    # Human edit removes protected word "कंपनी" -> flagged as WARNING / NEEDS_REVIEW
    edited = review.edit_cell(
        job_id=job_id,
        sentence_id="S001",
        language=TargetLanguage.HINDI,
        new_text="हमारा संगठन बजट तय करता है।",
    )
    assert edited.validation_status == ValidationStatus.WARNING
    assert edited.approval_status == ApprovalStatus.NEEDS_REVIEW

    with pytest.raises(ReviewGateError):
        review.approve_cell(
            job_id=job_id,
            sentence_id="S001",
            language=TargetLanguage.HINDI,
        )

    # Bulk approve only approves the 5 unflagged languages
    bulk_count = review.approve_all_unflagged(job_id)
    assert bulk_count == 5
    allowed, _ = review.can_export(job_id)
    assert allowed is False

    # Restore protected term and approve Hindi
    review.edit_cell(
        job_id=job_id,
        sentence_id="S001",
        language=TargetLanguage.HINDI,
        new_text="हमारी कंपनी बजट तय करती है।",
    )
    review.approve_cell(
        job_id=job_id,
        sentence_id="S001",
        language=TargetLanguage.HINDI,
    )
    review.approve_document(job_id)

    allowed_after, reasons_after = review.can_export(job_id)
    assert allowed_after is True
    assert reasons_after == []


async def test_auto_approve_passes_clean_lines_and_blocks_incomplete_lines(tmp_settings, seeded_dict) -> None:
    store = SQLiteStore(tmp_settings.db_path)

    # Case 1: Clean translations -> all 6 languages auto-approved
    clean_orch = TranslationOrchestrator(
        settings=tmp_settings,
        store=store,
        dictionary_manager=seeded_dict,
        provider=MockProvider(),
    )
    clean_job = await clean_orch.run_text_job("Our company sets the budget.", auto_approve_passed=True)
    review = ReviewManager(store)
    ok_clean, reasons_clean = review.can_export(clean_job)
    assert ok_clean is True
    assert reasons_clean == []

    # Case 2: Tamil leaves untranslated English words -> Tamil MUST NOT auto-approve
    def partial_hook(protected_text: str, lang: TargetLanguage, attempt: int) -> str:
        if lang == TargetLanguage.TAMIL:
            return "எங்கள் [[W0001]] sets the [[W0002]]."
        if lang == TargetLanguage.HINDI:
            return "हमारी [[W0001]] [[W0002]] तय करती है।"
        if lang == TargetLanguage.MALAYALAM:
            return "ഞങ്ങളുടെ [[W0001]] [[W0002]] നിശ്ചയിക്കുന്നു."
        if lang == TargetLanguage.TELUGU:
            return "మా [[W0001]] [[W0002]] నిర్ణయిస్తుంది."
        if lang == TargetLanguage.BENGALI:
            return "আমাদের [[W0001]] [[W0002]] নির্ধারণ করে।"
        return "आमची [[W0001]] [[W0002]] ठरवते."

    partial_orch = TranslationOrchestrator(
        settings=tmp_settings,
        store=store,
        dictionary_manager=seeded_dict,
        provider=MockProvider(translate_hook=partial_hook),
    )
    partial_job = await partial_orch.run_text_job("Our company sets the budget.", auto_approve_passed=True)
    ok_partial, reasons_partial = review.can_export(partial_job)
    assert ok_partial is False
    assert any("Tamil" in r for r in reasons_partial)
    ta_tr = store.get_translation(partial_job, "S001", TargetLanguage.TAMIL)
    assert ta_tr is not None
    assert ta_tr.validation_status == ValidationStatus.FAIL
    assert ta_tr.approval_status == ApprovalStatus.NEEDS_REVIEW
    hi_tr = store.get_translation(partial_job, "S001", TargetLanguage.HINDI)
    assert hi_tr is not None
    assert hi_tr.approval_status == ApprovalStatus.APPROVED_FINAL

    # Case 3: Provider skipped optional polishing on an otherwise completely translated line ->
    # auto_approve_verified approves it, while leaving untranslated lines blocked.
    tr_ta = store.get_translation(partial_job, "S001", TargetLanguage.TAMIL)
    assert tr_ta is not None
    review.edit_cell(
        job_id=partial_job,
        sentence_id="S001",
        language=TargetLanguage.TAMIL,
        new_text="எங்கள் கம்பெனி பட்ஜெட் நிர்ணயிக்கிறது.",
    )
    approved_now, remaining_now = review.auto_approve_verified(partial_job)
    assert approved_now == 1
    assert remaining_now == 0
