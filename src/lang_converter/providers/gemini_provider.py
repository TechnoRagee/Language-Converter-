"""Google Gemini API provider using google-genai async generate_content."""

from __future__ import annotations

import asyncio
from collections import deque
import os
import re
import time

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from lang_converter.config import TargetLanguage
from lang_converter.models import PolishResult
from lang_converter.providers.base import (
    BatchPolishResponseSchema,
    BatchTranslationResponseSchema,
    PolishResponseSchema,
    TranslationResponseSchema,
    build_batch_polish_user_prompt,
    build_batch_translation_user_prompt,
    build_polish_system_instruction,
    build_polish_user_prompt,
    build_translation_system_instruction,
    build_translation_user_prompt,
    extract_json_payload,
)

_RETRY_DELAY_RE = re.compile(r"retryDelay['\":\s]+(\d+(?:\.\d+)?)s", re.IGNORECASE)

DEFAULT_GEMINI_MODELS: list[str] = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.6-flash",
    "gemini-3.7-flash",
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
    "gemini-4-carbon",
    "gemini-4-neon",
    "gemma-4-31b-it",
    "gemma-4-26b-a4b-it",
]

_EXCLUDED_MODEL_KEYWORDS = (
    "image",
    "tts",
    "embedding",
    "omni",
    "transcribe",
    "nano-banana",
    "antigravity",
    "deep-research",
    "live",
    "gemini-4-argon",
)


