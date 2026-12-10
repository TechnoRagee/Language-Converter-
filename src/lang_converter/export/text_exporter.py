"""Plain text 6-language exporter."""

from __future__ import annotations

import re
from pathlib import Path

from lang_converter.config import ALL_LANGUAGES, LANGUAGE_SPECS, TargetLanguage
from lang_converter.models import SentenceTranslation, SourceBlock

_FMT_TAG_RE = re.compile(r"\[\[/?FMT_\d+\]\]")


class TextExporter:
    """Reconstructs and writes 6 separate plain-text translation files."""

    @staticmethod
    def build_language_texts(
        *,
        blocks: list[SourceBlock],
        translations: list[SentenceTranslation],
        target_languages: list[TargetLanguage] | None = None,
    ) -> dict[TargetLanguage, str]:
        langs = target_languages or list(ALL_LANGUAGES)
        tr_map = {(t.sentence_id, t.language): t for t in translations}
        outputs: dict[TargetLanguage, str] = {}

        for lang in langs:
            rendered_blocks: list[str] = []
            for block in blocks:
                sentence_texts: list[str] = []
                for sid in block.sentence_ids:
                    tr = tr_map.get((sid, lang))
                    if tr is not None and tr.final_text.strip():
                        clean = _FMT_TAG_RE.sub("", tr.final_text).strip()
                        sentence_texts.append(clean)
                if sentence_texts:
                    rendered_blocks.append(" ".join(sentence_texts))
            outputs[lang] = "\n\n".join(rendered_blocks)

        return outputs

    @classmethod
    def export_files(
        cls,
        *,
        output_dir: Path,
        base_name: str,
        blocks: list[SourceBlock],
        translations: list[SentenceTranslation],
        target_languages: list[TargetLanguage] | None = None,
    ) -> tuple[dict[TargetLanguage, str], dict[TargetLanguage, Path]]:
        output_dir.mkdir(parents=True, exist_ok=True)
        stem = Path(base_name).stem or "translation"
        texts = cls.build_language_texts(
            blocks=blocks,
            translations=translations,
            target_languages=target_languages,
        )
        paths: dict[TargetLanguage, Path] = {}

        for lang, content in texts.items():
            lang_name = LANGUAGE_SPECS[lang].name
            out_path = output_dir / f"{stem}_{lang_name}.txt"
            out_path.write_text(content, encoding="utf-8")
            paths[lang] = out_path

        return texts, paths
