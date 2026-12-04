"""Streamlit UI view for managing exception_dictionary.xlsx with AI Hindi suggestions."""

from __future__ import annotations

import streamlit as st

from lang_converter.config import ALL_LANGUAGES, LANGUAGE_SPECS, Settings, TargetLanguage, load_settings
from lang_converter.dictionary import (
    DictionaryAssistant,
    DuplicateEntryError,
    ExcelDictionaryManager,
    MissingTranslationsError,
)
from lang_converter.providers import create_provider, create_provider_with_fallback
from lang_converter.providers.base import HindiSuggestion
from lang_converter.providers.external_providers import OllamaProvider
from lang_converter.ui import run_async
from lang_converter.ui.translate_view import _ollama_model_hint, _rank_ollama_model


def _build_suggestion_provider(choice: str, settings: Settings, ollama_model: str | None = None):
    fb_model = ollama_model or settings.fallback_model
    if choice == "Auto (Gemini -> Ollama)":
        return create_provider_with_fallback(
            "gemini",
            settings.model,
            settings,
            enable_fallback=True,
            fallback_model_name=fb_model,
        )
    if choice == "Ollama":
        return create_provider("ollama", fb_model, settings)
    if choice == "Gemini":
        return create_provider("gemini", settings.model, settings)
    return create_provider("mock", "mock-deterministic-v1", settings)


def _clear_add_form_state() -> None:
    for key in (
        "add_eng_input",
        "add_inf",
        "dict_hindi_suggestions",
        "dict_suggestions_term",
        "dict_custom_hi",
        *(f"add_{lang.value}" for lang in ALL_LANGUAGES),
    ):
        st.session_state.pop(key, None)


