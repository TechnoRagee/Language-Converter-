"""Deterministic programmatic validation engine (Stages 4, 5, 6 & human edit)."""

from __future__ import annotations

import re
from collections import Counter

from lang_converter.config import ALL_LANGUAGES, LANGUAGE_SPECS, TargetLanguage
from lang_converter.models import (
    PlaceholderOccurrence,
    PolishResult,
    SourceSegment,
    ValidationCheckResult,
    ValidationStatus,
)

EXACT_PLACEHOLDER_RE = re.compile(r"\[\[(W\d{4,})\]\]")
LOOSE_PLACEHOLDER_RE = re.compile(r"\[{1,2}\s*([wW]\d{3,})\s*\]{1,2}")
FMT_TAG_RE = re.compile(r"\[\[(/?)(FMT_\d+)\]\]")
URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
LATIN_WORD_RE = re.compile(r"\b[A-Za-z][A-Za-z'-]*\b")

_ENGLISH_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "is",
        "am",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "have",
        "has",
        "had",
        "do",
        "does",
        "did",
        "will",
        "would",
        "shall",
        "should",
        "can",
        "could",
        "may",
        "might",
        "must",
        "and",
        "or",
        "but",
        "nor",
        "so",
        "yet",
        "for",
        "of",
        "in",
        "on",
        "at",
        "to",
        "from",
        "by",
        "with",
        "about",
        "against",
        "between",
        "into",
        "through",
        "during",
        "before",
        "after",
        "above",
        "below",
        "under",
        "over",
        "this",
        "that",
        "these",
        "those",
        "my",
        "our",
        "your",
        "his",
        "her",
        "its",
        "their",
        "we",
        "you",
        "they",
        "he",
        "she",
        "it",
        "who",
        "whom",
        "whose",
        "which",
        "what",
        "where",
        "when",
        "why",
        "how",
        "not",
        "no",
        "yes",
        "all",
        "any",
        "each",
        "every",
        "some",
        "many",
        "more",
        "most",
        "other",
        "such",
        "only",
        "own",
        "same",
        "than",
        "too",
        "very",
        "also",
        "just",
        "now",
        "here",
        "there",
        "please",
        "thank",
        "thanks",
    }
)


def _has_target_script_chars(text: str, language: TargetLanguage) -> bool:
    lo, hi = LANGUAGE_SPECS[language].unicode_range
    return any(lo <= ord(ch) <= hi for ch in text)


def _strip_tokens_for_script_check(text: str) -> str:
    cleaned = EXACT_PLACEHOLDER_RE.sub(" ", text)
    cleaned = FMT_TAG_RE.sub(" ", cleaned)
    return cleaned


def _strip_allowed_english(
    text: str,
    *,
    allowed_terms: list[str] | None = None,
) -> str:
    cleaned = _strip_tokens_for_script_check(text)
    cleaned = URL_RE.sub(" ", cleaned)
    cleaned = EMAIL_RE.sub(" ", cleaned)
    for term in sorted(set(allowed_terms or ()), key=len, reverse=True):
        if term and any(ch.isascii() and ch.isalpha() for ch in term):
            cleaned = re.sub(
                rf"(?<!\w){re.escape(term)}(?!\w)",
                " ",
                cleaned,
                flags=re.IGNORECASE,
            )
    return cleaned


