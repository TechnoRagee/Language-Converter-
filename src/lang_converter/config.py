"""Application configuration, target language metadata, and environment settings."""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import NamedTuple

from dotenv import load_dotenv
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class TargetLanguage(StrEnum):
    """Supported target Indian languages (must all be processed independently)."""

    HINDI = "hi"
    TAMIL = "ta"
    MALAYALAM = "ml"
    TELUGU = "te"
    BENGALI = "bn"
    MARATHI = "mr"


class LanguageSpec(NamedTuple):
    """Metadata and validation properties for a target language."""

    code: TargetLanguage
    name: str
    excel_column: str
    script_name: str
    unicode_range: tuple[int, int]
    guidance: str


LANGUAGE_SPECS: dict[TargetLanguage, LanguageSpec] = {
    TargetLanguage.HINDI: LanguageSpec(
        code=TargetLanguage.HINDI,
        name="Hindi",
        excel_column="Hindi",
        script_name="Devanagari",
        unicode_range=(0x0900, 0x097F),
        guidance=(
            "Use standard, pure (Shuddh) Hindi in Devanagari script, preferring Sanskrit-derived "
            "(Tatsama/Tadbhava) vocabulary over Urdu, Persian, or Arabic loanwords (for example, "
            "prefer आवश्यक over ज़रूरी, उपयोग over इस्तेमाल, समय over वक़्त, अधिक over ज़्यादा, "
            "परंतु over लेकिन, and कठिन over मुश्किल). Maintain correct gender, number, tense, "
            "and verb agreement, and match the formal or informative tone of the English source."
        ),
    ),
    TargetLanguage.TAMIL: LanguageSpec(
        code=TargetLanguage.TAMIL,
        name="Tamil",
        excel_column="Tamil",
        script_name="Tamil",
        unicode_range=(0x0B80, 0x0BFF),
        guidance=(
            "Use natural, grammatically correct Tamil in Tamil script. Maintain correct "
            "sentence structure and verb conjugations. Avoid unnatural word-for-word "
            "translation and match the formal or conversational register of the source."
        ),
    ),
    TargetLanguage.MALAYALAM: LanguageSpec(
        code=TargetLanguage.MALAYALAM,
        name="Malayalam",
        excel_column="Malayalam",
        script_name="Malayalam",
        unicode_range=(0x0D00, 0x0D7F),
        guidance=(
            "Use natural, grammatically correct Malayalam in Malayalam script. Maintain "
            "proper sentence structure, word agreement, and appropriate Malayalam vocabulary. "
            "Avoid unnecessarily literal translation."
        ),
    ),
    TargetLanguage.TELUGU: LanguageSpec(
        code=TargetLanguage.TELUGU,
        name="Telugu",
        excel_column="Telugu",
        script_name="Telugu",
        unicode_range=(0x0C00, 0x0C7F),
        guidance=(
            "Use natural, grammatically correct Telugu in Telugu script. Maintain correct "
            "verb forms, sentence structure, and commonly understood Telugu vocabulary while "
            "preserving intended meaning and tone."
        ),
    ),
    TargetLanguage.BENGALI: LanguageSpec(
        code=TargetLanguage.BENGALI,
        name="Bengali",
        excel_column="Bengali",
        script_name="Bengali",
        unicode_range=(0x0980, 0x09FF),
        guidance=(
            "Use standard Bengali script. Produce natural, fluent, grammatically correct "
            "Bengali with proper verb conjugations, gender-neutral constructions where "
            "appropriate, and commonly understood vocabulary."
        ),
    ),
    TargetLanguage.MARATHI: LanguageSpec(
        code=TargetLanguage.MARATHI,
        name="Marathi",
        excel_column="Marathi",
        script_name="Devanagari",
        unicode_range=(0x0900, 0x097F),
        guidance=(
            "Use standard Marathi in Devanagari script. Maintain correct gender, number, "
            "tense, and verb agreement. Avoid Hindi grammar patterns that are unnatural "
            "in Marathi and prefer commonly understood Marathi vocabulary."
        ),
    ),
}

ALL_LANGUAGES: tuple[TargetLanguage, ...] = (
    TargetLanguage.HINDI,
    TargetLanguage.TAMIL,
    TargetLanguage.MALAYALAM,
    TargetLanguage.TELUGU,
    TargetLanguage.BENGALI,
    TargetLanguage.MARATHI,
)


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables or .env."""

    model_config = SettingsConfigDict(
        env_prefix="CONVERTER_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    provider: str = Field(default="gemini")
    model: str = Field(default="gemini-3.5-flash-lite")
    dictionary_path: Path = Field(default=Path("exception_dictionary.xlsx"))
    db_path: Path = Field(default=Path("data/converter.db"))
    jobs_dir: Path = Field(default=Path("jobs"))
    max_concurrency: int = Field(default=2, ge=1, le=24)
    max_attempts: int = Field(default=3, ge=1, le=3)
    batch_size: int = Field(default=25, ge=1, le=30)
    rpm_limit: int = Field(default=14, ge=0, le=1000)
    enable_fallback: bool = Field(default=True)
    fallback_provider: str = Field(default="ollama")
    fallback_model: str = Field(default="llama3.1:latest")
    auto_approve_passed: bool = Field(default=True)
    ollama_base_url: str = Field(default="http://localhost:11434")


def load_settings() -> Settings:
    """Load .env if present and return validated application settings."""
    load_dotenv(override=False)
    return Settings()
