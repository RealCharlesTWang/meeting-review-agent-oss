import asyncio
import io
import tempfile
import threading
import time
import unittest
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import av
import numpy as np
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient, Response

from asr_service.app import create_app
from asr_service.config import Settings
from asr_service.moss import InvalidTranscript
from asr_service.schemas import Segment, Transcript

SAMPLE_RATE = 16_000
ENDPOINT = "/v1/transcriptions"
WAV_HEADERS = {"Content-Type": "audio/wav"}
EXPECTED = {
    "segments": [{"speaker": "S01", "start": 0.05, "end": 0.2, "text": "你好"}]
}


def tone() -> np.ndarray:
    times = np.arange(SAMPLE_RATE // 4) / SAMPLE_RATE
    return (0.25 * np.sin(2 * np.pi * 440 * times)).astype(np.float32)


def wav_bytes() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(SAMPLE_RATE)
        audio.writeframes((tone() * 32767).astype("<i2").tobytes())
    return buffer.getvalue()


def compressed_bytes(container_format: str, codec: str) -> bytes:
    buffer = io.BytesIO()
    with av.open(buffer, "w", format=container_format) as container:
        stream = container.add_stream(codec, rate=SAMPLE_RATE)
        stream.codec_context.layout = "mono"
        stream.codec_context.format = "fltp"
        frame = av.AudioFrame.from_ndarray(tone()[None, :], format="fltp", layout="mono")
        frame.sample_rate = SAMPLE_RATE
        for packet in stream.encode(frame):
            container.mux(packet)
        for packet in stream.encode(None):
            container.mux(packet)
    return buffer.getvalue()


class AsrHttpContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.wav = wav_bytes()
        self.transcript = Transcript(segments=[Segment(**EXPECTED["segments"][0])])
        self.transcribe = Mock(return_value=self.transcript)
        self.load_backend = Mock(return_value=SimpleNamespace(transcribe=self.transcribe))
        model_dir = tempfile.TemporaryDirectory()
        self.addCleanup(model_dir.cleanup)
        self.model_dir = Path(model_dir.name)

    def client(self, **overrides: float | int) -> TestClient:
        options = {
            "model_dir": self.model_dir,
            "max_upload_bytes": 128 * 1024,
            "max_audio_seconds": 2.0,
            "inference_timeout_seconds": 5.0,
            "max_tokens": 256,
        }
        settings = Settings(**(options | overrides))
        return TestClient(create_app(settings, load_backend=self.load_backend))

    def assert_error(self, response: Response, status: int, code: str) -> None:
        self.assertEqual(response.status_code, status, response.text)
        error = response.json()["error"]
        self.assertEqual(error["code"], code)
        self.assertTrue(error["message"])

    def test_health_and_binary_audio_contract(self) -> None:
        inputs = (
            ("audio/wav", self.wav),
            ("audio/mpeg", compressed_bytes("mp3", "libmp3lame")),
            ("audio/mp4", compressed_bytes("ipod", "aac")),
        )
        with self.client() as client:
            response = client.get("/healthz")
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json(), {"status": "ok"})
            for media_type, body in inputs:
                with self.subTest(media_type=media_type):
                    response = client.post(
                        ENDPOINT, content=body, headers={"Content-Type": media_type}
                    )
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(response.json(), EXPECTED)

        self.load_backend.assert_called_once_with(self.model_dir, 256)
        self.assertEqual(self.transcribe.call_count, 3)
        for call in self.transcribe.call_args_list:
            (samples,) = call.args
            self.assertEqual(samples.ndim, 1)
            self.assertEqual(samples.dtype, np.float32)
            self.assertGreaterEqual(len(samples), SAMPLE_RATE // 5)
            self.assertTrue(np.isfinite(samples).all())

    def test_unsupported_media_type(self) -> None:
        with self.client() as client:
            response = client.post(
                ENDPOINT, content=self.wav, headers={"Content-Type": "text/plain"}
            )
        self.assert_error(response, 415, "unsupported_media_type")
        self.transcribe.assert_not_called()

    def test_empty_or_corrupt_audio(self) -> None:
        with self.client() as client:
            for body in (b"", b"invalid RIFF payload"):
                with self.subTest(body=body):
                    response = client.post(ENDPOINT, content=body, headers=WAV_HEADERS)
                    self.assert_error(response, 422, "invalid_audio")
        self.transcribe.assert_not_called()

    def test_upload_byte_limit_with_and_without_content_length(self) -> None:
        with self.client(max_upload_bytes=len(self.wav) - 1) as client:
            response = client.post(ENDPOINT, content=self.wav, headers=WAV_HEADERS)
            self.assert_error(response, 413, "audio_too_large")
            self.assertIn("Content-Length", response.request.headers)

            chunks = iter([self.wav[:128], self.wav[128:]])
            response = client.post(ENDPOINT, content=chunks, headers=WAV_HEADERS)
            self.assert_error(response, 413, "audio_too_large")
            self.assertNotIn("Content-Length", response.request.headers)
        self.transcribe.assert_not_called()

    def test_stalled_upload_times_out_and_releases_slot(self) -> None:
        async def exercise() -> None:
            waiting_for_next_chunk = asyncio.Event()
            allow_next_chunk = asyncio.Event()

            async def stalled_body():
                yield self.wav[:128]
                waiting_for_next_chunk.set()
                await allow_next_chunk.wait()

            settings = Settings(model_dir=self.model_dir, upload_timeout_seconds=0.1)
            app = create_app(settings, load_backend=self.load_backend)
            async with app.router.lifespan_context(app), AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                response = await asyncio.wait_for(
                    client.post(ENDPOINT, content=stalled_body(), headers=WAV_HEADERS),
                    timeout=3,
                )
                self.assertTrue(waiting_for_next_chunk.is_set())
                self.assert_error(response, 408, "upload_timeout")
                self.transcribe.assert_not_called()

                response = await client.post(ENDPOINT, content=self.wav, headers=WAV_HEADERS)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json(), EXPECTED)
                self.transcribe.assert_called_once()

        asyncio.run(exercise())

    def test_decoded_duration_limit(self) -> None:
        with self.client(max_audio_seconds=0.125) as client:
            response = client.post(ENDPOINT, content=self.wav, headers=WAV_HEADERS)
        self.assert_error(response, 413, "audio_too_long")
        self.transcribe.assert_not_called()

    def test_invalid_model_output(self) -> None:
        self.transcribe.side_effect = InvalidTranscript("unexpected model output")
        with self.client() as client:
            response = client.post(ENDPOINT, content=self.wav, headers=WAV_HEADERS)
        self.assert_error(response, 502, "invalid_model_output")

    def test_busy_service_still_answers_health_check(self) -> None:
        entered = threading.Event()
        release = threading.Event()

        def block_inference(_samples: np.ndarray) -> Transcript:
            entered.set()
            if not release.wait(5):
                raise RuntimeError("test did not release inference")
            return self.transcript

        self.transcribe.side_effect = block_inference
        with self.client() as client, ThreadPoolExecutor(max_workers=1) as requests:
            first_request = requests.submit(
                client.post, ENDPOINT, content=self.wav, headers=WAV_HEADERS
            )
            try:
                self.assertTrue(entered.wait(3), "first inference did not start")
                self.assertEqual(client.get("/healthz").status_code, 200)
                self.assert_error(
                    client.post(ENDPOINT, content=self.wav, headers=WAV_HEADERS),
                    503,
                    "service_busy",
                )
                self.transcribe.assert_called_once()
            finally:
                release.set()
            response = first_request.result(timeout=3)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json(), EXPECTED)

    def test_timeout_holds_slot_until_worker_returns(self) -> None:
        entered = threading.Event()
        release = threading.Event()
        finished = threading.Event()

        def block_first_inference(_samples: np.ndarray) -> Transcript:
            if not entered.is_set():
                entered.set()
                if not release.wait(5):
                    raise RuntimeError("test did not release inference")
                finished.set()
            return self.transcript

        self.transcribe.side_effect = block_first_inference
        with self.client(inference_timeout_seconds=0.25) as client:
            try:
                self.assert_error(
                    client.post(ENDPOINT, content=self.wav, headers=WAV_HEADERS),
                    504,
                    "inference_timeout",
                )
                self.assertTrue(entered.wait(3), "timed out before test worker started")
                self.assertFalse(finished.is_set())
                self.assert_error(
                    client.post(ENDPOINT, content=self.wav, headers=WAV_HEADERS),
                    503,
                    "service_busy",
                )
                self.transcribe.assert_called_once()
            finally:
                release.set()
            self.assertTrue(finished.wait(3), "worker did not finish")

            # The thread can finish just before the event loop releases its slot.
            deadline = time.monotonic() + 3
            response = client.post(ENDPOINT, content=self.wav, headers=WAV_HEADERS)
            while response.status_code == 503 and time.monotonic() < deadline:
                response = client.post(ENDPOINT, content=self.wav, headers=WAV_HEADERS)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json(), EXPECTED)
            self.assertEqual(self.transcribe.call_count, 2)


if __name__ == "__main__":
    unittest.main()
