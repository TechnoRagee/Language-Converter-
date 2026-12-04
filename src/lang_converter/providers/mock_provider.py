"""Deterministic offline MockProvider for tests and dry-run previews."""

from __future__ import annotations

import re
from collections.abc import Callable

from lang_converter.config import TargetLanguage
from lang_converter.models import PolishResult

_MOCK_PREFIX: dict[TargetLanguage, str] = {
    TargetLanguage.HINDI: "यह वाक्य",
    TargetLanguage.TAMIL: "இந்த வாக்கியம்",
    TargetLanguage.MALAYALAM: "ഈ വാക്യം",
    TargetLanguage.TELUGU: "ఈ వాక్యం",
    TargetLanguage.BENGALI: "এই বাক্যটি",
    TargetLanguage.MARATHI: "हे वाक्य",
}

_MOCK_SUFFIX: dict[TargetLanguage, str] = {
    TargetLanguage.HINDI: "अनुवादित है।",
    TargetLanguage.TAMIL: "மொழிபெயர்க்கப்பட்டது.",
    TargetLanguage.MALAYALAM: "വിവർത്തനം ചെയ്തു.",
    TargetLanguage.TELUGU: "అనువదించబడింది.",
    TargetLanguage.BENGALI: "অনুবাদ করা হয়েছে।",
    TargetLanguage.MARATHI: "अनुवादित आहे.",
}

_TOKEN_RE = re.compile(r"\[\[W\d{4,}\]\]|\[\[/?FMT_\d+\]\]")


