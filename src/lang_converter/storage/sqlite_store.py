"""SQLite persistence layer for resumable translation jobs and audit trails."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from lang_converter.config import ALL_LANGUAGES, TargetLanguage
from lang_converter.models import (
    ApprovalStatus,
    AttemptRecord,
    InputFormat,
    JobRecord,
    JobStatus,
    LocationMetadata,
    PlaceholderOccurrence,
    RunSpan,
    SentenceTranslation,
    SourceBlock,
    SourceSegment,
    ValidationStatus,
    utc_now_iso,
)


class SQLiteStore:
    """Thread-safe local SQLite store for jobs, drafts, mappings, and audit logs."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    source_name TEXT NOT NULL,
                    input_format TEXT NOT NULL,
                    source_copy_path TEXT,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    target_languages_json TEXT NOT NULL DEFAULT '["hi","ta","ml","te","bn","mr"]',
                    status TEXT NOT NULL,
                    docx_warnings_json TEXT NOT NULL DEFAULT '[]',
                    total_paragraphs INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS source_blocks (
                    job_id TEXT NOT NULL,
                    block_id TEXT NOT NULL,
                    order_index INTEGER NOT NULL,
                    raw_text TEXT NOT NULL,
                    tagged_text TEXT NOT NULL,
                    location_json TEXT NOT NULL,
                    run_spans_json TEXT NOT NULL,
                    sentence_ids_json TEXT NOT NULL,
                    PRIMARY KEY (job_id, block_id),
                    FOREIGN KEY (job_id) REFERENCES jobs(job_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS source_segments (
                    job_id TEXT NOT NULL,
                    sentence_id TEXT NOT NULL,
                    block_id TEXT NOT NULL,
                    order_index INTEGER NOT NULL,
                    raw_text TEXT NOT NULL,
                    tagged_text TEXT NOT NULL,
                    protected_text TEXT NOT NULL,
                    location_json TEXT NOT NULL,
                    expected_placeholders_json TEXT NOT NULL,
                    expected_format_tags_json TEXT NOT NULL,
                    run_spans_json TEXT NOT NULL,
                    PRIMARY KEY (job_id, sentence_id),
                    FOREIGN KEY (job_id) REFERENCES jobs(job_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS placeholder_occurrences (
                    job_id TEXT NOT NULL,
                    placeholder_id TEXT NOT NULL,
                    entry_id TEXT NOT NULL,
                    sentence_id TEXT NOT NULL,
                    matched_text TEXT NOT NULL,
                    english_term TEXT NOT NULL,
                    start_char INTEGER NOT NULL,
                    end_char INTEGER NOT NULL,
                    location_json TEXT NOT NULL,
                    replacements_json TEXT NOT NULL,
                    PRIMARY KEY (job_id, placeholder_id),
                    FOREIGN KEY (job_id) REFERENCES jobs(job_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS sentence_translations (
                    job_id TEXT NOT NULL,
                    sentence_id TEXT NOT NULL,
                    language TEXT NOT NULL,
                    intermediate_draft TEXT NOT NULL DEFAULT '',
                    replaced_draft TEXT NOT NULL DEFAULT '',
                    polished_draft TEXT NOT NULL DEFAULT '',
                    final_text TEXT NOT NULL DEFAULT '',
                    validation_status TEXT NOT NULL,
                    approval_status TEXT NOT NULL,
                    attempts_json TEXT NOT NULL DEFAULT '[]',
                    warnings_json TEXT NOT NULL DEFAULT '[]',
                    errors_json TEXT NOT NULL DEFAULT '[]',
                    polishing_notes TEXT NOT NULL DEFAULT '',
                    human_edited INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (job_id, sentence_id, language),
                    FOREIGN KEY (job_id) REFERENCES jobs(job_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS audit_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    details_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (job_id) REFERENCES jobs(job_id) ON DELETE CASCADE
                );
                """
            )
            cols = {
                r["name"] for r in conn.execute("PRAGMA table_info(jobs)").fetchall()
            }
            if "target_languages_json" not in cols:
                conn.execute(
                    "ALTER TABLE jobs ADD COLUMN target_languages_json TEXT NOT NULL "
                    "DEFAULT '[\"hi\",\"ta\",\"ml\",\"te\",\"bn\",\"mr\"]'"
                )

    def save_job(self, job: JobRecord) -> None:
        job.updated_at = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO jobs (
                    job_id, source_name, input_format, source_copy_path, provider, model,
                    target_languages_json, status, docx_warnings_json, total_paragraphs, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    source_name = excluded.source_name,
                    input_format = excluded.input_format,
                    source_copy_path = excluded.source_copy_path,
                    provider = excluded.provider,
                    model = excluded.model,
                    target_languages_json = excluded.target_languages_json,
                    status = excluded.status,
                    docx_warnings_json = excluded.docx_warnings_json,
                    total_paragraphs = excluded.total_paragraphs,
                    updated_at = excluded.updated_at
                """,
                (
                    job.job_id,
                    job.source_name,
                    job.input_format.value,
                    job.source_copy_path,
                    job.provider,
                    job.model,
                    json.dumps([lang.value for lang in (job.target_languages or list(ALL_LANGUAGES))]),
                    job.status.value,
                    json.dumps(job.docx_warnings),
                    job.total_paragraphs,
                    job.created_at,
                    job.updated_at,
                ),
            )

    @staticmethod
    def _row_to_job(row: sqlite3.Row) -> JobRecord:
        raw_langs = row["target_languages_json"] if "target_languages_json" in row.keys() else None
        langs = (
            [TargetLanguage(code) for code in json.loads(raw_langs)]
            if raw_langs
            else list(ALL_LANGUAGES)
        )
        return JobRecord(
            job_id=row["job_id"],
            source_name=row["source_name"],
            input_format=InputFormat(row["input_format"]),
            source_copy_path=row["source_copy_path"],
            provider=row["provider"],
            model=row["model"],
            target_languages=langs or list(ALL_LANGUAGES),
            status=JobStatus(row["status"]),
            docx_warnings=json.loads(row["docx_warnings_json"]),
            total_paragraphs=row["total_paragraphs"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def get_job(self, job_id: str) -> JobRecord | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        if row is None:
            return None
        return self._row_to_job(row)

    def list_jobs(self, limit: int = 50) -> list[JobRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs ORDER BY updated_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row_to_job(row) for row in rows]

    def save_blocks(self, job_id: str, blocks: list[SourceBlock]) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM source_blocks WHERE job_id = ?", (job_id,))
            conn.executemany(
                """
                INSERT INTO source_blocks (
                    job_id, block_id, order_index, raw_text, tagged_text,
                    location_json, run_spans_json, sentence_ids_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        job_id,
                        b.block_id,
                        b.order_index,
                        b.raw_text,
                        b.tagged_text,
                        b.location.model_dump_json(),
                        json.dumps([s.model_dump() for s in b.run_spans]),
                        json.dumps(b.sentence_ids),
                    )
                    for b in blocks
                ],
            )

    def get_blocks(self, job_id: str) -> list[SourceBlock]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM source_blocks WHERE job_id = ? ORDER BY order_index ASC",
                (job_id,),
            ).fetchall()
        return [
            SourceBlock(
                block_id=row["block_id"],
                order_index=row["order_index"],
                raw_text=row["raw_text"],
                tagged_text=row["tagged_text"],
                location=LocationMetadata.model_validate_json(row["location_json"]),
                run_spans=[RunSpan.model_validate(s) for s in json.loads(row["run_spans_json"])],
                sentence_ids=json.loads(row["sentence_ids_json"]),
            )
            for row in rows
        ]

    def save_segments(self, job_id: str, segments: list[SourceSegment]) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM source_segments WHERE job_id = ?", (job_id,))
            conn.executemany(
                """
                INSERT INTO source_segments (
                    job_id, sentence_id, block_id, order_index, raw_text, tagged_text,
                    protected_text, location_json, expected_placeholders_json,
                    expected_format_tags_json, run_spans_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        job_id,
                        seg.sentence_id,
                        seg.block_id,
                        seg.order_index,
                        seg.raw_text,
                        seg.tagged_text,
                        seg.protected_text,
                        seg.location.model_dump_json(),
                        json.dumps(seg.expected_placeholders),
                        json.dumps(seg.expected_format_tags),
                        json.dumps([s.model_dump() for s in seg.run_spans]),
                    )
                    for seg in segments
                ],
            )

    def get_segments(self, job_id: str) -> list[SourceSegment]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM source_segments WHERE job_id = ? ORDER BY order_index ASC",
                (job_id,),
            ).fetchall()
        return [
            SourceSegment(
                sentence_id=row["sentence_id"],
                block_id=row["block_id"],
                order_index=row["order_index"],
                raw_text=row["raw_text"],
                tagged_text=row["tagged_text"],
                protected_text=row["protected_text"],
                location=LocationMetadata.model_validate_json(row["location_json"]),
                expected_placeholders=json.loads(row["expected_placeholders_json"]),
                expected_format_tags=json.loads(row["expected_format_tags_json"]),
                run_spans=[RunSpan.model_validate(s) for s in json.loads(row["run_spans_json"])],
            )
            for row in rows
        ]

    def save_occurrences(self, job_id: str, occurrences: list[PlaceholderOccurrence]) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM placeholder_occurrences WHERE job_id = ?", (job_id,))
            conn.executemany(
                """
                INSERT INTO placeholder_occurrences (
                    job_id, placeholder_id, entry_id, sentence_id, matched_text,
                    english_term, start_char, end_char, location_json, replacements_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        job_id,
                        occ.placeholder_id,
                        occ.entry_id,
                        occ.sentence_id,
                        occ.matched_text,
                        occ.english_term,
                        occ.start_char,
                        occ.end_char,
                        occ.location.model_dump_json(),
                        json.dumps({k.value: v for k, v in occ.replacements.items()}),
                    )
                    for occ in occurrences
                ],
            )

    def get_occurrences(self, job_id: str) -> list[PlaceholderOccurrence]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM placeholder_occurrences WHERE job_id = ? ORDER BY placeholder_id ASC",
                (job_id,),
            ).fetchall()
        return [
            PlaceholderOccurrence(
                placeholder_id=row["placeholder_id"],
                entry_id=row["entry_id"],
                sentence_id=row["sentence_id"],
                matched_text=row["matched_text"],
                english_term=row["english_term"],
                start_char=row["start_char"],
                end_char=row["end_char"],
                location=LocationMetadata.model_validate_json(row["location_json"]),
                replacements={
                    TargetLanguage(k): v for k, v in json.loads(row["replacements_json"]).items()
                },
            )
            for row in rows
        ]

    def upsert_translation(self, job_id: str, tr: SentenceTranslation) -> None:
        self.upsert_translations_bulk(job_id, [tr])

    def upsert_translations_bulk(
        self, job_id: str, translations: list[SentenceTranslation]
    ) -> None:
        """Persist multiple SentenceTranslation records in one atomic SQLite transaction."""
        if not translations:
            return
        now = utc_now_iso()
        rows = []
        for tr in translations:
            tr.updated_at = now
            rows.append(
                (
                    job_id,
                    tr.sentence_id,
                    tr.language.value,
                    tr.intermediate_draft,
                    tr.replaced_draft,
                    tr.polished_draft,
                    tr.final_text,
                    tr.validation_status.value,
                    tr.approval_status.value,
                    json.dumps([a.model_dump() for a in tr.attempts]),
                    json.dumps(tr.warnings),
                    json.dumps(tr.errors),
                    tr.polishing_notes,
                    1 if tr.human_edited else 0,
                    tr.updated_at,
                )
            )
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO sentence_translations (
                    job_id, sentence_id, language, intermediate_draft, replaced_draft,
                    polished_draft, final_text, validation_status, approval_status,
                    attempts_json, warnings_json, errors_json, polishing_notes,
                    human_edited, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id, sentence_id, language) DO UPDATE SET
                    intermediate_draft = excluded.intermediate_draft,
                    replaced_draft = excluded.replaced_draft,
                    polished_draft = excluded.polished_draft,
                    final_text = excluded.final_text,
                    validation_status = excluded.validation_status,
                    approval_status = excluded.approval_status,
                    attempts_json = excluded.attempts_json,
                    warnings_json = excluded.warnings_json,
                    errors_json = excluded.errors_json,
                    polishing_notes = excluded.polishing_notes,
                    human_edited = excluded.human_edited,
                    updated_at = excluded.updated_at
                """,
                rows,
            )

    def get_translations(self, job_id: str) -> list[SentenceTranslation]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM sentence_translations
                WHERE job_id = ?
                ORDER BY sentence_id ASC, language ASC
                """,
                (job_id,),
            ).fetchall()
        return [self._row_to_translation(row) for row in rows]

    def get_translation(
        self, job_id: str, sentence_id: str, language: TargetLanguage
    ) -> SentenceTranslation | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM sentence_translations
                WHERE job_id = ? AND sentence_id = ? AND language = ?
                """,
                (job_id, sentence_id, language.value),
            ).fetchone()
        return self._row_to_translation(row) if row is not None else None

    @staticmethod
    def _row_to_translation(row: sqlite3.Row) -> SentenceTranslation:
        return SentenceTranslation(
            sentence_id=row["sentence_id"],
            language=TargetLanguage(row["language"]),
            intermediate_draft=row["intermediate_draft"],
            replaced_draft=row["replaced_draft"],
            polished_draft=row["polished_draft"],
            final_text=row["final_text"],
            validation_status=ValidationStatus(row["validation_status"]),
            approval_status=ApprovalStatus(row["approval_status"]),
            attempts=[AttemptRecord.model_validate(a) for a in json.loads(row["attempts_json"])],
            warnings=json.loads(row["warnings_json"]),
            errors=json.loads(row["errors_json"]),
            polishing_notes=row["polishing_notes"],
            human_edited=bool(row["human_edited"]),
            updated_at=row["updated_at"],
        )

    def log_audit_event(
        self, job_id: str, event_type: str, actor: str, details: dict | None = None
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_events (job_id, event_type, actor, details_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (job_id, event_type, actor, json.dumps(details or {}), utc_now_iso()),
            )
