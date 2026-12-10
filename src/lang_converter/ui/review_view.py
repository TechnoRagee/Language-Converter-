"""Streamlit UI view for Stage 7 Translation Verification & Auto-Approval."""

from __future__ import annotations

import math
from collections import defaultdict

import streamlit as st

from lang_converter.config import ALL_LANGUAGES, LANGUAGE_SPECS, Settings
from lang_converter.dictionary import ExcelDictionaryManager
from lang_converter.models import ApprovalStatus, ValidationStatus
from lang_converter.pipeline import TranslationOrchestrator
from lang_converter.review import ReviewGateError, ReviewManager
from lang_converter.storage import SQLiteStore
from lang_converter.ui import run_async


def _badge(val_status: ValidationStatus, app_status: ApprovalStatus) -> str:
    return f"Validation: `{val_status.value}` | Status: `{app_status.value}`"


def render_review_view(
    *,
    settings: Settings,
    store: SQLiteStore,
    dict_mgr: ExcelDictionaryManager,
    job_id: str | None,
) -> None:
    st.header("Translation Verification & Auto-Approval")
    if not job_id:
        st.info("Select an existing job from the sidebar or run a new translation first.")
        return

    job = store.get_job(job_id)
    if job is None:
        st.error(f"Job `{job_id}` was not found.")
        return

    # Display persisted status flash message from previous button click
    flash = st.session_state.pop("review_flash", None)
    if flash:
        kind, msg = flash
        if kind == "success":
            st.success(msg)
        elif kind == "warning":
            st.warning(msg)
        else:
            st.error(msg)

    target_langs = job.target_languages or list(ALL_LANGUAGES)
    segments = store.get_segments(job_id)
    translations = store.get_translations(job_id)
    occurrences = store.get_occurrences(job_id)
    review_mgr = ReviewManager(store)

    tr_map = {(t.sentence_id, t.language): t for t in translations}
    occ_by_sentence = defaultdict(list)
    for occ in occurrences:
        occ_by_sentence[occ.sentence_id].append(occ)

    total_cells = len(segments) * len(target_langs)
    approved_cells = sum(1 for t in translations if t.approval_status == ApprovalStatus.APPROVED_FINAL)
    flagged_cells = sum(
        1
        for t in translations
        if t.validation_status in {ValidationStatus.FAIL, ValidationStatus.WARNING}
        or t.approval_status in {ApprovalStatus.NEEDS_REVIEW, ApprovalStatus.REJECTED}
    )

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Sentences", len(segments))
    m2.metric(f"Approved (of {len(target_langs)}x)", f"{approved_cells} / {total_cells}")
    m3.metric("Flagged / Needs Review", flagged_cells)
    m4.metric("Job Status", job.status.value)

    if job.docx_warnings:
        with st.expander(f"Document / Formatting Notices ({len(job.docx_warnings)})", expanded=False):
            for w in job.docx_warnings:
                st.warning(w)

    b1, b2, b3, b4 = st.columns([1.6, 1.3, 1.4, 1.7])
    if b1.button(
        "Auto-Approve Verified Lines",
        type="primary",
        help="Checks that all words are completely translated & protected terms match, then auto-approves clean lines.",
    ):
        approved_now, remaining_now = review_mgr.auto_approve_verified(job_id)
        if remaining_now == 0:
            st.session_state["review_flash"] = (
                "success",
                f"Auto-approved {approved_now} line(s). All translations verified and approved — ready to export!",
            )
        else:
            st.session_state["review_flash"] = (
                "warning",
                f"Auto-approved {approved_now} line(s); {remaining_now} item(s) still require manual review.",
            )
        st.rerun()

    if b2.button("Approve Unflagged Only"):
        count = review_mgr.approve_all_unflagged(job_id)
        st.session_state["review_flash"] = (
            "success",
            f"Bulk-approved {count} unflagged translation(s).",
        )
        st.rerun()

    if b3.button("Approve Complete Document"):
        try:
            review_mgr.approve_document(job_id)
            st.session_state["review_flash"] = (
                "success",
                "Document approved! Open 4. Export & Report to generate files.",
            )
            st.rerun()
        except ReviewGateError as exc:
            st.error(str(exc))

    filter_mode = b4.selectbox(
        "Filter sentences",
        ["All Sentences", "Flagged / Needs Review Only", "Pending Approval", "Approved Final"],
        label_visibility="collapsed",
        key=f"filter_{job_id}",
    )

    if approved_cells == total_cells and total_cells > 0:
        st.success(
            f"All {approved_cells}/{total_cells} translations passed verification and are approved! Open **4. Export & Report**."
        )

    # Filter sentences before paginating so rendering stays fast on large documents
    filtered_segments = []
    for seg in segments:
        seg_trs = [tr_map.get((seg.sentence_id, lang)) for lang in target_langs]
        is_flagged = any(
            t is None
            or t.validation_status in {ValidationStatus.FAIL, ValidationStatus.WARNING}
            or t.approval_status in {ApprovalStatus.NEEDS_REVIEW, ApprovalStatus.REJECTED}
            or bool(t.errors)
            or bool(t.warnings)
            for t in seg_trs
        )
        all_approved = all(
            t is not None and t.approval_status == ApprovalStatus.APPROVED_FINAL
            for t in seg_trs
        )
        if filter_mode == "Flagged / Needs Review Only" and not is_flagged:
            continue
        if filter_mode == "Pending Approval" and all_approved:
            continue
        if filter_mode == "Approved Final" and not all_approved:
            continue
        filtered_segments.append((seg, seg_trs, is_flagged, all_approved))

    if not filtered_segments:
        st.info("No sentences match the selected filter.")
        return

    # Pagination controls (keeps DOM small and buttons instant)
    page_key = f"review_page_{job_id}_{filter_mode}"
    p1, p2, p3 = st.columns([1.2, 2.5, 1.3])
    page_size = p3.selectbox("Per page", [5, 10, 20], index=1, key=f"ps_{job_id}")
    total_pages = max(1, math.ceil(len(filtered_segments) / page_size))
    current_page = min(max(1, st.session_state.get(page_key, 1)), total_pages)
    current_page = int(
        p2.number_input(
            f"Page (1–{total_pages}, showing {len(filtered_segments)} sentence(s))",
            min_value=1,
            max_value=total_pages,
            value=current_page,
            step=1,
            key=page_key,
        )
    )
    p1.caption(f"Showing page **{current_page}** of **{total_pages}**")

    start_idx = (current_page - 1) * page_size
    page_items = filtered_segments[start_idx : start_idx + page_size]

    st.divider()

    orchestrator: TranslationOrchestrator | None = None

    for seg, seg_trs, is_flagged, all_approved in page_items:
        loc_tag = seg.location.container_type
        header_icon = "🔴" if is_flagged else ("✅" if all_approved else "🟡")
        with st.expander(
            f"{header_icon} {seg.sentence_id} ({loc_tag}) — {seg.raw_text[:100]}",
            expanded=is_flagged and len(page_items) <= 10,
        ):
            st.markdown(f"**Original English ({seg.sentence_id})**: {seg.raw_text}")
            if seg.protected_text != seg.raw_text:
                st.caption(f"Protected Form: `{seg.protected_text}`")

            seg_occs = occ_by_sentence.get(seg.sentence_id, [])
            if seg_occs:
                occ_rows = []
                for occ in seg_occs:
                    r = {"Placeholder": f"[[{occ.placeholder_id}]]", "Matched": occ.matched_text}
                    for lang in target_langs:
                        r[LANGUAGE_SPECS[lang].name] = occ.replacements[lang]
                    occ_rows.append(r)
                st.dataframe(occ_rows, use_container_width=True, hide_index=True)

            cols = st.columns(min(2, len(target_langs)))
            for idx, lang in enumerate(target_langs):
                spec = LANGUAGE_SPECS[lang]
                tr = seg_trs[idx]
                with cols[idx % 2]:
                    st.markdown(f"#### {spec.name} (`{spec.code.value}`)")
                    if tr is None:
                        st.error("Missing translation record.")
                        continue

                    st.caption(_badge(tr.validation_status, tr.approval_status))
                    for err in tr.errors:
                        st.error(err)
                    for warn in tr.warnings:
                        st.warning(warn)
                    if tr.polishing_notes:
                        st.caption(f"Polisher note: {tr.polishing_notes}")

                    if len(tr.attempts) > 1 or tr.errors:
                        with st.expander(f"Retry & Attempt History ({len(tr.attempts)})", expanded=False):
                            for att in tr.attempts:
                                st.text(
                                    f"#{att.attempt_number} [{att.stage}] -> {att.validation_status.value}"
                                    + (f" | Errors: {'; '.join(att.errors)}" if att.errors else "")
                                )

                    edited_val = st.text_area(
                        f"{spec.name} translation",
                        value=tr.final_text,
                        key=f"txt_{job_id}_{seg.sentence_id}_{lang.value}",
                        height=90,
                        label_visibility="collapsed",
                    )

                    a1, a2, a3, a4 = st.columns(4)
                    if a1.button("Save Edit", key=f"save_{job_id}_{seg.sentence_id}_{lang.value}"):
                        review_mgr.edit_cell(
                            job_id=job_id,
                            sentence_id=seg.sentence_id,
                            language=lang,
                            new_text=edited_val,
                        )
                        st.session_state["review_flash"] = (
                            "success",
                            f"Saved edit for {seg.sentence_id} ({spec.name}).",
                        )
                        st.rerun()
                    if a2.button("Approve", key=f"app_{job_id}_{seg.sentence_id}_{lang.value}"):
                        try:
                            if edited_val.strip() != tr.final_text.strip():
                                review_mgr.edit_cell(
                                    job_id=job_id,
                                    sentence_id=seg.sentence_id,
                                    language=lang,
                                    new_text=edited_val,
                                )
                            review_mgr.approve_cell(
                                job_id=job_id,
                                sentence_id=seg.sentence_id,
                                language=lang,
                            )
                            st.session_state["review_flash"] = (
                                "success",
                                f"Approved {seg.sentence_id} ({spec.name}).",
                            )
                            st.rerun()
                        except ReviewGateError as exc:
                            st.error(str(exc))
                    if a3.button("Reject", key=f"rej_{job_id}_{seg.sentence_id}_{lang.value}"):
                        review_mgr.reject_cell(
                            job_id=job_id,
                            sentence_id=seg.sentence_id,
                            language=lang,
                        )
                        st.session_state["review_flash"] = (
                            "warning",
                            f"Rejected {seg.sentence_id} ({spec.name}).",
                        )
                        st.rerun()
                    if a4.button("Retranslate", key=f"ret_{job_id}_{seg.sentence_id}_{lang.value}"):
                        if orchestrator is None:
                            orchestrator = TranslationOrchestrator(
                                settings=settings,
                                store=store,
                                dictionary_manager=dict_mgr,
                            )
                        run_async(
                            orchestrator.retranslate_cell(
                                job_id=job_id,
                                sentence_id=seg.sentence_id,
                                language=lang,
                            )
                        )
                        st.session_state.pop(
                            f"txt_{job_id}_{seg.sentence_id}_{lang.value}", None
                        )
                        st.session_state["review_flash"] = (
                            "success",
                            f"Retranslated {seg.sentence_id} ({spec.name}).",
                        )
                        st.rerun()
