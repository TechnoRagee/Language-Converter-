"""Tests for DOCX parsing, 6-file export, structural preservation, and FinalValidator."""

from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH

from lang_converter.config import ALL_LANGUAGES, LANGUAGE_SPECS
from lang_converter.export import DocxExporter, FinalValidator
from lang_converter.pipeline import TranslationOrchestrator
from lang_converter.providers import MockProvider
from lang_converter.review import ReviewManager
from lang_converter.storage import SQLiteStore


def _create_rich_sample_docx(path: Path) -> None:
    doc = Document()
    sec = doc.sections[0]
    sec.header.paragraphs[0].text = "Company Confidential Header"
    sec.footer.paragraphs[0].text = "Annual Budget Footer"

    h = doc.add_heading("Company Strategy", level=1)
    h.alignment = WD_ALIGN_PARAGRAPH.CENTER

    p_mixed = doc.add_paragraph()
    p_mixed.add_run("Our ")
    r_bold = p_mixed.add_run("company")
    r_bold.bold = True
    p_mixed.add_run(" manages a flexible budget.")

    doc.add_paragraph("First bullet item.", style="List Bullet")
    doc.add_page_break()

    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "Department"
    tbl.cell(0, 1).text = "Budget"
    tbl.cell(1, 0).text = "Operations"
    tbl.cell(1, 1).text = "Approved by company."

    doc.save(str(path))


async def test_docx_roundtrip_preserves_structure_and_validates(tmp_settings, seeded_dict, tmp_path: Path) -> None:
    src_docx = tmp_path / "Speech_2026.docx"
    _create_rich_sample_docx(src_docx)
    original_bytes = src_docx.read_bytes()

    store = SQLiteStore(tmp_settings.db_path)
    orchestrator = TranslationOrchestrator(
        settings=tmp_settings,
        store=store,
        dictionary_manager=seeded_dict,
        provider=MockProvider(),
    )
    job_id = await orchestrator.run_docx_job(src_docx)

    # Original file must never be overwritten
    assert src_docx.read_bytes() == original_bytes

    review_mgr = ReviewManager(store)
    review_mgr.approve_all_unflagged(job_id)
    review_mgr.approve_document(job_id)

    job = store.get_job(job_id)
    assert job is not None and job.source_copy_path is not None

    out_dir = tmp_settings.jobs_dir / job_id / "output"
    paths, notices = DocxExporter.export_files(
        source_copy_path=Path(job.source_copy_path),
        output_dir=out_dir,
        original_filename=job.source_name,
        blocks=store.get_blocks(job_id),
        translations=store.get_translations(job_id),
    )

    assert len(paths) == 6
    for lang in ALL_LANGUAGES:
        expected_name = f"Speech_2026_{LANGUAGE_SPECS[lang].name}.docx"
        assert paths[lang].name == expected_name
        assert paths[lang].exists()

    ok, issues = FinalValidator.validate_exported_docx(
        source_copy_path=Path(job.source_copy_path),
        output_paths=paths,
        original_filename=job.source_name,
    )
    assert ok is True, f"DOCX validation failed: {issues}"

    # Verify table & heading structure survived in Hindi output
    hi_doc = Document(str(paths[ALL_LANGUAGES[0]]))
    assert len(hi_doc.tables) == 1
    assert "कंपनी" in hi_doc.tables[0].cell(1, 1).text
    assert hi_doc.sections[0].header.paragraphs[0].text
    assert hi_doc.sections[0].footer.paragraphs[0].text
