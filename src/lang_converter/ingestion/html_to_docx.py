"""Convert rich HTML (from the WYSIWYG editor or pasted Word HTML) into DOCX."""

from __future__ import annotations

import html as html_lib
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

from docx import Document
from docx.text.paragraph import Paragraph

_WS_RE = re.compile(r"[ \t\r\n]+")


@dataclass
class _FormatState:
    bold: bool = False
    italic: bool = False
    underline: bool = False


@dataclass
class _RunChunk:
    text: str
    bold: bool = False
    italic: bool = False
    underline: bool = False


@dataclass
class _BlockItem:
    kind: str  # "p", "h1".."h4", "ul", "ol"
    runs: list[_RunChunk]


@dataclass
class _TableItem:
    rows: list[list[tuple[bool, list[_RunChunk]]]]  # [(is_header, runs), ...]


class _RichHtmlParser(HTMLParser):
    """Parse rich-text editor HTML into structured paragraphs and tables."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[_BlockItem | _TableItem] = []
        self._fmt_stack: list[_FormatState] = [_FormatState()]
        self._skip_depth = 0
        self._current_block: _BlockItem | None = None
        self._list_stack: list[str] = []  # "ul" or "ol"

        # Table parsing state
        self._in_table = False
        self._table_rows: list[list[tuple[bool, list[_RunChunk]]]] = []
        self._current_row: list[tuple[bool, list[_RunChunk]]] | None = None
        self._in_cell = False
        self._cell_is_header = False
        self._cell_runs: list[_RunChunk] = []

    @property
    def _fmt(self) -> _FormatState:
        return self._fmt_stack[-1]

    def _flush_block(self) -> None:
        if self._current_block is not None:
            if any(r.text.strip() for r in self._current_block.runs):
                self.items.append(self._current_block)
            self._current_block = None

    def _append_run(self, text: str, *, force_bold: bool = False) -> None:
        if not text:
            return
        chunk = _RunChunk(
            text=text,
            bold=self._fmt.bold or force_bold,
            italic=self._fmt.italic,
            underline=self._fmt.underline,
        )
        if self._in_cell:
            self._cell_runs.append(chunk)
        else:
            if self._current_block is None:
                self._current_block = _BlockItem(kind="p", runs=[])
            self._current_block.runs.append(chunk)

    def _push_inline_style(self, tag: str, attrs_dict: dict[str, str]) -> None:
        cur = self._fmt
        nxt = _FormatState(bold=cur.bold, italic=cur.italic, underline=cur.underline)
        if tag in {"b", "strong"}:
            nxt.bold = True
        elif tag in {"i", "em"}:
            nxt.italic = True
        elif tag == "u":
            nxt.underline = True

        style = attrs_dict.get("style", "").lower()
        if "font-weight" in style and ("bold" in style or "700" in style or "800" in style or "900" in style):
            nxt.bold = True
        if "font-style" in style and "italic" in style:
            nxt.italic = True
        if "text-decoration" in style and "underline" in style:
            nxt.underline = True

        self._fmt_stack.append(nxt)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in {"script", "style", "head", "meta", "link", "xml"}:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return

        attrs_dict = {k.lower(): (v or "") for k, v in attrs}

        if tag == "br":
            if self._in_cell:
                if self._cell_runs and not self._cell_runs[-1].text.endswith("\n"):
                    self._append_run("\n")
            elif self._current_block is not None:
                self._append_run("\n")
            return

        if tag in {"ul", "ol"}:
            self._flush_block()
            self._list_stack.append(tag)
            return

        if tag == "li":
            self._flush_block()
            kind = self._list_stack[-1] if self._list_stack else "ul"
            self._current_block = _BlockItem(kind=kind, runs=[])
            return

        if tag in {"h1", "h2", "h3", "h4"}:
            self._flush_block()
            self._current_block = _BlockItem(kind=tag, runs=[])
            return

        if tag in {"p", "div", "blockquote"} and not self._in_cell:
            self._flush_block()
            self._current_block = _BlockItem(kind="p", runs=[])
            return

        if tag == "table":
            self._flush_block()
            self._in_table = True
            self._table_rows = []
            return

        if tag == "tr" and self._in_table:
            self._current_row = []
            return

        if tag in {"th", "td"} and self._in_table:
            self._in_cell = True
            self._cell_is_header = tag == "th"
            self._cell_runs = []
            return

        if tag in {"b", "strong", "i", "em", "u", "span", "a", "font"}:
            self._push_inline_style(tag, attrs_dict)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in {"script", "style", "head", "meta", "link", "xml"}:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return

        if tag in {"b", "strong", "i", "em", "u", "span", "a", "font"}:
            if len(self._fmt_stack) > 1:
                self._fmt_stack.pop()
            return

        if tag in {"th", "td"} and self._in_table and self._in_cell:
            if self._current_row is not None:
                self._current_row.append((self._cell_is_header, self._cell_runs))
            self._in_cell = False
            self._cell_is_header = False
            self._cell_runs = []
            return

        if tag == "tr" and self._in_table:
            if self._current_row:
                self._table_rows.append(self._current_row)
            self._current_row = None
            return

        if tag == "table" and self._in_table:
            if self._table_rows:
                self.items.append(_TableItem(rows=self._table_rows))
            self._in_table = False
            self._table_rows = []
            return

        if tag in {"ul", "ol"}:
            self._flush_block()
            if self._list_stack:
                self._list_stack.pop()
            return

        if tag in {"h1", "h2", "h3", "h4", "li"}:
            self._flush_block()
            return

        if tag in {"p", "div", "blockquote"}:
            if self._in_cell:
                if self._cell_runs and not self._cell_runs[-1].text.endswith("\n"):
                    self._append_run("\n")
            else:
                self._flush_block()

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0 or not data:
            return
        # Collapse raw HTML source newlines/tabs while preserving spaces
        cleaned = _WS_RE.sub(" ", data)
        if cleaned == " " and (
            (self._in_cell and not self._cell_runs)
            or (not self._in_cell and (self._current_block is None or not self._current_block.runs))
        ):
            return
        self._append_run(cleaned, force_bold=self._cell_is_header)

    def close(self) -> None:
        super().close()
        self._flush_block()


def _write_runs(paragraph: Paragraph, runs: list[_RunChunk]) -> None:
    """Write RunChunks onto a python-docx Paragraph, trimming outer whitespace."""
    # Trim leading whitespace on first run and trailing whitespace on last run
    normalized = [
        _RunChunk(text=r.text, bold=r.bold, italic=r.italic, underline=r.underline)
        for r in runs
        if r.text
    ]
    if not normalized:
        return
    normalized[0].text = normalized[0].text.lstrip()
    normalized[-1].text = normalized[-1].text.rstrip()
    for chunk in normalized:
        if not chunk.text:
            continue
        run = paragraph.add_run(chunk.text)
        if chunk.bold:
            run.bold = True
        if chunk.italic:
            run.italic = True
        if chunk.underline:
            run.underline = True


def html_has_visible_text(html_content: str) -> bool:
    """Return True if the HTML string contains non-whitespace visible text."""
    if not html_content:
        return False
    stripped = re.sub(r"<[^>]+>", " ", html_content)
    return bool(html_lib.unescape(stripped).strip())


def html_to_docx(html_content: str, output_path: Path) -> Path:
    """Convert rich HTML into a Word (.docx) file at `output_path`."""
    parser = _RichHtmlParser()
    parser.feed(html_content or "")
    parser.close()

    doc = Document()

    for item in parser.items:
        if isinstance(item, _BlockItem):
            if item.kind.startswith("h") and item.kind[1:].isdigit():
                level = min(max(int(item.kind[1:]), 1), 4)
                p = doc.add_heading("", level=level)
            elif item.kind == "ul":
                p = doc.add_paragraph("", style="List Bullet")
            elif item.kind == "ol":
                p = doc.add_paragraph("", style="List Number")
            else:
                p = doc.add_paragraph("")
            _write_runs(p, item.runs)
        elif isinstance(item, _TableItem):
            max_cols = max((len(r) for r in item.rows), default=0)
            if max_cols == 0:
                continue
            table = doc.add_table(rows=len(item.rows), cols=max_cols)
            table.style = "Table Grid"
            for r_idx, row in enumerate(item.rows):
                for c_idx, (_is_hdr, cell_runs) in enumerate(row):
                    cell = table.cell(r_idx, c_idx)
                    p = cell.paragraphs[0]
                    _write_runs(p, cell_runs)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    return output_path
