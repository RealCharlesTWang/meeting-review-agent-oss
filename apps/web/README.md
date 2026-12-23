# Meeting Review Workbench

The Next.js workbench lets you upload recordings, follow processing, and revisit recordings, speaker-labeled transcripts, and review reports in the history. Clicking report evidence highlights the matching transcript segment and seeks to its start in the audio player. The workbench reloads the current status and results from the backend API when you refresh or reopen a recording link.

The interface defaults to English. Use the language switcher in the top bar to select English or Chinese. A browser cookie saves your choice across refreshes. Transcript text and report content appear in the language in which they were saved.

## Run locally

Follow the [backend setup guide](../../services/backend/README.md) to start Docker, apply the database migrations, and run the backend API and both workers. Start the [MOSS ASR service](../../services/asr/README.md). The transcription worker queues a review when an upload from the workbench finishes transcribing. The review worker reads its DeepSeek credentials from your local configuration.

Run the following commands from the repository root. Next.js requires Node.js 20.9 or later. [Next.js system requirements](https://nextjs.org/docs/app/getting-started/installation#system-requirements)

```sh
cd apps/web
npm ci
npm run dev -- --hostname 127.0.0.1 --port 3000
```

Open `http://127.0.0.1:3000`. The frontend proxies `/backend` to `http://127.0.0.1:8002` by default. Set `WEB_BACKEND_URL` to use a different backend address. The browser uploads recordings directly to presigned MinIO or S3 URLs, so it needs access to the storage endpoint.

## Verify the workflow

1. Choose a WAV, MP3, or M4A recording and start the upload and review.
2. Open the recording details to follow transcription and review progress. The backend saves each stage, so you can refresh and pick up where you left off.
3. Click an evidence timestamp in the report. Check that the matching transcript segment is highlighted and the player seeks to that segment.
4. Reopen the recording from history and check that its transcript and report load.
5. Switch to Chinese and refresh to verify that the workbench remembers the selection. Switch back to English and verify that the saved transcript and report content stay the same in both languages.
6. Confirm report deletion in the review panel and verify that the audio and transcript are still available. Then confirm recording deletion and verify that the recording disappears from history.

```sh
npm run typecheck
npm run build
```
