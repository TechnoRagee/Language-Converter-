"""Main Streamlit web application for the Multilingual Language Converter Agent."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import streamlit as st

_SRC_DIR = str(Path(__file__).resolve().parents[2])
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

# Bridge Streamlit Community Cloud secrets into environment variables when present
try:
    for _k, _v in st.secrets.items():
        if isinstance(_v, (str, int, float, bool)) and _k not in os.environ:
            os.environ[_k] = str(_v)
except Exception:
    pass

from lang_converter.config import Settings, load_settings
from lang_converter.dictionary import ExcelDictionaryManager
from lang_converter.logging_setup import configure_logging
from lang_converter.storage import SQLiteStore
from lang_converter.ui.dictionary_view import render_dictionary_view
from lang_converter.ui.export_report_view import render_export_report_view
from lang_converter.ui.review_view import render_review_view
from lang_converter.ui.translate_view import render_translate_view

_PAGES = [
    "1. Translate & Process",
    "2. Exception Dictionary",
    "3. Verification & Auto-Approval",
    "4. Export & Report",
]


@st.cache_resource
def _get_settings() -> Settings:
    return load_settings()


@st.cache_resource
def _get_store(db_path: str) -> SQLiteStore:
    return SQLiteStore(db_path)  # type: ignore[arg-type]


def main() -> None:
    st.set_page_config(
        page_title="Multilingual Language Converter Agent",
        page_icon="🌐",
        layout="wide",
    )

    settings = _get_settings()
    configure_logging(settings.jobs_dir / "logs")
    store = _get_store(str(settings.db_path))
    dict_mgr = ExcelDictionaryManager(settings.dictionary_path)

    if not st.session_state.get("dict_initialized"):
        dict_mgr.ensure_workbook()
        st.session_state["dict_initialized"] = True

    st.title("Multilingual Language Converter Agent")
    st.caption(
        "English -> Hindi, Tamil, Malayalam, Telugu, Bengali, Marathi | "
        "Deterministic Exception Dictionary + Completeness Verification & Auto-Approval"
    )

    with st.sidebar:
        st.subheader("Saved Jobs (SQLite)")
        jobs = store.list_jobs(limit=25)
        if not jobs:
            st.caption("No translation jobs yet.")
        else:
            job_labels = {
                j.job_id: f"{j.source_name} [{j.status.value}] ({j.job_id})"
                for j in jobs
            }
            job_ids = list(job_labels.keys())
            current = st.session_state.get("active_job_id")
            default_idx = job_ids.index(current) if current in job_ids else 0
            active_job_id = st.selectbox(
                "Active Job",
                job_ids,
                index=default_idx,
                format_func=lambda jid: job_labels[jid],
            )
            st.session_state["active_job_id"] = active_job_id

        st.divider()
        st.caption(f"Dictionary: `{settings.dictionary_path}`")
        st.caption(f"Database: `{settings.db_path}`")

    # Render ONLY the selected page so large jobs never bog down unrelated tabs
    selected_page = st.radio(
        "Navigation",
        _PAGES,
        horizontal=True,
        key="active_page",
        label_visibility="collapsed",
    )
    st.divider()

    if selected_page == _PAGES[0]:
        render_translate_view(settings=settings, store=store, dict_mgr=dict_mgr)
    elif selected_page == _PAGES[1]:
        render_dictionary_view(dict_mgr, settings=settings)
    elif selected_page == _PAGES[2]:
        render_review_view(
            settings=settings,
            store=store,
            dict_mgr=dict_mgr,
            job_id=st.session_state.get("active_job_id"),
        )
    else:
        render_export_report_view(
            settings=settings,
            store=store,
            job_id=st.session_state.get("active_job_id"),
        )


if __name__ == "__main__":
    main()
