"""Tests for OllamaProvider batching, model discovery, and UI ranking."""

from __future__ import annotations

import json

import httpx

from lang_converter.config import TargetLanguage
from lang_converter.providers.external_providers import OllamaProvider
from lang_converter.ui.translate_view import _rank_ollama_model


def test_list_available_models_and_ranking(monkeypatch) -> None:
    def fake_get(url: str, timeout: float = 1.5):
        return httpx.Response(
            200,
            json={
                "models": [
                    {"name": "llama3.2:1b"},
                    {"name": "codegemma:latest"},
                    {"name": "llama3.1:latest"},
                    {"name": "qwen3.5:cloud"},
                    {"name": "glm-5.3-flash:cloud"},
                ]
            },
            request=httpx.Request("GET", url),
        )

    monkeypatch.setattr(httpx, "get", fake_get)
    models = OllamaProvider.list_available_models("http://localhost:11434")
    ranked = sorted(models, key=_rank_ollama_model)
    assert ranked[0] == "glm-5.3-flash:cloud"
    assert ranked[1] == "llama3.1:latest"
    assert set(ranked[2:]) == {"codegemma:latest", "llama3.2:1b", "qwen3.5:cloud"}


async def test_ollama_provider_batch_translate_and_polish(monkeypatch) -> None:
    captured_payloads: list[dict] = []

    async def fake_post(self, url: str, json: dict):
        captured_payloads.append(json)
        if "Polish grammar" in json["messages"][1]["content"]:
            body = {
                "items": [
                    {
                        "sentence_id": "S001",
                        "polished_text": "यह एक परीक्षण है।",
                        "meaning_preserved": True,
                        "uncertainty_flag": False,
                        "grammar_notes": "Clean.",
                    }
                ]
            }
        else:
            body = {
                "items": [
                    {"sentence_id": "S001", "translated_text": "यह एक परीक्षण है।"}
                ]
            }
        return httpx.Response(
            200,
            json={"message": {"content": json_lib.dumps(body)}},
            request=httpx.Request("POST", url),
        )

    import json as json_lib

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    provider = OllamaProvider(model="qwen3.5:cloud", num_ctx=32768)

    tr_map = await provider.translate_batch(
        items=[("S001", "This is a test.")],
        target_lang=TargetLanguage.HINDI,
    )
    assert tr_map == {"S001": "यह एक परीक्षण है।"}

    pol_map = await provider.polish_batch(
        items=[
            {
                "sentence_id": "S001",
                "original_english": "This is a test.",
                "translated_text": tr_map["S001"],
                "protected_values": [],
            }
        ],
        target_lang=TargetLanguage.HINDI,
    )
    assert pol_map["S001"].polished_text == "यह एक परीक्षण है।"
    assert captured_payloads[0]["options"]["num_ctx"] == 32768
