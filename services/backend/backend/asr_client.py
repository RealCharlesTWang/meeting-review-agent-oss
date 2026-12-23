from __future__ import annotations

from collections.abc import Iterator
from typing import BinaryIO

import httpx
from pydantic import ValidationError

from .schemas import AsrTranscript

_CHUNK_BYTES = 128 * 1024
_ASR_ERROR_CODES = {
    "audio_too_large",
    "audio_too_long",
    "inference_failed",
    "inference_timeout",
    "invalid_audio",
    "invalid_content_length",
    "invalid_model_output",
    "service_busy",
    "unsupported_media_type",
    "upload_interrupted",
    "upload_timeout",
}


class AsrRequestError(RuntimeError):
    def __init__(
        self, code: str, *, retryable: bool, retry_after_seconds: int | None = None
    ) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable
        self.retry_after_seconds = retry_after_seconds


def _chunks(audio: BinaryIO) -> Iterator[bytes]:
    while chunk := audio.read(_CHUNK_BYTES):
        yield chunk


def _service_error(response: httpx.Response) -> AsrRequestError:
    code = None
    try:
        candidate = response.json()["error"]["code"]
        if isinstance(candidate, str) and candidate in _ASR_ERROR_CODES:
            code = candidate
    except (KeyError, TypeError, ValueError):
        pass

    retryable = response.status_code in (408, 429) or 500 <= response.status_code < 600
    if response.status_code == 502 and code == "invalid_model_output":
        retryable = False

    retry_after_seconds = None
    if retryable:
        # PR 2 sends Retry-After as a delay in seconds.
        try:
            delay = int(response.headers["Retry-After"])
            if delay >= 0:
                retry_after_seconds = delay
        except (KeyError, ValueError):
            pass
    error_code = f"asr_{code}" if code else f"asr_http_{response.status_code}"
    return AsrRequestError(
        error_code, retryable=retryable, retry_after_seconds=retry_after_seconds
    )


class AsrClient:
    def __init__(self, client: httpx.Client) -> None:
        self._client = client

    def transcribe(
        self, audio: BinaryIO, *, content_type: str, size_bytes: int
    ) -> list[dict]:
        try:
            response = self._client.post(
                "v1/transcriptions",
                headers={
                    "Content-Type": content_type,
                    "Content-Length": str(size_bytes),
                },
                content=_chunks(audio),
            )
        except httpx.TimeoutException:
            raise AsrRequestError("asr_timeout", retryable=True) from None
        except httpx.RequestError:
            raise AsrRequestError("asr_unavailable", retryable=True) from None

        if response.status_code != 200:
            raise _service_error(response)
        try:
            transcript = AsrTranscript.model_validate_json(response.content)
        except ValidationError:
            raise AsrRequestError("asr_invalid_model_output", retryable=False) from None
        return [segment.model_dump() for segment in transcript.segments]
