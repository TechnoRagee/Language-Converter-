"""DOCX 6-language exporter preserving structure and run-level formatting."""

from __future__ import annotations

import re
from copy import deepcopy
from pathlib import Path

from docx import Document
from docx.document import Document as DocxDocument
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
from docx.table import Table
from docx.text.paragraph import Paragraph

from lang_converter.config import ALL_LANGUAGES, LANGUAGE_SPECS, TargetLanguage
from lang_converter.models import RunSpan, SentenceTranslation, SourceBlock

_FMT_SPAN_RE = re.compile(r"\[\[(FMT_\d+)\]\](.*?)\[\[/\1\]\]", re.DOTALL)
_ANY_FMT_TAG_RE = re.compile(r"\[\[/?FMT_\d+\]\]")


def _dominant_rpr(paragraph: Paragraph):
    """Clone the XML rPr of the longest non-empty run in `paragraph`, if any."""
    best_len = -1
    best_rpr = None
    for r in paragraph._element.findall(qn("w:r")):
        t_len = sum(len(t.text or "") for t in r.findall(qn("w:t")))
        rpr = r.find(qn("w:rPr"))
        if t_len > best_len and rpr is not None:
            best_len = t_len
            best_rpr = rpr
    return deepcopy(best_rpr) if best_rpr is not None else None


def _apply_span_style(run, span: RunSpan) -> None:
    if span.bold is not None:
        run.bold = span.bold
    if span.italic is not None:
        run.italic = span.italic
    if span.underline is not None:
        run.underline = span.underline
    if span.font_name:
        run.font.name = span.font_name
    if span.font_size_pt:
        run.font.size = Pt(span.font_size_pt)
    if span.color_rgb and len(span.color_rgb) == 6:
        try:
            run.font.color.rgb = RGBColor.from_string(span.color_rgb)
        except ValueError:
            pass


def _add_hyperlink(paragraph: Paragraph, url: str, text: str, span: RunSpan) -> None:
    """Append a clickable w:hyperlink run inside `paragraph`."""
    part = paragraph.part
    rel_id = part.relate_to(
        url,
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
        is_external=True,
    )
    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("r:id"), rel_id)

    new_run = OxmlElement("w:r")
    rpr = OxmlElement("w:rPr")
    if span.bold:
        rpr.append(OxmlElement("w:b"))
    if span.italic:
        rpr.append(OxmlElement("w:i"))
    u = OxmlElement("w:u")
    u.set(qn("w:val"), "single")
    rpr.append(u)
    color = OxmlElement("w:color")
    color.set(qn("w:val"), span.color_rgb or "0563C1")
    rpr.append(color)
    new_run.append(rpr)

    t_el = OxmlElement("w:t")
    t_el.set(qn("xml:space"), "preserve")
    t_el.text = text
    new_run.append(t_el)
    hyperlink.append(new_run)
    paragraph._element.append(hyperlink)


def _clear_paragraph_text_preserve_breaks(paragraph: Paragraph) -> list:
    """Remove text runs and hyperlinks while preserving pPr and page-break elements."""
    p_el = paragraph._element
    preserved_breaks = []
    to_remove = []
    for child in list(p_el):
        if child.tag in {qn("w:r"), qn("w:hyperlink")}:
            # Preserve page breaks contained inside a run
            for br in child.findall(f".//{qn('w:br')}"):
                if br.get(qn("w:type")) == "page":
                    preserved_breaks.append(deepcopy(br))
            to_remove.append(child)
    for child in to_remove:
        p_el.remove(child)
    return preserved_breaks


def _reappend_page_breaks(paragraph: Paragraph, breaks: list) -> None:
    if not breaks:
        return
    br_run = OxmlElement("w:r")
    for br in breaks:
        br_run.append(br)
    paragraph._element.append(br_run)


def _tokens_balanced(text: str, expected_ids: set[str]) -> bool:
    found = [m.group(1) for m in _FMT_SPAN_RE.finditer(text)]
    if not expected_ids:
        return False
    return set(found) == expected_ids


