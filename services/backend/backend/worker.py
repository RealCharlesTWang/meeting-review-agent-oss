from __future__ import annotations

import argparse
import logging
import signal
import threading
from dataclasses import dataclass

import httpx
import psycopg
from pydantic import ValidationError

from .asr_client import AsrClient, AsrRequestError
from .config import Settings
from .object_cleanup import process_object_cleanup
from .repository import Repository
from .storage import S3Storage, StorageUnavailable, UploadMismatch, UploadMissing

logger = logging.getLogger(__name__)
_MAX_RETRY_DELAY_SECONDS = 300


@dataclass
class Worker:
    settings: Settings
    repository: Repository
    storage: S3Storage
    asr: AsrClient

    def run_once(self) -> bool:
        process_object_cleanup(self.repository, self.storage, self.settings.retry_base_seconds)
        job = self.repository.claim(self.settings.lease_seconds, self.settings.max_attempts)
        if job is None:
            return False
        recording = self.repository.get_recording(job["recording_id"])
        if recording is None:
            self._fail(job, "recording_missing")
            return True

        try:
            with self.storage.open_audio(recording["object_key"]) as audio:
                segments = self.asr.transcribe(
                    audio,
                    content_type=recording["content_type"],
                    size_bytes=recording["size_bytes"],
                )
        except UploadMissing:
            self._fail(job, "storage_object_missing")
        except UploadMismatch:
            self._fail(job, "storage_object_mismatch")
        except StorageUnavailable:
            self._fail(job, "storage_unavailable", retryable=True)
        except AsrRequestError as error:
            self._fail(
                job,
                error.code,
                retryable=error.retryable,
                retry_after_seconds=error.retry_after_seconds,
            )
        else:
            if self.repository.complete(job["id"], job["lease_token"], segments):
                logger.info("Transcription succeeded job_id=%s", job["id"])
            else:
                logger.info("Discarded expired transcription result job_id=%s", job["id"])
        return True

    def _fail(
        self,
        job: dict,
        code: str,
        *,
        retryable: bool = False,
        retry_after_seconds: int | None = None,
    ) -> None:
        retry_delay_seconds = None
        if retryable and job["attempts"] < self.settings.max_attempts:
            delay = self.settings.retry_base_seconds * 2 ** min(job["attempts"] - 1, 10)
            retry_delay_seconds = min(_MAX_RETRY_DELAY_SECONDS, max(delay, retry_after_seconds or 0))
        updated = self.repository.fail(job["id"], job["lease_token"], code, retry_delay_seconds)
        if updated:
            status = "queued" if retry_delay_seconds is not None else "failed"
            logger.warning("Transcription %s job_id=%s error_code=%s", status, job["id"], code)
        else:
            logger.info("Discarded expired transcription failure job_id=%s", job["id"])


def main() -> int:
    parser = argparse.ArgumentParser(description="Process queued recording transcriptions")
    parser.add_argument("--once", action="store_true", help="attempt at most one queued job")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        settings = Settings.from_env()
    except ValidationError as error:
        logger.error(
            "Invalid worker settings: %s",
            error.errors(include_input=False, include_context=False, include_url=False),
        )
        return 2

    stop = threading.Event()

    def request_stop(_signum, _frame) -> None:
        stop.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    repository = Repository(settings.database_url)
    storage = S3Storage(
        settings.s3_endpoint_url,
        settings.s3_region,
        settings.s3_access_key,
        settings.s3_secret_key,
        settings.s3_bucket,
    )
    timeout = httpx.Timeout(
        settings.asr_timeout_seconds,
        connect=min(settings.asr_timeout_seconds, 5.0),
    )
    with httpx.Client(base_url=settings.asr_base_url, timeout=timeout, trust_env=False) as client:
        worker = Worker(settings, repository, storage, AsrClient(client))
        while not stop.is_set():
            try:
                processed = worker.run_once()
            except psycopg.OperationalError:
                logger.warning("Worker database unavailable")
                if args.once:
                    return 1
                stop.wait(settings.poll_seconds)
                continue
            except psycopg.Error as error:
                logger.error("Worker database operation failed: %s", type(error).__name__)
                return 1
            if args.once:
                return 0
            if not processed:
                stop.wait(settings.poll_seconds)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
