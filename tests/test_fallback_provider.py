"""Tests for automatic primary-to-fallback provider failover."""

from __future__ import annotations

from lang_converter.config import TargetLanguage
from lang_converter.models import ApprovalStatus
from lang_converter.pipeline import TranslationOrchestrator
from lang_converter.providers import FallbackProvider, MockProvider
from lang_converter.review import ReviewManager
from lang_converter.storage import SQLiteStore


class _ExhaustedPrimaryProvider:
    name = "gemini"
    model = "gemini-3.5-flash-lite"

    def __init__(self) -> None:
        self.calls = 0

    async def translate_sentence(self, **kwargs) -> str:
        self.calls += 1
        raise RuntimeError("Daily Free Tier quota exhausted for model 'gemini-3.5-flash-lite'.")

    async def polish_sentence(self, **kwargs):
        self.calls += 1
        raise RuntimeError("Daily Free Tier quota exhausted.")

    async def translate_batch(self, **kwargs):
        self.calls += 1
        raise RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded.")

    async def polish_batch(self, **kwargs):
        self.calls += 1
        raise RuntimeError("429 RESOURCE_EXHAUSTED.")


async def test_fallback_provider_latches_and_completes_pipeline(tmp_settings, seeded_dict) -> None:
    events: list[str] = []
    primary = _ExhaustedPrimaryProvider()
    fallback = MockProvider(model="qwen3.5:cloud")
    wrapper = FallbackProvider(
        primary=primary,
        fallback=fallback,
        on_fallback=events.append,
    )

    store = SQLiteStore(tmp_settings.db_path)
    orch = TranslationOrchestrator(
        settings=tmp_settings,
        store=store,
        dictionary_manager=seeded_dict,
        provider=wrapper,
    )
    job_id = await orch.run_text_job(
        "Our company supports growth. The budget is approved.",
        auto_approve_passed=True,
    )

    assert wrapper.switched is True
    assert wrapper.name == "mock"
    assert primary.calls == 1  # Latches on first failure; never wastes extra calls
    assert len(events) == 1

    ok, reasons = ReviewManager(store).can_export(job_id)
    assert ok is True
    assert reasons == []

    job = store.get_job(job_id)
    assert job is not None
    assert job.model == "qwen3.5:cloud"
    trs = store.get_translations(job_id)
    assert all(t.approval_status == ApprovalStatus.APPROVED_FINAL for t in trs)