def _write_paragraph_translated(
    paragraph: Paragraph,
    combined_text: str,
    block: SourceBlock,
    language_name: str,
) -> str | None:
    """Write translated text into `paragraph` while preserving run formatting where possible.

    Returns an optional formatting notice string if inline formatting had to fall back.
    """
    dom_rpr = _dominant_rpr(paragraph)

    # Case 1: Uniform paragraph formatting -> keep first run's rPr intact
    if not block.location.has_mixed_runs:
        clean_text = _ANY_FMT_TAG_RE.sub("", combined_text)
        breaks = _clear_paragraph_text_preserve_breaks(paragraph)
        run = paragraph.add_run(clean_text)
        if dom_rpr is not None:
            run._element.insert(0, deepcopy(dom_rpr))
        elif block.run_spans:
            _apply_span_style(run, block.run_spans[0])
        _reappend_page_breaks(paragraph, breaks)
        return None

    # Case 2: Mixed inline formatting -> reconstruct [[FMT_n]]...[[/FMT_n]] spans
    span_map = {sp.span_id: sp for sp in block.run_spans}
    expected_ids = set(_FMT_SPAN_RE.findall(block.tagged_text)[i][0] for i in range(len(_FMT_SPAN_RE.findall(block.tagged_text))))

    if expected_ids and _tokens_balanced(combined_text, expected_ids):
        breaks = _clear_paragraph_text_preserve_breaks(paragraph)
        cursor = 0
        for m in _FMT_SPAN_RE.finditer(combined_text):
            if m.start() > cursor:
                plain_chunk = _ANY_FMT_TAG_RE.sub("", combined_text[cursor : m.start()])
                if plain_chunk:
                    r = paragraph.add_run(plain_chunk)
                    if dom_rpr is not None:
                        r._element.insert(0, deepcopy(dom_rpr))
            fmt_id = m.group(1)
            inner_text = _ANY_FMT_TAG_RE.sub("", m.group(2))
            sp = span_map.get(fmt_id)
            if sp and sp.hyperlink_url:
                _add_hyperlink(paragraph, sp.hyperlink_url, inner_text, sp)
            elif sp is not None:
                r = paragraph.add_run(inner_text)
                _apply_span_style(r, sp)
            else:
                r = paragraph.add_run(inner_text)
                if dom_rpr is not None:
                    r._element.insert(0, deepcopy(dom_rpr))
            cursor = m.end()

        if cursor < len(combined_text):
            tail_chunk = _ANY_FMT_TAG_RE.sub("", combined_text[cursor:])
            if tail_chunk:
                r = paragraph.add_run(tail_chunk)
                if dom_rpr is not None:
                    r._element.insert(0, deepcopy(dom_rpr))
        _reappend_page_breaks(paragraph, breaks)
        return None

    # Case 3: Inline markers lost/unbalanced -> fallback to dominant paragraph run style + notice
    clean_text = _ANY_FMT_TAG_RE.sub("", combined_text)
    breaks = _clear_paragraph_text_preserve_breaks(paragraph)
    run = paragraph.add_run(clean_text)
    if dom_rpr is not None:
        run._element.insert(0, deepcopy(dom_rpr))
    _reappend_page_breaks(paragraph, breaks)
    return (
        f"{language_name} ({block.block_id}): mixed inline formatting markers could not be mapped cleanly; "
        "applied dominant paragraph run formatting."
    )


def _locate_body_paragraphs_and_tables(doc: DocxDocument) -> tuple[list[Paragraph], list[Table]]:
    paragraphs: list[Paragraph] = []
    tables: list[Table] = []
    for child in doc.element.body:
        if child.tag == qn("w:p"):
            paragraphs.append(Paragraph(child, doc))
        elif child.tag == qn("w:tbl"):
            tables.append(Table(child, doc))
    return paragraphs, tables


