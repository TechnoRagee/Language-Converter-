"""OpenAI, Anthropic, and local Ollama pluggable provider adapters."""

from __future__ import annotations

import os

import httpx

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


class OpenAIProvider:
    """Async adapter for OpenAI Chat Completions JSON mode."""

    name = "openai"

    def __init__(self, model: str = "gpt-4o-mini", api_key: str | None = None) -> None:
        self.model = model
        self._api_key = api_key or os.getenv("OPENAI_API_KEY")
        if not self._api_key:
            raise RuntimeError("OPENAI_API_KEY is not set.")

    async def _chat_json(self, system: str, user: str) -> dict:
        async with httpx.AsyncClient(timeout=90.0) as client:
            resp = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {self._api_key}"},
                json={
                    "model": self.model,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                },
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
            return extract_json_payload(content)

    async def generate_json(
        self,
        *,
        system_instruction: str,
        prompt: str,
        schema: dict,
    ) -> dict:
        sys_msg = system_instruction + f"\nRespond with ONLY valid JSON matching schema: {schema}"
        return await self._chat_json(sys_msg, prompt)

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
        sys_msg = (
            build_translation_system_instruction(target_lang)
            + '\nRespond with JSON: {"translated_text": "..."}'
        )
        user_msg = build_translation_user_prompt(
            sentence_id=sentence_id,
            protected_text=protected_text,
            target_lang=target_lang,
            context_prev=context_prev,
            context_next=context_next,
            retry_feedback=retry_feedback,
        )
        data = await self._chat_json(sys_msg, user_msg)
        return TranslationResponseSchema.model_validate(data).translated_text.strip()

    async def polish_sentence(
        self,
        *,
        sentence_id: str,
        original_english: str,
        translated_text: str,
        target_lang: TargetLanguage,
        protected_values: list[str],
    ) -> PolishResult:
        sys_msg = (
            build_polish_system_instruction(target_lang)
            + '\nRespond with JSON: {"polished_text": "...", "meaning_preserved": true, '
            '"uncertainty_flag": false, "grammar_notes": "..."}'
        )
        user_msg = build_polish_user_prompt(
            sentence_id=sentence_id,
            original_english=original_english,
            translated_text=translated_text,
            target_lang=target_lang,
            protected_values=protected_values,
        )
        parsed = PolishResponseSchema.model_validate(await self._chat_json(sys_msg, user_msg))
        return PolishResult(
            polished_text=parsed.polished_text.strip(),
            meaning_preserved=parsed.meaning_preserved,
            uncertainty_flag=parsed.uncertainty_flag,
            grammar_notes=parsed.grammar_notes.strip(),
        )


class AnthropicProvider:
    """Async adapter for Anthropic Messages API."""

    name = "anthropic"

    def __init__(self, model: str = "claude-sonnet-4-20250514", api_key: str | None = None) -> None:
        self.model = model
        self._api_key = api_key or os.getenv("ANTHROPIC_API_KEY")
        if not self._api_key:
            raise RuntimeError("ANTHROPIC_API_KEY is not set.")

    async def _message_json(self, system: str, user: str) -> dict:
        async with httpx.AsyncClient(timeout=90.0) as client:
            resp = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": self._api_key,
                    "anthropic-version": "2023-06-01",
                },
                json={
                    "model": self.model,
                    "max_tokens": 1024,
                    "system": system,
                    "messages": [{"role": "user", "content": user}],
                },
            )
            resp.raise_for_status()
            text = resp.json()["content"][0]["text"]
            return extract_json_payload(text)

    async def generate_json(
        self,
        *,
        system_instruction: str,
        prompt: str,
        schema: dict,
    ) -> dict:
        sys_msg = system_instruction + f"\nReturn ONLY valid JSON matching schema: {schema}"
        return await self._message_json(sys_msg, prompt)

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
        sys_msg = (
            build_translation_system_instruction(target_lang)
            + '\nReturn ONLY JSON: {"translated_text": "..."}'
        )
        user_msg = build_translation_user_prompt(
            sentence_id=sentence_id,
            protected_text=protected_text,
            target_lang=target_lang,
            context_prev=context_prev,
            context_next=context_next,
            retry_feedback=retry_feedback,
        )
        return TranslationResponseSchema.model_validate(
            await self._message_json(sys_msg, user_msg)
        ).translated_text.strip()

    async def polish_sentence(
        self,
        *,
        sentence_id: str,
        original_english: str,
        translated_text: str,
        target_lang: TargetLanguage,
        protected_values: list[str],
    ) -> PolishResult:
        sys_msg = (
            build_polish_system_instruction(target_lang)
            + '\nReturn ONLY JSON: {"polished_text": "...", "meaning_preserved": true, '
            '"uncertainty_flag": false, "grammar_notes": "..."}'
        )
        user_msg = build_polish_user_prompt(
            sentence_id=sentence_id,
            original_english=original_english,
            translated_text=translated_text,
            target_lang=target_lang,
            protected_values=protected_values,
        )
        parsed = PolishResponseSchema.model_validate(
            await self._message_json(sys_msg, user_msg)
        )
        return PolishResult(
            polished_text=parsed.polished_text.strip(),
            meaning_preserved=parsed.meaning_preserved,
            uncertainty_flag=parsed.uncertainty_flag,
            grammar_notes=parsed.grammar_notes.strip(),
        )


