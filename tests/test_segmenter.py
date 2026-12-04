"""Tests for sentence segmentation and inline formatting tag balancing."""

from __future__ import annotations

from lang_converter.ingestion import PlainTextProcessor, SentenceSegmenter
from lang_converter.models import LocationMetadata, SourceBlock


def test_abbreviations_and_decimals_not_split() -> None:
    text = "Dr. Smith allocated Rs. 3.5 crore for Mr. Rao. That was approved yesterday."
    blocks, segments = PlainTextProcessor().process(text)
    assert len(blocks) == 1
    assert len(segments) == 2
    assert segments[0].sentence_id == "S001"
    assert segments[1].sentence_id == "S002"
    assert "3.5" in segments[0].raw_text


def test_format_tags_balanced_across_sentence_split() -> None:
    block = SourceBlock(
        block_id="B0001",
        order_index=0,
        raw_text="First bold sentence. Second bold sentence.",
        tagged_text="[[FMT_1]]First bold sentence. Second bold sentence.[[/FMT_1]]",
        location=LocationMetadata(container_type="paragraph", has_mixed_runs=True),
    )
    segments = SentenceSegmenter().segment_blocks([block])
    assert len(segments) == 2
    assert segments[0].tagged_text == "[[FMT_1]]First bold sentence.[[/FMT_1]]"
    assert segments[1].tagged_text == "[[FMT_1]]Second bold sentence.[[/FMT_1]]"