def render_dictionary_view(
    dict_mgr: ExcelDictionaryManager,
    *,
    settings: Settings | None = None,
) -> None:
    st.header("Exception Word Dictionary")
    st.caption(
        f"Central Excel file: `{dict_mgr.xlsx_path}` — Protected words/phrases are matched "
        "deterministically in Python and never altered during translation or grammar polishing."
    )

    if settings is None:
        settings = load_settings()

    if not st.session_state.get("dict_initialized"):
        dict_mgr.ensure_workbook()
        st.session_state["dict_initialized"] = True

    flash = st.session_state.pop("dict_flash", None)
    if flash:
        kind, msg = flash
        if kind == "success":
            st.success(msg)
        elif kind == "warning":
            st.warning(msg)
        else:
            st.error(msg)

    col_search, col_sample = st.columns([3, 1])
    with col_search:
        query = st.text_input(
            "Search dictionary (English, inflections, or target translations)",
            key="dict_search",
        )
    with col_sample:
        st.write("")
        st.write("")
        if st.button("Load Sample Entries", help="Adds illustrative Company & Budget examples"):
            added = dict_mgr.load_sample_entries()
            st.session_state["dict_flash"] = (
                "success",
                f"Added {added} illustrative sample entry(s). Verify native translations before production use.",
            )
            st.rerun()

    try:
        entries = dict_mgr.search_entries(query)
    except Exception as exc:
        st.error(f"Dictionary validation error: {exc}")
        return

    if not entries:
        st.info("No dictionary entries found yet. Add your first protected word or phrase below.")
    else:
        rows = []
        for entry in entries:
            row = {
                "ID": entry.entry_id,
                "English Word/Phrase": entry.english_term,
                "Inflections": ", ".join(entry.inflections),
            }
            for lang in ALL_LANGUAGES:
                row[LANGUAGE_SPECS[lang].excel_column] = entry.translations.get(lang, "")
            rows.append(row)
        st.dataframe(rows, use_container_width=True, hide_index=True)

    st.divider()
    tab_add, tab_bulk, tab_edit = st.tabs(
        ["Add New Entry", "Bulk Add Entries", "Edit / Delete Existing Entry"]
    )

    with tab_add:
        st.markdown(
            "Enter an English word, **get Hindi suggestions**, pick the right meaning, "
            "and **auto-fill all 6 languages**—or type all 6 manually. Review before saving."
        )

        e_col, p_col, btn_col = st.columns([2.2, 1.5, 1.3])
        eng = e_col.text_input(
            "English Word/Phrase *",
            key="add_eng_input",
            placeholder="e.g. map, company, budget",
        )
        provider_choice = p_col.selectbox(
            "Suggestion Provider",
            ["Auto (Gemini -> Ollama)", "Ollama", "Gemini", "Mock"],
            index=0,
            key="dict_suggest_provider",
        )
        ollama_model_pick: str | None = None
        if provider_choice in {"Auto (Gemini -> Ollama)", "Ollama"}:
            installed_ollama = sorted(
                OllamaProvider.list_available_models(settings.ollama_base_url),
                key=_rank_ollama_model,
            )
            if installed_ollama:
                def_idx = (
                    installed_ollama.index(settings.fallback_model)
                    if settings.fallback_model in installed_ollama
                    else 0
                )
                ollama_model_pick = st.selectbox(
                    "Ollama Model (for Ollama / Failover)",
                    installed_ollama,
                    index=def_idx,
                    format_func=lambda m: f"{m} — {_ollama_model_hint(m)}",
                    key="dict_ollama_model",
                )

        btn_col.write("")
        btn_col.write("")
        if btn_col.button(
            "1. Get Hindi Suggestions",
            disabled=not eng.strip(),
            use_container_width=True,
        ):
            try:
                provider = _build_suggestion_provider(provider_choice, settings, ollama_model_pick)
                assistant = DictionaryAssistant(provider)
                with st.spinner(f"Finding Hindi suggestions for '{eng.strip()}'..."):
                    suggestions = run_async(assistant.suggest_hindi(eng.strip(), max_suggestions=10))
                st.session_state["dict_hindi_suggestions"] = [s.model_dump() for s in suggestions]
                st.session_state["dict_suggestions_term"] = " ".join(eng.strip().split())
                if suggestions:
                    st.session_state["add_hi"] = suggestions[0].hindi
                st.rerun()
            except Exception as exc:
                st.session_state.pop("dict_hindi_suggestions", None)
                st.session_state.pop("dict_suggestions_term", None)
                st.error(f"Could not fetch Hindi suggestions: {exc}")

        raw_suggestions = st.session_state.get("dict_hindi_suggestions") or []
        suggested_term = st.session_state.get("dict_suggestions_term", "")
        current_norm = " ".join(eng.strip().split()).casefold()
        if raw_suggestions and suggested_term and suggested_term.casefold() == current_norm:
            suggestions = [HindiSuggestion.model_validate(s) for s in raw_suggestions]
            st.markdown(f"**Step 2 — Select Hindi meaning for `{suggested_term}`:**")
            labels = [
                f"{s.hindi}  —  {s.gloss} [{s.kind}]"
                for s in suggestions
            ]
            custom_label = "Custom Hindi (type my own below)"
            radio_options = [*labels, custom_label]
            picked_label = st.radio(
                "Hindi suggestions",
                radio_options,
                key="dict_hi_radio",
                label_visibility="collapsed",
            )

            if picked_label == custom_label:
                chosen_hi = st.text_input(
                    "Enter custom Hindi word/phrase",
                    key="dict_custom_hi",
                ).strip()
                chosen_kind = "native"
                chosen_gloss = ""
            else:
                picked_idx = labels.index(picked_label)
                picked_obj = suggestions[picked_idx]
                chosen_hi = picked_obj.hindi
                chosen_kind = picked_obj.kind
                chosen_gloss = picked_obj.gloss

            if st.button(
                "2. Auto-Fill All 6 Languages from Selected Hindi",
                type="secondary",
                disabled=not chosen_hi,
            ):
                try:
                    provider = _build_suggestion_provider(provider_choice, settings, ollama_model_pick)
                    assistant = DictionaryAssistant(provider)
                    with st.spinner(
                        f"Generating Tamil, Malayalam, Telugu, Bengali & Marathi for '{suggested_term}' ({chosen_hi})..."
                    ):
                        filled = run_async(
                            assistant.generate_all_six_languages(
                                english_term=suggested_term,
                                selected_hindi=chosen_hi,
                                kind=chosen_kind,
                                gloss=chosen_gloss,
                            )
                        )
                    for lang, val in filled.items():
                        st.session_state[f"add_{lang.value}"] = val
                    st.session_state["dict_flash"] = (
                        "success",
                        f"Auto-filled all 6 languages for '{suggested_term}' (Hindi: '{chosen_hi}'). Review and click Save Dictionary Entry below.",
                    )
                    st.rerun()
                except Exception as exc:
                    st.error(f"Could not auto-fill remaining languages: {exc}")

        with st.form("add_dict_entry_form", clear_on_submit=False):
            inf_raw = st.text_input(
                "Explicit Allowed Inflections / Plurals (comma-separated, optional)",
                placeholder="e.g. maps, mapped",
                key="add_inf",
            )
            cols = st.columns(3)
            lang_inputs: dict[TargetLanguage, str] = {}
            for idx, lang in enumerate(ALL_LANGUAGES):
                spec = LANGUAGE_SPECS[lang]
                with cols[idx % 3]:
                    lang_inputs[lang] = st.text_input(
                        f"{spec.name} ({spec.code.value}) *",
                        key=f"add_{lang.value}",
                    )
            submitted = st.form_submit_button("Save Dictionary Entry", type="primary")

        if submitted:
            inflections = [v.strip() for v in inf_raw.split(",") if v.strip()]
            try:
                created = dict_mgr.add_entry(eng, lang_inputs, inflections)
                _clear_add_form_state()
                st.session_state["dict_flash"] = (
                    "success",
                    f"Saved '{created.english_term}' ({created.entry_id}) to {dict_mgr.xlsx_path.name}.",
                )
                st.rerun()
            except MissingTranslationsError as exc:
                st.error(str(exc))
            except DuplicateEntryError as exc:
                st.warning(str(exc))
                st.session_state["edit_selected_term"] = exc.existing_entry.english_term
            except Exception as exc:
                st.error(str(exc))

    with tab_bulk:
        st.markdown(
            "Add multiple protected words at once—either paste a list of English words for "
            "**AI Hindi suggestions & 6-language auto-fill**, upload a `.xlsx`/`.csv`, or edit rows directly."
        )

        bulk_mode = st.radio(
            "Bulk Input Method",
            ["Paste English Words (AI Assist)", "Manual Table / Upload CSV or Excel"],
            horizontal=True,
            key="bulk_input_mode",
        )

        if bulk_mode == "Paste English Words (AI Assist)":
            bp_col1, bp_col2 = st.columns([2.2, 1.5])
            bulk_words_raw = bp_col1.text_area(
                "English words/phrases (one per line or comma-separated)",
                placeholder="map\ncompany\nbudget\nrailway",
                height=120,
                key="bulk_words_text",
            )
            bulk_prov_choice = bp_col2.selectbox(
                "Bulk Suggestion Provider",
                ["Auto (Gemini -> Ollama)", "Ollama", "Gemini", "Mock"],
                index=0,
                key="bulk_suggest_provider",
            )
            bulk_ollama_model: str | None = None
            if bulk_prov_choice in {"Auto (Gemini -> Ollama)", "Ollama"}:
                installed_bulk = sorted(
                    OllamaProvider.list_available_models(settings.ollama_base_url),
                    key=_rank_ollama_model,
                )
                if installed_bulk:
                    b_def = (
                        installed_bulk.index(settings.fallback_model)
                        if settings.fallback_model in installed_bulk
                        else 0
                    )
                    bulk_ollama_model = bp_col2.selectbox(
                        "Ollama Model",
                        installed_bulk,
                        index=b_def,
                        format_func=lambda m: f"{m} — {_ollama_model_hint(m)}",
                        key="bulk_ollama_model",
                    )

            parsed_terms: list[str] = []
            seen_terms: set[str] = set()
            for raw_chunk in bulk_words_raw.replace(",", "\n").splitlines():
                cleaned = " ".join(raw_chunk.strip().split())
                if cleaned and cleaned.casefold() not in seen_terms:
                    seen_terms.add(cleaned.casefold())
                    parsed_terms.append(cleaned)

            if st.button(
                "1. Get Hindi Suggestions for All Words",
                disabled=not parsed_terms,
                key="btn_bulk_hindi",
            ):
                existing_keys = {
                    " ".join(e.english_term.strip().split()).casefold()
                    for e in dict_mgr.load_entries(strict=False)
                }
                new_terms = [t for t in parsed_terms if t.casefold() not in existing_keys]
                skipped_dups = [t for t in parsed_terms if t.casefold() in existing_keys]
                if skipped_dups:
                    st.warning(
                        "Skipped word(s) already in dictionary: " + ", ".join(skipped_dups)
                    )
                if new_terms:
                    try:
                        provider = _build_suggestion_provider(
                            bulk_prov_choice, settings, bulk_ollama_model
                        )
                        assistant = DictionaryAssistant(provider)
                        with st.spinner(
                            f"Generating Hindi suggestions for {len(new_terms)} word(s)..."
                        ):
                            sug_map, err_map = run_async(
                                assistant.suggest_hindi_bulk(new_terms, max_suggestions=8)
                            )
                        st.session_state["bulk_hindi_map"] = {
                            term: [s.model_dump() for s in sugs]
                            for term, sugs in sug_map.items()
                        }
                        st.session_state["bulk_hindi_errors"] = err_map
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Bulk Hindi suggestions failed: {exc}")

            bulk_hindi_map: dict[str, list[dict]] = st.session_state.get("bulk_hindi_map") or {}
            bulk_hindi_errs: dict[str, str] = st.session_state.get("bulk_hindi_errors") or {}
            for err_term, err_msg in bulk_hindi_errs.items():
                st.error(f"'{err_term}': {err_msg}")

            if bulk_hindi_map:
                st.markdown("**Step 2 — Pick the preferred Hindi meaning for each word:**")
                selections: list[tuple[str, str, str, str]] = []
                for idx, (term, raw_sugs) in enumerate(bulk_hindi_map.items()):
                    sugs = [HindiSuggestion.model_validate(s) for s in raw_sugs]
                    if not sugs:
                        continue
                    c_term, c_pick, c_custom = st.columns([1.2, 2.5, 1.3])
                    c_term.markdown(f"**{idx + 1}. `{term}`**")
                    labels = [f"{s.hindi} — {s.gloss} [{s.kind}]" for s in sugs]
                    picked_lbl = c_pick.selectbox(
                        f"Hindi for {term}",
                        [*labels, "Custom Hindi..."],
                        key=f"bulk_pick_{term}",
                        label_visibility="collapsed",
                    )
                    if picked_lbl == "Custom Hindi...":
                        custom_val = c_custom.text_input(
                            f"Custom Hindi for {term}",
                            key=f"bulk_custom_{term}",
                            placeholder="Type Hindi",
                            label_visibility="collapsed",
                        ).strip()
                        if custom_val:
                            selections.append((term, custom_val, "native", ""))
                    else:
                        chosen_obj = sugs[labels.index(picked_lbl)]
                        c_custom.caption(f"Selected: `{chosen_obj.hindi}`")
                        selections.append(
                            (term, chosen_obj.hindi, chosen_obj.kind, chosen_obj.gloss)
                        )

                if st.button(
                    "2. Auto-Fill All 6 Languages into Review Table",
                    disabled=not selections,
                    key="btn_bulk_fill_6",
                ):
                    try:
                        provider = _build_suggestion_provider(
                            bulk_prov_choice, settings, bulk_ollama_model
                        )
                        assistant = DictionaryAssistant(provider)
                        with st.spinner(
                            f"Generating all 6 languages for {len(selections)} word(s)..."
                        ):
                            six_map, six_errs = run_async(
                                assistant.generate_all_six_bulk(selections)
                            )
                        grid_rows = []
                        for term, lang_map in six_map.items():
                            row_dict = {
                                "Include": True,
                                "English Word/Phrase": term,
                                "Allowed Inflections": "",
                            }
                            for lang in ALL_LANGUAGES:
                                row_dict[LANGUAGE_SPECS[lang].excel_column] = lang_map[lang]
                            grid_rows.append(row_dict)
                        st.session_state["bulk_review_rows"] = grid_rows
                        if six_errs:
                            st.session_state["dict_flash"] = (
                                "warning",
                                f"Auto-filled {len(grid_rows)} word(s); {len(six_errs)} failed: "
                                + "; ".join(f"{k}: {v}" for k, v in six_errs.items()),
                            )
                        else:
                            st.session_state["dict_flash"] = (
                                "success",
                                f"Auto-filled {len(grid_rows)} word(s). Review/edit below and click Save All Checked Entries.",
                            )
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Bulk 6-language generation failed: {exc}")
        else:
            u_col, t_col = st.columns([2.5, 1.5])
            bulk_file = u_col.file_uploader(
                "Upload CSV or Excel (.csv / .xlsx) with 7 columns (plus optional 8th Inflections column)",
                type=["csv", "xlsx"],
                key="bulk_upload_file",
            )
            if bulk_file is not None and u_col.button("Load File into Review Table", key="btn_load_bulk_file"):
                try:
                    parsed_rows = dict_mgr.parse_bulk_spreadsheet(
                        bulk_file.getvalue(), bulk_file.name
                    )
                    grid_rows = []
                    for eng_term, lang_map, infs in parsed_rows:
                        row_dict = {
                            "Include": True,
                            "English Word/Phrase": eng_term,
                            "Allowed Inflections": ", ".join(infs),
                        }
                        for lang in ALL_LANGUAGES:
                            row_dict[LANGUAGE_SPECS[lang].excel_column] = lang_map.get(lang, "")
                        grid_rows.append(row_dict)
                    st.session_state["bulk_review_rows"] = grid_rows
                    st.success(f"Loaded {len(grid_rows)} row(s) into the editable table below.")
                except Exception as exc:
                    st.error(f"Failed to parse uploaded file: {exc}")

            t_col.write("")
            t_col.write("")
            if t_col.button("Load Blank 5-Row Grid", key="btn_blank_bulk_grid"):
                blank_rows = []
                for _ in range(5):
                    r = {
                        "Include": True,
                        "English Word/Phrase": "",
                        "Allowed Inflections": "",
                    }
                    for lang in ALL_LANGUAGES:
                        r[LANGUAGE_SPECS[lang].excel_column] = ""
                    blank_rows.append(r)
                st.session_state["bulk_review_rows"] = blank_rows

        bulk_rows = st.session_state.get("bulk_review_rows") or []
        if bulk_rows:
            st.markdown("**Step 3 — Review, edit, or uncheck rows, then save:**")
            edited_rows = st.data_editor(
                bulk_rows,
                num_rows="dynamic",
                use_container_width=True,
                hide_index=True,
                key="bulk_data_editor",
            )
            sb1, sb2 = st.columns([1.6, 1.2])
            if sb1.button("Save All Checked Entries", type="primary", key="btn_save_bulk_rows"):
                to_save: list[tuple[str, dict[TargetLanguage, str], list[str]]] = []
                for row in edited_rows:
                    if not row.get("Include", True):
                        continue
                    eng_val = str(row.get("English Word/Phrase") or "").strip()
                    inf_val = str(row.get("Allowed Inflections") or "")
                    if not eng_val and all(
                        not str(row.get(LANGUAGE_SPECS[lang].excel_column) or "").strip()
                        for lang in ALL_LANGUAGES
                    ):
                        continue
                    trans = {
                        lang: str(row.get(LANGUAGE_SPECS[lang].excel_column) or "").strip()
                        for lang in ALL_LANGUAGES
                    }
                    infs = [v.strip() for v in inf_val.split(",") if v.strip()]
                    to_save.append((eng_val, trans, infs))

                if not to_save:
                    st.warning("No checked rows with data to save.")
                else:
                    created, row_errors = dict_mgr.add_entries_bulk(to_save)
                    if created and not row_errors:
                        st.session_state.pop("bulk_review_rows", None)
                        st.session_state.pop("bulk_hindi_map", None)
                        st.session_state.pop("bulk_hindi_errors", None)
                        st.session_state["dict_flash"] = (
                            "success",
                            f"Saved {len(created)} new dictionary entry(s) to {dict_mgr.xlsx_path.name}.",
                        )
                        st.rerun()
                    elif created and row_errors:
                        st.success(f"Saved {len(created)} valid entry(s).")
                        for err in row_errors:
                            st.error(err)
                    else:
                        for err in row_errors:
                            st.error(err)

            if sb2.button("Clear Bulk Table", key="btn_clear_bulk"):
                st.session_state.pop("bulk_review_rows", None)
                st.session_state.pop("bulk_hindi_map", None)
                st.session_state.pop("bulk_hindi_errors", None)
                st.rerun()

    with tab_edit:
        all_entries = dict_mgr.load_entries(strict=False)
        if not all_entries:
            st.info("No entries available to edit.")
        else:
            terms = [e.english_term for e in all_entries]
            default_term = st.session_state.get("edit_selected_term")
            default_idx = terms.index(default_term) if default_term in terms else 0
            selected_term = st.selectbox("Select entry to edit or delete", terms, index=default_idx)
            selected_entry = next(e for e in all_entries if e.english_term == selected_term)

            with st.form("edit_dict_entry_form"):
                new_eng = st.text_input("English Word/Phrase *", value=selected_entry.english_term)
                new_inf_raw = st.text_input(
                    "Explicit Allowed Inflections / Plurals (comma-separated)",
                    value=", ".join(selected_entry.inflections),
                )
                cols = st.columns(3)
                edit_langs: dict[TargetLanguage, str] = {}
                for idx, lang in enumerate(ALL_LANGUAGES):
                    spec = LANGUAGE_SPECS[lang]
                    with cols[idx % 3]:
                        edit_langs[lang] = st.text_input(
                            f"{spec.name} ({spec.code.value}) *",
                            value=selected_entry.translations.get(lang, ""),
                            key=f"edit_{selected_entry.entry_id}_{lang.value}",
                        )
                c1, c2 = st.columns(2)
                save_btn = c1.form_submit_button("Update Entry", type="primary")
                del_btn = c2.form_submit_button("Delete Entry", type="secondary")

            if save_btn:
                inflections = [v.strip() for v in new_inf_raw.split(",") if v.strip()]
                try:
                    updated = dict_mgr.update_entry(selected_term, new_eng, edit_langs, inflections)
                    st.session_state["dict_flash"] = (
                        "success",
                        f"Updated '{updated.english_term}'.",
                    )
                    st.rerun()
                except (MissingTranslationsError, DuplicateEntryError, ValueError) as exc:
                    st.error(str(exc))
            elif del_btn:
                if dict_mgr.delete_entry(selected_term):
                    st.session_state["dict_flash"] = (
                        "success",
                        f"Deleted '{selected_term}'.",
                    )
                    st.rerun()
