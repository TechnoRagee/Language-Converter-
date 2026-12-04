"""Unique placeholder tagging ([[W0001]]) and occurrence mapping."""

from __future__ import annotations

import re

from lang_converter.dictionary.matcher import DictionaryMatcher, MatchSpan
from lang_converter.models import LocationMetadata, PlaceholderOccurrence

_FMT_TAG_RE = re.compile(r"\[\[/?FMT_\d+\]\]")


def _strip_format_tags_with_map(tagged_text: str) -> tuple[str, list[int]]:
    """Strip [[FMT_n]]/[[/FMT_n]] tags and map each plain char index to tagged_text index."""
    plain_chars: list[str] = []
    plain_to_tagged: list[int] = []
    pos = 0
    for m in _FMT_TAG_RE.finditer(tagged_text):
        while pos < m.start():
            plain_chars.append(tagged_text[pos])
            plain_to_tagged.append(pos)
            pos += 1
        pos = m.end()
    while pos < len(tagged_text):
        plain_chars.append(tagged_text[pos])
        plain_to_tagged.append(pos)
        pos += 1
    return "".join(plain_chars), plain_to_tagged


class PlaceholderTagger:
    """Assigns document-unique [[Wxxxx]] placeholders for matched dictionary terms."""

    def __init__(self, start_index: int = 1) -> None:
        self._counter = start_index

    def _next_placeholder_id(self) -> str:
        pid = f"W{self._counter:04d}"
        self._counter += 1
        return pid

    def tag_sentence(
        self,
        *,
        sentence_id: str,
        raw_text: str,
        tagged_text: str,
        location: LocationMetadata,
        matcher: DictionaryMatcher,
    ) -> tuple[str, list[PlaceholderOccurrence], list[str]]:
        """Match dictionary terms in sentence and replace with unique [[Wxxxx]] tokens.

        Returns `(protected_text, occurrences, warnings)`.
        """
        plain_from_tagged, index_map = _strip_format_tags_with_map(tagged_text)
        # Match against plain_from_tagged (which equals raw_text when tags are valid)
        target_plain = plain_from_tagged if plain_from_tagged == raw_text else raw_text
        matches: list[MatchSpan] = matcher.find_matches(target_plain)
        if not matches:
            return tagged_text, [], []

        occurrences: list[PlaceholderOccurrence] = []
        warnings: list[str] = []

        if target_plain == plain_from_tagged and index_map:
            pieces: list[str] = []
            cursor = 0
            for span in matches:
                pid = self._next_placeholder_id()
                tagged_start = index_map[span.start]
                tagged_end = index_map[span.end - 1] + 1

                # If a formatting tag sits strictly inside the matched phrase, drop the inner tag
                # to preserve the protected dictionary word atomically and record a notice.
                inner_slice = tagged_text[tagged_start:tagged_end]
                if _FMT_TAG_RE.search(inner_slice):
                    warnings.append(
                        f"{sentence_id}: Protected phrase '{span.matched_text}' spanned an inline "
                        "formatting boundary; inline tag collapsed around placeholder."
                    )

                pieces.append(tagged_text[cursor:tagged_start])
                pieces.append(f"[[{pid}]]")
                cursor = tagged_end

                occurrences.append(
                    PlaceholderOccurrence(
                        placeholder_id=pid,
                        entry_id=span.entry.entry_id,
                        sentence_id=sentence_id,
                        matched_text=span.matched_text,
                        english_term=span.entry.english_term,
                        start_char=span.start,
                        end_char=span.end,
                        location=location,
                        replacements=dict(span.entry.translations),
                    )
                )
            pieces.append(tagged_text[cursor:])
            return "".join(pieces), occurrences, warnings

        # Fallback: direct replacement on raw_text
        pieces = []
        cursor = 0
        for span in matches:
            pid = self._next_placeholder_id()
            pieces.append(raw_text[cursor : span.start])
            pieces.append(f"[[{pid}]]")
            cursor = span.end
            occurrences.append(
                PlaceholderOccurrence(
                    placeholder_id=pid,
                    entry_id=span.entry.entry_id,
                    sentence_id=sentence_id,
                    matched_text=span.matched_text,
                    english_term=span.entry.english_term,
                    start_char=span.start,
                    end_char=span.end,
                    location=location,
                    replacements=dict(span.entry.translations),
                )
            )
        pieces.append(raw_text[cursor:])
        return "".join(pieces), occurrences, warnings
