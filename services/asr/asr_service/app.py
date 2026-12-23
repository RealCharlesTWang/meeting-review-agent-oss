from __future__ import annotations

import asyncio
import logging
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Protocol

import numpy as np
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.requests import ClientDisconnect

from .audio import AudioTooLong, InvalidAudio, decode_audio
from .config import Settings
from .moss import InvalidTranscript, MossBackend
from .schemas import ErrorDetail, ErrorResponse, Transcript

logger = logging.getLogger(__name__)

_AUDIO_FORMATS = {
    "audio/wav": "wav",
    "audio/wave": "wav",
    "audio/x-wav": "wav",
    "audio/vnd.wave": "wav",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/mp4": "m4a",
    "audio/m4a": "m4a",
    "audio/x-m4a": "m4a",
}


class _Transcriber(Protocol):
    def transcribe(self, samples: np.ndarray) -> Transcript: ...


class _HttpError(Exception):
    def __init__(
        self, status: int, code: str, message: str, headers: dict[str, str] | None = None
    ) -> None:
        super().__init__(message)
        self.status = status
        self.detail = ErrorDetail(code=code, message=message)
        self.headers = headers


@dataclass
class _Runtime:
    settings: Settings
    backend: _Transcriber
    executor: ThreadPoolExecutor
    busy: bool = False

    def transcribe(self, file: BinaryIO, audio_format: str) -> Transcript:
        with file:
            samples = decode_audio(file, audio_format, self.settings.max_audio_seconds)
        return self.backend.transcribe(samples)

    def finish_request(self, job: asyncio.Future[Transcript]) -> None:
        self.busy = False
        if not job.cancelled():
            # A timed-out caller may have stopped awaiting this worker.
            job.exception()


def _audio_format(request: Request, max_bytes: int) -> str:
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    encoding = request.headers.get("content-encoding", "identity").strip().lower()
    if media_type not in _AUDIO_FORMATS or encoding != "identity":
        raise _HttpError(415, "unsupported_media_type", "Send raw WAV, MP3 or M4A audio")

    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            size = int(content_length)
        except ValueError:
            raise _HttpError(400, "invalid_content_length", "Invalid Content-Length") from None
        if size < 0:
            raise _HttpError(400, "invalid_content_length", "Invalid Content-Length")
        if size > max_bytes:
            raise _HttpError(413, "audio_too_large", "Audio exceeds the upload byte limit")
    return _AUDIO_FORMATS[media_type]


async def _receive_audio(request: Request, file: BinaryIO, max_bytes: int) -> None:
    received = 0
    async for chunk in request.stream():
        received += len(chunk)
        if received > max_bytes:
            raise _HttpError(413, "audio_too_large", "Audio exceeds the upload byte limit")
        file.write(chunk)
    if received == 0:
        raise _HttpError(422, "invalid_audio", "Audio body is empty")
    file.seek(0)


def create_app(
    settings: Settings | None = None,
    *,
    load_backend: Callable[[Path, int], _Transcriber] = MossBackend.load,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        config = settings if settings is not None else Settings.from_env()
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="moss")
        try:
            backend = await asyncio.get_running_loop().run_in_executor(
                executor, load_backend, config.model_dir, config.max_tokens
            )
            app.state.runtime = _Runtime(config, backend, executor)
            yield
        finally:
            await asyncio.to_thread(executor.shutdown)

    app = FastAPI(title="Meeting Review ASR", version="1", lifespan=lifespan)

    @app.exception_handler(_HttpError)
    async def http_error(_: Request, error: _HttpError) -> JSONResponse:
        body = ErrorResponse(error=error.detail)
        return JSONResponse(body.model_dump(), status_code=error.status, headers=error.headers)

    @app.get("/healthz")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post(
        "/v1/transcriptions",
        response_model=Transcript,
        responses={
            status: {"model": ErrorResponse}
            for status in (400, 408, 413, 415, 422, 500, 502, 503, 504)
        },
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    media_type: {"schema": {"type": "string", "format": "binary"}}
                    for media_type in ("audio/wav", "audio/mpeg", "audio/mp4")
                },
            }
        },
    )
    async def transcribe(request: Request) -> Transcript:
        runtime: _Runtime = request.app.state.runtime
        max_bytes = runtime.settings.max_upload_bytes
        audio_format = _audio_format(request, max_bytes)
        if runtime.busy:
            raise _HttpError(
                503, "service_busy", "The model is processing another recording", {"Retry-After": "1"}
            )

        runtime.busy = True
        file = None
        job = None
        try:
            file = tempfile.TemporaryFile()
            try:
                async with asyncio.timeout(runtime.settings.upload_timeout_seconds):
                    await _receive_audio(request, file, max_bytes)
            except TimeoutError:
                raise _HttpError(408, "upload_timeout", "Audio upload exceeded the time limit") from None
            job = asyncio.get_running_loop().run_in_executor(
                runtime.executor, runtime.transcribe, file, audio_format
            )
            job.add_done_callback(runtime.finish_request)
            # Cancelling HTTP work must not free the slot while Metal is still running.
            async with asyncio.timeout(runtime.settings.inference_timeout_seconds):
                return await asyncio.shield(job)
        except ClientDisconnect:
            raise _HttpError(400, "upload_interrupted", "Audio upload was interrupted") from None
        except AudioTooLong:
            raise _HttpError(413, "audio_too_long", "Audio exceeds the duration limit") from None
        except InvalidAudio:
            raise _HttpError(422, "invalid_audio", "Audio could not be decoded") from None
        except InvalidTranscript:
            raise _HttpError(502, "invalid_model_output", "Model returned an invalid transcript") from None
        except TimeoutError:
            raise _HttpError(504, "inference_timeout", "Audio inference exceeded the time limit") from None
        except _HttpError:
            raise
        except Exception as error:
            logger.error("ASR request failed with %s", type(error).__name__)
            raise _HttpError(500, "inference_failed", "Audio inference failed") from None
        finally:
            if job is None:
                runtime.busy = False
                if file is not None:
                    file.close()

    return app
