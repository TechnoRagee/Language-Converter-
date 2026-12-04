"""Exception dictionary management, deterministic matching, tagging, and replacement."""

from lang_converter.dictionary.assistant import DictionaryAssistant
from lang_converter.dictionary.excel_manager import (
    DuplicateEntryError,
    ExcelDictionaryManager,
    MissingTranslationsError,
)
from lang_converter.dictionary.matcher import DictionaryMatcher, MatchSpan
from lang_converter.dictionary.placeholders import PlaceholderTagger
from lang_converter.dictionary.replacer import PlaceholderReplacer

__all__ = [
    "DictionaryAssistant",
    "DictionaryMatcher",
    "DuplicateEntryError",
    "ExcelDictionaryManager",
    "MatchSpan",
    "MissingTranslationsError",
    "PlaceholderReplacer",
    "PlaceholderTagger",
]
