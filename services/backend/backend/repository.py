"""PostgreSQL persistence for recordings and leased transcription work."""

from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row

Record = dict[str, Any]
MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"


def migrate(dsn: str) -> None:
    with psycopg.connect(dsn) as connection:
        # Run migrations under one transaction so interrupted runs can retry.
        connection.execute("SELECT pg_advisory_xact_lock(68032110761)")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS backend_schema_migrations (version text PRIMARY KEY)"
        )
        applied = {
            row[0] for row in connection.execute("SELECT version FROM backend_schema_migrations")
        }
        for migration in sorted(MIGRATIONS.glob("*.sql")):
            if migration.name in applied:
                continue
            connection.execute(migration.read_text(encoding="utf-8"), prepare=False)
            connection.execute(
                "INSERT INTO backend_schema_migrations (version) VALUES (%s)",
                (migration.name,),
            )


def enqueue_analysis_if_ready(
    connection: psycopg.Connection[Record], recording_id: UUID, model: str, template_version: str
) -> None:
    connection.execute(
        """
        INSERT INTO analysis_jobs (id, transcription_job_id, model, template_version)
        SELECT %s, id, %s, %s
        FROM transcription_jobs
        WHERE recording_id = %s AND status = 'succeeded'
        ON CONFLICT (transcription_job_id) DO NOTHING
        """,
        (uuid4(), model, template_version, recording_id),
    )


def lock_recording(connection: psycopg.Connection[Record], recording_id: UUID) -> bool:
    return connection.execute(
        "SELECT id FROM recordings WHERE id = %s FOR KEY SHARE", (recording_id,)
    ).fetchone() is not None


