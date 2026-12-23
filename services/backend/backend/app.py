from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import psycopg
from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from .analysis_api import AnalysisDetail, AnalysisJob
from .analysis_repository import AnalysisRepository
from .config import Settings
from .object_cleanup import process_object_cleanup
from .repository import Repository
from .review import TEMPLATE_VERSION
from .schemas import (
    ErrorDetail,
    ErrorResponse,
    Job,
    RecordingCreate,
    RecordingCreated,
    RecordingDetail,
    RecordingHistory,
    StoredTranscript,
)
from .storage import S3Storage, StorageUnavailable, UploadMismatch, UploadMissing


class _ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


def _error_response(status: int, code: str, message: str) -> JSONResponse:
    body = ErrorResponse(error=ErrorDetail(code=code, message=message))
    return JSONResponse(body.model_dump(), status_code=status)


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings if settings is not None else Settings.from_env()
    repository = Repository(config.database_url)
    analysis = AnalysisRepository(config.database_url)
    storage = S3Storage(
        config.s3_endpoint_url,
        config.s3_region,
        config.s3_access_key,
        config.s3_secret_key,
        config.s3_bucket,
    )
    app = FastAPI(title="Meeting Review Backend", version="1")

    def require_recording(recording_id: UUID) -> dict:
        recording = repository.get_recording(recording_id)
        if recording is None:
            raise _ApiError(404, "recording_not_found", "Recording not found")
        return recording

    def require_upload(recording: dict) -> None:
        try:
            storage.verify_upload(
                recording["object_key"], recording["content_type"], recording["size_bytes"]
            )
        except UploadMissing:
            raise _ApiError(409, "upload_missing", "The recording audio has not been uploaded") from None
        except UploadMismatch:
            raise _ApiError(422, "upload_mismatch", "Uploaded audio does not match the recording") from None

    @app.exception_handler(_ApiError)
    async def handle_api_error(_: Request, error: _ApiError) -> JSONResponse:
        return _error_response(error.status, error.code, str(error))

    @app.exception_handler(psycopg.OperationalError)
    async def handle_database_error(_: Request, __: Exception) -> JSONResponse:
        return _error_response(503, "database_unavailable", "Database is unavailable")

    @app.exception_handler(StorageUnavailable)
    async def handle_storage_error(_: Request, __: Exception) -> JSONResponse:
        return _error_response(503, "storage_unavailable", "Audio storage is unavailable")

    @app.get("/healthz")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/v1/recordings", status_code=201)
    def create_recording(body: RecordingCreate) -> RecordingCreated:
        if body.size_bytes > config.max_upload_bytes:
            raise _ApiError(413, "audio_too_large", "Audio exceeds the upload byte limit")
        recording_id = uuid4()
        upload_url, upload_headers = storage.presign_upload(
            f"recordings/{recording_id}", body.content_type, body.size_bytes, config.upload_expires_seconds
        )
        repository.create_recording(
            body.filename,
            body.content_type,
            body.size_bytes,
            recording_id=recording_id,
            upload_expires_at=datetime.now(timezone.utc)
            + timedelta(seconds=config.upload_expires_seconds),
        )
        return RecordingCreated(
            recording_id=recording_id,
            upload_url=upload_url,
            upload_headers=upload_headers,
            expires_in_seconds=config.upload_expires_seconds,
        )

    @app.get("/v1/recordings")
    def list_recordings(
        limit: int = Query(default=20, ge=1, le=100), offset: int = Query(default=0, ge=0)
    ) -> RecordingHistory:
        return RecordingHistory(recordings=repository.list_recordings(limit, offset))

    @app.get("/v1/recordings/{recording_id}")
    def get_recording(recording_id: UUID) -> RecordingDetail:
        recording = require_recording(recording_id)
        return RecordingDetail(**recording, job=repository.get_job(recording_id))

    @app.delete(
        "/v1/recordings/{recording_id}",
        status_code=204,
        response_class=Response,
        responses={202: {"description": "Recording removed and object cleanup pending"}},
    )
    def delete_recording(recording_id: UUID) -> Response:
        repository.delete_recording(recording_id)
        process_object_cleanup(repository, storage, config.retry_base_seconds, recording_id)
        return Response(status_code=202 if repository.cleanup_pending(recording_id) else 204)

    @app.post("/v1/recordings/{recording_id}/process", status_code=202)
    def enqueue_recording(recording_id: UUID, analyze: bool = False) -> Job:
        recording = require_recording(recording_id)
        existing_job = repository.get_job(recording_id)
        if existing_job is not None and not analyze:
            return Job.model_validate(existing_job)
        if existing_job is None:
            require_upload(recording)

        try:
            job = repository.enqueue(
                recording_id,
                analysis_model=config.deepseek_model if analyze else None,
                analysis_template_version=TEMPLATE_VERSION if analyze else None,
            )
        except LookupError:
            raise _ApiError(404, "recording_not_found", "Recording not found") from None
        return Job.model_validate(job)

    @app.get(
        "/v1/recordings/{recording_id}/audio",
        response_class=RedirectResponse,
        status_code=307,
    )
    def get_recording_audio(recording_id: UUID) -> RedirectResponse:
        recording = require_recording(recording_id)
        require_upload(recording)
        return RedirectResponse(
            storage.presign_download(recording["object_key"], config.upload_expires_seconds),
            status_code=307,
            headers={"Cache-Control": "private, no-store"},
        )

    @app.get("/v1/recordings/{recording_id}/transcript")
    def get_transcript(recording_id: UUID) -> StoredTranscript:
        require_recording(recording_id)
        job = repository.get_job(recording_id)
        if job is None or job["status"] != "succeeded":
            raise _ApiError(409, "transcript_not_ready", "The transcript is not ready")
        return StoredTranscript(
            recording_id=recording_id, segments=repository.get_segments(recording_id)
        )

    @app.post("/v1/recordings/{recording_id}/analysis", status_code=202)
    def enqueue_analysis(recording_id: UUID) -> AnalysisJob:
        require_recording(recording_id)
        job = analysis.enqueue(recording_id, config.deepseek_model, TEMPLATE_VERSION)
        if job is None:
            require_recording(recording_id)
            raise _ApiError(409, "transcript_not_ready", "The transcript is not ready")
        return AnalysisJob.model_validate(job)

    @app.delete("/v1/recordings/{recording_id}/analysis", status_code=204, response_class=Response)
    def delete_analysis(recording_id: UUID) -> Response:
        analysis.delete(recording_id)
        return Response(status_code=204)

    @app.get("/v1/recordings/{recording_id}/analysis")
    def get_analysis(recording_id: UUID) -> AnalysisDetail:
        require_recording(recording_id)
        job = analysis.get_job(recording_id)
        if job is None:
            raise _ApiError(404, "analysis_not_requested", "Analysis has not been requested")
        report = analysis.get_report(recording_id) if job["status"] == "succeeded" else None
        return AnalysisDetail(job=job, report=report)

    return app