class OllamaProvider:
    """Async adapter for locally hosted and Ollama-cloud models."""

    name = "ollama"

    def __init__(
        self,
        model: str = "llama3.1:latest",
        base_url: str | None = None,
        num_ctx: int = 32768,
    ) -> None:
        self.model = model
        self._base_url = (base_url or os.getenv("OLLAMA_BASE_URL") or "http://localhost:11434").rstrip("/")
        self._num_ctx = num_ctx

    @staticmethod
    def list_available_models(base_url: str | None = None) -> list[str]:
        """Return model names currently available on the local Ollama server."""
        url = (base_url or os.getenv("OLLAMA_BASE_URL") or "http://localhost:11434").rstrip("/")
        try:
            resp = httpx.get(f"{url}/api/tags", timeout=1.5)
            resp.raise_for_status()
            models = resp.json().get("models", [])
            return [m["name"] for m in models if isinstance(m, dict) and m.get("name")]
        except Exception:
            return []

    async def _chat_json(
        self,
        system: str,
        user: str,
        *,
        timeout_s: float = 120.0,
        response_format: str | dict = "json",
    ) -> dict:
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            resp = await client.post(
                f"{self._base_url}/api/chat",
                json={
                    "model": self.model,
                    "format": response_format,
                    "stream": False,
                    "options": {"num_ctx": self._num_ctx},
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                },
            )
            if resp.status_code >= 400:
                try:
                    err_msg = resp.json().get("error") or resp.text
                except Exception:
                    err_msg = resp.text
                raise RuntimeError(
                    f"Ollama error ({resp.status_code}) for model '{self.model}': {err_msg}"
                )
            content = resp.json()["message"]["content"]
            return extract_json_payload(content)

    async def generate_json(
        self,
        *,
        system_instruction: str,
        prompt: str,
        schema: dict,
    ) -> dict:
        # Use Ollama's native structured output schema without echoing raw $defs in prompt text
        required_keys = list(schema.get("properties", {}).keys())
        sys_msg = (
            system_instruction
            + f"\nReturn ONLY a valid JSON data object (NOT a schema) with keys: {required_keys}."
        )
        return await self._chat_json(
            sys_msg,
            prompt,
            timeout_s=120.0,
            response_format=schema,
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
        sys_msg = (
            build_translation_system_instruction(target_lang)
            + '\nReturn ONLY JSON: {"translated_text": "..."}'
        )
        user_msg = build_translation_user_prompt(
            sentence_id=sentence_id,
            protected_text=protected_text,
            target_lang=target_lang,
            context_prev=context_prev,
            context_next=context_next,
            retry_feedback=retry_feedback,
        )
        return TranslationResponseSchema.model_validate(
            await self._chat_json(sys_msg, user_msg)
        ).translated_text.strip()

    async def polish_sentence(
        self,
        *,
        sentence_id: str,
        original_english: str,
        translated_text: str,
        target_lang: TargetLanguage,
        protected_values: list[str],
    ) -> PolishResult:
        sys_msg = (
            build_polish_system_instruction(target_lang)
            + '\nReturn ONLY JSON: {"polished_text": "...", "meaning_preserved": true, '
            '"uncertainty_flag": false, "grammar_notes": "..."}'
        )
        user_msg = build_polish_user_prompt(
            sentence_id=sentence_id,
            original_english=original_english,
            translated_text=translated_text,
            target_lang=target_lang,
            protected_values=protected_values,
        )
        parsed = PolishResponseSchema.model_validate(await self._chat_json(sys_msg, user_msg))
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
        sys_msg = (
            build_translation_system_instruction(target_lang)
            + '\nReturn ONLY JSON matching: {"items": [{"sentence_id": "S001", "translated_text": "..."}]}'
        )
        user_msg = build_batch_translation_user_prompt(items=items, target_lang=target_lang)
        parsed = BatchTranslationResponseSchema.model_validate(
            await self._chat_json(sys_msg, user_msg, timeout_s=180.0)
        )
        return {item.sentence_id: item.translated_text.strip() for item in parsed.items}

    async def polish_batch(
        self,
        *,
        items: list[dict],
        target_lang: TargetLanguage,
    ) -> dict[str, PolishResult]:
        sys_msg = (
            build_polish_system_instruction(target_lang)
            + '\nReturn ONLY JSON matching: {"items": [{"sentence_id": "S001", '
            '"polished_text": "...", "meaning_preserved": true, '
            '"uncertainty_flag": false, "grammar_notes": "..."}]}'
        )
        user_msg = build_batch_polish_user_prompt(items=items, target_lang=target_lang)
        parsed = BatchPolishResponseSchema.model_validate(
            await self._chat_json(sys_msg, user_msg, timeout_s=180.0)
        )
        return {
            item.sentence_id: PolishResult(
                polished_text=item.polished_text.strip(),
                meaning_preserved=item.meaning_preserved,
                uncertainty_flag=item.uncertainty_flag,
                grammar_notes=item.grammar_notes.strip(),
            )
            for item in parsed.items
        }