class Repository:
    def __init__(self, dsn: str):
        self.dsn = dsn

    def _connect(self) -> psycopg.Connection[Record]:
        return psycopg.connect(self.dsn, row_factory=dict_row)

    def create_recording(
        self,
        filename: str,
        content_type: str,
        size_bytes: int,
        *,
        recording_id: UUID | None = None,
        upload_expires_at: datetime | None = None,
    ) -> Record:
        recording_id = recording_id if recording_id is not None else uuid4()
        with self._connect() as connection:
            return connection.execute(
                """
                INSERT INTO recordings
                    (id, filename, content_type, size_bytes, object_key, upload_expires_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id, filename, content_type, size_bytes, object_key, created_at
                """,
                (
                    recording_id, filename, content_type, size_bytes,
                    f"recordings/{recording_id}", upload_expires_at,
                ),
            ).fetchone()

    def delete_recording(self, recording_id: UUID) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                WITH deleted AS (
                    DELETE FROM recordings WHERE id = %s
                    RETURNING id, object_key, upload_expires_at
                )
                INSERT INTO recording_object_deletions (recording_id, object_key, final_check_at)
                SELECT id, object_key,
                       COALESCE(upload_expires_at, clock_timestamp() + INTERVAL '7 days')
                           + INTERVAL '5 minutes'
                FROM deleted
                """,
                (recording_id,),
            )

    def get_due_cleanup(self, recording_id: UUID | None = None) -> Record | None:
        with self._connect() as connection:
            return connection.execute(
                """
                SELECT recording_id, object_key, due_at,
                       final_check_at <= clock_timestamp() AS final_pass
                FROM recording_object_deletions
                WHERE due_at <= clock_timestamp()
                  AND (%s::uuid IS NULL OR recording_id = %s)
                ORDER BY due_at, recording_id
                LIMIT 1
                """,
                (recording_id, recording_id),
            ).fetchone()

    def finish_cleanup(self, recording_id: UUID, due_at: datetime, final_pass: bool) -> None:
        with self._connect() as connection:
            if final_pass:
                connection.execute(
                    "DELETE FROM recording_object_deletions WHERE recording_id = %s AND due_at = %s",
                    (recording_id, due_at),
                )
            else:
                # A previously issued signed PUT can recreate this key until it expires.
                connection.execute(
                    """
                    UPDATE recording_object_deletions
                    SET initial_pending = false, due_at = final_check_at
                    WHERE recording_id = %s AND due_at = %s
                    """,
                    (recording_id, due_at),
                )

    def retry_cleanup(self, recording_id: UUID, due_at: datetime, delay_seconds: float) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE recording_object_deletions
                SET due_at = clock_timestamp() + %s * INTERVAL '1 second'
                WHERE recording_id = %s AND due_at = %s
                """,
                (delay_seconds, recording_id, due_at),
            )

    def cleanup_pending(self, recording_id: UUID) -> bool:
        with self._connect() as connection:
            return connection.execute(
                """
                SELECT recording_id FROM recording_object_deletions
                WHERE recording_id = %s AND initial_pending
                """,
                (recording_id,),
            ).fetchone() is not None

    def get_recording(self, recording_id: UUID) -> Record | None:
        with self._connect() as connection:
            return connection.execute(
                """
                SELECT id, filename, content_type, size_bytes, object_key, created_at
                FROM recordings WHERE id = %s
                """,
                (recording_id,),
            ).fetchone()

    def list_recordings(self, limit: int, offset: int) -> list[Record]:
        with self._connect() as connection:
            return connection.execute(
                """
                SELECT recordings.id, filename, content_type, size_bytes, object_key,
                       recordings.created_at, transcription_jobs.status AS job_status
                FROM recordings
                LEFT JOIN transcription_jobs ON transcription_jobs.recording_id = recordings.id
                ORDER BY recordings.created_at DESC, recordings.id DESC
                LIMIT %s OFFSET %s
                """,
                (limit, offset),
            ).fetchall()

    def get_job(self, recording_id: UUID) -> Record | None:
        with self._connect() as connection:
            return self._job(connection, recording_id)

    @staticmethod
    def _job(connection: psycopg.Connection[Record], recording_id: UUID) -> Record | None:
        return connection.execute(
            """
            SELECT id, recording_id, status, attempts, error_code, created_at, updated_at,
                   analysis_model, analysis_template_version, analysis_auto_disabled
            FROM transcription_jobs WHERE recording_id = %s
            """,
            (recording_id,),
        ).fetchone()

    def enqueue(
        self,
        recording_id: UUID,
        *,
        analysis_model: str | None = None,
        analysis_template_version: str | None = None,
    ) -> Record:
        with self._connect() as connection:
            if not lock_recording(connection, recording_id):
                raise LookupError("Recording does not exist")
            connection.execute(
                """
                INSERT INTO transcription_jobs
                    (id, recording_id, analysis_model, analysis_template_version)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (recording_id) DO UPDATE
                SET analysis_model = EXCLUDED.analysis_model,
                    analysis_template_version = EXCLUDED.analysis_template_version
                WHERE EXCLUDED.analysis_model IS NOT NULL
                  AND transcription_jobs.analysis_model IS NULL
                  AND NOT transcription_jobs.analysis_auto_disabled
                """,
                (uuid4(), recording_id, analysis_model, analysis_template_version),
            )
            # The upsert locks the row until commit, including when the intent was already set.
            # Completion either sees this intent or already finished before this lock was acquired.
            job = self._job(connection, recording_id)
            if job is None:
                raise LookupError("Transcription job disappeared during enqueue")
            if analysis_model is not None and job["status"] == "succeeded" and not job["analysis_auto_disabled"]:
                enqueue_analysis_if_ready(
                    connection, recording_id, job["analysis_model"], job["analysis_template_version"]
                )
            return job

    def claim(self, lease_seconds: float, max_attempts: int) -> Record | None:
        with self._connect() as connection:
            connection.execute(
                """
                WITH exhausted AS (
                    SELECT id FROM transcription_jobs
                    WHERE attempts >= %s
                      AND (status = 'queued' OR
                           (status = 'running' AND lease_until <= clock_timestamp()))
                    FOR UPDATE SKIP LOCKED
                )
                UPDATE transcription_jobs AS jobs
                SET status = 'failed',
                    error_code = CASE WHEN jobs.status = 'running' THEN 'worker_lease_expired'
                                      ELSE jobs.error_code END,
                    lease_token = NULL, lease_until = NULL, updated_at = clock_timestamp()
                FROM exhausted WHERE jobs.id = exhausted.id
                """,
                (max_attempts,),
            )
            return connection.execute(
                """
                WITH candidate AS (
                    SELECT id FROM transcription_jobs
                    WHERE attempts < %s
                      AND ((status = 'queued' AND available_at <= clock_timestamp())
                           OR (status = 'running' AND lease_until <= clock_timestamp()))
                    ORDER BY CASE WHEN status = 'queued' THEN available_at ELSE lease_until END,
                             created_at, id
                    LIMIT 1 FOR UPDATE SKIP LOCKED
                )
                UPDATE transcription_jobs AS jobs
                SET status = 'running', attempts = attempts + 1, lease_token = %s,
                    lease_until = clock_timestamp() + %s * INTERVAL '1 second',
                    updated_at = clock_timestamp()
                FROM candidate WHERE jobs.id = candidate.id
                RETURNING jobs.id, jobs.recording_id, jobs.status, jobs.attempts, jobs.error_code,
                          jobs.created_at, jobs.updated_at, jobs.lease_token
                """,
                (max_attempts, uuid4(), lease_seconds),
            ).fetchone()

    def complete(self, job_id: UUID, lease_token: UUID, segments: list[Record]) -> bool:
        with self._connect() as connection:
            # Lock the recording before the job so completion and cascading deletion
            # take parent and child locks in the same order.
            recording = connection.execute(
                """
                SELECT recordings.id
                FROM recordings
                JOIN transcription_jobs AS jobs ON jobs.recording_id = recordings.id
                WHERE jobs.id = %s FOR KEY SHARE OF recordings
                """,
                (job_id,),
            ).fetchone()
            if recording is None:
                return False

            job = connection.execute(
                """
                UPDATE transcription_jobs
                SET status = 'succeeded', lease_token = NULL, lease_until = NULL,
                    error_code = NULL, updated_at = clock_timestamp()
                WHERE id = %s AND status = 'running' AND lease_token = %s
                  AND lease_until > clock_timestamp()
                RETURNING recording_id, analysis_model, analysis_template_version, analysis_auto_disabled
                """,
                (job_id, lease_token),
            ).fetchone()
            if job is None:
                return False

            with connection.cursor() as cursor:
                cursor.executemany(
                    """
                    INSERT INTO transcript_segments
                        (id, recording_id, position, speaker, start_seconds, end_seconds, text)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    [
                        (
                            uuid4(), job["recording_id"], position, segment["speaker"],
                            segment["start"], segment["end"], segment["text"],
                        )
                        for position, segment in enumerate(segments)
                    ],
                )
            if job["analysis_model"] is not None and not job["analysis_auto_disabled"]:
                enqueue_analysis_if_ready(
                    connection,
                    job["recording_id"],
                    job["analysis_model"],
                    job["analysis_template_version"],
                )
            return True

    def fail(
        self, job_id: UUID, lease_token: UUID, error_code: str, retry_delay_seconds: float | None
    ) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE transcription_jobs
                SET status = %s, error_code = %s, lease_token = NULL, lease_until = NULL,
                    available_at = clock_timestamp() + %s * INTERVAL '1 second',
                    updated_at = clock_timestamp()
                WHERE id = %s AND status = 'running' AND lease_token = %s
                  AND lease_until > clock_timestamp()
                """,
                (
                    "failed" if retry_delay_seconds is None else "queued",
                    error_code,
                    retry_delay_seconds if retry_delay_seconds is not None else 0,
                    job_id,
                    lease_token,
                ),
            )
            return cursor.rowcount == 1

    def get_segments(self, recording_id: UUID) -> list[Record]:
        with self._connect() as connection:
            return connection.execute(
                """
                SELECT id, position, speaker, start_seconds AS start, end_seconds AS "end", text
                FROM transcript_segments WHERE recording_id = %s ORDER BY position
                """,
                (recording_id,),
            ).fetchall()
