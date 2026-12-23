"""Store leased review jobs and reports tied to an immutable transcription."""

from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .repository import Record, enqueue_analysis_if_ready, lock_recording


class AnalysisRepository:
    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    def _connect(self) -> psycopg.Connection[Record]:
        return psycopg.connect(self._dsn, row_factory=dict_row)

    def enqueue(self, recording_id: UUID, model: str, template_version: str) -> Record | None:
        with self._connect() as connection:
            if not lock_recording(connection, recording_id):
                return None
            connection.execute(
                "SELECT id FROM transcription_jobs WHERE recording_id = %s FOR NO KEY UPDATE",
                (recording_id,),
            )
            enqueue_analysis_if_ready(connection, recording_id, model, template_version)
            # Read again to see an insert committed by a competing submitter.
            return self._job(connection, recording_id)

    def delete(self, recording_id: UUID) -> None:
        with self._connect() as connection:
            if not lock_recording(connection, recording_id):
                return
            transcription = connection.execute(
                """
                UPDATE transcription_jobs
                SET analysis_auto_disabled = true,
                    analysis_model = NULL,
                    analysis_template_version = NULL
                WHERE recording_id = %s
                RETURNING id
                """,
                (recording_id,),
            ).fetchone()
            if transcription is not None:
                # Use a fresh snapshot after waiting for a transcription that may have
                # created an automatic analysis job in its completion transaction.
                connection.execute(
                    "DELETE FROM analysis_jobs WHERE transcription_job_id = %s",
                    (transcription["id"],),
                )

    def get_job(self, recording_id: UUID) -> Record | None:
        with self._connect() as connection:
            return self._job(connection, recording_id)

    @staticmethod
    def _job(connection: psycopg.Connection[Record], recording_id: UUID) -> Record | None:
        return connection.execute(
            """
            SELECT jobs.id, transcripts.recording_id, jobs.transcription_job_id,
                   jobs.model, jobs.template_version, jobs.status, jobs.attempts,
                   jobs.error_code, jobs.created_at, jobs.updated_at
            FROM analysis_jobs AS jobs
            JOIN transcription_jobs AS transcripts ON transcripts.id = jobs.transcription_job_id
            WHERE transcripts.recording_id = %s
            """,
            (recording_id,),
        ).fetchone()

    def get_report(self, recording_id: UUID) -> Record | None:
        with self._connect() as connection:
            return connection.execute(
                """
                SELECT reports.id, reports.analysis_job_id, transcripts.recording_id,
                       jobs.transcription_job_id, jobs.model, jobs.template_version,
                       reports.result, reports.created_at
                FROM analysis_reports AS reports
                JOIN analysis_jobs AS jobs ON jobs.id = reports.analysis_job_id
                JOIN transcription_jobs AS transcripts ON transcripts.id = jobs.transcription_job_id
                WHERE transcripts.recording_id = %s
                """,
                (recording_id,),
            ).fetchone()

    def claim(self, lease_seconds: float, max_attempts: int) -> Record | None:
        with self._connect() as connection:
            connection.execute(
                """
                WITH exhausted AS (
                    SELECT id FROM analysis_jobs
                    WHERE attempts >= %s
                      AND (status = 'queued' OR
                           (status = 'running' AND lease_until <= clock_timestamp()))
                    FOR UPDATE SKIP LOCKED
                )
                UPDATE analysis_jobs AS jobs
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
                    SELECT id FROM analysis_jobs
                    WHERE attempts < %s
                      AND ((status = 'queued' AND available_at <= clock_timestamp())
                           OR (status = 'running' AND lease_until <= clock_timestamp()))
                    ORDER BY CASE WHEN status = 'queued' THEN available_at ELSE lease_until END,
                             created_at, id
                    LIMIT 1 FOR UPDATE SKIP LOCKED
                ),
                claimed AS (
                    UPDATE analysis_jobs AS jobs
                    SET status = 'running', attempts = attempts + 1, lease_token = %s,
                        lease_until = clock_timestamp() + %s * INTERVAL '1 second',
                        updated_at = clock_timestamp()
                    FROM candidate WHERE jobs.id = candidate.id
                    RETURNING jobs.id, jobs.transcription_job_id, jobs.model, jobs.template_version,
                              jobs.status, jobs.attempts, jobs.error_code, jobs.created_at,
                              jobs.updated_at, jobs.lease_token
                )
                SELECT claimed.*, transcripts.recording_id
                FROM claimed
                JOIN transcription_jobs AS transcripts ON transcripts.id = claimed.transcription_job_id
                """,
                (max_attempts, uuid4(), lease_seconds),
            ).fetchone()

    def complete(self, job_id: UUID, lease_token: UUID, result: Record) -> bool:
        with self._connect() as connection:
            job = connection.execute(
                """
                UPDATE analysis_jobs
                SET status = 'succeeded', lease_token = NULL, lease_until = NULL,
                    error_code = NULL, updated_at = clock_timestamp()
                WHERE id = %s AND status = 'running' AND lease_token = %s
                  AND lease_until > clock_timestamp()
                RETURNING id
                """,
                (job_id, lease_token),
            ).fetchone()
            if job is None:
                return False

            connection.execute(
                "INSERT INTO analysis_reports (id, analysis_job_id, result) VALUES (%s, %s, %s)",
                (uuid4(), job_id, Jsonb(result)),
            )
            return True

    def fail(
        self, job_id: UUID, lease_token: UUID, error_code: str, retry_delay_seconds: float | None
    ) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE analysis_jobs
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
