import json
import unittest
from unittest.mock import Mock
from uuid import uuid4

import httpx

from backend.analysis_worker import AnalysisWorker
from backend.config import Settings
from backend.deepseek import DeepSeekClient, DeepSeekError
from backend.review import TEMPLATE_VERSION, empty_report


_MESSAGES = [{"role": "system", "content": "仅输出 JSON"}]


class DeepSeekClientTests(unittest.TestCase):
    def _complete(self, handler) -> str:
        with httpx.Client(
            base_url="https://api.deepseek.test/v1",
            headers={"Authorization": "Bearer fixture-token"},
            transport=httpx.MockTransport(handler),
        ) as client:
            return DeepSeekClient(client, max_tokens=768).complete(
                model="deepseek-flash", messages=_MESSAGES
            )

    def test_sends_non_streaming_json_mode_request(self):
        content = '{"summary": null}'

        def handler(request):
            self.assertEqual(request.method, "POST")
            self.assertEqual(request.url.path, "/v1/chat/completions")
            self.assertEqual(request.headers["Authorization"], "Bearer fixture-token")
            self.assertEqual(
                json.loads(request.content),
                {
                    "model": "deepseek-flash",
                    "messages": _MESSAGES,
                    "response_format": {"type": "json_object"},
                    "thinking": {"type": "disabled"},
                    "max_tokens": 768,
                    "temperature": 0,
                    "stream": False,
                },
            )
            choice = {"finish_reason": "stop", "message": {"content": content}}
            return httpx.Response(200, json={"choices": [choice]})

        self.assertEqual(self._complete(handler), content)

    def test_retries_transient_statuses_and_honors_retry_after(self):
        for status, retryable in ((401, False), (402, False), (422, False), (429, True), (503, True)):
            with self.subTest(status=status), self.assertRaises(DeepSeekError) as raised:
                self._complete(lambda _: httpx.Response(status, headers={"Retry-After": "7"}))
            self.assertEqual(raised.exception.code, f"deepseek_http_{status}")
            self.assertEqual(raised.exception.retryable, retryable)
            self.assertEqual(raised.exception.retry_after_seconds, 7 if retryable else None)

    def test_rejects_blank_truncated_and_malformed_completions(self):
        for choices in (
            [],
            [{"finish_reason": "stop", "message": {"content": "   "}}],
            [{"finish_reason": "length", "message": {"content": "{}"}}],
            [{"finish_reason": "stop", "message": {"content": {}}}],
        ):
            with self.subTest(choices=choices), self.assertRaises(DeepSeekError) as raised:
                self._complete(lambda _: httpx.Response(200, json={"choices": choices}))
            self.assertEqual(raised.exception.code, "deepseek_invalid_output")
            self.assertTrue(raised.exception.retryable)

    def test_handles_provider_interruptions_without_reusing_partial_output(self):
        for reason, code, retryable in (
            ("insufficient_system_resource", "deepseek_unavailable", True),
            ("aborted", "deepseek_unavailable", True),
            ("content_filter", "deepseek_content_filtered", False),
        ):
            def handler(_):
                return httpx.Response(200, json={"choices": [{"finish_reason": reason}]})

            with self.subTest(reason=reason), self.assertRaises(DeepSeekError) as raised:
                self._complete(handler)
            self.assertEqual(raised.exception.code, code)
            self.assertEqual(raised.exception.retryable, retryable)

    def test_sanitizes_transport_failures(self):
        for failure, code in (
            (httpx.ReadTimeout, "deepseek_timeout"),
            (httpx.ConnectError, "deepseek_unavailable"),
        ):
            def handler(request):
                raise failure("upstream details", request=request)

            with self.subTest(code=code), self.assertRaises(DeepSeekError) as raised:
                self._complete(handler)
            self.assertEqual(str(raised.exception), code)
            self.assertTrue(raised.exception.retryable)


class AnalysisWorkerTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings()
        self.transcripts = Mock()
        self.jobs = Mock()
        self.job = {
            "id": uuid4(),
            "recording_id": uuid4(),
            "model": "deepseek-flash",
            "template_version": TEMPLATE_VERSION,
            "attempts": 1,
            "lease_token": uuid4(),
            "error_code": None,
        }

    def test_validates_provider_report_and_repairs_a_retry(self):
        segment_id = uuid4()
        self.transcripts.get_segments.return_value = [
            {"id": segment_id, "speaker": "S01", "start": 0, "end": 1, "text": "今天安排会后回访。"}
        ]
        next_lease = uuid4()
        self.jobs.claim.side_effect = [
            self.job,
            dict(self.job, attempts=2, lease_token=next_lease, error_code="analysis_invalid_report"),
        ]
        result = empty_report().model_dump(mode="json")
        result["summary"] = {"text": "讨论会后回访。", "evidence_segment_ids": [str(segment_id)]}
        invalid = dict(result, summary={"text": "无关联摘要", "evidence_segment_ids": [str(uuid4())]})
        requests = []

        def handler(request):
            body = json.loads(request.content)
            transcript = json.loads(body["messages"][1]["content"])["transcript"]
            self.assertEqual(transcript[0]["id"], str(segment_id))
            requests.append(body)
            content = invalid if len(requests) == 1 else result
            choice = {"finish_reason": "stop", "message": {"content": json.dumps(content)}}
            return httpx.Response(200, json={"choices": [choice]})

        with httpx.Client(
            base_url="https://api.deepseek.test", transport=httpx.MockTransport(handler)
        ) as client:
            worker = AnalysisWorker(
                self.settings, self.transcripts, self.jobs, DeepSeekClient(client, max_tokens=768)
            )
            self.assertTrue(worker.run_once())
            self.jobs.complete.assert_not_called()
            self.jobs.fail.assert_called_once_with(
                self.job["id"], self.job["lease_token"], "analysis_invalid_report",
                self.settings.retry_base_seconds,
            )
            self.assertTrue(worker.run_once())

        self.assertNotEqual(requests[0]["messages"][0], requests[1]["messages"][0])
        self.jobs.complete.assert_called_once_with(self.job["id"], next_lease, result)

    def test_empty_transcript_persists_empty_report_without_provider_call(self):
        self.jobs.claim.return_value = self.job
        self.transcripts.get_segments.return_value = []
        deepseek = Mock(spec=DeepSeekClient)
        worker = AnalysisWorker(self.settings, self.transcripts, self.jobs, deepseek)

        self.assertTrue(worker.run_once())

        deepseek.complete.assert_not_called()
        self.jobs.complete.assert_called_once_with(
            self.job["id"], self.job["lease_token"], empty_report().model_dump(mode="json")
        )


if __name__ == "__main__":
    unittest.main()
