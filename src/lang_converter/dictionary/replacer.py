"""Deterministic Python placeholder replacement engine."""

from __future__ import annotations

import re

from lang_converter.config import TargetLanguage
from lang_converter.models import PlaceholderOccurrence

PLACEHOLDER_TOKEN_RE = re.compile(r"\[\[(W\d{4,})\]\]")


class ReplacementError(ValueError):
    """Raised when deterministic placeholder replacement encounters an invalid state."""


class PlaceholderReplacer:
    """Replaces [[Wxxxx]] placeholders using recorded language-specific mappings."""

    @staticmethod
    def replace(
        translated_with_placeholders: str,
        occurrences: list[PlaceholderOccurrence],
        language: TargetLanguage,
    ) -> tuple[str, list[dict[str, str]]]:
        """Replace placeholders in `translated_with_placeholders` for `language`.

        Returns `(replaced_text, audit_records)`.
        """
        occ_by_id = {occ.placeholder_id: occ for occ in occurrences}
        audit_records: list[dict[str, str]] = []

        def _sub(match: re.Match[str]) -> str:
            pid = match.group(1)
            occ = occ_by_id.get(pid)
            if occ is None:
                raise ReplacementError(
                    f"Unexpected placeholder [[{pid}]] not found in occurrence map."
                )
            replacement = occ.replacements.get(language)
            if replacement is None or not replacement.strip():
                raise ReplacementError(
                    f"Missing replacement value for [[{pid}]] in language '{language.value}'."
                )
            audit_records.append(
                {
                    "placeholder_id": pid,
                    "entry_id": occ.entry_id,
                    "english_match": occ.matched_text,
                    "language": language.value,
                    "replacement": replacement,
                }
            )
            return replacement

        replaced = PLACEHOLDER_TOKEN_RE.sub(_sub, translated_with_placeholders)
        return replaced, audit_records
