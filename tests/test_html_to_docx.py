from pathlib import Path

from docx import Document

from lang_converter.config import Settings, TargetLanguage
from lang_converter.dictionary import ExcelDictionaryManager
from lang_converter.export import DocxExporter, FinalValidator
from lang_converter.ingestion.docx_parser import DocxParser
from lang_converter.ingestion.html_to_docx import html_has_visible_text, html_to_docx
from lang_converter.pipeline import TranslationOrchestrator
from lang_converter.storage import SQLiteStore


def test_html_has_visible_text() -> None:
    assert not html_has_visible_text("")
    assert not html_has_visible_text("<p><br></p><div>  </div>")
    assert html_has_visible_text("<p>Hello <b>world</b></p>")


def test_html_to_docx_preserves_headings_lists_inline_and_tables(tmp_path: Path) -> None:
    sample_html = """
    <h1>Annual Report</h1>
    <p>The <b>economy</b> is growing <i>steadily</i> and <u>safely</u>.</p>
    <ul>
      <li>First bullet point</li>
      <li>Second bullet point</li>
    </ul>
    <ol>
      <li>Step one</li>
    </ol>
    <table>
      <thead><tr><th>City</th><th>Status</th></tr></thead>
      <tbody><tr><td>Delhi</td><td>Active</td></tr></tbody>
    </table>
    """
    out_docx = tmp_path / "rich_input.docx"
    html_to_docx(sample_html, out_docx)
    assert out_docx.exists()

    doc = Document(str(out_docx))
    para_texts = [p.text for p in doc.paragraphs if p.text.strip()]
    assert "Annual Report" in para_texts
    assert "The economy is growing steadily and safely." in para_texts
    assert "First bullet point" in para_texts
    assert "Step one" in para_texts

    styles = [p.style.name for p in doc.paragraphs if p.text.strip()]
    assert "Heading 1" in styles
    assert "List Bullet" in styles
    assert "List Number" in styles

    p_inline = next(p for p in doc.paragraphs if "economy" in p.text)
    assert any(r.bold and "economy" in r.text for r in p_inline.runs)
    assert any(r.italic and "steadily" in r.text for r in p_inline.runs)
    assert any(r.underline and "safely" in r.text for r in p_inline.runs)

    assert len(doc.tables) == 1
    assert doc.tables[0].cell(0, 0).text.strip() == "City"
    assert doc.tables[0].cell(1, 0).text.strip() == "Delhi"


async def test_rich_html_docx_end_to_end_pipeline(tmp_path: Path) -> None:
    dict_path = tmp_path / "exception_dictionary.xlsx"
    dm = ExcelDictionaryManager(dict_path)
    dm.ensure_workbook()

    html_input = (
        "<h2>Overview</h2>"
        "<p>This is a <b>bold</b> sentence.</p>"
        "<ul><li>Bullet item one.</li></ul>"
        "<table><tr><th>Key</th><th>Value</th></tr><tr><td>Alpha</td><td>One</td></tr></table>"
    )
    src_docx = tmp_path / "formatted_document.docx"
    html_to_docx(html_input, src_docx)

    # Verify DocxParser extracts blocks cleanly
    blocks, _segs, _notices, _wc = DocxParser().parse(src_docx)
    assert len(blocks) >= 5

    settings = Settings(
        dictionary_path=dict_path,
        db_path=tmp_path / "converter.db",
        jobs_dir=tmp_path / "jobs",
        log_dir=tmp_path / "logs",
    )
    store = SQLiteStore(settings.db_path)

    orch = TranslationOrchestrator(settings=settings, store=store, dictionary_manager=dm)
    job_id = await orch.run_docx_job(
        src_docx,
        provider_name="mock",
        run_polishing=False,
        target_languages=[TargetLanguage.HINDI, TargetLanguage.TAMIL],
    )

    job = store.get_job(job_id)
    assert job is not None
    out_dir = tmp_path / "exported"
    docx_paths, _notices = DocxExporter.export_files(
        source_copy_path=Path(job.source_copy_path),
        output_dir=out_dir,
        original_filename=job.source_name,
        blocks=store.get_blocks(job_id),
        translations=store.get_translations(job_id),
        target_languages=[TargetLanguage.HINDI, TargetLanguage.TAMIL],
    )
    ok, issues = FinalValidator.validate_exported_docx(
        source_copy_path=Path(job.source_copy_path),
        output_paths=docx_paths,
        original_filename=job.source_name,
        target_languages=[TargetLanguage.HINDI, TargetLanguage.TAMIL],
    )
    assert ok, issues
