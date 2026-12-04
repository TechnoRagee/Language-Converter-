"""Tests for Stage 6 grammar polishing and automatic protection rollback."""

from __future__ import annotations

from lang_converter.config import TargetLanguage
from lang_converter.models import (
    ApprovalStatus,
    LocationMetadata,
    PlaceholderOccurrence,
    PolishResult,
    SentenceTranslation,
    SourceSegment,
    ValidationStatus,
)
from lang_converter.pipeline import GrammarPolisher
from lang_converter.providers import MockProvider
from tests.conftest import SAMPLE_TRANSLATIONS_COMPANY


async def test_polisher_rolls_back_when_protected_term_is_altered() -> None:
    seg = SourceSegment(
        sentence_id="S001",
        block_id="B0001",
        order_index=0,
        raw_text="Our company helps.",
        tagged_text="Our company helps.",
        protected_text="Our [[W0001]] helps.",
        location=LocationMetadata(),
        expected_placeholders=["W0001"],
    )
    occ = PlaceholderOccurrence(
        placeholder_id="W0001",
        entry_id="D0001",
        sentence_id="S001",
        matched_text="company",
        english_term="Company",
        start_char=4,
        end_char=11,
        location=LocationMetadata(),
        replacements=SAMPLE_TRANSLATIONS_COMPANY,
    )
    tr = SentenceTranslation(
        sentence_id="S001",
        language=TargetLanguage.HINDI,
        intermediate_draft="हमारी [[W0001]] मदद करती है।",
        replaced_draft="हमारी कंपनी मदद करती है।",
        final_text="हमारी कंपनी मदद करती है।",
        validation_status=ValidationStatus.PASS,
        approval_status=ApprovalStatus.AI_DRAFT,
    )

    def bad_polish(text: str, lang: TargetLanguage, protected: list[str]) -> PolishResult:
        return PolishResult(
            polished_text="हमारी संस्था मदद करती है।",  # Replaced कंपनी with synonym संस्था
            meaning_preserved=True,
            uncertainty_flag=False,
        )

    polisher = GrammarPolisher(MockProvider(polish_hook=bad_polish))
    updated = await polisher.polish_one(segment=seg, translation=tr, occurrences=[occ])

    assert updated.final_text == "हमारी कंपनी मदद करती है।"
    assert updated.validation_status == ValidationStatus.WARNING
    assert updated.approval_status == ApprovalStatus.NEEDS_REVIEW
    assert any("rejected" in w.lower() for w in updated.warnings)


async def test_polish_dictionary_only_skips_plain_sentences(tmp_settings, seeded_dict) -> None:
    from lang_converter.pipeline import TranslationOrchestrator
    from lang_converter.storage import SQLiteStore

    polished_ids: list[str] = []

    def tracking_polish(text: str, lang: TargetLanguage, protected: list[str]) -> PolishResult:
        polished_ids.append(f"{lang.value}:{text}")
        return PolishResult(polished_text=text, meaning_preserved=True, uncertainty_flag=False)

    store = SQLiteStore(tmp_settings.db_path)
    orch = TranslationOrchestrator(
        settings=tmp_settings,
        store=store,
        dictionary_manager=seeded_dict,
        provider=MockProvider(polish_hook=tracking_polish),
    )
    job_id = await orch.run_text_job(
        "Our company grows fast. The weather is sunny.",
        run_polishing=True,
        polish_dictionary_only=True,
        auto_approve_passed=True,
    )
    # Only S001 ("Our company grows fast.") contains a dictionary term; S002 must skip polishing.
    assert len(polished_ids) == 6
    trs = store.get_translations(job_id)
    assert len(trs) == 12
    assert all(t.approval_status == ApprovalStatus.APPROVED_FINAL for t in trs)
    s002_trs = [t for t in trs if t.sentence_id == "S002"]
    assert all(t.polished_draft == "" for t in s002_trs)
