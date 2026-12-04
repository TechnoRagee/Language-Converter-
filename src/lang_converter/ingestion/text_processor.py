"""Plain text ingestion processor."""

from __future__ import annotations

from lang_converter.ingestion.segmenter import SentenceSegmenter
from lang_converter.models import LocationMetadata, SourceBlock, SourceSegment


class PlainTextProcessor:
    """Converts raw English text into SourceBlocks and SourceSegments."""

    def __init__(self, segmenter: SentenceSegmenter | None = None) -> None:
        self._segmenter = segmenter or SentenceSegmenter()

    def process(self, text: str) -> tuple[list[SourceBlock], list[SourceSegment]]:
        """Split plain text by lines/paragraphs and segment each non-empty block."""
        lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        blocks: list[SourceBlock] = []

        for idx, line in enumerate(lines):
            stripped = line.strip()
            if not stripped:
                continue
            block_id = f"B{len(blocks) + 1:04d}"
            blocks.append(
                SourceBlock(
                    block_id=block_id,
                    order_index=len(blocks),
                    raw_text=stripped,
                    tagged_text=stripped,
                    location=LocationMetadata(
                        container_type="plain_text",
                        block_index=idx,
                        paragraph_index=idx,
                    ),
                )
            )

        segments = self._segmenter.segment_blocks(blocks)
        return blocks, segments
