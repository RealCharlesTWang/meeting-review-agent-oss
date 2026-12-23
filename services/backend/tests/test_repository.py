import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from backend.analysis_repository import AnalysisRepository
from backend.repository import Repository, migrate


DATABASE_URL = os.environ.get("BACKEND_TEST_DATABASE_URL") or os.environ.get(
    "BACKEND_DATABASE_URL"
)
SEGMENT = {"speaker": "S01", "start": 0.1, "end": 1.5, "text": "你好"}
ANALYSIS_INTENT = {"analysis_model": "test-model", "analysis_template_version": "test-template"}


@unittest.skipUnless(DATABASE_URL, "Set BACKEND_TEST_DATABASE_URL for PostgreSQL tests")
class RepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        schema_name = f"backend_test_{uuid4().hex}"
        self.schema = sql.Identifier(schema_name)
        with psycopg.connect(DATABASE_URL, autocommit=True) as connection:
            connection.execute(sql.SQL("CREATE SCHEMA {}").format(self.schema))
        self.addCleanup(self.drop_test_schema)
        self.dsn = make_conninfo(DATABASE_URL, options=f"-c search_path={schema_name}")
        migrate(self.dsn)
        self.repo = Repository(self.dsn)
        self.analysis = AnalysisRepository(self.dsn)
        self.recording = self.repo.create_recording("meeting.wav", "audio/wav", 100)

    def drop_test_schema(self) -> None:
        with psycopg.connect(DATABASE_URL, autocommit=True) as connection:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(self.schema))

    def test_duplicate_enqueue_and_competing_claims_publish_one_result(self) -> None:
        migrate(self.dsn)
        recording_id = self.recording["id"]
        ready = Barrier(2)

        def enqueue(_):
            ready.wait(timeout=5)
            return self.repo.enqueue(recording_id)

        def claim(_):
            ready.wait(timeout=5)
            return self.repo.claim(60, 3)

        with ThreadPoolExecutor(max_workers=2) as workers:
            jobs = list(workers.map(enqueue, range(2)))
            self.assertEqual(jobs[0]["id"], jobs[1]["id"])
            claims = [job for job in workers.map(claim, range(2)) if job is not None]

        self.assertEqual(len(claims), 1)
        job = claims[0]
        self.assertEqual(job["attempts"], 1)
        self.assertTrue(self.repo.complete(job["id"], job["lease_token"], [SEGMENT]))
        self.assertFalse(self.repo.complete(job["id"], job["lease_token"], [SEGMENT]))
        self.assertEqual(self.repo.get_job(recording_id)["status"], "succeeded")
        self.assertEqual(self.repo.list_recordings(1, 0)[0]["job_status"], "succeeded")
        stored = self.repo.get_segments(recording_id)
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["position"], 0)
        self.assertEqual(stored[0]["text"], SEGMENT["text"])
        self.assertEqual(stored, self.repo.get_segments(recording_id))

    def test_expired_lease_reclaims_job_and_rejects_stale_writes(self) -> None:
        recording_id = self.recording["id"]
        self.repo.enqueue(recording_id)
        original = self.repo.claim(60, 2)
        self.expire_lease(original["id"])
        self.assertFalse(self.repo.complete(original["id"], original["lease_token"], [SEGMENT]))
        replacement = self.repo.claim(60, 2)
        self.assertEqual(original["id"], replacement["id"])
        self.assertNotEqual(original["lease_token"], replacement["lease_token"])
        self.assertEqual(replacement["attempts"], 2)
        self.assertFalse(self.repo.complete(original["id"], original["lease_token"], [SEGMENT]))
        self.assertFalse(self.repo.fail(original["id"], original["lease_token"], "stale", None))
        self.expire_lease(replacement["id"])
        self.assertIsNone(self.repo.claim(60, 2))
        exhausted = self.repo.get_job(recording_id)
        self.assertEqual(exhausted["status"], "failed")
        self.assertEqual(exhausted["error_code"], "worker_lease_expired")
        self.assertEqual(self.repo.get_segments(recording_id), [])

    def expire_lease(self, job_id) -> None:
        with psycopg.connect(self.dsn) as connection:
            connection.execute(
                "UPDATE transcription_jobs SET lease_until = now() - INTERVAL '1 second' WHERE id = %s",
                (job_id,),
            )

    def test_retry_delay_and_terminal_failure(self) -> None:
        recording_id = self.recording["id"]
        self.repo.enqueue(recording_id)
        job = self.repo.claim(60, 2)
        self.assertTrue(self.repo.fail(job["id"], job["lease_token"], "service_busy", 60))
        self.assertEqual(self.repo.get_job(recording_id)["status"], "queued")
        self.assertIsNone(self.repo.claim(60, 2))
        with psycopg.connect(self.dsn) as connection:
            connection.execute(
                "UPDATE transcription_jobs SET available_at = now() WHERE id = %s", (job["id"],)
            )
        retry = self.repo.claim(60, 2)
        self.assertEqual(retry["attempts"], 2)
        self.assertTrue(self.repo.fail(retry["id"], retry["lease_token"], "invalid_audio", None))
        self.assertEqual(self.repo.get_job(recording_id)["status"], "failed")
        self.assertEqual(self.repo.get_job(recording_id)["error_code"], "invalid_audio")
        self.assertIsNone(self.repo.claim(60, 2))

    def test_bad_segment_rolls_back_status_and_any_inserted_segments(self) -> None:
        recording_id = self.recording["id"]
        self.repo.enqueue(recording_id)
        job = self.repo.claim(60, 3)
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.repo.complete(job["id"], job["lease_token"], [SEGMENT, SEGMENT | {"end": 0}])

        self.assertEqual(self.repo.get_job(recording_id)["status"], "running")
        self.assertEqual(self.repo.get_segments(recording_id), [])
        self.assertTrue(self.repo.complete(job["id"], job["lease_token"], [SEGMENT]))
        self.assertEqual(len(self.repo.get_segments(recording_id)), 1)

    def test_analysis_intent_waits_for_committed_transcript(self) -> None:
        recording_id = self.recording["id"]
        self.repo.enqueue(recording_id, **ANALYSIS_INTENT)
        job = self.repo.claim(60, 3)
        self.assertIsNone(self.analysis.get_job(recording_id))

        with self.assertRaises(psycopg.errors.CheckViolation):
            self.repo.complete(job["id"], job["lease_token"], [SEGMENT, SEGMENT | {"end": 0}])
        self.assertIsNone(self.analysis.get_job(recording_id))
        self.assertEqual(self.repo.get_segments(recording_id), [])

        self.assertTrue(self.repo.complete(job["id"], job["lease_token"], [SEGMENT]))
        review = self.analysis.get_job(recording_id)
        self.assertEqual(review["transcription_job_id"], job["id"])
        self.assertEqual(review["status"], "queued")
        self.assertEqual(review["model"], ANALYSIS_INTENT["analysis_model"])
        self.assertEqual(review["template_version"], ANALYSIS_INTENT["analysis_template_version"])

    def test_completed_transcription_can_opt_in_without_reprocessing(self) -> None:
        recording_id = self.recording["id"]
        self.repo.enqueue(recording_id)
        job = self.repo.claim(60, 3)
        self.assertTrue(self.repo.complete(job["id"], job["lease_token"], [SEGMENT]))
        stored = self.repo.get_segments(recording_id)
        self.assertIsNone(self.analysis.get_job(recording_id))

        requested = self.repo.enqueue(recording_id, **ANALYSIS_INTENT)
        self.assertEqual(requested["status"], "succeeded")
        self.assertEqual(requested["id"], job["id"])
        review = self.analysis.get_job(recording_id)
        self.repo.enqueue(
            recording_id, analysis_model="other-model", analysis_template_version="other-template"
        )
        self.assertEqual(self.analysis.get_job(recording_id), review)
        self.assertEqual(self.repo.get_segments(recording_id), stored)

    def test_completion_and_concurrent_opt_in_publish_one_analysis_job(self) -> None:
        recording_id = self.recording["id"]
        self.repo.enqueue(recording_id)
        job = self.repo.claim(60, 3)
        ready = Barrier(2)

        def request_analysis():
            ready.wait(timeout=5)
            return self.repo.enqueue(recording_id, **ANALYSIS_INTENT)

        with ThreadPoolExecutor(max_workers=1) as workers:
            requested = workers.submit(request_analysis)
            ready.wait(timeout=5)
            self.assertTrue(self.repo.complete(job["id"], job["lease_token"], [SEGMENT]))
            self.assertEqual(requested.result()["id"], job["id"])

        review = self.analysis.claim(60, 3)
        self.assertEqual(review["transcription_job_id"], job["id"])
        self.assertIsNone(self.analysis.claim(60, 3))
