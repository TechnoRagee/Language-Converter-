"""Command-line interface for headless dictionary checks, pipeline runs, and diagnostics."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from lang_converter.config import load_settings
from lang_converter.dictionary import ExcelDictionaryManager
from lang_converter.logging_setup import configure_logging
from lang_converter.pipeline import TranslationOrchestrator
from lang_converter.reporting import ReportBuilder
from lang_converter.review import ReviewManager
from lang_converter.storage import SQLiteStore


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lang-converter",
        description="Multilingual Language Converter Agent CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-dict", help="Create or validate exception_dictionary.xlsx")

    run_p = sub.add_parser("run", help="Run Stages 1–6 on plain text or a .docx file")
    run_p.add_argument("--text", type=str, help="Plain English text to translate")
    run_p.add_argument("--docx", type=Path, help="Path to input .docx file")
    run_p.add_argument("--provider", type=str, default=None, help="Provider (gemini/openai/anthropic/ollama/mock)")
    run_p.add_argument("--model", type=str, default=None, help="Model override")
    run_p.add_argument("--no-polish", action="store_true", help="Skip Stage 6 grammar polishing")
    run_p.add_argument(
        "--no-auto-approve",
        action="store_true",
        help="Require manual human approval even for lines passing all checks",
    )

    rep_p = sub.add_parser("report", help="Print Section 16 Processing Report for a job ID")
    rep_p.add_argument("job_id", type=str)
    rep_p.add_argument("--json", action="store_true", help="Output JSON instead of Markdown")

    sub.add_parser("list-jobs", help="List persisted translation jobs")
    return parser


def main(argv: list[str] | None = None) -> int:
    settings = load_settings()
    configure_logging(settings.jobs_dir / "logs")
    parser = _build_parser()
    args = parser.parse_args(argv)

    dict_mgr = ExcelDictionaryManager(settings.dictionary_path)
    store = SQLiteStore(settings.db_path)

    if args.command == "init-dict":
        entries = dict_mgr.load_entries(strict=True)
        print(f"Dictionary ready at {settings.dictionary_path} ({len(entries)} entries).")
        return 0

    if args.command == "list-jobs":
        jobs = store.list_jobs()
        for job in jobs:
            print(f"{job.job_id} | {job.input_format.value} | {job.status.value} | {job.source_name}")
        return 0

    if args.command == "report":
        report = ReportBuilder(store).build(args.job_id)
        if args.json:
            print(report.model_dump_json(indent=2))
        else:
            print(ReportBuilder.to_markdown(report))
        return 0

    if args.command == "run":
        orchestrator = TranslationOrchestrator(
            settings=settings,
            store=store,
            dictionary_manager=dict_mgr,
        )
        if args.docx:
            job_id = asyncio.run(
                orchestrator.run_docx_job(
                    args.docx,
                    provider_name=args.provider,
                    model_name=args.model,
                    run_polishing=not args.no_polish,
                    auto_approve_passed=not args.no_auto_approve,
                    on_stage=print,
                )
            )
        elif args.text:
            job_id = asyncio.run(
                orchestrator.run_text_job(
                    args.text,
                    provider_name=args.provider,
                    model_name=args.model,
                    run_polishing=not args.no_polish,
                    auto_approve_passed=not args.no_auto_approve,
                    on_stage=print,
                )
            )
        else:
            parser.error("Provide either --text or --docx.")
            return 2

        ok, reasons = ReviewManager(store).can_export(job_id)
        print(f"\nJob ID: {job_id}")
        print(f"Ready for export: {ok} (Mandatory human review required; {len(reasons)} pending item(s)).")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
