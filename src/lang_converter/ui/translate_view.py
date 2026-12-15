"""Streamlit UI view for plain-text and DOCX ingestion + running Stages 1–6."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import streamlit as st

from lang_converter.config import ALL_LANGUAGES, LANGUAGE_SPECS, Settings
from lang_converter.dictionary import ExcelDictionaryManager
from lang_converter.ingestion.html_to_docx import html_has_visible_text, html_to_docx
from lang_converter.models import ApprovalStatus
from lang_converter.pipeline import TranslationOrchestrator
from lang_converter.providers.external_providers import OllamaProvider
from lang_converter.providers.gemini_provider import GeminiProvider
from lang_converter.storage import SQLiteStore
from lang_converter.ui import run_async
from lang_converter.ui.rich_editor import rich_text_editor

_DEFAULT_MODELS: dict[str, str] = {
    "gemini": "gemini-3.5-flash-lite",
    "openai": "gpt-4o-mini",
    "anthropic": "claude-sonnet-4-20250514",
    "ollama": "llama3.1:latest",
    "mock": "mock-deterministic-v1",
}


def _rank_ollama_model(name: str) -> tuple[int, str]:
    low = name.lower()
    if any(k in low for k in ("gemma4", "gemma3", "glm-5", "qwen3:")):
        return (0, low)
    if "llama3.1" in low or "qwen2.5" in low:
        return (1, low)
    if "qwen3.5:cloud" in low or "code" in low or ":1b" in low or ":0.5b" in low:
        return (3, low)
    return (2, low)


def _ollama_model_hint(name: str) -> str:
    low = name.lower()
    if "qwen3.5:cloud" in low:
        return "Retired on Ollama Cloud (use glm-5.3-flash:cloud or llama3.1:latest)"
    if any(k in low for k in ("gemma4", "gemma3", "glm-5", "qwen3:")):
        return "Recommended for 6 Indian languages"
    if "llama3.1" in low or "qwen2.5" in low:
        return "Local/offline option (no cloud expiry)"
    if "code" in low:
        return "Code-focused model (not recommended for translation)"
    if ":1b" in low or ":0.5b" in low:
        return "Very small model (lower translation accuracy)"
    return "General model"


def _rank_gemini_model(name: str) -> tuple[int, str]:
    low = name.lower()
    if low == "gemini-3.5-flash-lite":
        return (0, low)
    if low == "gemini-3.1-flash-lite":
        return (1, low)
    if "flash" in low and "3.8" not in low and "2.5" not in low:
        return (2, low)
    if low == "gemini-3.8-flash":
        return (3, low)
    if low.startswith("gemini-4-"):
        return (4, low)
    if low.startswith("gemma-4-"):
        return (5, low)
    if "2.5" in low:
        return (7, low)
    return (6, low)


def _gemini_model_hint(name: str) -> str:
    low = name.lower()
    if low == "gemini-3.5-flash-lite":
        return "Best Free Tier (500 RPD / 15 RPM)"
    if low == "gemini-3.1-flash-lite":
        return "Backup Free Tier (500 RPD / 15 RPM)"
    if low == "gemini-3.8-flash":
        return "Limited Free Tier (20 RPD / 5 RPM)"
    if low.startswith("gemini-4-"):
        return "Gemini 4 (Paid / subject to availability)"
    if low.startswith("gemma-4-"):
        return "Hosted Gemma 4"
    if "2.5" in low:
        return "Legacy model"
    return "Standard Gemini Flash"


@st.cache_data(ttl=300, show_spinner=False)
def _cached_gemini_models() -> list[str]:
    return sorted(GeminiProvider.list_available_models(), key=_rank_gemini_model)


def _api_key_configured(provider_name: str) -> bool:
    if provider_name == "gemini":
        return bool(os.getenv("GEMINI_API_KEY"))
    if provider_name == "openai":
        return bool(os.getenv("OPENAI_API_KEY"))
    if provider_name == "anthropic":
        return bool(os.getenv("ANTHROPIC_API_KEY"))
    return True


def render_translate_view(
    *,
    settings: Settings,
    store: SQLiteStore,
    dict_mgr: ExcelDictionaryManager,
) -> None:
    st.header("Translate English Text or DOCX")
    st.caption(
        "Stages 1–6: Ingestion & segmentation -> Exception dictionary tagging -> "
        "Independent 6-language translation -> Placeholder validation & retries -> "
        "Dictionary replacement -> Grammar polishing."
    )

    try:
        entries = dict_mgr.load_entries(strict=True)
        st.success(f"Dictionary validated: {len(entries)} protected entry(s) loaded from `{dict_mgr.xlsx_path.name}`.")
    except Exception as exc:
        st.error(f"Dictionary error: {exc} Fix this in the Exception Dictionary tab before translating.")
        return

    with st.expander("Translation Engine Settings", expanded=True):
        c1, c2, c3, c4 = st.columns([1.0, 1.3, 1.4, 1.3])
        providers = ["gemini", "openai", "anthropic", "ollama", "mock"]
        default_idx = providers.index(settings.provider) if settings.provider in providers else 0
        provider_name = c1.selectbox("Provider", providers, index=default_idx)
        default_model = settings.model if provider_name == settings.provider else _DEFAULT_MODELS[provider_name]
        if provider_name == "ollama":
            installed = sorted(
                OllamaProvider.list_available_models(settings.ollama_base_url),
                key=_rank_ollama_model,
            )
            if installed:
                options = [*installed, "Custom model..."]
                sel_idx = installed.index(default_model) if default_model in installed else 0
                picked = c2.selectbox(
                    "Ollama Model",
                    options,
                    index=sel_idx,
                    format_func=lambda m: m if m == "Custom model..." else f"{m} — {_ollama_model_hint(m)}",
                )
                if picked == "Custom model...":
                    model_name = c2.text_input("Custom Ollama Model", value=default_model)
                else:
                    model_name = picked
            else:
                model_name = c2.text_input("Model (Ollama not detected on port 11434)", value=default_model)
                st.info("Start the Ollama app or `ollama serve` to auto-list your installed models here.")
        elif provider_name == "gemini":
            gemini_models = _cached_gemini_models()
            g_options = [*gemini_models, "Custom model..."]
            g_idx = gemini_models.index(default_model) if default_model in gemini_models else 0
            picked_g = c2.selectbox(
                "Gemini Model",
                g_options,
                index=g_idx,
                format_func=lambda m: m if m == "Custom model..." else f"{m} — {_gemini_model_hint(m)}",
            )
            if picked_g == "Custom model...":
                model_name = c2.text_input("Custom Gemini Model", value=default_model)
            else:
                model_name = picked_g
        else:
            model_name = c2.text_input("Model", value=default_model)
        polish_mode = c3.selectbox(
            "Grammar Polishing",
            [
                "Dictionary terms only (Save quota)",
                "All sentences",
                "Off (Fastest / Max daily volume)",
            ],
            index=0,
            help="Dictionary terms only polishes sentences containing protected words from exception_dictionary.xlsx.",
        )
        run_polishing = polish_mode != "Off (Fastest / Max daily volume)"
        polish_dictionary_only = polish_mode == "Dictionary terms only (Save quota)"
        auto_approve_passed = c4.checkbox(
            "Auto-approve fully translated lines",
            value=settings.auto_approve_passed,
            help="Automatically approve lines where all words are translated and all dictionary/validation checks pass. Flagged or incomplete lines still require review.",
        )

        enable_fallback = False
        fallback_model_name: str | None = None
        if provider_name == "gemini":
            f1, f2 = st.columns([1.5, 1.5])
            enable_fallback = f1.checkbox(
                "Auto-switch to Ollama if Gemini quota runs out",
                value=settings.enable_fallback,
                help="If Gemini hits its daily/rate limit, automatically finish remaining batches with Ollama.",
            )
            if enable_fallback:
                fb_installed = sorted(
                    OllamaProvider.list_available_models(settings.ollama_base_url),
                    key=_rank_ollama_model,
                )
                if fb_installed:
                    fb_idx = (
                        fb_installed.index(settings.fallback_model)
                        if settings.fallback_model in fb_installed
                        else 0
                    )
                    fallback_model_name = f2.selectbox(
                        "Fallback Ollama Model",
                        fb_installed,
                        index=fb_idx,
                        format_func=lambda m: f"{m} — {_ollama_model_hint(m)}",
                    )
                else:
                    fallback_model_name = f2.text_input(
                        "Fallback Ollama Model (start Ollama app if needed)",
                        value=settings.fallback_model,
                    )

        if not _api_key_configured(provider_name):
            st.warning(
                f"API key environment variable for `{provider_name}` is not set. "
                "Add it to `.env` or select `ollama` / `mock`."
            )

        selected_languages = st.multiselect(
            "Target Languages",
            options=list(ALL_LANGUAGES),
            default=list(ALL_LANGUAGES),
            format_func=lambda lang: f"{LANGUAGE_SPECS[lang].name} ({lang.value})",
            help="Translate all 6 languages or pick specific language(s) to save time and API quota.",
        )
        if not selected_languages:
            st.warning("Select at least one target language above.")

    input_mode = st.segmented_control(
        "Input Format",
        ["Rich Text (Word-style)", "Plain Text", "Microsoft Word (.docx)"],
        default="Rich Text (Word-style)",
    ) or "Rich Text (Word-style)"

    orchestrator = TranslationOrchestrator(
        settings=settings,
        store=store,
        dictionary_manager=dict_mgr,
    )

    def _show_completion_summary(job_id: str) -> None:
        trs = store.get_translations(job_id)
        approved = sum(1 for t in trs if t.approval_status == ApprovalStatus.APPROVED_FINAL)
        total = len(trs)
        pending = total - approved
        if pending == 0 and total > 0:
            st.success(
                f"Job `{job_id}` complete: all **{approved}/{total}** translations passed completeness & dictionary checks and were **auto-approved**. You can download outputs in **4. Export & Report** (or inspect in Tab 3)."
            )
        else:
            st.warning(
                f"Job `{job_id}` complete: **{approved}/{total}** translations approved; **{pending}** flagged/unapproved item(s) require review in **3. Verification & Auto-Approval**."
            )

    lang_count = len(selected_languages)
    lang_label = f"{lang_count} Language{'s' if lang_count != 1 else ''}"

    if input_mode == "Rich Text (Word-style)":
        source_name = st.text_input("Document Label", value="formatted_document.docx")
        st.caption(
            "Type or paste formatted content from Word/Docs (headings, bold, italic, underline, "
            "bullets, numbered lists, and tables). Output Word (.docx) files keep the exact same format."
        )
        editor_html = rich_text_editor(key="rich_input_editor")
        has_text = html_has_visible_text(editor_html)
        if st.button(
            f"Start Translation ({lang_label})",
            type="primary",
            disabled=(not has_text or not selected_languages),
        ):
            status_box = st.status("Running Rich Text -> DOCX translation pipeline...", expanded=True)
            live_line = status_box.empty()
            try:
                clean_name = (source_name.strip() or "formatted_document.docx")
                if not clean_name.lower().endswith(".docx"):
                    clean_name = f"{Path(clean_name).stem}.docx"
                with tempfile.TemporaryDirectory() as tmp_dir:
                    tmp_path = Path(tmp_dir) / clean_name
                    html_to_docx(editor_html, tmp_path)
                    job_id = run_async(
                        orchestrator.run_docx_job(
                            tmp_path,
                            provider_name=provider_name,
                            model_name=model_name.strip() or None,
                            run_polishing=run_polishing,
                            polish_dictionary_only=polish_dictionary_only,
                            target_languages=selected_languages,
                            auto_approve_passed=auto_approve_passed,
                            enable_fallback=enable_fallback,
                            fallback_model_name=fallback_model_name,
                            on_stage=lambda msg: live_line.write(msg),
                        )
                    )
                status_box.update(label=f"Pipeline completed! Job ID: {job_id}", state="complete")
                st.session_state["active_job_id"] = job_id
                _show_completion_summary(job_id)
            except Exception as exc:
                status_box.update(label="Pipeline failed", state="error")
                st.error(str(exc))
    elif input_mode == "Plain Text":
        source_name = st.text_input("Document Label", value="speech_text.txt")
        text_input = st.text_area(
            "Enter or paste English text",
            height=200,
            placeholder="Paste your English speech or paragraph(s) here...",
        )
        if st.button(
            f"Start Translation ({lang_label})",
            type="primary",
            disabled=(not text_input.strip() or not selected_languages),
        ):
            status_box = st.status("Running translation pipeline...", expanded=True)
            live_line = status_box.empty()
            try:
                job_id = run_async(
                    orchestrator.run_text_job(
                        text_input,
                        source_name=source_name.strip() or "plain_text_input.txt",
                        provider_name=provider_name,
                        model_name=model_name.strip() or None,
                        run_polishing=run_polishing,
                        polish_dictionary_only=polish_dictionary_only,
                        target_languages=selected_languages,
                        auto_approve_passed=auto_approve_passed,
                        enable_fallback=enable_fallback,
                        fallback_model_name=fallback_model_name,
                        on_stage=lambda msg: live_line.write(msg),
                    )
                )
                status_box.update(label=f"Pipeline completed! Job ID: {job_id}", state="complete")
                st.session_state["active_job_id"] = job_id
                _show_completion_summary(job_id)
            except Exception as exc:
                status_box.update(label="Pipeline failed", state="error")
                st.error(str(exc))
    else:
        uploaded = st.file_uploader("Upload English Word document (.docx)", type=["docx"])
        if uploaded is not None and st.button(
            f"Process DOCX & Translate ({lang_label})",
            type="primary",
            disabled=not selected_languages,
        ):
            status_box = st.status("Running DOCX translation pipeline...", expanded=True)
            live_line = status_box.empty()
            try:
                with tempfile.TemporaryDirectory() as tmp_dir:
                    tmp_path = Path(tmp_dir) / uploaded.name
                    tmp_path.write_bytes(uploaded.getvalue())
                    job_id = run_async(
                        orchestrator.run_docx_job(
                            tmp_path,
                            provider_name=provider_name,
                            model_name=model_name.strip() or None,
                            run_polishing=run_polishing,
                            polish_dictionary_only=polish_dictionary_only,
                            target_languages=selected_languages,
                            auto_approve_passed=auto_approve_passed,
                            enable_fallback=enable_fallback,
                            fallback_model_name=fallback_model_name,
                            on_stage=lambda msg: live_line.write(msg),
                        )
                    )
                status_box.update(label=f"DOCX pipeline completed! Job ID: {job_id}", state="complete")
                st.session_state["active_job_id"] = job_id
                _show_completion_summary(job_id)
            except Exception as exc:
                status_box.update(label="DOCX pipeline failed", state="error")
                st.error(str(exc))
