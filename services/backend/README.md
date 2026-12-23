# Recording API and Background Workers

Recordings upload directly to S3-compatible storage. The backend API verifies the uploaded object and queues a job in PostgreSQL. A separate worker claims the job, calls the [MOSS ASR service](../asr/README.md), and saves the speaker-labeled transcript with stable segment IDs in PostgreSQL.

## Run locally

For the complete stack, follow the [local quickstart](../../README.md#quickstart) from the repository root. The steps below run the backend components separately.

Run the following commands from the repository root. This setup uses Docker Desktop's `desktop-linux` context. PostgreSQL and MinIO listen locally on ports `15432` and `19000`, respectively, and store data in named Compose volumes.

```sh
docker --context desktop-linux compose -f services/backend/compose.yaml up -d --wait
docker --context desktop-linux compose -f services/backend/compose.yaml ps
uv --native-tls sync --project services/backend --locked --python 3.13
(cd services/backend && uv run --locked python -m backend.bootstrap)
```

On the first startup, Compose builds the local MinIO image from the checksum-verified [upstream release package](https://github.com/minio/minio/releases/tag/RELEASE.2025-09-07T16-13-09Z). To use a compatible image already imported into Docker, set `MEETING_REVIEW_MINIO_IMAGE` to its local tag.

Follow the [ASR service setup guide](../asr/README.md) to start MOSS on your Mac. The default port is `8001`. From the repository root, run each of the following commands in a separate terminal.

```sh
uv run --project services/backend --locked uvicorn \
  --app-dir services/backend backend.app:create_app --factory \
  --host 127.0.0.1 --port 8002
```

```sh
cd services/backend
uv run --locked python -m backend.worker
```

## Upload and retrieve recordings

| Endpoint | Behavior |
| --- | --- |
| `POST /v1/recordings` | Takes `filename`, `content_type`, and `size_bytes`. Returns the recording ID, a presigned `upload_url`, and `upload_headers`. |
| `POST /v1/recordings/{id}/process` | Checks the size and media type of the S3 object, then returns `202` and the job. Repeat requests reuse the same job. |
| `GET /v1/recordings/{id}` | Returns recording metadata, job status, attempt count, and the most recent error code. |
| `GET /v1/recordings/{id}/audio` | Checks the recording object and returns a `307` redirect to a short-lived S3 playback URL. The player can seek using range requests. |
| `GET /v1/recordings/{id}/transcript` | Returns the saved transcript. Each segment has `id`, `position`, `speaker`, `start`, `end`, and `text`. Timestamps are in seconds. |
| `GET /v1/recordings?limit=20&offset=0` | Lists recordings and their job statuses, newest first. |

After creating the recording, send the raw file bytes to `upload_url` in a `PUT` request with the returned upload headers. The browser sets the `Content-Length` for the file body. Use `audio/wav` for WAV, `audio/mpeg` for MP3, and `audio/mp4` for M4A. The upload URL binds the declared size and media type, and a conditional write prevents overwriting the same object. [S3 conditional writes](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html)

After uploading, call `process` and poll the recording details. A successful job progresses through `queued → running → succeeded`. Retryable errors return the job to `queued` after a delay. Permanent errors and exhausted attempts set it to `failed`. If a worker stops, another worker can reclaim the job after its lease expires. Saving transcript segments and marking the job as succeeded happen in one transaction and require a valid lease. [PostgreSQL row locking](https://www.postgresql.org/docs/16/sql-select.html#SQL-FOR-UPDATE-SHARE)

The following command verifies the workflow by uploading a recording, submitting the same job twice, waiting for completion, and querying the transcript twice. It prints the recording ID, job ID, segment count, and elapsed processing time.

```sh
uv run --project services/backend --locked python services/backend/verify_recording.py /path/recording.wav
```

## DeepSeek review

For an existing local database, rerun `backend.bootstrap` to apply the review migration. Add `BACKEND_DEEPSEEK_API_KEY` to the local, Git-ignored file `services/backend/.env.deepseek`, then start the review worker in a separate terminal. You can also supply credentials using the `DEEPSEEK_API_KEY` environment variable.

```sh
cd services/backend
uv run --locked --env-file .env.deepseek python -m backend.analysis_worker
```

After transcription succeeds, submit a review to `POST /v1/recordings/{id}/analysis`. The response includes `202` and the job details. This also works for existing transcripts. Repeat submissions reuse the job for that transcript. Query `GET /v1/recordings/{id}/analysis` for its status. A successful response includes `job` and `report`.

To queue a review automatically after transcription, call `POST /v1/recordings/{id}/process?analyze=true`. The transcription worker creates the review job in the same transaction that saves the transcript. The same endpoint can also queue a review for a recording that has already been transcribed.

```sh
recording_id='replace-with-an-existing-recording-uuid'
curl --fail-with-body -X POST "http://127.0.0.1:8002/v1/recordings/$recording_id/analysis"
curl --fail-with-body "http://127.0.0.1:8002/v1/recordings/$recording_id/analysis"
```

`report.result` includes `summary`, `topics`, `decisions`, `action_items`, `risks`, and `business_tags`. Each populated entry includes `evidence_segment_ids` that reference segment IDs returned by the transcript endpoint for the same recording. Decisions are marked proposed, confirmed, rejected, or pending. For action items, missing owners and due dates are `null`. Explicitly stated deadlines retain their original wording.

Each report stores the transcription job ID, template version `meeting-review-zh-v1`, and model ID. The first template supplies seven general business tags covering requirements, progress, scheduling, collaboration, delivery, risks, and resources. The review worker sends the saved transcript to DeepSeek and validates the JSON structure, fields, and segment references before saving the report. It retries temporary failures and invalid responses up to the configured limit using the same transcript. [DeepSeek JSON output](https://api-docs.deepseek.com/guides/json_mode/)

## Delete recordings or reports

| Endpoint | Behavior |
| --- | --- |
| `DELETE /v1/recordings/{id}` | Deletes the recording, transcript, transcription job, review job, and report from PostgreSQL and removes the source audio from MinIO. Returns `204` when cleanup finishes, or `202` when database deletion has finished and object cleanup is pending retry. |
| `DELETE /v1/recordings/{id}/analysis` | Deletes the review job and report while preserving the audio and transcript. Returns `204`. To generate another report, explicitly submit a new review. |

Deleting a recording or report invalidates the associated jobs' leases, preventing in-flight workers from writing results. Recording deletion and queuing object cleanup happen in the same database transaction. The transcription worker retries cleanup if MinIO is temporarily unavailable. It checks the object again after the signed upload URL expires to remove any late upload. Local MinIO uses a recordings bucket with versioning disabled. [S3 object deletion](https://docs.aws.amazon.com/AmazonS3/latest/API/API_DeleteObject.html)

## Configuration

Prefix these environment variables with `BACKEND_`.

| Suffix | Default |
| --- | --- |
| `DATABASE_URL` | `postgresql://meeting_review:meeting_review_dev@127.0.0.1:15432/meeting_review` |
| `S3_ENDPOINT_URL` | `http://127.0.0.1:19000` |
| `S3_REGION` | `us-east-1` |
| `S3_ACCESS_KEY` | `meeting-review-dev` |
| `S3_SECRET_KEY` | `meeting-review-dev-secret` |
| `S3_BUCKET` | `meeting-review-audio` |
| `ASR_BASE_URL` | `http://127.0.0.1:8001` |
| `MAX_UPLOAD_BYTES` | `134217728` (128 MiB) |
| `UPLOAD_EXPIRES_SECONDS` | `900` |
| `ASR_TIMEOUT_SECONDS` | `660` |
| `LEASE_SECONDS` | `900` |
| `MAX_ATTEMPTS` | `3` |
| `POLL_SECONDS` | `1` |
| `RETRY_BASE_SECONDS` | `5` |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` |
| `DEEPSEEK_API_KEY` | Required for the review worker |
| `DEEPSEEK_MODEL` | `deepseek-flash` |
| `DEEPSEEK_TIMEOUT_SECONDS` | `90` |
| `DEEPSEEK_MAX_TOKENS` | `4096` |
| `ANALYSIS_LEASE_SECONDS` | `180` |

## Tests

```sh
cd services/backend
BACKEND_TEST_DATABASE_URL=postgresql://meeting_review:meeting_review_dev@127.0.0.1:15432/meeting_review \
  uv run --locked python -m unittest discover -s tests -v
```

Database tests use isolated temporary schemas to verify concurrent jobs, expired leases, retries, and transaction rollbacks. ASR and DeepSeek client tests cover request formatting and error classification. Review tests validate the report structure and evidence references.
