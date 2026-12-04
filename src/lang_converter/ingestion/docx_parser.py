"""Microsoft Word (.docx) structural & inline-formatting extractor."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Iterable

from docx import Document
from docx.document import Document as DocxDocument
from docx.oxml.ns import qn
from docx.table import Table, _Cell
from docx.text.paragraph import Paragraph

from lang_converter.ingestion.segmenter import SentenceSegmenter
from lang_converter.models import LocationMetadata, RunSpan, SourceBlock, SourceSegment

_UNSUPPORTED_XPATH_CHECKS: list[tuple[str, str]] = [
    (".//w:drawing", "Embedded drawing/image/chart (w:drawing)"),
    (".//w:pict", "Legacy VML picture/shape (w:pict)"),
    (".//w:txbxContent", "Text box content (w:txbxContent)"),
    (".//w:footnoteReference", "Footnote reference"),
    (".//w:endnoteReference", "Endnote reference"),
    (".//w:object", "Embedded OLE object"),
    (".//m:oMath", "Office Math equation (m:oMath)"),
]


def _style_signature(span: RunSpan) -> tuple:
    return (
        bool(span.bold),
        bool(span.italic),
        bool(span.underline),
        span.font_name or "",
        span.font_size_pt or 0.0,
        span.color_rgb or "",
        span.hyperlink_url or "",
    )


def _extract_paragraph_runs(paragraph: Paragraph) -> tuple[str, list[RunSpan], bool, str]:
    """Extract plain text, RunSpans, mixed-run flag, and tagged_text for a paragraph."""
    raw_spans: list[RunSpan] = []
    span_counter = 1

    # Walk direct XML children of w:p so hyperlinks and runs stay in exact reading order.
    part = paragraph.part
    for child in paragraph._element:
        tag = child.tag
        if tag == qn("w:r"):
            text_parts = [t.text or "" for t in child.findall(qn("w:t"))]
            # Also check tabs / line breaks inside run
            for sub in child:
                if sub.tag == qn("w:tab"):
                    text_parts.append("\t")
                elif sub.tag == qn("w:br") and sub.get(qn("w:type")) != "page":
                    text_parts.append("\n")
            run_text = "".join(text_parts)
            if not run_text:
                continue
            rpr = child.find(qn("w:rPr"))
            bold = _parse_tri_bool(rpr, "w:b")
            italic = _parse_tri_bool(rpr, "w:i")
            underline = _parse_underline(rpr)
            font_name, font_size_pt, color_rgb = _parse_font_props(rpr)
            raw_spans.append(
                RunSpan(
                    span_id=f"FMT_{span_counter}",
                    text=run_text,
                    bold=bold,
                    italic=italic,
                    underline=underline,
                    font_name=font_name,
                    font_size_pt=font_size_pt,
                    color_rgb=color_rgb,
                )
            )
            span_counter += 1
        elif tag == qn("w:hyperlink"):
            rel_id = child.get(qn("r:id"))
            url = None
            if rel_id and rel_id in part.rels:
                url = part.rels[rel_id].target_ref
            link_texts: list[str] = []
            first_rpr = None
            for r_el in child.findall(qn("w:r")):
                if first_rpr is None:
                    first_rpr = r_el.find(qn("w:rPr"))
                for t_el in r_el.findall(qn("w:t")):
                    link_texts.append(t_el.text or "")
            link_text = "".join(link_texts)
            if link_text:
                bold = _parse_tri_bool(first_rpr, "w:b")
                italic = _parse_tri_bool(first_rpr, "w:i")
                underline = _parse_underline(first_rpr)
                font_name, font_size_pt, color_rgb = _parse_font_props(first_rpr)
                raw_spans.append(
                    RunSpan(
                        span_id=f"FMT_{span_counter}",
                        text=link_text,
                        bold=bold,
                        italic=italic,
                        underline=underline,
                        font_name=font_name,
                        font_size_pt=font_size_pt,
                        color_rgb=color_rgb,
                        hyperlink_url=url,
                    )
                )
                span_counter += 1

    if not raw_spans:
        plain = paragraph.text or ""
        return plain, [], False, plain

    # Merge adjacent spans with identical formatting signatures
    merged_spans: list[RunSpan] = []
    for sp in raw_spans:
        if merged_spans and _style_signature(merged_spans[-1]) == _style_signature(sp):
            merged_spans[-1].text += sp.text
        else:
            sp.span_id = f"FMT_{len(merged_spans) + 1}"
            merged_spans.append(sp)

    full_text = "".join(sp.text for sp in merged_spans)
    signatures = {_style_signature(sp) for sp in merged_spans if sp.text.strip()}
    has_mixed_runs = len(signatures) > 1

    if not has_mixed_runs:
        return full_text, merged_spans, False, full_text

    # Identify dominant signature (by character count) so only non-dominant styled runs get tags
    char_counts: dict[tuple, int] = {}
    for sp in merged_spans:
        sig = _style_signature(sp)
        char_counts[sig] = char_counts.get(sig, 0) + len(sp.text)
    dominant_sig = max(char_counts, key=lambda k: char_counts[k])

    tagged_parts: list[str] = []
    for sp in merged_spans:
        if _style_signature(sp) != dominant_sig and sp.text.strip():
            # Keep leading/trailing whitespace outside the tag to aid natural translation
            leading = sp.text[: len(sp.text) - len(sp.text.lstrip())]
            trailing = sp.text[len(sp.text.rstrip()) :]
            core = sp.text.strip()
            tagged_parts.append(f"{leading}[[{sp.span_id}]]{core}[[/{sp.span_id}]]{trailing}")
        else:
            tagged_parts.append(sp.text)

    return full_text, merged_spans, True, "".join(tagged_parts)


def _parse_tri_bool(rpr, tag_name: str) -> bool | None:
    if rpr is None:
        return None
    el = rpr.find(qn(tag_name))
    if el is None:
        return None
    val = el.get(qn("w:val"))
    if val is None:
        return True
    return val.lower() not in {"0", "false", "off"}


def _parse_underline(rpr) -> bool | None:
    if rpr is None:
        return None
    el = rpr.find(qn("w:u"))
    if el is None:
        return None
    val = el.get(qn("w:val"))
    return val is None or val.lower() != "none"


def _parse_font_props(rpr) -> tuple[str | None, float | None, str | None]:
    if rpr is None:
        return None, None, None
    font_name = None
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is not None:
        font_name = rfonts.get(qn("w:ascii")) or rfonts.get(qn("w:hAnsi"))

    font_size_pt = None
    sz = rpr.find(qn("w:sz"))
    if sz is not None and sz.get(qn("w:val")):
        try:
            font_size_pt = int(sz.get(qn("w:val"))) / 2.0
        except ValueError:
            font_size_pt = None

    color_rgb = None
    col = rpr.find(qn("w:color"))
    if col is not None:
        val = col.get(qn("w:val"))
        if val and val.lower() != "auto":
            color_rgb = val
    return font_name, font_size_pt, color_rgb


def _detect_unsupported_elements(paragraph: Paragraph) -> list[str]:
    found: list[str] = []
    el = paragraph._element
    for xpath_expr, label in _UNSUPPORTED_XPATH_CHECKS:
        try:
            if el.xpath(xpath_expr):
                found.append(label)
        except Exception:
            continue
    return found


def _has_page_break(paragraph: Paragraph) -> bool:
    if paragraph.paragraph_format.page_break_before:
        return True
    for br in paragraph._element.findall(f".//{qn('w:br')}"):
        if br.get(qn("w:type")) == "page":
            return True
    return False


def _is_list_item(paragraph: Paragraph) -> bool:
    ppr = paragraph._element.find(qn("w:pPr"))
    if ppr is not None and ppr.find(qn("w:numPr")) is not None:
        return True
    style_name = paragraph.style.name.lower() if paragraph.style and paragraph.style.name else ""
    return "list" in style_name or "bullet" in style_name


def _container_type_for_paragraph(paragraph: Paragraph) -> str:
    style_name = paragraph.style.name.lower() if paragraph.style and paragraph.style.name else ""
    if style_name.startswith("heading") or style_name in {"title", "subtitle"}:
        return "heading"
    if _is_list_item(paragraph):
        return "list_item"
    return "paragraph"


class DocxParser:
    """Parses .docx documents into SourceBlocks and SourceSegments without mutating source."""

    def __init__(self, segmenter: SentenceSegmenter | None = None) -> None:
        self._segmenter = segmenter or SentenceSegmenter()

    @staticmethod
    def copy_source_document(source_path: Path, dest_dir: Path) -> Path:
        """Create an immutable working copy of the original DOCX file."""
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_path = dest_dir / source_path.name
        shutil.copy2(source_path, dest_path)
        return dest_path

    def parse(self, docx_path: Path) -> tuple[list[SourceBlock], list[SourceSegment], list[str], int]:
        """Parse DOCX and return `(blocks, segments, docx_warnings, total_paragraphs)`."""
        doc: DocxDocument = Document(str(docx_path))
        blocks: list[SourceBlock] = []
        docx_warnings: list[str] = []
        total_paragraphs = 0

        body = doc.element.body
        p_idx = 0
        t_idx = 0

        for child in body:
            if child.tag == qn("w:p"):
                para = Paragraph(child, doc)
                total_paragraphs += 1
                block = self._paragraph_to_block(
                    para,
                    block_counter=len(blocks) + 1,
                    container_override=None,
                    paragraph_index=p_idx,
                )
                p_idx += 1
                if block is not None:
                    if block.location.unsupported_elements:
                        docx_warnings.append(
                            f"Body paragraph {p_idx}: detected unsupported element(s): "
                            + ", ".join(block.location.unsupported_elements)
                        )
                    if block.raw_text.strip():
                        blocks.append(block)
            elif child.tag == qn("w:tbl"):
                table = Table(child, doc)
                seen_cells: set = set()
                for r_idx, row in enumerate(table.rows):
                    for c_idx, cell in enumerate(row.cells):
                        if cell._tc in seen_cells:
                            continue
                        seen_cells.add(cell._tc)
                        cell_blocks, cell_paras, cell_warnings = self._extract_cell_blocks(
                            cell,
                            start_counter=len(blocks) + 1,
                            table_index=t_idx,
                            row_index=r_idx,
                            col_index=c_idx,
                        )
                        total_paragraphs += cell_paras
                        blocks.extend(cell_blocks)
                        docx_warnings.extend(cell_warnings)
                t_idx += 1

        # Headers and footers across sections
        seen_hf_elements: set = set()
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
                if hf is None or hf.is_linked_to_previous:
                    continue
                if hf._element in seen_hf_elements:
                    continue
                seen_hf_elements.add(hf._element)
                container_type = "header" if "header" in kind else "footer"
                for hp_idx, para in enumerate(hf.paragraphs):
                    total_paragraphs += 1
                    block = self._paragraph_to_block(
                        para,
                        block_counter=len(blocks) + 1,
                        container_override=container_type,
                        paragraph_index=hp_idx,
                        section_index=s_idx,
                        header_footer_kind=kind,
                    )
                    if block is not None and block.raw_text.strip():
                        blocks.append(block)

        # Re-number order_index sequentially
        for i, b in enumerate(blocks):
            b.order_index = i

        segments = self._segmenter.segment_blocks(blocks)
        return blocks, segments, list(dict.fromkeys(docx_warnings)), total_paragraphs

    def _extract_cell_blocks(
        self,
        cell: _Cell,
        *,
        start_counter: int,
        table_index: int,
        row_index: int,
        col_index: int,
    ) -> tuple[list[SourceBlock], int, list[str]]:
        cell_blocks: list[SourceBlock] = []
        warnings: list[str] = []
        para_count = 0
        for p_idx, para in enumerate(cell.paragraphs):
            para_count += 1
            block = self._paragraph_to_block(
                para,
                block_counter=start_counter + len(cell_blocks),
                container_override="table_cell",
                paragraph_index=p_idx,
                table_index=table_index,
                row_index=row_index,
                col_index=col_index,
            )
            if block is not None:
                if block.location.unsupported_elements:
                    warnings.append(
                        f"Table {table_index + 1} (row {row_index + 1}, col {col_index + 1}): "
                        + ", ".join(block.location.unsupported_elements)
                    )
                if block.raw_text.strip():
                    cell_blocks.append(block)
        return cell_blocks, para_count, warnings

    @staticmethod
    def _paragraph_to_block(
        para: Paragraph,
        *,
        block_counter: int,
        container_override: str | None,
        paragraph_index: int,
        table_index: int | None = None,
        row_index: int | None = None,
        col_index: int | None = None,
        section_index: int | None = None,
        header_footer_kind: str | None = None,
    ) -> SourceBlock | None:
        raw_text, run_spans, has_mixed_runs, tagged_text = _extract_paragraph_runs(para)
        unsupported = _detect_unsupported_elements(para)
        if not raw_text.strip() and not unsupported:
            return None

        container = container_override or _container_type_for_paragraph(para)
        alignment = str(para.alignment) if para.alignment is not None else None
        style_name = para.style.name if para.style and para.style.name else None

        loc = LocationMetadata(
            container_type=container,  # type: ignore[arg-type]
            block_index=block_counter - 1,
            paragraph_index=paragraph_index,
            table_index=table_index,
            row_index=row_index,
            col_index=col_index,
            section_index=section_index,
            header_footer_kind=header_footer_kind,
            style_name=style_name,
            alignment=alignment,
            is_list_item=_is_list_item(para),
            has_mixed_runs=has_mixed_runs,
            has_page_break=_has_page_break(para),
            unsupported_elements=unsupported,
        )
        return SourceBlock(
            block_id=f"B{block_counter:04d}",
            order_index=block_counter - 1,
            raw_text=raw_text.strip(),
            tagged_text=tagged_text.strip(),
            location=loc,
            run_spans=run_spans,
        )
