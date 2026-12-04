"""Automatic failover wrapper switching from primary provider to fallback on quota/errors."""

from __future__ import annotations

import logging
from collections.abc import Callable

from lang_converter.config import TargetLanguage
from lang_converter.models import PolishResult

logger = logging.getLogger("lang_converter.fallback")


def _should_failover(exc: Exception) -> bool:
    """Return True for quota exhaustion, rate limits, timeouts, or server/connection failures."""
    msg = str(exc).lower()
    keywords = (
        "quota",
        "resource_exhausted",
        "429",
        "rate limit",
        "ratelimit",
        "exhausted",
        "timeout",
        "500",
        "502",
        "503",
        "504",
        "internal",
        "unavailable",
        "api_key",
    )
    if any(k in msg for k in keywords):
        return True
    return isinstance(exc, (TimeoutError, ConnectionError, RuntimeError))


class FallbackProvider:
    """Wraps a primary provider (e.g. Gemini) and automatically switches to fallback (e.g. Ollama)."""

    def __init__(
        self,
        *,
        primary,
        fallback,
        on_fallback: Callable[[str], None] | None = None,
    ) -> None:
        self._primary = primary
        self._fallback = fallback
        self._on_fallback = on_fallback
        self._switched = False
        self.fallback_reason: str | None = None

    @property
    def name(self) -> str:
        return self._fallback.name if self._switched else self._primary.name

    @property
    def model(self) -> str:
        return self._fallback.model if self._switched else self._primary.model

    @property
    def switched(self) -> bool:
        return self._switched

    def _activate_fallback(self, exc: Exception) -> None:
        if not self._switched:
            self._switched = True
            self.fallback_reason = (
                f"{self._primary.name} ({self._primary.model}) unavailable ({type(exc).__name__}); "
                f"switched automatically to {self._fallback.name} ({self._fallback.model})."
            )
            logger.warning(
                "Provider failover primary=%s:%s -> fallback=%s:%s reason=%s",
                self._primary.name,
                self._primary.model,
                self._fallback.name,
                self._fallback.model,
                type(exc).__name__,
            )
            if self._on_fallback is not None:
                self._on_fallback(self.fallback_reason)

    async def generate_json(
        self,
        *,
        system_instruction: str,
        prompt: str,
        schema: dict,
    ) -> dict:
        if not self._switched and hasattr(self._primary, "generate_json"):
            try:
                return await self._primary.generate_json(
                    system_instruction=system_instruction,
                    prompt=prompt,
                    schema=schema,
                )
            except Exception as exc:
                if not _should_failover(exc):
                    raise
                self._activate_fallback(exc)

        return await self._fallback.generate_json(
            system_instruction=system_instruction,
            prompt=prompt,
            schema=schema,
        )

    async def translate_sentence(
        self,
        *,
        sentence_id: str,
        protected_text: str,
        target_lang: TargetLanguage,
        context_prev: str | None = None,
        context_next: str | None = None,
        retry_feedback: str | None = None,
    ) -> str:
        if not self._switched:
            try:
                return await self._primary.translate_sentence(
                    sentence_id=sentence_id,
                    protected_text=protected_text,
                    target_lang=target_lang,
                    context_prev=context_prev,
                    context_next=context_next,
                    retry_feedback=retry_feedback,
                )
            except Exception as exc:
                if not _should_failover(exc):
                    raise
                self._activate_fallback(exc)

        return await self._fallback.translate_sentence(
            sentence_id=sentence_id,
            protected_text=protected_text,
            target_lang=target_lang,
            context_prev=context_prev,
            context_next=context_next,
            retry_feedback=retry_feedback,
        )

    async def polish_sentence(
        self,
        *,
        sentence_id: str,
        original_english: str,
        translated_text: str,
        target_lang: TargetLanguage,
        protected_values: list[str],
    ) -> PolishResult:
        if not self._switched:
            try:
                return await self._primary.polish_sentence(
                    sentence_id=sentence_id,
                    original_english=original_english,
                    translated_text=translated_text,
                    target_lang=target_lang,
                    protected_values=protected_values,
                )
            except Exception as exc:
                if not _should_failover(exc):
                    raise
                self._activate_fallback(exc)

        return await self._fallback.polish_sentence(
            sentence_id=sentence_id,
            original_english=original_english,
            translated_text=translated_text,
            target_lang=target_lang,
            protected_values=protected_values,
        )

    async def translate_batch(
        self,
        *,
        items: list[tuple[str, str]],
        target_lang: TargetLanguage,
    ) -> dict[str, str]:
        if not self._switched and hasattr(self._primary, "translate_batch"):
            try:
                return await self._primary.translate_batch(items=items, target_lang=target_lang)
            except Exception as exc:
                if not _should_failover(exc):
                    raise
                self._activate_fallback(exc)

        if hasattr(self._fallback, "translate_batch"):
            return await self._fallback.translate_batch(items=items, target_lang=target_lang)

        results: dict[str, str] = {}
        for sid, txt in items:
            results[sid] = await self._fallback.translate_sentence(
                sentence_id=sid,
                protected_text=txt,
                target_lang=target_lang,
            )
        return results

    async def polish_batch(
        self,
        *,
        items: list[dict],
        target_lang: TargetLanguage,
    ) -> dict[str, PolishResult]:
        if not self._switched and hasattr(self._primary, "polish_batch"):
            try:
                return await self._primary.polish_batch(items=items, target_lang=target_lang)
            except Exception as exc:
                if not _should_failover(exc):
                    raise
                self._activate_fallback(exc)

        if hasattr(self._fallback, "polish_batch"):
            return await self._fallback.polish_batch(items=items, target_lang=target_lang)

        results: dict[str, PolishResult] = {}
        for item in items:
            results[item["sentence_id"]] = await self._fallback.polish_sentence(
                sentence_id=item["sentence_id"],
                original_english=item["original_english"],
                translated_text=item["translated_text"],
                target_lang=target_lang,
                protected_values=item["protected_values"],
            )
        return results