class DocxExporter:
    """Generates 6 separate format-preserved .docx files from approved translations."""

    @staticmethod
    def expected_filenames(
        original_filename: str,
        target_languages: list[TargetLanguage] | None = None,
    ) -> dict[TargetLanguage, str]:
        stem = Path(original_filename).stem
        langs = target_languages or list(ALL_LANGUAGES)
        return {
            lang: f"{stem}_{LANGUAGE_SPECS[lang].name}.docx"
            for lang in langs
        }

    @classmethod
    def export_files(
        cls,
        *,
        source_copy_path: Path,
        output_dir: Path,
        original_filename: str,
        blocks: list[SourceBlock],
        translations: list[SentenceTranslation],
        target_languages: list[TargetLanguage] | None = None,
    ) -> tuple[dict[TargetLanguage, Path], list[str]]:
        """Clone source DOCX per language, apply approved translations, and return `(paths, notices)`."""
        output_dir.mkdir(parents=True, exist_ok=True)
        langs = target_languages or list(ALL_LANGUAGES)
        tr_map = {(t.sentence_id, t.language): t for t in translations}
        filenames = cls.expected_filenames(original_filename, langs)
        output_paths: dict[TargetLanguage, Path] = {}
        formatting_notices: list[str] = []

        for lang in langs:
            lang_name = LANGUAGE_SPECS[lang].name
            out_path = output_dir / filenames[lang]
            doc: DocxDocument = Document(str(source_copy_path))
            body_paras, body_tables = _locate_body_paragraphs_and_tables(doc)

            # Build section header/footer lookup matching DocxParser
            hf_lookup: dict[tuple[int, str], list[Paragraph]] = {}
            for s_idx, section in enumerate(doc.sections):
                hf_variants = [
                    ("header", section.header),
                    ("first_page_header", section.first_page_header),
                    ("even_page_header", section.even_page_header),
                    ("footer", section.footer),
                    ("first_page_footer", section.first_page_footer),
                    ("even_page_footer", section.even_page_footer),
                ]
                for kind, hf in hf_variants:
                    if hf is not None and not hf.is_linked_to_previous:
                        hf_lookup[(s_idx, kind)] = list(hf.paragraphs)

            for block in blocks:
                if not block.sentence_ids:
                    continue
                translated_parts: list[str] = []
                for sid in block.sentence_ids:
                    tr = tr_map.get((sid, lang))
                    if tr is not None:
                        translated_parts.append(tr.final_text.strip())
                combined = " ".join(p for p in translated_parts if p)

                loc = block.location
                target_para: Paragraph | None = None
                if loc.container_type in {"paragraph", "heading", "list_item"}:
                    if loc.paragraph_index is not None and loc.paragraph_index < len(body_paras):
                        target_para = body_paras[loc.paragraph_index]
                elif loc.container_type == "table_cell":
                    if (
                        loc.table_index is not None
                        and loc.row_index is not None
                        and loc.col_index is not None
                        and loc.paragraph_index is not None
                        and loc.table_index < len(body_tables)
                    ):
                        tbl = body_tables[loc.table_index]
                        cell = tbl.rows[loc.row_index].cells[loc.col_index]
                        if loc.paragraph_index < len(cell.paragraphs):
                            target_para = cell.paragraphs[loc.paragraph_index]
                elif loc.container_type in {"header", "footer"}:
                    if (
                        loc.section_index is not None
                        and loc.header_footer_kind is not None
                        and loc.paragraph_index is not None
                    ):
                        paras = hf_lookup.get((loc.section_index, loc.header_footer_kind), [])
                        if loc.paragraph_index < len(paras):
                            target_para = paras[loc.paragraph_index]

                if target_para is None:
                    formatting_notices.append(
                        f"{lang_name} ({block.block_id}): target paragraph locator could not be matched in cloned DOCX."
                    )
                    continue

                notice = _write_paragraph_translated(target_para, combined, block, lang_name)
                if notice:
                    formatting_notices.append(notice)

            doc.save(str(out_path))
            output_paths[lang] = out_path

        return output_paths, list(dict.fromkeys(formatting_notices))

    @classmethod
    def export_plain_text_docx(
        cls,
        *,
        output_dir: Path,
        base_name: str,
        blocks: list[SourceBlock],
        translations: list[SentenceTranslation],
        target_languages: list[TargetLanguage] | None = None,
    ) -> dict[TargetLanguage, Path]:
        """Create Word (.docx) files when the source input was plain text."""
        output_dir.mkdir(parents=True, exist_ok=True)
        langs = target_languages or list(ALL_LANGUAGES)
        tr_map = {(t.sentence_id, t.language): t for t in translations}
        filenames = cls.expected_filenames(base_name, langs)
        output_paths: dict[TargetLanguage, Path] = {}

        for lang in langs:
            out_path = output_dir / filenames[lang]
            doc = Document()
            for block in blocks:
                sentence_texts: list[str] = []
                for sid in block.sentence_ids:
                    tr = tr_map.get((sid, lang))
                    if tr is not None and tr.final_text.strip():
                        clean = _ANY_FMT_TAG_RE.sub("", tr.final_text).strip()
                        sentence_texts.append(clean)
                if sentence_texts:
                    doc.add_paragraph(" ".join(sentence_texts))
            doc.save(str(out_path))
            output_paths[lang] = out_path

        return output_paths