class MockProvider:
    """Deterministic test/offline provider that preserves placeholders and formatting tags."""

    name = "mock"

    def __init__(
        self,
        model: str = "mock-deterministic-v1",
        translate_hook: Callable[[str, TargetLanguage, int], str] | None = None,
        polish_hook: Callable[[str, TargetLanguage, list[str]], PolishResult] | None = None,
    ) -> None:
        self.model = model
        self._translate_hook = translate_hook
        self._polish_hook = polish_hook
        self._call_counts: dict[tuple[str, TargetLanguage], int] = {}

    async def translate_sentence(
        self,
        *,
        sentence_id: str,
        protected_text: str,
        target_lang: TargetLanguage,
        context_prev: str | None = None,
        context_next: str | None = None,
        retry_feedback: str | None = None,
    ) -> str:
        key = (sentence_id, target_lang)
        self._call_counts[key] = self._call_counts.get(key, 0) + 1
        attempt = self._call_counts[key]

        if self._translate_hook is not None:
            return self._translate_hook(protected_text, target_lang, attempt)

        # Preserve every [[Wxxxx]] and [[FMT_n]]...[[/FMT_n]] segment in order
        preserved_tokens: list[str] = []
        # Extract formatted chunks or standalone placeholders cleanly
        fmt_or_placeholder = re.compile(
            r"\[\[FMT_\d+\]\].*?\[\[/FMT_\d+\]\]|\[\[W\d{4,}\]\]"
        )
        for m in fmt_or_placeholder.finditer(protected_text):
            preserved_tokens.append(m.group(0))

        body = " ".join(preserved_tokens)
        prefix = _MOCK_PREFIX[target_lang]
        suffix = _MOCK_SUFFIX[target_lang]
        if body:
            return f"{prefix} {body} {suffix}"
        return f"{prefix} {suffix}"

    async def polish_sentence(
        self,
        *,
        sentence_id: str,
        original_english: str,
        translated_text: str,
        target_lang: TargetLanguage,
        protected_values: list[str],
    ) -> PolishResult:
        if self._polish_hook is not None:
            return self._polish_hook(translated_text, target_lang, protected_values)

        return PolishResult(
            polished_text=translated_text.strip(),
            meaning_preserved=True,
            uncertainty_flag=False,
            grammar_notes="Verified natural flow without modifying protected dictionary terms.",
        )

    async def translate_batch(
        self,
        *,
        items: list[tuple[str, str]],
        target_lang: TargetLanguage,
    ) -> dict[str, str]:
        results: dict[str, str] = {}
        for sid, txt in items:
            results[sid] = await self.translate_sentence(
                sentence_id=sid,
                protected_text=txt,
                target_lang=target_lang,
            )
        return results

    async def generate_json(
        self,
        *,
        system_instruction: str,
        prompt: str,
        schema: dict,
    ) -> dict:
        """Deterministic JSON responses for DictionaryAssistant tests and offline dry runs."""
        if "Hindi dictionary suggestions" in prompt:
            m = re.search(r'English Word/Phrase:\s*"([^"]+)"', prompt)
            term = m.group(1) if m else "Term"
            if term.strip().casefold() == "map":
                return {
                    "suggestions": [
                        {"hindi": "नक्शा", "gloss": "common geographic map", "kind": "native"},
                        {"hindi": "मानचित्र", "gloss": "formal/atlas map", "kind": "native"},
                        {"hindi": "मैप", "gloss": "phonetic Devanagari transliteration", "kind": "transliteration"},
                        {"hindi": "रेखाचित्र", "gloss": "diagram / schematic map", "kind": "native"},
                        {"hindi": "खाका", "gloss": "outline / layout plan", "kind": "native"},
                        {"hindi": "map", "gloss": "keep original English spelling", "kind": "english_keep"},
                    ]
                }
            return {
                "suggestions": [
                    {"hindi": f"{term}_हिंदी1", "gloss": "primary Hindi sense", "kind": "native"},
                    {"hindi": f"{term}_हिंदी2", "gloss": "formal Hindi sense", "kind": "native"},
                    {"hindi": f"{term}_मैप", "gloss": "phonetic transliteration", "kind": "transliteration"},
                    {"hindi": term, "gloss": "keep original English spelling", "kind": "english_keep"},
                ]
            }

        m_eng = re.search(r'Original English Word/Phrase:\s*"([^"]+)"', prompt)
        term = m_eng.group(1) if m_eng else "Term"
        if "kind=english_keep" in prompt:
            return {
                "tamil": term,
                "malayalam": term,
                "telugu": term,
                "bengali": term,
                "marathi": term,
            }
        if term.strip().casefold() == "map":
            return {
                "tamil": "வரைபடம்",
                "malayalam": "ഭൂപടம்",
                "telugu": "పటం",
                "bengali": "মানচিত্র",
                "marathi": "नकाशा",
            }
        return {
            "tamil": f"{term}_தமிழ்",
            "malayalam": f"{term}_മലയാളം",
            "telugu": f"{term}_తెలుగు",
            "bengali": f"{term}_বাংলা",
            "marathi": f"{term}_मराठी",
        }

    async def polish_batch(
        self,
        *,
        items: list[dict],
        target_lang: TargetLanguage,
    ) -> dict[str, PolishResult]:
        results: dict[str, PolishResult] = {}
        for item in items:
            results[item["sentence_id"]] = await self.polish_sentence(
                sentence_id=item["sentence_id"],
                original_english=item["original_english"],
                translated_text=item["translated_text"],
                target_lang=target_lang,
                protected_values=item["protected_values"],
            )
        return results

    async def generate_json(
        self,
        *,
        system_instruction: str,
        prompt: str,
        schema: dict,
    ) -> dict:
        """Deterministic JSON responses for DictionaryAssistant tests and offline dry runs."""
        if "Hindi dictionary suggestions" in prompt:
            m = re.search(r'English Word/Phrase:\s*"([^"]+)"', prompt)
            term = m.group(1) if m else "Term"
            if term.strip().casefold() == "map":
                return {
                    "suggestions": [
                        {"hindi": "नक्शा", "gloss": "common geographic map", "kind": "native"},
                        {"hindi": "मानचित्र", "gloss": "formal/atlas map", "kind": "native"},
                        {"hindi": "मैप", "gloss": "phonetic Devanagari transliteration", "kind": "transliteration"},
                        {"hindi": "रेखाचित्र", "gloss": "diagram / schematic map", "kind": "native"},
                        {"hindi": "खाका", "gloss": "outline / layout plan", "kind": "native"},
                        {"hindi": "map", "gloss": "keep original English spelling", "kind": "english_keep"},
                    ]
                }
            return {
                "suggestions": [
                    {"hindi": f"{term}_हिंदी1", "gloss": "primary Hindi sense", "kind": "native"},
                    {"hindi": f"{term}_हिंदी2", "gloss": "formal Hindi sense", "kind": "native"},
                    {"hindi": f"{term}_मैप", "gloss": "phonetic transliteration", "kind": "transliteration"},
                    {"hindi": term, "gloss": "keep original English spelling", "kind": "english_keep"},
                ]
            }

        m_eng = re.search(r'Original English Word/Phrase:\s*"([^"]+)"', prompt)
        term = m_eng.group(1) if m_eng else "Term"
        if "kind=english_keep" in prompt:
            return {
                "tamil": term,
                "malayalam": term,
                "telugu": term,
                "bengali": term,
                "marathi": term,
            }
        if term.strip().casefold() == "map":
            return {
                "tamil": "வரைபடம்",
                "malayalam": "ഭൂപടம்",
                "telugu": "పటం",
                "bengali": "মানচিত্র",
                "marathi": "नकाशा",
            }
        return {
            "tamil": f"{term}_தமிழ்",
            "malayalam": f"{term}_മലയാളം",
            "telugu": f"{term}_తెలుగు",
            "bengali": f"{term}_বাংলা",
            "marathi": f"{term}_मराठी",
        }
