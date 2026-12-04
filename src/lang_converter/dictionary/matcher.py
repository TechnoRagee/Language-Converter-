"""Deterministic Python dictionary matching engine (no LLM involvement)."""

from __future__ import annotations

import re
from dataclasses import dataclass

from lang_converter.models import DictionaryEntry


@dataclass(frozen=True)
class MatchSpan:
    """Non-overlapping matched dictionary span in plain text."""

    start: int
    end: int
    matched_text: str
    matched_variant: str
    entry: DictionaryEntry


@dataclass(frozen=True)
class _CompiledRule:
    variant: str
    entry: DictionaryEntry
    pattern: re.Pattern[str]


def _build_boundary_pattern(variant: str) -> re.Pattern[str]:
    """Build a case-insensitive, whole-word/phrase, punctuation-aware regex."""
    escaped = re.escape(variant.strip())
    # Normalize internal whitespace in multi-word phrases so tabs/multiple spaces still match
    escaped = re.sub(r"(?:\\\s)+", r"\\s+", escaped)

    starts_word = bool(variant and (variant[0].isalnum() or variant[0] == "_"))
    ends_word = bool(variant and (variant[-1].isalnum() or variant[-1] == "_"))

    left_boundary = r"(?<!\w)" if starts_word else r"(?:^|(?<=[\s(\[\{\"'.,;:!?/\\-]))"
    right_boundary = r"(?!\w)" if ends_word else r"(?:$|(?=[\s)\]\}\"'.,;:!?/\\-]))"
    return re.compile(f"{left_boundary}{escaped}{right_boundary}", re.IGNORECASE)


class DictionaryMatcher:
    """Longest-phrase-first, non-overlapping, case-insensitive Python matcher."""

    def __init__(self, entries: list[DictionaryEntry]) -> None:
        candidates: list[tuple[str, DictionaryEntry]] = []
        seen_variants: set[str] = set()
        for entry in entries:
            variants = [entry.english_term, *entry.inflections]
            for variant in variants:
                cleaned = " ".join(variant.strip().split())
                if not cleaned:
                    continue
                norm = cleaned.casefold()
                if norm in seen_variants:
                    continue
                seen_variants.add(norm)
                candidates.append((cleaned, entry))

        # Longest phrase first (character length, then token count)
        candidates.sort(
            key=lambda item: (len(item[0]), len(item[0].split())),
            reverse=True,
        )
        self._rules: list[_CompiledRule] = [
            _CompiledRule(
                variant=variant,
                entry=entry,
                pattern=_build_boundary_pattern(variant),
            )
            for variant, entry in candidates
        ]

    def find_matches(self, text: str) -> list[MatchSpan]:
        """Return sorted non-overlapping dictionary matches in `text`."""
        if not text or not self._rules:
            return []

        occupied = [False] * len(text)
        matches: list[MatchSpan] = []

        for rule in self._rules:
            for m in rule.pattern.finditer(text):
                start, end = m.start(), m.end()
                if start >= end:
                    continue
                if any(occupied[start:end]):
                    continue
                for idx in range(start, end):
                    occupied[idx] = True
                matches.append(
                    MatchSpan(
                        start=start,
                        end=end,
                        matched_text=m.group(0),
                        matched_variant=rule.variant,
                        entry=rule.entry,
                    )
                )

        matches.sort(key=lambda s: s.start)
        return matches
