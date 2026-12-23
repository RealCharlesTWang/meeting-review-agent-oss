import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from backend.analysis_repository import AnalysisRepository
from backend.repository import Repository, migrate

DATABASE_URL = os.environ.get("BACKEND_TEST_DATABASE_URL")
ANALYSIS_INTENT = {"analysis_model": "test-model", "analysis_template_version": "test-template"}
SEGMENT = {"speaker": "S01", "start": 0.1, "end": 1.0, "text": "测试片段"}
REPORT = {"summary": "测试复盘"}


@unittest.skipUnless(DATABASE_URL, "Set BACKEND_TEST_DATABASE_URL for PostgreSQL tests")
class DeletionRepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        schema_name = f"deletion_test_{uuid4().hex}"
        self.schema = sql.Identifier(schema_name)
        with psycopg.connect(DATABASE_URL, autocommit=True) as connection:
            connection.execute(sql.SQL("CREATE SCHEMA {}").format(self.schema))
        self.addCleanup(self.drop_test_schema)
        self.dsn = make_conninfo(
            DATABASE_URL,
            options=f"-c search_path={schema_name} -c statement_timeout=5000",
        )
        migrate(self.dsn)
        self.repo = Repository(self.dsn)
        self.analysis = AnalysisRepository(self.dsn)

    def drop_test_schema(self) -> None:
        with psycopg.connect(DATABASE_URL, autocommit=True) as connection:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(self.schema))

    def recording(self):
        return self.repo.create_recording(
            "deletion-test.wav", "audio/wav", 100,
            recording_id=uuid4(),
            upload_expires_at=datetime.now(UTC) + timedelta(minutes=15),
        )

    def begin_transcription(self, recording_id):
        self.repo.enqueue(recording_id, **ANALYSIS_INTENT)
        return self.repo.claim(60, 3)

    def test_delete_recording_fences_a_running_transcription(self) -> None:
        recording = self.recording()
        recording_id = recording["id"]
        job = self.begin_transcription(recording_id)

        self.repo.delete_recording(recording_id)
        self.assertFalse(self.repo.complete(job["id"], job["lease_token"], [SEGMENT]))
        self.assertFalse(self.repo.fail(job["id"], job["lease_token"], "stale_worker", None))
        self.assertIsNone(self.repo.get_recording(recording_id))
        self.assertIsNone(self.repo.get_job(recording_id))
        self.assertEqual(self.repo.get_segments(recording_id), [])
        self.assertIsNone(self.analysis.get_job(recording_id))

        cleanup = self.repo.get_due_cleanup(recording_id)
        self.assertEqual(cleanup["object_key"], recording["object_key"])
        self.assertTrue(self.repo.cleanup_pending(recording_id))
        self.repo.delete_recording(recording_id)
        self.assertEqual(self.repo.get_due_cleanup(recording_id), cleanup)

    def test_delete_recording_cascades_completed_transcript_and_report(self) -> None:
        recording_id = self.recording()["id"]
        transcript = self.begin_transcription(recording_id)
        self.assertTrue(self.repo.complete(transcript["id"], transcript["lease_token"], [SEGMENT]))
        review = self.analysis.claim(60, 3)
        self.assertTrue(self.analysis.complete(review["id"], review["lease_token"], REPORT))
        self.assertIsNotNone(self.analysis.get_report(recording_id))

        self.repo.delete_recording(recording_id)

        self.assertEqual(self.repo.list_recordings(20, 0), [])
        self.assertEqual(self.repo.get_segments(recording_id), [])
        self.assertIsNone(self.repo.get_job(recording_id))
        self.assertIsNone(self.analysis.get_job(recording_id))
        self.assertIsNone(self.analysis.get_report(recording_id))

    def test_delete_report_fences_a_running_review_and_allows_explicit_replacement(self) -> None:
        recording_id = self.recording()["id"]
        transcript = self.begin_transcription(recording_id)
        self.assertTrue(self.repo.complete(transcript["id"], transcript["lease_token"], [SEGMENT]))
        segments = self.repo.get_segments(recording_id)
        original = self.analysis.claim(60, 3)

        self.analysis.delete(recording_id)
        self.assertIsNone(self.analysis.get_job(recording_id))
        self.assertFalse(self.analysis.complete(original["id"], original["lease_token"], REPORT))
        self.assertFalse(self.analysis.fail(original["id"], original["lease_token"], "stale_worker", 0))
        self.assertIsNotNone(self.repo.get_recording(recording_id))
        self.assertEqual(self.repo.get_segments(recording_id), segments)
        self.assertIsNone(self.repo.get_due_cleanup(recording_id))

        self.repo.enqueue(recording_id, **ANALYSIS_INTENT)
        self.assertIsNone(self.analysis.get_job(recording_id))
        replacement = self.analysis.enqueue(recording_id, "test-model", "test-template")
        self.assertNotEqual(replacement["id"], original["id"])
        self.assertFalse(self.analysis.complete(original["id"], original["lease_token"], REPORT))
        new_claim = self.analysis.claim(60, 3)
        self.assertTrue(self.analysis.complete(new_claim["id"], new_claim["lease_token"], REPORT))

        self.analysis.delete(recording_id)
        self.analysis.delete(recording_id)
        self.assertIsNone(self.analysis.get_report(recording_id))
        self.assertEqual(self.repo.get_segments(recording_id), segments)

    def test_delete_review_races_with_automatic_enqueue(self) -> None:
        recording_id = self.recording()["id"]
        job = self.begin_transcription(recording_id)
        barrier = Barrier(2)

        def complete():
            barrier.wait(timeout=5)
            return self.repo.complete(job["id"], job["lease_token"], [SEGMENT])

        with ThreadPoolExecutor(max_workers=1) as pool:
            completing = pool.submit(complete)
            barrier.wait(timeout=5)
            self.analysis.delete(recording_id)
            self.assertTrue(completing.result(timeout=7))

        self.assertEqual(len(self.repo.get_segments(recording_id)), 1)
        self.assertIsNone(self.analysis.get_job(recording_id))

    def test_delete_recording_and_worker_completion_take_consistent_locks(self) -> None:
        recording_id = self.recording()["id"]
        job = self.begin_transcription(recording_id)
        barrier = Barrier(2)

        def complete():
            barrier.wait(timeout=5)
            return self.repo.complete(job["id"], job["lease_token"], [SEGMENT])

        with ThreadPoolExecutor(max_workers=1) as pool:
            completing = pool.submit(complete)
            barrier.wait(timeout=5)
            self.repo.delete_recording(recording_id)
            completing.result(timeout=7)

        self.assertIsNone(self.repo.get_job(recording_id))
        self.assertIsNone(self.analysis.get_job(recording_id))
        self.assertEqual(self.repo.get_segments(recording_id), [])

    def test_cleanup_retries_and_rechecks_after_the_upload_link_expires(self) -> None:
        recording_id = self.recording()["id"]
        self.repo.delete_recording(recording_id)
        first = self.repo.get_due_cleanup()
        self.assertEqual(first["recording_id"], recording_id)
        self.assertFalse(first["final_pass"])

        self.repo.retry_cleanup(recording_id, first["due_at"], 60)
        self.repo.finish_cleanup(recording_id, first["due_at"], False)
        self.assertIsNone(self.repo.get_due_cleanup(recording_id))
        self.assertTrue(self.repo.cleanup_pending(recording_id))

        with psycopg.connect(self.dsn) as connection:
            connection.execute(
                """
                UPDATE recording_object_deletions SET due_at = now() - INTERVAL '1 second'
                WHERE recording_id = %s
                """,
                (recording_id,),
            )
        retry = self.repo.get_due_cleanup(recording_id)
        self.repo.finish_cleanup(recording_id, retry["due_at"], False)
        self.assertFalse(self.repo.cleanup_pending(recording_id))
        self.assertIsNone(self.repo.get_due_cleanup(recording_id))

        with psycopg.connect(self.dsn) as connection:
            connection.execute(
                """
                UPDATE recording_object_deletions
                SET due_at = now() - INTERVAL '1 second',
                    final_check_at = now() - INTERVAL '1 second'
                WHERE recording_id = %s
                """,
                (recording_id,),
            )
        final = self.repo.get_due_cleanup(recording_id)
        self.assertTrue(final["final_pass"])
        self.repo.finish_cleanup(recording_id, final["due_at"], True)
        self.assertIsNone(self.repo.get_due_cleanup(recording_id))
        with psycopg.connect(self.dsn) as connection:
            self.assertEqual(
                connection.execute("SELECT count(*) FROM recording_object_deletions").fetchone()[0],
                0,
            )
