from __future__ import annotations

import httpx


class DeepSeekError(RuntimeError):
    def __init__(
        self, code: str, *, retryable: bool, retry_after_seconds: int | None = None
    ) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable
        self.retry_after_seconds = retry_after_seconds


def _http_error(response: httpx.Response) -> DeepSeekError:
    status = response.status_code
    retryable = status in (408, 429) or 500 <= status < 600
    retry_after_seconds = None
    if retryable:
        try:
            retry_after = int(response.headers.get("Retry-After", ""))
            if retry_after >= 0:
                retry_after_seconds = retry_after
        except ValueError:
            pass
    return DeepSeekError(
        f"deepseek_http_{status}", retryable=retryable, retry_after_seconds=retry_after_seconds
    )


class DeepSeekClient:
    def __init__(self, client: httpx.Client, *, max_tokens: int) -> None:
        self._client = client
        self._max_tokens = max_tokens

    def complete(self, *, model: str, messages: list[dict[str, str]]) -> str:
        try:
            response = self._client.post(
                "chat/completions",
                json={
                    "model": model,
                    "messages": messages,
                    "response_format": {"type": "json_object"},
                    "thinking": {"type": "disabled"},
                    "max_tokens": self._max_tokens,
                    "temperature": 0,
                    "stream": False,
                },
            )
        except httpx.TimeoutException:
            raise DeepSeekError("deepseek_timeout", retryable=True) from None
        except httpx.RequestError:
            raise DeepSeekError("deepseek_unavailable", retryable=True) from None

        if response.status_code != 200:
            raise _http_error(response)
        try:
            choice = response.json()["choices"][0]
            reason = choice["finish_reason"]
        except (ValueError, KeyError, IndexError, TypeError):
            raise DeepSeekError("deepseek_invalid_output", retryable=True) from None

        if reason in ("insufficient_system_resource", "aborted"):
            raise DeepSeekError("deepseek_unavailable", retryable=True)
        if reason == "content_filter":
            raise DeepSeekError("deepseek_content_filtered", retryable=False)
        if reason != "stop":
            raise DeepSeekError("deepseek_invalid_output", retryable=True)
        try:
            content = choice["message"]["content"]
        except (KeyError, TypeError):
            raise DeepSeekError("deepseek_invalid_output", retryable=True) from None
        if not isinstance(content, str) or not content.strip():
            raise DeepSeekError("deepseek_invalid_output", retryable=True)
        return content