class GeminiProvider:
    """Async Gemini provider powered by `client.aio.models.generate_content`."""

    name = "gemini"

    def __init__(
        self,
        model: str = "gemini-3.5-flash-lite",
        api_key: str | None = None,
        min_request_interval_s: float = 0.4,
        rpm_limit: int = 14,
    ) -> None:
        self.model = model
        resolved_key = (api_key or os.getenv("GEMINI_API_KEY") or "").strip()
        if not resolved_key:
            raise RuntimeError(
                "GEMINI_API_KEY is not set. Configure it in .env or your environment variables."
            )
        self._client = genai.Client(api_key=resolved_key)
        self._min_interval_s = min_request_interval_s
        self._rpm_limit = max(0, rpm_limit)
        self._pace_lock = asyncio.Lock()
        self._last_request_ts = 0.0
        self._recent_timestamps: deque[float] = deque()

    @staticmethod
    def list_available_models(api_key: str | None = None) -> list[str]:
        """Return text-generation Gemini/Gemma models accessible to the configured API key."""
        resolved_key = (api_key or os.getenv("GEMINI_API_KEY") or "").strip()
        if not resolved_key:
            return list(DEFAULT_GEMINI_MODELS)
        try:
            client = genai.Client(api_key=resolved_key)
            names: list[str] = []
            for m in client.models.list():
                raw_name = getattr(m, "name", "") or ""
                short = raw_name.removeprefix("models/").strip()
                if not short:
                    continue
                low = short.lower()
                if any(k in low for k in _EXCLUDED_MODEL_KEYWORDS):
                    continue
                if low.startswith(("gemini-", "gemma-")):
                    names.append(short)
            return names or list(DEFAULT_GEMINI_MODELS)
        except Exception:
            return list(DEFAULT_GEMINI_MODELS)

    async def _pace(self) -> None:
        async with self._pace_lock:
            now = time.monotonic()
            # Sliding 60-second window limiter to stay under Free Tier RPM caps
            if self._rpm_limit > 0:
                while self._recent_timestamps and (now - self._recent_timestamps[0]) >= 60.5:
                    self._recent_timestamps.popleft()
                if len(self._recent_timestamps) >= self._rpm_limit:
                    window_wait = 60.5 - (now - self._recent_timestamps[0])
                    if window_wait > 0:
                        await asyncio.sleep(window_wait)
                    now = time.monotonic()
                    while self._recent_timestamps and (now - self._recent_timestamps[0]) >= 60.5:
                        self._recent_timestamps.popleft()

            wait_s = self._min_interval_s - (now - self._last_request_ts)
            if wait_s > 0:
                await asyncio.sleep(wait_s)
                now = time.monotonic()

            self._last_request_ts = now
            if self._rpm_limit > 0:
                self._recent_timestamps.append(now)

    @staticmethod
    def _is_daily_quota_exhausted(msg: str) -> bool:
        return "GenerateRequestsPerDay" in msg or "PerDay" in msg

    @staticmethod
    def _parse_retry_delay(msg: str, default_s: float) -> float:
        m = _RETRY_DELAY_RE.search(msg)
        if not m:
            return default_s
        try:
            return min(max(float(m.group(1)) + 1.0, default_s), 35.0)
        except ValueError:
            return default_s

    async def _generate_json(
        self,
        *,
        system_instruction: str,
        prompt: str,
        schema: dict,
        timeout_s: float = 60.0,
    ) -> dict:
        backoff_delays = (3.0, 8.0, 16.0)
        for attempt in range(len(backoff_delays) + 1):
            await self._pace()
            try:
                response = await asyncio.wait_for(
                    self._client.aio.models.generate_content(
                        model=self.model,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            system_instruction=system_instruction,
                            response_mime_type="application/json",
                            response_json_schema=schema,
                        ),
                    ),
                    timeout=timeout_s,
                )
                return extract_json_payload(response.text or "")
            except genai_errors.APIError as exc:
                msg = str(exc)
                if self._is_daily_quota_exhausted(msg):
                    raise RuntimeError(
                        f"Daily Free Tier quota exhausted for model '{self.model}'. "
                        "Switch to 'gemini-3.5-flash-lite' (or another model) in Settings, or enable billing."
                    ) from exc
                is_transient = exc.code in {429, 500, 502, 503, 504}
                if is_transient and attempt < len(backoff_delays):
                    delay = self._parse_retry_delay(msg, backoff_delays[attempt])
                    await asyncio.sleep(delay)
                    continue
                raise

        raise RuntimeError("Gemini request failed after transient backoff retries.")

    async def generate_json(
        self,
        *,
        system_instruction: str,
        prompt: str,
        schema: dict,
    ) -> dict:
        """Execute a structured JSON generation request."""
        return await self._generate_json(
            system_instruction=system_instruction,
            prompt=prompt,
            schema=schema,
            timeout_s=45.0,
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
        payload = await self._generate_json(
            system_instruction=build_translation_system_instruction(target_lang),
            prompt=build_translation_user_prompt(
                sentence_id=sentence_id,
                protected_text=protected_text,
                target_lang=target_lang,
                context_prev=context_prev,
                context_next=context_next,
                retry_feedback=retry_feedback,
            ),
            schema=TranslationResponseSchema.model_json_schema(),
        )
        parsed = TranslationResponseSchema.model_validate(payload)
        return parsed.translated_text.strip()

    async def polish_sentence(
        self,
        *,
        sentence_id: str,
        original_english: str,
        translated_text: str,
        target_lang: TargetLanguage,
        protected_values: list[str],
    ) -> PolishResult:
        payload = await self._generate_json(
            system_instruction=build_polish_system_instruction(target_lang),
            prompt=build_polish_user_prompt(
                sentence_id=sentence_id,
                original_english=original_english,
                translated_text=translated_text,
                target_lang=target_lang,
                protected_values=protected_values,
            ),
            schema=PolishResponseSchema.model_json_schema(),
        )
        parsed = PolishResponseSchema.model_validate(payload)
        return PolishResult(
            polished_text=parsed.polished_text.strip(),
            meaning_preserved=parsed.meaning_preserved,
            uncertainty_flag=parsed.uncertainty_flag,
            grammar_notes=parsed.grammar_notes.strip(),
        )

    async def translate_batch(
        self,
        *,
        items: list[tuple[str, str]],
        target_lang: TargetLanguage,
    ) -> dict[str, str]:
        payload = await self._generate_json(
            system_instruction=build_translation_system_instruction(target_lang),
            prompt=build_batch_translation_user_prompt(items=items, target_lang=target_lang),
            schema=BatchTranslationResponseSchema.model_json_schema(),
            timeout_s=90.0,
        )
        parsed = BatchTranslationResponseSchema.model_validate(payload)
        return {item.sentence_id: item.translated_text.strip() for item in parsed.items}

    async def polish_batch(
        self,
        *,
        items: list[dict],
        target_lang: TargetLanguage,
    ) -> dict[str, PolishResult]:
        payload = await self._generate_json(
            system_instruction=build_polish_system_instruction(target_lang),
            prompt=build_batch_polish_user_prompt(items=items, target_lang=target_lang),
            schema=BatchPolishResponseSchema.model_json_schema(),
            timeout_s=90.0,
        )
        parsed = BatchPolishResponseSchema.model_validate(payload)
        return {
            item.sentence_id: PolishResult(
                polished_text=item.polished_text.strip(),
                meaning_preserved=item.meaning_preserved,
                uncertainty_flag=item.uncertainty_flag,
                grammar_notes=item.grammar_notes.strip(),
            )
            for item in parsed.items
        }