class ValidationEngine:
    """Performs mandatory programmatic validation at every pipeline boundary."""

    @staticmethod
    def validate_completeness(
        *,
        source_text: str,
        translated_text: str,
        language: TargetLanguage,
        allowed_english_terms: list[str] | None = None,
    ) -> ValidationCheckResult:
        """Check that all translatable English words in the line were actually translated."""
        errors: list[str] = []
        warnings: list[str] = []

        src_clean = _strip_allowed_english(source_text, allowed_terms=allowed_english_terms)
        out_clean = _strip_allowed_english(translated_text, allowed_terms=allowed_english_terms)

        src_words = LATIN_WORD_RE.findall(src_clean)
        out_words = LATIN_WORD_RE.findall(out_clean)

        if not src_words:
            return ValidationCheckResult(status=ValidationStatus.PASS)

        # Require target script characters whenever source has translatable English words
        if not _has_target_script_chars(out_clean, language):
            errors.append(
                f"Output does not contain {LANGUAGE_SPECS[language].script_name} script characters."
            )
            return ValidationCheckResult(status=ValidationStatus.FAIL, errors=errors)

        src_lower = {w.casefold() for w in src_words}
        untranslated_hard: list[str] = []
        untranslated_soft: list[str] = []

        for word in out_words:
            # Skip short all-caps acronyms (e.g. AI, IT, GDP, USA)
            if word.isupper() and len(word) <= 5:
                continue
            w_lower = word.casefold()
            if w_lower in _ENGLISH_STOPWORDS:
                untranslated_hard.append(word)
            elif w_lower in src_lower:
                # Lowercase source words left verbatim are untranslated common words -> FAIL
                if word.islower() and len(word) >= 2:
                    untranslated_hard.append(word)
                elif len(word) >= 2:
                    untranslated_soft.append(word)
            elif word.islower() and len(word) >= 3:
                untranslated_soft.append(word)

        # If a high proportion of source words remained in Latin script, fail hard for retry
        non_acronym_src = [w for w in src_words if not (w.isupper() and len(w) <= 5)]
        if non_acronym_src and len(untranslated_hard) + len(untranslated_soft) >= max(
            3, int(len(non_acronym_src) * 0.4) + 1
        ):
            combined = list(dict.fromkeys([*untranslated_hard, *untranslated_soft]))
            errors.append(
                "Incomplete translation — multiple English words remain untranslated: "
                + ", ".join(combined[:8])
                + "."
            )
        elif untranslated_hard:
            uniq = list(dict.fromkeys(untranslated_hard))
            errors.append(
                "Untranslated English word(s) detected: " + ", ".join(uniq[:8]) + "."
            )
        elif untranslated_soft:
            uniq = list(dict.fromkeys(untranslated_soft))
            warnings.append(
                "Unconverted Latin/English word(s) remain (verify if proper noun or needs translation): "
                + ", ".join(uniq[:8])
                + "."
            )

        status = (
            ValidationStatus.FAIL
            if errors
            else (ValidationStatus.WARNING if warnings else ValidationStatus.PASS)
        )
        return ValidationCheckResult(status=status, errors=errors, warnings=warnings)

    @staticmethod
    def validate_intermediate_translation(
        *,
        segment: SourceSegment,
        translated_text: str,
        language: TargetLanguage,
    ) -> ValidationCheckResult:
        """Stage 4: Validate placeholder integrity and completeness before replacement."""
        errors: list[str] = []
        warnings: list[str] = []
        text = (translated_text or "").strip()

        if not text:
            errors.append("Translated sentence is empty.")
            return ValidationCheckResult(status=ValidationStatus.FAIL, errors=errors)

        expected = list(segment.expected_placeholders)
        found_exact = EXACT_PLACEHOLDER_RE.findall(text)
        found_counts = Counter(found_exact)
        expected_counts = Counter(expected)

        for pid, req_count in expected_counts.items():
            actual_count = found_counts.get(pid, 0)
            if actual_count == 0:
                errors.append(f"Missing required placeholder [[{pid}]].")
            elif actual_count > req_count:
                errors.append(
                    f"Placeholder [[{pid}]] was duplicated ({actual_count} times instead of {req_count})."
                )

        for pid in found_counts:
            if pid not in expected_counts:
                errors.append(f"Unexpected placeholder [[{pid}]] appeared in translation.")

        # Detect malformed placeholder syntax like [W0001] or [[w0001]]
        stripped_exact = EXACT_PLACEHOLDER_RE.sub("", text)
        malformed = LOOSE_PLACEHOLDER_RE.findall(stripped_exact)
        if malformed:
            errors.append(
                f"Modified or malformed placeholder syntax detected: {', '.join(malformed)}."
            )

        # Completeness check: verify all non-placeholder English words were translated
        completeness = ValidationEngine.validate_completeness(
            source_text=segment.protected_text,
            translated_text=text,
            language=language,
        )
        errors.extend(completeness.errors)
        warnings.extend(completeness.warnings)

        # Check formatting tags softly (warning only, since DOCX exporter falls back cleanly)
        if segment.expected_format_tags:
            for fmt_id in segment.expected_format_tags:
                if f"[[{fmt_id}]]" not in text or f"[[/{fmt_id}]]" not in text:
                    warnings.append(
                        f"Inline formatting tag [[{fmt_id}]] was not preserved; DOCX export will use dominant paragraph style."
                    )

        status = (
            ValidationStatus.FAIL
            if errors
            else (ValidationStatus.WARNING if warnings else ValidationStatus.PASS)
        )
        return ValidationCheckResult(status=status, errors=errors, warnings=warnings)

    @staticmethod
    def validate_post_replacement(
        *,
        replaced_text: str,
        occurrences: list[PlaceholderOccurrence],
        language: TargetLanguage,
        source_text: str | None = None,
    ) -> ValidationCheckResult:
        """Stage 5: Verify every placeholder was replaced with the exact language column value."""
        errors: list[str] = []
        warnings: list[str] = []
        text = (replaced_text or "").strip()

        if not text:
            errors.append("Post-replacement sentence is empty.")
            return ValidationCheckResult(status=ValidationStatus.FAIL, errors=errors)

        remaining = EXACT_PLACEHOLDER_RE.findall(text)
        if remaining:
            errors.append(
                f"Unreplaced placeholder(s) remain after dictionary substitution: {', '.join(remaining)}."
            )

        loose = LOOSE_PLACEHOLDER_RE.findall(text)
        if loose:
            errors.append(f"Malformed placeholder remnant detected: {', '.join(loose)}.")

        expected_values = [occ.replacements[language] for occ in occurrences]
        for val, required_count in Counter(expected_values).items():
            actual_count = text.count(val)
            if actual_count < required_count:
                errors.append(
                    f"Protected dictionary value '{val}' expected {required_count} time(s), "
                    f"found {actual_count}."
                )

        # Cross-language column leak check (only for values unique to other languages)
        expected_set = set(expected_values)
        for occ in occurrences:
            for other_lang in ALL_LANGUAGES:
                if other_lang == language:
                    continue
                other_val = occ.replacements[other_lang]
                if other_val not in expected_set and len(other_val) >= 2 and other_val in text:
                    if not other_val.isascii():
                        errors.append(
                            f"Wrong-language dictionary value '{other_val}' ({other_lang.value}) "
                            f"detected inside {language.value} output."
                        )

        if source_text:
            allowed_terms = [
                *[occ.matched_text for occ in occurrences],
                *[occ.english_term for occ in occurrences],
                *expected_values,
            ]
            completeness = ValidationEngine.validate_completeness(
                source_text=source_text,
                translated_text=text,
                language=language,
                allowed_english_terms=allowed_terms,
            )
            errors.extend(completeness.errors)
            warnings.extend(completeness.warnings)

        status = (
            ValidationStatus.FAIL
            if errors
            else (ValidationStatus.WARNING if warnings else ValidationStatus.PASS)
        )
        return ValidationCheckResult(status=status, errors=errors, warnings=warnings)

    @staticmethod
    def validate_post_polishing(
        *,
        replaced_draft: str,
        polish_result: PolishResult,
        occurrences: list[PlaceholderOccurrence],
        language: TargetLanguage,
        source_text: str | None = None,
    ) -> ValidationCheckResult:
        """Stage 6: Ensure grammar polishing kept every protected dictionary value intact."""
        errors: list[str] = []
        warnings: list[str] = []
        polished = (polish_result.polished_text or "").strip()

        if not polished:
            errors.append("Polished output is empty.")
            return ValidationCheckResult(status=ValidationStatus.FAIL, errors=errors)

        if EXACT_PLACEHOLDER_RE.search(polished):
            errors.append("Placeholder token appeared in polished output.")

        expected_values = [occ.replacements[language] for occ in occurrences]
        for val, required_count in Counter(expected_values).items():
            actual_count = polished.count(val)
            if actual_count < required_count:
                errors.append(
                    f"Grammar polishing modified or dropped protected dictionary value '{val}'."
                )

        if not polish_result.meaning_preserved:
            errors.append("Grammar polisher flagged possible meaning drift.")

        if polish_result.uncertainty_flag:
            warnings.append(
                "Grammar polisher flagged linguistic uncertainty around protected term; human review recommended."
            )

        if source_text:
            allowed_terms = [
                *[occ.matched_text for occ in occurrences],
                *[occ.english_term for occ in occurrences],
                *expected_values,
            ]
            completeness = ValidationEngine.validate_completeness(
                source_text=source_text,
                translated_text=polished,
                language=language,
                allowed_english_terms=allowed_terms,
            )
            errors.extend(completeness.errors)
            warnings.extend(completeness.warnings)

        # Guard against severe truncation or hallucinated expansion
        base_len = max(len(_strip_tokens_for_script_check(replaced_draft).strip()), 1)
        polished_len = len(_strip_tokens_for_script_check(polished).strip())
        if base_len >= 15 and (polished_len < base_len * 0.35 or polished_len > base_len * 2.8):
            warnings.append(
                "Polished text length diverged noticeably from pre-polish draft; verify completeness."
            )

        status = (
            ValidationStatus.FAIL
            if errors
            else (ValidationStatus.WARNING if warnings else ValidationStatus.PASS)
        )
        return ValidationCheckResult(status=status, errors=errors, warnings=warnings)

    @staticmethod
    def validate_human_edit(
        *,
        edited_text: str,
        occurrences: list[PlaceholderOccurrence],
        language: TargetLanguage,
        source_text: str | None = None,
    ) -> ValidationCheckResult:
        """Stage 7: Revalidate a human reviewer's manual edit for protected-term & completeness."""
        errors: list[str] = []
        warnings: list[str] = []
        text = (edited_text or "").strip()

        if not text:
            errors.append("Edited translation cannot be empty.")
            return ValidationCheckResult(status=ValidationStatus.FAIL, errors=errors)

        if EXACT_PLACEHOLDER_RE.search(text):
            errors.append("Raw [[Wxxxx]] placeholder found in edited text.")

        expected_values = [occ.replacements[language] for occ in occurrences]
        for val, required_count in Counter(expected_values).items():
            actual_count = text.count(val)
            if actual_count < required_count:
                warnings.append(
                    f"Human edit altered or removed protected dictionary value '{val}'. "
                    "Please restore the protected term or update the dictionary before approval."
                )

        if source_text:
            allowed_terms = [
                *[occ.matched_text for occ in occurrences],
                *[occ.english_term for occ in occurrences],
                *expected_values,
            ]
            completeness = ValidationEngine.validate_completeness(
                source_text=source_text,
                translated_text=text,
                language=language,
                allowed_english_terms=allowed_terms,
            )
            warnings.extend(completeness.errors)
            warnings.extend(completeness.warnings)

        status = (
            ValidationStatus.FAIL
            if errors
            else (ValidationStatus.WARNING if warnings else ValidationStatus.PASS)
        )
        return ValidationCheckResult(status=status, errors=errors, warnings=warnings)
