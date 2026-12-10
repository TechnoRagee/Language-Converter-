"""End-to-end integration test from plain text through export and Processing Report."""

from __future__ import annotations

from lang_converter.config import ALL_LANGUAGES
from lang_converter.export import DocxExporter, FinalValidator, TextExporter
from lang_converter.models import JobStatus
from lang_converter.pipeline import TranslationOrchestrator
from lang_converter.providers import MockProvider
from lang_converter.reporting import ReportBuilder
from lang_converter.review import ReviewManager
from lang_converter.storage import SQLiteStore


async def test_end_to_end_plain_text_pipeline_and_report(tmp_settings, seeded_dict) -> None:
    store = SQLiteStore(tmp_settings.db_path)
    orchestrator = TranslationOrchestrator(
        settings=tmp_settings,
        store=store,
        dictionary_manager=seeded_dict,
        provider=MockProvider(),
    )
    text = "Our company supports innovation.\n\nThe budget is approved."
    job_id = await orchestrator.run_text_job(text, source_name="keynote.txt", auto_approve_passed=False)

    review = ReviewManager(store)
    approved = review.approve_all_unflagged(job_id)
    assert approved == 12  # 2 sentences x 6 languages
    review.approve_document(job_id)

    final_val = FinalValidator(store).validate_before_export(job_id)
    assert final_val.passed is True

    texts, paths = TextExporter.export_files(
        output_dir=tmp_settings.jobs_dir / job_id / "output",
        base_name="keynote.txt",
        blocks=store.get_blocks(job_id),
        translations=store.get_translations(job_id),
    )
    assert len(texts) == 6
    assert len(paths) == 6
    for lang in ALL_LANGUAGES:
        assert paths[lang].exists()

    job = store.get_job(job_id)
    assert job is not None
    job.status = JobStatus.EXPORTED
    store.save_job(job)

    report = ReportBuilder(store).build(
        job_id,
        export_files=[p.name for p in paths.values()],
    )
    assert report.total_sentences == 2
    assert report.total_protected_occurrences == 2
    assert report.total_approved_sentences == 2
    assert report.total_failed_sentences == 0
    assert len(report.language_rows) == 6

    md = ReportBuilder.to_markdown(report)
    assert "keynote.txt" in md
    assert "Bengali" in md
    assert "Marathi" in md


async def test_multi_sentence_batched_pipeline_auto_approves(tmp_settings, seeded_dict) -> None:
    tmp_settings.batch_size = 3
    store = SQLiteStore(tmp_settings.db_path)
    orchestrator = TranslationOrchestrator(
        settings=tmp_settings,
        store=store,
        dictionary_manager=seeded_dict,
        provider=MockProvider(),
    )
    text = (
        "Sentence one from our company. "
        "Sentence two covers the budget. "
        "Sentence three outlines growth. "
        "Sentence four discusses research. "
        "Sentence five lists milestones. "
        "Sentence six reviews staffing. "
        "Sentence seven concludes the briefing."
    )
    job_id = await orchestrator.run_text_job(text, source_name="batched.txt", auto_approve_passed=True)
    ok, reasons = ReviewManager(store).can_export(job_id)
    assert ok is True
    assert reasons == []
    assert len(store.get_translations(job_id)) == 7 * 6

    docx_paths = DocxExporter.export_plain_text_docx(
        output_dir=tmp_settings.jobs_dir / job_id / "output",
        base_name="batched.txt",
        blocks=store.get_blocks(job_id),
        translations=store.get_translations(job_id),
    )
    assert len(docx_paths) == 6
    for lang in ALL_LANGUAGES:
        assert docx_paths[lang].suffix == ".docx"
        assert docx_paths[lang].exists()


async def test_subset_target_languages_end_to_end(tmp_settings, seeded_dict) -> None:
    from lang_converter.config import TargetLanguage

    store = SQLiteStore(tmp_settings.db_path)
    orchestrator = TranslationOrchestrator(
        settings=tmp_settings,
        store=store,
        dictionary_manager=seeded_dict,
        provider=MockProvider(),
    )
    chosen = [TargetLanguage.HINDI, TargetLanguage.TAMIL]
    job_id = await orchestrator.run_text_job(
        "Our company supports growth.",
        source_name="subset.txt",
        target_languages=chosen,
        auto_approve_passed=True,
    )

    job = store.get_job(job_id)
    assert job is not None
    assert job.target_languages == chosen
    assert len(store.get_translations(job_id)) == 2

    ok, reasons = ReviewManager(store).can_export(job_id)
    assert ok is True
    assert reasons == []

    val = FinalValidator(store).validate_before_export(job_id)
    assert val.passed is True

    texts, txt_paths = TextExporter.export_files(
        output_dir=tmp_settings.jobs_dir / job_id / "output",
        base_name="subset.txt",
        blocks=store.get_blocks(job_id),
        translations=store.get_translations(job_id),
        target_languages=chosen,
    )
    assert set(texts.keys()) == set(chosen)
    assert set(txt_paths.keys()) == set(chosen)

    report = ReportBuilder(store).build(job_id)
    assert [r.language for r in report.language_rows] == chosen
