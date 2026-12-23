import io
import unittest

import httpx

from backend.asr_client import AsrClient, AsrRequestError


class _Audio(io.BytesIO):
    def read(self, size: int = -1) -> bytes:
        if not 0 < size <= 256 * 1024:
            raise AssertionError("expected a bounded audio read")
        return super().read(size)


class AsrClientTests(unittest.TestCase):
    def test_streams_audio_with_pr2_headers_and_parses_segments(self):
        audio = b"audio sample" * (32 * 1024)
        segments = [{"speaker": "S01", "start": 0.0, "end": 0.5, "text": "你好"}]

        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.method, "POST")
            self.assertEqual(request.url.path, "/v1/transcriptions")
            self.assertEqual(request.headers["Content-Type"], "audio/wav")
            self.assertEqual(request.headers["Content-Length"], str(len(audio)))
            self.assertEqual(request.content, audio)
            return httpx.Response(200, json={"segments": segments})

        with httpx.Client(base_url="http://asr.test", transport=httpx.MockTransport(handler)) as client:
            result = AsrClient(client).transcribe(
                _Audio(audio), content_type="audio/wav", size_bytes=len(audio)
            )
        self.assertEqual(result, segments)

    def test_only_retries_transient_errors(self):
        cases = [
            (503, "service_busy", True, 5),
            (504, "inference_timeout", True, None),
            (422, "invalid_audio", False, None),
            (502, "invalid_model_output", False, None),
        ]
        for status, code, retryable, delay in cases:
            with self.subTest(status=status, code=code):
                headers = {"Retry-After": str(delay)} if delay is not None else {}
                response = httpx.Response(status, json={"error": {"code": code}}, headers=headers)
                transport = httpx.MockTransport(lambda request: response)
                with httpx.Client(base_url="http://asr.test", transport=transport) as client:
                    with self.assertRaises(AsrRequestError) as raised:
                        AsrClient(client).transcribe(_Audio(b"x"), content_type="audio/wav", size_bytes=1)
                self.assertEqual(raised.exception.code, f"asr_{code}")
                self.assertEqual(raised.exception.retryable, retryable)
                self.assertEqual(raised.exception.retry_after_seconds, delay)

    def test_rejects_invalid_success_body(self):
        response = httpx.Response(200, json={"segments": [{"text": "missing timestamps"}]})
        with httpx.Client(
            base_url="http://asr.test", transport=httpx.MockTransport(lambda request: response)
        ) as client:
            with self.assertRaises(AsrRequestError) as raised:
                AsrClient(client).transcribe(_Audio(b"x"), content_type="audio/wav", size_bytes=1)
        self.assertEqual(raised.exception.code, "asr_invalid_model_output")
        self.assertFalse(raised.exception.retryable)
