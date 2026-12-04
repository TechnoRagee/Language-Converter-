"""Tests for GeminiProvider model discovery, filtering, and UI ranking."""

from __future__ import annotations

from types import SimpleNamespace

from google import genai

from lang_converter.providers.gemini_provider import DEFAULT_GEMINI_MODELS, GeminiProvider
from lang_converter.ui.translate_view import _gemini_model_hint, _rank_gemini_model


def test_gemini_model_filtering_and_ranking(monkeypatch) -> None:
    fake_models = [
        SimpleNamespace(name="models/gemini-2.5-flash"),
        SimpleNamespace(name="models/gemini-4-hydrogen"),
        SimpleNamespace(name="models/gemini-4-argon"),
        SimpleNamespace(name="models/gemini-3.8-flash-tts"),
        SimpleNamespace(name="models/gemini-nano-banana-2.1"),
        SimpleNamespace(name="models/gemini-3.8-flash"),
        SimpleNamespace(name="models/gemini-3.1-flash-lite"),
        SimpleNamespace(name="models/gemini-3.5-flash-lite"),
        SimpleNamespace(name="models/gemma-4-31b-it"),
    ]

    class _FakeModels:
        def list(self):
            return fake_models

    class _FakeClient:
        def __init__(self, api_key: str):
            self.models = _FakeModels()

    monkeypatch.setattr(genai, "Client", _FakeClient)
    models = GeminiProvider.list_available_models(api_key="test-key")
    assert "gemini-3.8-flash-tts" not in models
    assert "gemini-nano-banana-2.1" not in models
    assert "gemini-4-argon" not in models

    ranked = sorted(models, key=_rank_gemini_model)
    assert ranked[0] == "gemini-3.5-flash-lite"
    assert ranked[1] == "gemini-3.1-flash-lite"
    assert "Free Tier" in _gemini_model_hint(ranked[0])


def test_gemini_list_falls_back_when_no_key(monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    models = GeminiProvider.list_available_models(api_key="")
    assert models == DEFAULT_GEMINI_MODELS
