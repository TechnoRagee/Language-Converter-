"""Base protocol, prompt templates, and structured output schemas for providers."""

from __future__ import annotations

import json
import re
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, Field

from lang_converter.config import LANGUAGE_SPECS, TargetLanguage
from lang_converter.models import PolishResult


class TranslationResponseSchema(BaseModel):
    """Structured JSON output expected from translation providers."""

    translated_text: str = Field(
        description="The translated sentence in the target language with all [[Wxxxx]] and [[FMT_n]] tags preserved verbatim."
    )


class PolishResponseSchema(BaseModel):
    """Structured JSON output expected from grammar-polishing providers."""

    polished_text: str = Field(
        description="Grammatically polished sentence with all protected dictionary terms and [[FMT_n]] tags unchanged."
    )
    meaning_preserved: bool = Field(
        description="True only if meaning, facts, numbers, and names remain completely faithful to the original English."
    )
    uncertainty_flag: bool = Field(
        description="True if a natural sentence cannot be formed without altering a protected word or if meaning is uncertain."
    )
    grammar_notes: str = Field(
        default="",
        description="Brief note of adjustments made or linguistic issues needing human review.",
    )


class BatchTranslationItem(BaseModel):
    sentence_id: str
    translated_text: str


class BatchTranslationResponseSchema(BaseModel):
    items: list[BatchTranslationItem]


class BatchPolishItem(BaseModel):
    sentence_id: str
    polished_text: str
    meaning_preserved: bool = True
    uncertainty_flag: bool = False
    grammar_notes: str = ""


class BatchPolishResponseSchema(BaseModel):
    items: list[BatchPolishItem]


class HindiSuggestion(BaseModel):
    """Single candidate Hindi translation/transliteration for a dictionary word."""

    hindi: str = Field(description="Candidate Hindi word/phrase in Devanagari or kept English.")
    gloss: str = Field(description="Short English sense/usage explanation.")
    kind: Literal["native", "transliteration", "english_keep"] = "native"


class HindiSuggestionsResponseSchema(BaseModel):
    suggestions: list[HindiSuggestion]


class RemainingLanguagesResponseSchema(BaseModel):
    tamil: str
    malayalam: str
    telugu: str
    bengali: str
    marathi: str


@runtime_checkable
class TranslationProvider(Protocol):
    """Abstract interface implemented by every translation/polishing provider."""

    name: str
    model: str

    async def translate_sentence(
        self,
        *,
        sentence_id: str,
        protected_text: str,
        target_lang: TargetLanguage,
        context_prev: str | None = None,
        context_next: str | None = None,
        retry_feedback: str | None = None,
    ) -> str: ...

    async def polish_sentence(
        self,
        *,
        sentence_id: str,
        original_english: str,
        translated_text: str,
        target_lang: TargetLanguage,
        protected_values: list[str],
    ) -> PolishResult: ...


def build_translation_system_instruction(target_lang: TargetLanguage) -> str:
    spec = LANGUAGE_SPECS[target_lang]
    return (
        f"You are an expert professional translator converting English into {spec.name} "
        f"({spec.script_name} script).\n"
        f"Language guidance: {spec.guidance}\n"
        "STRICT RULES:\n"
        "1. Translate directly from English into the target language. Never use another language as a pivot.\n"
        "2. Preserve every placeholder token such as [[W0001]], [[W0002]] EXACTLY as written—never translate, "
        "modify, split, duplicate, or omit any [[Wxxxx]] token.\n"
        "3. If formatting markers like [[FMT_1]]...[[/FMT_1]] are present, wrap the corresponding translated span "
        "in the exact same tags.\n"
        "4. Preserve meaning, tone, numbers, dates, names, and measurements accurately without adding or omitting facts.\n"
        f"5. Write ALL proper nouns, place/state/country names, and person names in {spec.script_name} script "
        "(transliterate or use the standard target-language name, e.g., Madhya Pradesh -> मध्य प्रदेश in Hindi). "
        "Never leave English/Latin words in the output except [[Wxxxx]] tokens or short all-caps acronyms (e.g., AI, GDP).\n"
        "6. Return valid JSON matching the requested schema."
    )


def build_translation_user_prompt(
    *,
    sentence_id: str,
    protected_text: str,
    target_lang: TargetLanguage,
    context_prev: str | None = None,
    context_next: str | None = None,
    retry_feedback: str | None = None,
) -> str:
    spec = LANGUAGE_SPECS[target_lang]
    parts = [f"Sentence ID: {sentence_id}", f"Target Language: {spec.name} ({spec.code.value})"]
    if context_prev:
        parts.append(f"Previous sentence (context only, do NOT translate): {context_prev}")
    if context_next:
        parts.append(f"Next sentence (context only, do NOT translate): {context_next}")
    if retry_feedback:
        parts.append(
            f"IMPORTANT RETRY FEEDBACK (fix this issue from the previous attempt): {retry_feedback}"
        )
    parts.append(f"Translate this protected English sentence:\n{protected_text}")
    return "\n\n".join(parts)


