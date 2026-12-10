"""Streamlit UI view for Stage 8 Final Validation/Export and Stage 9 Processing Report."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import streamlit as st

from lang_converter.config import ALL_LANGUAGES, LANGUAGE_SPECS, Settings, TargetLanguage
from lang_converter.export import DocxExporter, FinalValidator, TextExporter
from lang_converter.models import InputFormat, JobStatus
from lang_converter.reporting import ReportBuilder
from lang_converter.storage import SQLiteStore

_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _build_zip_bytes(file_paths: list[Path]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in file_paths:
            if p.exists():
                zf.write(p, arcname=p.name)
    return buf.getvalue()


def _discover_existing_outputs(
    output_dir: Path,
    base_name: str,
    target_languages: list[TargetLanguage] | None = None,
) -> tuple[dict[TargetLanguage, Path], dict[TargetLanguage, Path]]:
    """Find previously generated .docx and .txt outputs on disk for a job."""
    stem = Path(base_name).stem or "translation"
    langs = target_languages or list(ALL_LANGUAGES)
    docx_paths: dict[TargetLanguage, Path] = {}
    txt_paths: dict[TargetLanguage, Path] = {}
    for lang in langs:
        lang_name = LANGUAGE_SPECS[lang].name
        dp = output_dir / f"{stem}_{lang_name}.docx"
        if dp.exists():
            docx_paths[lang] = dp
        tp = output_dir / f"{stem}_{lang_name}.txt"
        if tp.exists():
            txt_paths[lang] = tp
    return docx_paths, txt_paths


def render_export_report_view(
    *,
    settings: Settings,
    store: SQLiteStore,
    job_id: str | None,
) -> None:
    st.header("Final Validation, Export & Processing Report")
    if not job_id:
        st.info("Select a job from the sidebar or run a translation first.")
        return

    job = store.get_job(job_id)
    if job is None:
        st.error(f"Job `{job_id}` not found.")
        return

    final_validator = FinalValidator(store)
    validation = final_validator.validate_before_export(job_id)

    st.subheader("Pre-Export Validation Checklist (Section 15)")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Translations", "PASS" if validation.translation_ok else "FAIL")
    c2.metric("Dictionary", "PASS" if validation.dictionary_ok else "FAIL")
    c3.metric("Grammar", "PASS" if validation.grammar_ok else "WARNING")
    c4.metric("Approval", "PASS" if validation.approval_ok else "LOCKED")

    if not validation.passed:
        st.error(
            "Final export is LOCKED until all verification and approval items pass. "
            "Resolve the items below in **3. Verification & Auto-Approval**."
        )
        with st.expander(f"Blocking Items ({len(validation.issues)})", expanded=True):
            for issue in validation.issues[:50]:
                st.write(f"- {issue}")
    else:
        st.success("All mandatory validations and approvals passed. Export is unlocked.")
        output_dir = settings.jobs_dir / job_id / "output"
        target_langs = job.target_languages or list(ALL_LANGUAGES)
        blocks = store.get_blocks(job_id)
        translations = store.get_translations(job_id)

        if st.button(f"Generate Final Outputs ({len(target_langs)} Language{'s' if len(target_langs) != 1 else ''})", type="primary"):
            if job.input_format == InputFormat.PLAIN_TEXT:
                texts, txt_paths = TextExporter.export_files(
                    output_dir=output_dir,
                    base_name=job.source_name,
                    blocks=blocks,
                    translations=translations,
                    target_languages=target_langs,
                )
                docx_paths = DocxExporter.export_plain_text_docx(
                    output_dir=output_dir,
                    base_name=job.source_name,
                    blocks=blocks,
                    translations=translations,
                    target_languages=target_langs,
                )
                st.session_state[f"export_texts_{job_id}"] = texts
                st.session_state[f"export_txt_paths_{job_id}"] = txt_paths
                st.session_state[f"export_docx_paths_{job_id}"] = docx_paths
                st.session_state[f"export_notices_{job_id}"] = []
                job.status = JobStatus.EXPORTED
                store.save_job(job)
                store.log_audit_event(job_id, "EXPORTED_TEXT_AND_DOCX", "human_reviewer")
            else:
                if not job.source_copy_path or not Path(job.source_copy_path).exists():
                    st.error("Source DOCX working copy is missing.")
                    return
                docx_paths, notices = DocxExporter.export_files(
                    source_copy_path=Path(job.source_copy_path),
                    output_dir=output_dir,
                    original_filename=job.source_name,
                    blocks=blocks,
                    translations=translations,
                    target_languages=target_langs,
                )
                docx_ok, docx_issues = FinalValidator.validate_exported_docx(
                    source_copy_path=Path(job.source_copy_path),
                    output_paths=docx_paths,
                    original_filename=job.source_name,
                    target_languages=target_langs,
                )
                texts, txt_paths = TextExporter.export_files(
                    output_dir=output_dir,
                    base_name=job.source_name,
                    blocks=blocks,
                    translations=translations,
                    target_languages=target_langs,
                )
                if not docx_ok:
                    st.error("DOCX post-export validation detected errors:")
                    for issue in docx_issues:
                        st.write(f"- {issue}")
                else:
                    st.success(f"All {len(target_langs)} exported Word (.docx) file(s) passed structural and tag-free verification.")
                    job.status = JobStatus.EXPORTED
                    store.save_job(job)
                    store.log_audit_event(job_id, "EXPORTED_DOCX", "human_reviewer")

                st.session_state[f"export_texts_{job_id}"] = texts
                st.session_state[f"export_txt_paths_{job_id}"] = txt_paths
                st.session_state[f"export_docx_paths_{job_id}"] = docx_paths
                st.session_state[f"export_notices_{job_id}"] = [*notices, *docx_issues]

        disk_docx, disk_txt = _discover_existing_outputs(output_dir, job.source_name, target_langs)
        export_docx_paths: dict[TargetLanguage, Path] = (
            st.session_state.get(f"export_docx_paths_{job_id}") or disk_docx
        )
        export_txt_paths: dict[TargetLanguage, Path] = (
            st.session_state.get(f"export_txt_paths_{job_id}") or disk_txt
        )
        export_texts: dict[TargetLanguage, str] = st.session_state.get(f"export_texts_{job_id}", {})
        if not export_texts and export_txt_paths:
            export_texts = {
                lang: p.read_text(encoding="utf-8")
                for lang, p in export_txt_paths.items()
                if p.exists()
            }

        if export_docx_paths:
            st.subheader("Download Word Documents (.docx)")
            st.caption(f"Saved in `{output_dir.resolve()}`")
            zip_docx = _build_zip_bytes(list(export_docx_paths.values()))
            st.download_button(
                "Download All 6 Word Files (.docx ZIP)",
                data=zip_docx,
                file_name=f"{Path(job.source_name).stem}_all_6_word_docs.zip",
                mime="application/zip",
                key=f"zip_docx_{job_id}",
            )
            dl_cols = st.columns(min(3, len(target_langs)))
            for idx, lang in enumerate(target_langs):
                p: Path | None = export_docx_paths.get(lang)
                if p and p.exists():
                    with dl_cols[idx % 3]:
                        st.download_button(
                            f"Download {LANGUAGE_SPECS[lang].name} (.docx)",
                            data=p.read_bytes(),
                            file_name=p.name,
                            mime=_DOCX_MIME,
                            key=f"dl_docx_{job_id}_{lang.value}",
                        )

        if export_txt_paths:
            with st.expander("Download Plain Text Files (.txt)", expanded=False):
                zip_txt = _build_zip_bytes(list(export_txt_paths.values()))
                st.download_button(
                    "Download All 6 Text Files (.txt ZIP)",
                    data=zip_txt,
                    file_name=f"{Path(job.source_name).stem}_all_6_text.zip",
                    mime="application/zip",
                    key=f"zip_txt_{job_id}",
                )
                t_cols = st.columns(min(3, len(target_langs)))
                for idx, lang in enumerate(target_langs):
                    p = export_txt_paths.get(lang)
                    if p and p.exists():
                        with t_cols[idx % 3]:
                            st.download_button(
                                f"Download {LANGUAGE_SPECS[lang].name} (.txt)",
                                data=p.read_bytes(),
                                file_name=p.name,
                                mime="text/plain",
                                key=f"dl_txt_{job_id}_{lang.value}",
                            )

        if export_texts:
            st.subheader("Translated Text Preview (Copy / View)")
            lang_tabs = st.tabs([LANGUAGE_SPECS[lang].name for lang in target_langs])
            for tab, lang in zip(lang_tabs, target_langs):
                with tab:
                    st.code(export_texts.get(lang, ""), language=None)

    st.divider()
    st.subheader("Processing Report (Section 16)")
    notices = st.session_state.get(f"export_notices_{job_id}", [])
    all_exported = [
        *[p.name for p in (st.session_state.get(f"export_docx_paths_{job_id}") or {}).values()],
        *[p.name for p in (st.session_state.get(f"export_txt_paths_{job_id}") or {}).values()],
    ]
    report = ReportBuilder(store).build(
        job_id,
        formatting_notices=notices,
        export_files=all_exported,
    )
    md_report = ReportBuilder.to_markdown(report)
    st.markdown(md_report)

    rc1, rc2 = st.columns(2)
    rc1.download_button(
        "Download Report (Markdown)",
        data=md_report.encode("utf-8"),
        file_name=f"processing_report_{job_id}.md",
        mime="text/markdown",
    )
    rc2.download_button(
        "Download Report (JSON)",
        data=report.model_dump_json(indent=2).encode("utf-8"),
        file_name=f"processing_report_{job_id}.json",
        mime="application/json",
    )
