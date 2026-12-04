"""AI-assisted Exception Dictionary suggestion & 6-language auto-fill service."""

from __future__ import annotations

import asyncio

from lang_converter.config import ALL_LANGUAGES, TargetLanguage
from lang_converter.providers.base import (
    HindiSuggestion,
    HindiSuggestionsResponseSchema,
    RemainingLanguagesResponseSchema,
    build_hindi_suggestions_prompts,
    build_remaining_languages_prompts,
)


class DictionaryAssistant:
    """Generates Hindi dictionary candidates and auto-fills the other 5 target languages."""

    def __init__(self, provider) -> None:
        self._provider = provider

    async def suggest_hindi(
        self,
        english_term: str,
        *,
        max_suggestions: int = 10,
    ) -> list[HindiSuggestion]:
        """Generate up to `max_suggestions` distinct Hindi options for `english_term`."""
        cleaned = " ".join(english_term.strip().split())
        if not cleaned:
            raise ValueError("Enter an English Word/Phrase before requesting suggestions.")

        if not hasattr(self._provider, "generate_json"):
            raise RuntimeError(
                f"Provider '{getattr(self._provider, 'name', 'unknown')}' does not support structured suggestions."
            )

        sys_msg, user_msg = build_hindi_suggestions_prompts(
            cleaned, max_suggestions=max_suggestions
        )
        payload = await self._provider.generate_json(
            system_instruction=sys_msg,
            prompt=user_msg,
            schema=HindiSuggestionsResponseSchema.model_json_schema(),
        )
        parsed = HindiSuggestionsResponseSchema.model_validate(payload)

        deduped: list[HindiSuggestion] = []
        seen: set[str] = set()
        for item in parsed.suggestions:
            val = item.hindi.strip()
            if not val:
                continue
            key = val.casefold()
            if key in seen:
                continue
            seen.add(key)
            deduped.append(
                HindiSuggestion(
                    hindi=val,
                    gloss=item.gloss.strip() or "Candidate translation",
                    kind=item.kind,
                )
            )
            if len(deduped) >= max_suggestions:
                break

        # Always ensure keeping original English spelling is offered as an explicit choice
        if cleaned.casefold() not in seen:
            deduped.append(
                HindiSuggestion(
                    hindi=cleaned,
                    gloss="Keep original English spelling",
                    kind="english_keep",
                )
            )

        return deduped

    async def generate_all_six_languages(
        self,
        *,
        english_term: str,
        selected_hindi: str,
        kind: str = "native",
        gloss: str = "",
    ) -> dict[TargetLanguage, str]:
        """Return all 6 target-language values anchored to `english_term` + `selected_hindi`."""
        cleaned_eng = " ".join(english_term.strip().split())
        cleaned_hi = selected_hindi.strip()
        if not cleaned_eng:
            raise ValueError("English Word/Phrase cannot be empty.")
        if not cleaned_hi:
            raise ValueError("Select or enter a Hindi word first.")

        if not hasattr(self._provider, "generate_json"):
            raise RuntimeError(
                f"Provider '{getattr(self._provider, 'name', 'unknown')}' does not support structured suggestions."
            )

        sys_msg, user_msg = build_remaining_languages_prompts(
            english_term=cleaned_eng,
            selected_hindi=cleaned_hi,
            kind=kind,
            gloss=gloss,
        )
        payload = await self._provider.generate_json(
            system_instruction=sys_msg,
            prompt=user_msg,
            schema=RemainingLanguagesResponseSchema.model_json_schema(),
        )
        parsed = RemainingLanguagesResponseSchema.model_validate(payload)

        result: dict[TargetLanguage, str] = {
            TargetLanguage.HINDI: cleaned_hi,
            TargetLanguage.TAMIL: parsed.tamil.strip(),
            TargetLanguage.MALAYALAM: parsed.malayalam.strip(),
            TargetLanguage.TELUGU: parsed.telugu.strip(),
            TargetLanguage.BENGALI: parsed.bengali.strip(),
            TargetLanguage.MARATHI: parsed.marathi.strip(),
        }

        missing = [lang for lang in ALL_LANGUAGES if not result.get(lang)]
        if missing:
            raise RuntimeError(
                "Suggestion response left empty language field(s): "
                + ", ".join(m.value for m in missing)
            )

        return result

    async def suggest_hindi_bulk(
        self,
        terms: list[str],
        *,
        max_suggestions: int = 8,
        max_concurrency: int = 2,
    ) -> tuple[dict[str, list[HindiSuggestion]], dict[str, str]]:
        """Generate Hindi suggestions for multiple English terms concurrently.

        Returns `(suggestions_by_term, errors_by_term)`.
        """
        cleaned_terms: list[str] = []
        seen: set[str] = set()
        for t in terms:
            norm = " ".join(t.strip().split())
            if norm and norm.casefold() not in seen:
                seen.add(norm.casefold())
                cleaned_terms.append(norm)

        sem = asyncio.Semaphore(max(1, max_concurrency))
        suggestions_map: dict[str, list[HindiSuggestion]] = {}
        errors_map: dict[str, str] = {}

        async def _one(term: str) -> None:
            try:
                async with sem:
                    suggestions_map[term] = await self.suggest_hindi(
                        term, max_suggestions=max_suggestions
                    )
            except Exception as exc:
                errors_map[term] = str(exc)

        await asyncio.gather(*[_one(t) for t in cleaned_terms])
        return suggestions_map, errors_map

    async def generate_all_six_bulk(
        self,
        selections: list[tuple[str, str, str, str]],
        *,
        max_concurrency: int = 2,
    ) -> tuple[dict[str, dict[TargetLanguage, str]], dict[str, str]]:
        """Generate all 6 target languages for multiple `(term, selected_hindi, kind, gloss)` items."""
        sem = asyncio.Semaphore(max(1, max_concurrency))
        results_map: dict[str, dict[TargetLanguage, str]] = {}
        errors_map: dict[str, str] = {}

        async def _one(term: str, hi: str, kind: str, gloss: str) -> None:
            try:
                async with sem:
                    results_map[term] = await self.generate_all_six_languages(
                        english_term=term,
                        selected_hindi=hi,
                        kind=kind,
                        gloss=gloss,
                    )
            except Exception as exc:
                errors_map[term] = str(exc)

        await asyncio.gather(*[_one(t, hi, k, g) for t, hi, k, g in selections])
        return results_map, errors_map
