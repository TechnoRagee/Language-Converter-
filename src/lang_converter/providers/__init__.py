"""Translation provider factory and exports."""

from __future__ import annotations

from collections.abc import Callable

from lang_converter.config import Settings
from lang_converter.providers.base import TranslationProvider
from lang_converter.providers.external_providers import (
    AnthropicProvider,
    OllamaProvider,
    OpenAIProvider,
)
from lang_converter.providers.fallback_provider import FallbackProvider
from lang_converter.providers.gemini_provider import GeminiProvider
from lang_converter.providers.mock_provider import MockProvider

__all__ = [
    "AnthropicProvider",
    "FallbackProvider",
    "GeminiProvider",
    "MockProvider",
    "OllamaProvider",
    "OpenAIProvider",
    "TranslationProvider",
    "create_provider",
    "create_provider_with_fallback",
]


def create_provider(
    provider_name: str,
    model_name: str | None = None,
    settings: Settings | None = None,
) -> TranslationProvider:
    """Instantiate a configured TranslationProvider by name."""
    name = provider_name.strip().lower()
    if name == "gemini":
        return GeminiProvider(
            model=model_name or (settings.model if settings else "gemini-3.5-flash-lite"),
            rpm_limit=settings.rpm_limit if settings else 14,
        )
    if name == "openai":
        return OpenAIProvider(model=model_name or "gpt-4o-mini")
    if name == "anthropic":
        return AnthropicProvider(model=model_name or "claude-sonnet-4-20250514")
    if name == "ollama":
        base_url = settings.ollama_base_url if settings else None
        return OllamaProvider(model=model_name or "llama3.1:latest", base_url=base_url)
    if name == "mock":
        return MockProvider(model=model_name or "mock-deterministic-v1")
    raise ValueError(f"Unsupported translation provider: '{provider_name}'.")


def create_provider_with_fallback(
    provider_name: str,
    model_name: str | None = None,
    settings: Settings | None = None,
    *,
    enable_fallback: bool | None = None,
    fallback_provider_name: str | None = None,
    fallback_model_name: str | None = None,
    on_fallback: Callable[[str], None] | None = None,
) -> TranslationProvider:
    """Instantiate primary provider wrapped with automatic failover if enabled."""
    use_fallback = (
        settings.enable_fallback if (enable_fallback is None and settings is not None) else bool(enable_fallback)
    )
    fb_name = (
        fallback_provider_name
        or (settings.fallback_provider if settings is not None else "ollama")
    ).strip().lower()
    fb_model = fallback_model_name or (settings.fallback_model if settings is not None else "llama3.1:latest")

    norm_primary = provider_name.strip().lower()
    if not use_fallback or norm_primary in {"mock", fb_name}:
        return create_provider(provider_name, model_name, settings)

    fallback = create_provider(fb_name, fb_model, settings)
    try:
        primary = create_provider(provider_name, model_name, settings)
    except Exception as exc:
        if on_fallback is not None:
            on_fallback(
                f"{provider_name} initialization failed ({exc}); using {fb_name} ({fb_model})."
            )
        return fallback

    return FallbackProvider(primary=primary, fallback=fallback, on_fallback=on_fallback)
