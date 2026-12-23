from __future__ import annotations

import argparse
import logging
import signal
import threading
from dataclasses import dataclass

import httpx
import psycopg
from pydantic import ValidationError

from .analysis_repository import AnalysisRepository
from .config import Settings
from .deepseek import DeepSeekClient, DeepSeekError
from .repository import Repository
from .review import TEMPLATE_VERSION, InvalidReview, build_messages, empty_report, parse_report

logger = logging.getLogger(__name__)
_MAX_RETRY_DELAY_SECONDS = 300
_INVALID_REPORT = "analysis_invalid_report"
_REPAIR_ERRORS = {_INVALID_REPORT, "deepseek_invalid_output"}


@dataclass
class AnalysisWorker:
    settings: Settings
    repository: Repository
    jobs: AnalysisRepository
    deepseek: DeepSeekClient

    def run_once(self) -> bool:
        job = self.jobs.claim(self.settings.analysis_lease_seconds, self.settings.max_attempts)
        if job is None:
            return False
        if job["template_version"] != TEMPLATE_VERSION:
            self._fail(job, "analysis_template_unavailable")
            return True

        segments = self.repository.get_segments(job["recording_id"])
        try:
            if segments:
                content = self.deepseek.complete(
                    model=job["model"],
                    messages=build_messages(segments, repair=job["error_code"] in _REPAIR_ERRORS),
                )
                report = parse_report(content, segments)
            else:
                report = empty_report()
        except DeepSeekError as error:
            self._fail(
                job,
                error.code,
                retryable=error.retryable,
                retry_after_seconds=error.retry_after_seconds,
            )
        except InvalidReview:
            self._fail(job, _INVALID_REPORT, retryable=True)
        else:
            if self.jobs.complete(job["id"], job["lease_token"], report.model_dump(mode="json")):
                logger.info("Analysis succeeded job_id=%s", job["id"])
            else:
                logger.info("Discarded expired analysis result job_id=%s", job["id"])
        return True

    def _fail(
        self,
        job: dict,
        code: str,
        *,
        retryable: bool = False,
        retry_after_seconds: int | None = None,
    ) -> None:
        delay = None
        if retryable and job["attempts"] < self.settings.max_attempts:
            backoff = self.settings.retry_base_seconds * 2 ** min(job["attempts"] - 1, 10)
            delay = min(_MAX_RETRY_DELAY_SECONDS, max(backoff, retry_after_seconds or 0))
        if self.jobs.fail(job["id"], job["lease_token"], code, delay):
            status = "queued" if delay is not None else "failed"
            logger.warning("Analysis %s job_id=%s error_code=%s", status, job["id"], code)
        else:
            logger.info("Discarded expired analysis failure job_id=%s", job["id"])


def main() -> int:
    parser = argparse.ArgumentParser(description="Process queued DeepSeek meeting reviews")
    parser.add_argument("--once", action="store_true", help="attempt at most one queued job")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        settings = Settings.from_env()
    except ValidationError as error:
        logger.error(
            "Invalid analysis worker settings: %s",
            error.errors(include_input=False, include_context=False, include_url=False),
        )
        return 2

    if settings.deepseek_api_key is None or not settings.deepseek_api_key.get_secret_value().strip():
        logger.error("Set BACKEND_DEEPSEEK_API_KEY or DEEPSEEK_API_KEY before starting analysis")
        return 2

    stop = threading.Event()

    def request_stop(_signum, _frame) -> None:
        stop.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    timeout = httpx.Timeout(
        settings.deepseek_timeout_seconds,
        connect=min(settings.deepseek_timeout_seconds, 5.0),
    )
    with httpx.Client(
        base_url=settings.deepseek_base_url,
        headers={"Authorization": f"Bearer {settings.deepseek_api_key.get_secret_value().strip()}"},
        timeout=timeout,
        trust_env=False,
    ) as client:
        worker = AnalysisWorker(
            settings,
            Repository(settings.database_url),
            AnalysisRepository(settings.database_url),
            DeepSeekClient(client, max_tokens=settings.deepseek_max_tokens),
        )
        while not stop.is_set():
            try:
                processed = worker.run_once()
            except psycopg.OperationalError:
                logger.warning("Analysis worker database unavailable")
                if args.once:
                    return 1
                stop.wait(settings.poll_seconds)
                continue
            except psycopg.Error as error:
                logger.error("Analysis worker database operation failed: %s", type(error).__name__)
                return 1
            if args.once:
                return 0
            if not processed:
                stop.wait(settings.poll_seconds)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
