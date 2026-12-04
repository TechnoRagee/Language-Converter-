"""Deterministic English sentence segmentation with format-tag preservation."""

from __future__ import annotations

import re

import pysbd

from lang_converter.models import LocationMetadata, RunSpan, SourceBlock, SourceSegment

_FMT_OPEN_RE = re.compile(r"\[\[(FMT_\d+)\]\]")
_FMT_CLOSE_RE = re.compile(r"\[\[/(FMT_\d+)\]\]")
_ANY_FMT_RE = re.compile(r"\[\[(/?)(FMT_\d+)\]\]")


def _balance_format_tags(text: str) -> str:
    """Ensure every [[FMT_n]] tag opened in a sentence slice is closed and vice-versa."""
    # Track tags opened inside slice without matching close, or closed without matching open
    open_stack: list[str] = []
    unmatched_closes: list[str] = []

    for m in _ANY_FMT_RE.finditer(text):
        is_close = m.group(1) == "/"
        tag_id = m.group(2)
        if not is_close:
            open_stack.append(tag_id)
        else:
            if open_stack and open_stack[-1] == tag_id:
                open_stack.pop()
            elif tag_id in open_stack:
                open_stack.remove(tag_id)
            else:
                unmatched_closes.append(tag_id)

    prefix = "".join(f"[[{tid}]]" for tid in unmatched_closes)
    suffix = "".join(f"[[/{tid}]]" for tid in reversed(open_stack))
    return f"{prefix}{text}{suffix}"


def _map_plain_slices_to_tagged(
    raw_text: str, tagged_text: str, slices: list[tuple[int, int]]
) -> list[str]:
    """Project raw_text sentence slices onto tagged_text while balancing [[FMT_n]] tags."""
    if raw_text == tagged_text:
        return [raw_text[start:end].strip() for start, end in slices]

    plain_chars: list[str] = []
    plain_to_tagged: list[int] = []
    open_stack_at_plain: list[list[str]] = []
    active_stack: list[str] = []

    pos = 0
    for m in _ANY_FMT_RE.finditer(tagged_text):
        while pos < m.start():
            plain_chars.append(tagged_text[pos])
            plain_to_tagged.append(pos)
            open_stack_at_plain.append(list(active_stack))
            pos += 1
        is_close = m.group(1) == "/"
        tag_id = m.group(2)
        if not is_close:
            active_stack.append(tag_id)
        elif tag_id in active_stack:
            active_stack.remove(tag_id)
        pos = m.end()
    while pos < len(tagged_text):
        plain_chars.append(tagged_text[pos])
        plain_to_tagged.append(pos)
        open_stack_at_plain.append(list(active_stack))
        pos += 1

    rebuilt_plain = "".join(plain_chars)
    if rebuilt_plain != raw_text or not plain_to_tagged:
        return [raw_text[start:end].strip() for start, end in slices]

    results: list[str] = []
    for start, end in slices:
        if start >= end:
            continue
        while start < end and raw_text[start].isspace():
            start += 1
        while end > start and raw_text[end - 1].isspace():
            end -= 1
        if start >= end:
            continue
        t_start = plain_to_tagged[start]
        t_end = plain_to_tagged[end - 1] + 1
        prefix = "".join(f"[[{tid}]]" for tid in open_stack_at_plain[start])
        suffix = "".join(f"[[/{tid}]]" for tid in reversed(open_stack_at_plain[end - 1]))
        snippet = f"{prefix}{tagged_text[t_start:t_end].strip()}{suffix}"
        results.append(snippet)
    return results


class SentenceSegmenter:
    """Segments source blocks into uniquely ID'd sentences (S001, S002, ...)."""

    def __init__(self) -> None:
        self._segmenter = pysbd.Segmenter(language="en", clean=False)

    def split_sentences(self, text: str) -> list[tuple[int, int, str]]:
        """Return `(start, end, sentence_text)` spans inside `text`."""
        if not text or not text.strip():
            return []

        raw_sentences = self._segmenter.segment(text)
        spans: list[tuple[int, int, str]] = []
        cursor = 0
        for sent in raw_sentences:
            cleaned = sent.strip()
            if not cleaned:
                continue
            idx = text.find(cleaned, cursor)
            if idx == -1:
                idx = text.find(cleaned)
            if idx == -1:
                # Defensive fallback if pysbd normalized internal whitespace
                spans.append((cursor, cursor + len(cleaned), cleaned))
                cursor += len(cleaned)
            else:
                spans.append((idx, idx + len(cleaned), cleaned))
                cursor = idx + len(cleaned)
        return spans

    def segment_blocks(self, blocks: list[SourceBlock]) -> list[SourceSegment]:
        """Segment all SourceBlocks into ordered SourceSegments with S001... IDs."""
        segments: list[SourceSegment] = []
        counter = 1

        for block in blocks:
            spans = self.split_sentences(block.raw_text)
            if not spans:
                continue

            tagged_slices = _map_plain_slices_to_tagged(
                block.raw_text,
                block.tagged_text,
                [(s, e) for s, e, _ in spans],
            )

            block_sentence_ids: list[str] = []
            for idx, (_, _, sent_raw) in enumerate(spans):
                sid = f"S{counter:03d}"
                counter += 1
                sent_tagged = tagged_slices[idx] if idx < len(tagged_slices) else sent_raw
                fmt_tags = sorted(set(_FMT_OPEN_RE.findall(sent_tagged)))
                block_sentence_ids.append(sid)

                segments.append(
                    SourceSegment(
                        sentence_id=sid,
                        block_id=block.block_id,
                        order_index=len(segments),
                        raw_text=sent_raw,
                        tagged_text=sent_tagged,
                        protected_text=sent_tagged,
                        location=LocationMetadata(**block.location.model_dump()),
                        expected_format_tags=fmt_tags,
                        run_spans=list(block.run_spans) if fmt_tags or not block.location.has_mixed_runs else [],
                    )
                )

            block.sentence_ids = block_sentence_ids

        return segments