def build_polish_system_instruction(target_lang: TargetLanguage) -> str:
    spec = LANGUAGE_SPECS[target_lang]
    return (
        f"You are a senior {spec.name} ({spec.script_name} script) copyeditor.\n"
        f"Language guidance: {spec.guidance}\n"
        "STRICT GRAMMAR POLISHING RULES:\n"
        "1. Improve grammar, sentence flow, natural phrasing, punctuation, and word order around protected terms.\n"
        "2. NEVER alter, inflect, re-spell, replace with synonyms, or remove any protected dictionary string listed.\n"
        "3. If a protected term requires a grammatical suffix or particle, keep the protected term verbatim and use "
        "a natural construction around it. If that is impossible, set uncertainty_flag=true.\n"
        "4. Preserve any [[FMT_n]]...[[/FMT_n]] formatting markers verbatim.\n"
        "5. Never add new facts or remove information from the original English sentence.\n"
        "6. Return valid JSON matching the requested schema."
    )


def build_polish_user_prompt(
    *,
    sentence_id: str,
    original_english: str,
    translated_text: str,
    target_lang: TargetLanguage,
    protected_values: list[str],
) -> str:
    spec = LANGUAGE_SPECS[target_lang]
    protected_list = ", ".join(f'"{v}"' for v in protected_values) if protected_values else "(none)"
    return (
        f"Sentence ID: {sentence_id}\n"
        f"Target Language: {spec.name}\n"
        f"Original English: {original_english}\n"
        f"Protected Dictionary Strings (MUST remain exact): {protected_list}\n"
        f"Draft {spec.name} Translation:\n{translated_text}"
    )


def build_batch_translation_user_prompt(
    *,
    items: list[tuple[str, str]],
    target_lang: TargetLanguage,
) -> str:
    spec = LANGUAGE_SPECS[target_lang]
    payload = [{"sentence_id": sid, "protected_english": txt} for sid, txt in items]
    return (
        f"Target Language: {spec.name} ({spec.code.value})\n"
        "Translate EVERY item independently into complete, natural "
        f"{spec.name}, keeping each sentence_id exact and all [[Wxxxx]] / [[FMT_n]] tokens verbatim.\n"
        f"Input items JSON:\n{json.dumps(payload, ensure_ascii=False)}"
    )


def build_batch_polish_user_prompt(
    *,
    items: list[dict],
    target_lang: TargetLanguage,
) -> str:
    spec = LANGUAGE_SPECS[target_lang]
    return (
        f"Target Language: {spec.name} ({spec.code.value})\n"
        "Polish grammar and fluency for EVERY item below while keeping each sentence_id exact "
        "and keeping all protected_values and [[FMT_n]] tokens completely unchanged.\n"
        f"Input items JSON:\n{json.dumps(items, ensure_ascii=False)}"
    )


def extract_json_payload(raw_text: str) -> dict:
    """Parse JSON response resiliently even if wrapped in markdown fences."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return json.loads(cleaned)


def build_hindi_suggestions_prompts(
    english_term: str, *, max_suggestions: int = 10
) -> tuple[str, str]:
    """Return `(system_instruction, user_prompt)` for generating diverse Hindi dictionary options."""
    system = (
        "You are an expert English-to-Hindi lexicographer and translator.\n"
        f"Provide up to {max_suggestions} distinct, accurate Hindi options for the given English word or phrase.\n"
        "Include:\n"
        "- Common everyday Hindi equivalents (kind='native')\n"
        "- Formal / official / domain-specific Hindi equivalents for other senses of the word (kind='native')\n"
        "- Common phonetic Devanagari transliteration used in Indian speech, if natural (kind='transliteration')\n"
        "- Keep the original English spelling as a final option (kind='english_keep')\n"
        "Give each item a concise English gloss explaining its exact sense so the user can choose the intended meaning.\n"
        "Return valid JSON only."
    )
    user = (
        f'English Word/Phrase: "{english_term.strip()}"\n'
        f"Generate up to {max_suggestions} Hindi dictionary suggestions."
    )
    return system, user


def build_remaining_languages_prompts(
    *,
    english_term: str,
    selected_hindi: str,
    kind: str = "native",
    gloss: str = "",
) -> tuple[str, str]:
    """Return `(system_instruction, user_prompt)` to translate English into Tamil, Malayalam, Telugu, Bengali, and Marathi using the chosen Hindi only for sense disambiguation."""
    system = (
        "You are an expert multilingual lexicographer for Indian languages.\n"
        "Translate the ORIGINAL English word/phrase directly and independently into Tamil, Malayalam, Telugu, Bengali, and Marathi.\n"
        "Use the user's selected Hindi word ONLY to disambiguate which meaning/style was chosen:\n"
        "- If kind='native', provide the natural native word/phrase in each language matching that exact sense.\n"
        "- If kind='transliteration', provide the standard phonetic transliteration of the English word in each target script.\n"
        "- If kind='english_keep', keep the exact English word or standard script equivalent as appropriate (keeping English verbatim if requested).\n"
        "Never use Hindi grammar inside Marathi or other languages. Every field must be non-empty.\n"
        "Return valid JSON only."
    )
    sense_info = f" ({gloss})" if gloss else ""
    user = (
        f'Original English Word/Phrase: "{english_term.strip()}"\n'
        f'User-Selected Hindi Sense: "{selected_hindi.strip()}" [kind={kind}{sense_info}]\n'
        "Provide the corresponding dictionary replacement strings for: tamil, malayalam, telugu, bengali, marathi."
    )
    return system, user
