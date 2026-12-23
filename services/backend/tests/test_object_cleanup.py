import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, call, patch
from uuid import uuid4

import httpx

from backend.app import create_app
from backend.config import Settings
from backend.storage import StorageUnavailable
from backend.worker import Worker


class ObjectCleanupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.recording_id = uuid4()
        self.object_key = f"recordings/{self.recording_id}"
        self.due_at = datetime.now(timezone.utc)
        self.calls = Mock()
        self.repository = self.calls.repository
        self.analysis = self.calls.analysis
        self.storage = self.calls.storage
        self.settings = Settings(retry_base_seconds=7)
        self.repository.get_due_cleanup.return_value = {
            "recording_id": self.recording_id,
            "object_key": self.object_key,
            "due_at": self.due_at,
            "final_pass": False,
        }
        with (
            patch("backend.app.Repository", return_value=self.repository),
            patch("backend.app.AnalysisRepository", return_value=self.analysis),
            patch("backend.app.S3Storage", return_value=self.storage),
        ):
            app = create_app(self.settings)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://backend.test")
        self.addAsyncCleanup(self.client.aclose)

    async def test_records_the_upload_expiry_after_signing(self):
        self.storage.presign_upload.return_value = ("https://object.test/upload", {"If-None-Match": "*"})
        started_at = datetime.now(timezone.utc)
        response = await self.client.post(
            "/v1/recordings",
            json={"filename": "review.wav", "content_type": "audio/wav", "size_bytes": 20},
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            [entry[0] for entry in self.calls.mock_calls],
            ["storage.presign_upload", "repository.create_recording"],
        )
        expiry = self.repository.create_recording.call_args.kwargs["upload_expires_at"]
        self.assertGreaterEqual(expiry, started_at + timedelta(seconds=self.settings.upload_expires_seconds))
        recording_id = self.repository.create_recording.call_args.kwargs["recording_id"]
        self.assertEqual(response.json()["recording_id"], str(recording_id))
        self.assertEqual(self.storage.presign_upload.call_args.args[0], f"recordings/{recording_id}")

    async def test_removes_recording_before_object_cleanup(self):
        self.repository.cleanup_pending.return_value = False
        response = await self.client.delete(f"/v1/recordings/{self.recording_id}")
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b"")
        self.assertEqual(
            self.calls.mock_calls,
            [
                call.repository.delete_recording(self.recording_id),
                call.repository.get_due_cleanup(self.recording_id),
                call.storage.delete_audio(self.object_key),
                call.repository.finish_cleanup(self.recording_id, self.due_at, False),
                call.repository.cleanup_pending(self.recording_id),
            ],
        )

    async def test_recording_deletion_returns_accepted_and_reschedules_storage_outage(self):
        self.storage.delete_audio.side_effect = StorageUnavailable("temporary object outage")
        self.repository.cleanup_pending.return_value = True
        with self.assertLogs("backend.object_cleanup", level="WARNING"):
            response = await self.client.delete(f"/v1/recordings/{self.recording_id}")
        self.assertEqual(response.status_code, 202)
        self.repository.retry_cleanup.assert_called_once_with(self.recording_id, self.due_at, 7)
        self.repository.finish_cleanup.assert_not_called()

    async def test_repeating_deletion_with_no_pending_object_is_idempotent(self):
        self.repository.get_due_cleanup.return_value = None
        self.repository.cleanup_pending.return_value = False
        for _ in range(2):
            response = await self.client.delete(f"/v1/recordings/{self.recording_id}")
            self.assertEqual(response.status_code, 204)
        self.storage.delete_audio.assert_not_called()

    async def test_review_only_deletion_never_touches_the_recording_or_storage(self):
        response = await self.client.delete(f"/v1/recordings/{self.recording_id}/analysis")
        self.assertEqual(response.status_code, 204)
        self.assertEqual(self.calls.mock_calls, [call.analysis.delete(self.recording_id)])

    def test_worker_processes_one_final_sweep_alongside_transcription_poll(self):
        self.repository.get_due_cleanup.return_value["final_pass"] = True
        self.repository.claim.return_value = None
        worker = Worker(self.settings, self.repository, self.storage, Mock())
        self.assertFalse(worker.run_once())
        self.assertEqual(
            self.calls.mock_calls,
            [
                call.repository.get_due_cleanup(None),
                call.storage.delete_audio(self.object_key),
                call.repository.finish_cleanup(self.recording_id, self.due_at, True),
                call.repository.claim(self.settings.lease_seconds, self.settings.max_attempts),
            ],
        )
