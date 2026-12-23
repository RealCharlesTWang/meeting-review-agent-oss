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

DATABASE_URL = os.environ.get("BACKEND_TEST_DATABASE_URL")
MODEL = "deepseek-flash"
TEMPLATE = "meeting-review-zh-v1"
SEGMENT = {"speaker": "S01", "start": 0.1, "end": 1.5, "text": "周三下午演示。"}


@unittest.skipUnless(DATABASE_URL, "Set BACKEND_TEST_DATABASE_URL for PostgreSQL tests")
class AnalysisRepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        schema_name = f"analysis_test_{uuid4().hex}"
        self.schema = sql.Identifier(schema_name)
        with psycopg.connect(DATABASE_URL, autocommit=True) as connection:
            connection.execute(sql.SQL("CREATE SCHEMA {}").format(self.schema))
        self.addCleanup(self.drop_test_schema)
        self.dsn = make_conninfo(DATABASE_URL, options=f"-c search_path={schema_name}")
        migrate(self.dsn)
        self.transcripts = Repository(self.dsn)
        self.reviews = AnalysisRepository(self.dsn)
        self.recording_id = self.transcripts.create_recording("meeting.wav", "audio/wav", 100)["id"]

    def drop_test_schema(self) -> None:
        with psycopg.connect(DATABASE_URL, autocommit=True) as connection:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(self.schema))

    def finish_transcription(self):
        self.transcripts.enqueue(self.recording_id)
        job = self.transcripts.claim(60, 3)
        self.assertTrue(self.transcripts.complete(job["id"], job["lease_token"], [SEGMENT]))
        return job["id"]

    def report_result(self):
        segment = self.transcripts.get_segments(self.recording_id)[0]
        return {"summary": {"text": "周三演示", "evidence_segment_ids": [str(segment["id"])]}}

    def test_enqueue_requires_successful_transcription(self) -> None:
        self.assertIsNone(self.reviews.enqueue(uuid4(), MODEL, TEMPLATE))
        self.assertIsNone(self.reviews.enqueue(self.recording_id, MODEL, TEMPLATE))

        self.transcripts.enqueue(self.recording_id)
        self.assertIsNone(self.reviews.enqueue(self.recording_id, MODEL, TEMPLATE))
        job = self.transcripts.claim(60, 3)
        self.assertIsNone(self.reviews.enqueue(self.recording_id, MODEL, TEMPLATE))
        self.assertTrue(self.transcripts.fail(job["id"], job["lease_token"], "asr_error", None))

        self.assertIsNone(self.reviews.enqueue(self.recording_id, MODEL, TEMPLATE))
        self.assertIsNone(self.reviews.get_job(self.recording_id))
        self.assertIsNone(self.reviews.get_report(self.recording_id))

    def test_concurrent_submissions_and_claims_publish_one_bound_report(self) -> None:
        transcription_id = self.finish_transcription()
        barrier = Barrier(2)

        def enqueue(_):
            barrier.wait(timeout=5)
            return self.reviews.enqueue(self.recording_id, MODEL, TEMPLATE)

        def claim(_):
            barrier.wait(timeout=5)
            return self.reviews.claim(60, 3)

        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = list(pool.map(enqueue, range(2)))
            claims = [job for job in pool.map(claim, range(2)) if job is not None]

        self.assertEqual(jobs[0]["id"], jobs[1]["id"])
        self.assertEqual(len(claims), 1)
        job = claims[0]
        self.assertEqual(job["recording_id"], self.recording_id)
        self.assertEqual(job["transcription_job_id"], transcription_id)
        self.assertEqual(job["attempts"], 1)

        result = self.report_result()
        self.assertTrue(self.reviews.complete(job["id"], job["lease_token"], result))
        self.assertFalse(self.reviews.complete(job["id"], job["lease_token"], result))
        duplicate = self.reviews.enqueue(self.recording_id, "other-model", "other-template")
        self.assertEqual(duplicate["id"], job["id"])
        self.assertEqual(duplicate["status"], "succeeded")
        self.assertEqual(duplicate["model"], MODEL)
        self.assertEqual(duplicate["template_version"], TEMPLATE)

        report = self.reviews.get_report(self.recording_id)
        self.assertEqual(report["analysis_job_id"], job["id"])
        self.assertEqual(report["recording_id"], self.recording_id)
        self.assertEqual(report["transcription_job_id"], transcription_id)
        self.assertEqual(report["model"], MODEL)
        self.assertEqual(report["template_version"], TEMPLATE)
        self.assertEqual(report["result"], result)
        self.assertEqual(report, self.reviews.get_report(self.recording_id))
        self.assertEqual(self.transcripts.get_job(self.recording_id)["attempts"], 1)

    def test_retries_fence_expired_workers_and_stop_at_limit(self) -> None:
        self.finish_transcription()
        self.reviews.enqueue(self.recording_id, MODEL, TEMPLATE)
        original = self.reviews.claim(60, 3)
        self.assertTrue(
            self.reviews.fail(original["id"], original["lease_token"], "provider_timeout", 60)
        )
        self.assertEqual(self.reviews.get_job(self.recording_id)["status"], "queued")
        self.assertIsNone(self.reviews.claim(60, 3))

        self.move_job_time_to_past(original["id"], "available_at")
        second = self.reviews.claim(60, 3)
        self.assertEqual(second["attempts"], 2)
        self.move_job_time_to_past(second["id"], "lease_until")

        final = self.reviews.claim(60, 3)
        self.assertEqual(final["id"], original["id"])
        self.assertEqual(final["attempts"], 3)
        self.assertNotEqual(final["lease_token"], second["lease_token"])
        self.assertFalse(self.reviews.complete(second["id"], second["lease_token"], self.report_result()))
        self.assertFalse(self.reviews.fail(second["id"], second["lease_token"], "stale_worker", None))

        self.move_job_time_to_past(final["id"], "lease_until")
        self.assertIsNone(self.reviews.claim(60, 3))
        exhausted = self.reviews.get_job(self.recording_id)
        self.assertEqual(exhausted["status"], "failed")
        self.assertEqual(exhausted["error_code"], "worker_lease_expired")
        self.assertIsNone(self.reviews.get_report(self.recording_id))

    def move_job_time_to_past(self, job_id, column: str) -> None:
        with psycopg.connect(self.dsn) as connection:
            connection.execute(
                sql.SQL("UPDATE analysis_jobs SET {} = now() - INTERVAL '1 second' WHERE id = %s")
                .format(sql.Identifier(column)),
                (job_id,),
            )

    def test_report_constraint_rolls_back_job_completion(self) -> None:
        self.finish_transcription()
        self.reviews.enqueue(self.recording_id, MODEL, TEMPLATE)
        job = self.reviews.claim(60, 3)
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.reviews.complete(job["id"], job["lease_token"], [])

        self.assertEqual(self.reviews.get_job(self.recording_id)["status"], "running")
        self.assertIsNone(self.reviews.get_report(self.recording_id))
        self.assertTrue(self.reviews.complete(job["id"], job["lease_token"], self.report_result()))
        self.assertIsNotNone(self.reviews.get_report(self.recording_id))
