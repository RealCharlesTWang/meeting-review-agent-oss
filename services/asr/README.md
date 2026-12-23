# Standalone ASR Inference Service

This FastAPI service uses MOSS-Transcribe-Diarize 0.9B to transcribe WAV, MP3, and M4A recordings with speaker labels and timestamps. Inference runs on Apple Silicon with MLX. The service loads the model once when the process starts.

## Run locally

Run the following commands from the repository root on Apple Silicon with Python 3.13 and `uv`. If you already have the same model revision, set `ASR_MODEL_DIR` to that checkpoint directory.

```sh
uv --native-tls sync --project services/asr --locked --python 3.13
uv run --project services/asr --locked hf download vanch007/mlx-MOSS-Transcribe-Diarize-8bit \
  --revision 7210aef739be6b9e068fba9b1d60369ec053655b \
  --local-dir .local/models/moss-8bit

ASR_MODEL_DIR="$PWD/.local/models/moss-8bit" HF_HUB_OFFLINE=1 \
  uv run --project services/asr --locked uvicorn \
  --app-dir services/asr asr_service.app:create_app --factory \
  --host 127.0.0.1 --port 8001 --workers 1
```

Each process holds one copy of the model and handles one active transcription request at a time. The service runs with one Uvicorn worker by default to keep a single copy of the weights on the GPU.

## HTTP API

`GET /healthz` returns `200 {"status":"ok"}` once the model has loaded. This endpoint stays available during inference.

`POST /v1/transcriptions` takes raw audio bytes in the request body. Use `audio/wav` for WAV, `audio/mpeg` for MP3, and `audio/mp4` for M4A.

```sh
curl --fail-with-body http://127.0.0.1:8001/v1/transcriptions \
  -H 'Content-Type: audio/wav' \
  --data-binary @recording.wav
```

This example shows a transcript from a Chinese recording.

```json
{
  "segments": [
    {"speaker": "S01", "start": 0.47, "end": 3.22, "text": "我们先确认下周的演示安排。"},
    {"speaker": "S02", "start": 3.58, "end": 6.68, "text": "会议室已经定好了，就在周三下午。"}
  ]
}
```

Timestamps are in seconds and satisfy `0 <= start < end <= duration`. Segments are sorted by start time and can overlap. Speaker labels apply within a single recording. The service clips the last timestamp to the recording's duration if the model runs past it by at most 50 ms. The service can return an empty array when the model finds no speech. It returns an error for truncated or malformed model output.

### Error responses

```json
{"error": {"code": "invalid_audio", "message": "Audio could not be decoded"}}
```

| HTTP | Error code | Condition |
| --- | --- | --- |
| 400 | `invalid_content_length`, `upload_interrupted` | Invalid content length or interrupted upload |
| 408 | `upload_timeout` | Upload exceeded the time limit |
| 413 | `audio_too_large`, `audio_too_long` | Upload exceeded the byte limit or decoded audio exceeded the duration limit |
| 415 | `unsupported_media_type` | Unsupported media type or request body encoding |
| 422 | `invalid_audio` | Empty request body or audio could not be decoded |
| 500 | `inference_failed` | Internal service error |
| 502 | `invalid_model_output` | Invalid model output or generation reached the token limit |
| 503 | `service_busy` | Another request is active. The response includes `Retry-After`. |
| 504 | `inference_timeout` | Decoding and inference exceeded the time limit |

After a `504`, the model thread continues processing the original request. New transcription requests receive `503` until the thread finishes and releases the slot. The backend worker can use these error codes to decide when to wait or retry.

## Configuration

| Environment variable | Default | Description |
| --- | --- | --- |
| `ASR_MODEL_DIR` | Required | Directory containing the local MOSS MLX weights |
| `ASR_MAX_UPLOAD_BYTES` | `134217728` | Maximum raw request body size (128 MiB) |
| `ASR_MAX_AUDIO_SECONDS` | `1800` | Maximum duration calculated from the sample count after decoding to 16 kHz mono |
| `ASR_UPLOAD_TIMEOUT_SECONDS` | `60` | Maximum time to receive the request body |
| `ASR_INFERENCE_TIMEOUT_SECONDS` | `600` | Maximum wait from submitting the file to the model thread through decoding and inference |
| `ASR_MAX_TOKENS` | `16384` | Maximum generated tokens per recording |

## Tests

```sh
cd services/asr
uv run --locked python -m unittest discover -s tests -v
```

HTTP contract tests use a fake model and real audio containers to cover all three input formats, request limits, error responses, and recovery after a timeout. Model adapter tests verify transcript parsing and timestamp boundaries.
