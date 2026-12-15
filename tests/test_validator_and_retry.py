"""Tests for placeholder validation, targeted retries (max 3), and failure escalation."""

from __future__ import annotations

from lang_converter.config import TargetLanguage
from lang_converter.models import (
    ApprovalStatus,
    LocationMetadata,
    PlaceholderOccurrence,
    SourceSegment,
    ValidationStatus,
)
from lang_converter.pipeline import TranslationRunner, ValidationEngine
from lang_converter.providers import MockProvider
from tests.conftest import SAMPLE_TRANSLATIONS_COMPANY


def _sample_segment() -> SourceSegment:
    return SourceSegment(
        sentence_id="S001",
        block_id="B0001",
        order_index=0,
        raw_text="Our company grows.",
        tagged_text="Our company grows.",
        protected_text="Our [[W0001]] grows.",
        location=LocationMetadata(),
        expected_placeholders=["W0001"],
    )


async def test_targeted_retry_recovers_on_attempt_2() -> None:
    seg = _sample_segment()

    def hook(protected_text: str, lang: TargetLanguage, attempt: int) -> str:
        if lang == TargetLanguage.TAMIL and attempt == 1:
            return "எங்கள் நிறுவனம் வளர்கிறது."  # Dropped [[W0001]] on attempt 1
        if lang == TargetLanguage.TAMIL:
            return "எங்கள் [[W0001]] வளர்கிறது."
        return "यह [[W0001]] बढ़ता है।"

    provider = MockProvider(translate_hook=hook)
    runner = TranslationRunner(provider, max_attempts=3)

    tr_ta = await runner.translate_one(segment=seg, language=TargetLanguage.TAMIL)
    assert tr_ta.validation_status == ValidationStatus.PASS
    assert len(tr_ta.attempts) == 2
    assert tr_ta.attempts[0].validation_status == ValidationStatus.FAIL
    assert tr_ta.attempts[1].validation_status == ValidationStatus.PASS


async def test_max_3_attempts_escalates_to_fail_and_needs_review() -> None:
    seg = _sample_segment()

    def always_bad(protected_text: str, lang: TargetLanguage, attempt: int) -> str:
        return "यह [[W0001]] [[W0001]] डुप्लिकेट है।"

    provider = MockProvider(translate_hook=always_bad)
    runner = TranslationRunner(provider, max_attempts=3)

    tr_hi = await runner.translate_one(segment=seg, language=TargetLanguage.HINDI)
    assert tr_hi.validation_status == ValidationStatus.FAIL
    assert tr_hi.approval_status == ApprovalStatus.NEEDS_REVIEW
    assert len(tr_hi.attempts) == 3
    assert any("duplicated" in e for e in tr_hi.errors)


def test_post_replacement_detects_wrong_language_leak() -> None:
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
    check = ValidationEngine.validate_post_replacement(
        replaced_text="हमारी கம்பெனி बढ़ती है।",  # Tamil replacement leaked into Hindi
        occurrences=[occ],
        language=TargetLanguage.HINDI,
    )
    assert check.status == ValidationStatus.FAIL


def test_completeness_catches_untranslated_words_and_allows_english_dict_term() -> None:
    incomplete = ValidationEngine.validate_completeness(
        source_text="The annual report is ready.",
        translated_text="वार्षिक report is ready.",
        language=TargetLanguage.HINDI,
    )
    assert incomplete.status == ValidationStatus.FAIL

    unconverted_proper_noun = ValidationEngine.validate_completeness(
        source_text="It shares boundaries with Madhya Pradesh and Bihar.",
        translated_text="यह Madhya Pradesh और बिहार के साथ सीमा साझा करता है।",
        language=TargetLanguage.HINDI,
    )
    assert unconverted_proper_noun.status == ValidationStatus.FAIL

    # Intentional English spelling from dictionary must pass completeness
    allowed_occ = PlaceholderOccurrence(
        placeholder_id="W0001",
        entry_id="D0001",
        sentence_id="S001",
        matched_text="Company",
        english_term="Company",
        start_char=4,
        end_char=11,
        location=LocationMetadata(),
        replacements={**SAMPLE_TRANSLATIONS_COMPANY, TargetLanguage.TAMIL: "Company"},
    )
    intentional = ValidationEngine.validate_post_replacement(
        replaced_text="எங்கள் Company வளர்கிறது.",
        occurrences=[allowed_occ],
        language=TargetLanguage.TAMIL,
        source_text="Our Company grows.",
    )
    assert intentional.status == ValidationStatus.PASS
