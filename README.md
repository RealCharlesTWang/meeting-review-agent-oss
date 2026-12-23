# Meeting Review Agent

Turn a recorded meeting into a speaker-labeled transcript and a review report you can check against the recording. Upload a WAV, MP3, or M4A file to follow the processing, read the report, and jump from any cited finding to what was said.

## Demo

[![Meeting Review Agent shows a timestamped transcript and a report with evidence links](docs/demo/preview.png)](docs/demo/meeting-review-agent-demo.mp4)

The 48-second demo follows a public Mandarin recording from upload through transcription, report generation, evidence playback, and reopening from history. The video has Chinese on-screen captions. [Watch or download the MP4](docs/demo/meeting-review-agent-demo.mp4)

## What it does

- Transcribes recorded conversations with anonymous speaker labels and segment timestamps using MOSS-Transcribe-Diarize.
- Generates a DeepSeek report with a summary, topics, decisions, action items, risks, and business tags. Findings link back to source transcript segments.
- Keeps the original audio, transcript, and report in a workbench with processing progress and history. Delete a report on its own or delete the recording and its related data.
- Offers English and Simplified Chinese interface controls. The bundled report template writes in Simplified Chinese, and both transcript and report text display as saved.

## Quickstart

Use an **Apple Silicon Mac** for the bundled MOSS inference service. Install `uv`, Node.js 20.9 or later, and Docker with Compose v2, and have `curl` available. You also need a DeepSeek API key for report generation. [Install uv](https://docs.astral.sh/uv/getting-started/installation/) · [Download Node.js](https://nodejs.org/en/download) · [Install Docker Desktop](https://docs.docker.com/desktop/setup/install/mac-install/) · [Get a DeepSeek key](https://platform.deepseek.com/)

```sh
git clone https://github.com/RealCharlesTWang/meeting-review-agent-oss.git
cd meeting-review-agent-oss
./scripts/local.sh setup
cp services/backend/.env.example services/backend/.env.deepseek
```

Setup installs the locked dependencies, builds the web app, and downloads the pinned MLX checkpoint (about 1.3 GB). Set `BACKEND_DEEPSEEK_API_KEY` in `services/backend/.env.deepseek`, which is ignored by Git. Start Docker, then launch the app.

```sh
./scripts/local.sh start
```

The launcher starts PostgreSQL and MinIO, initializes storage, then starts MOSS, the API, both workers, and the workbench. Docker builds the local MinIO image on first use. Once the launcher reports it is ready, open [http://127.0.0.1:3000](http://127.0.0.1:3000).

The launcher writes process logs to `.local/logs/`. Press Ctrl+C to stop the app processes. To stop the storage containers and keep their volumes, run `docker compose -f services/backend/compose.yaml stop` in the same Docker context.

## Review a recording

1. Select **Upload recording**, choose a WAV, MP3, or M4A file, and select **Upload and review**. The bundled setup accepts up to 128 MiB and 30 minutes per recording.
2. Wait for transcription and review to finish. Use the history to reopen a recording or refresh the page to check its progress.
3. Select a timestamp in the review report to highlight the cited transcript segment and seek the audio player to that moment.
4. Use the language switch in the top bar to change the interface. Use **Delete report** to keep the audio and transcript, or **Delete recording** to remove the entire entry.

## Architecture and data

The Next.js workbench uploads audio to MinIO through a presigned URL. The FastAPI backend tracks jobs in PostgreSQL. A transcription worker sends the recording to the MOSS service, and a separate review worker sends the timestamped transcript to DeepSeek. PostgreSQL stores both results. With the bundled local setup, the audio stays on your machine and the transcript is sent to DeepSeek for report generation.

The included configuration binds services to loopback and uses development storage credentials. It is intended for local use. The app has no sign-in or per-user access controls.

- [ASR setup and HTTP contract](services/asr/README.md)
- [Backend API, storage, workers, and configuration](services/backend/README.md)
- [Web setup and workflow verification](apps/web/README.md)
- [Local ASR proof of concept and benchmarks](experiments/moss-mlx/README.md)

## License

Project source uses the MIT License. The demo video and preview are distributed under CC BY-SA 4.0. The video includes an excerpt from AISHELL-4. [Project license](LICENSE) · [Demo attribution](docs/demo/NOTICE.md)
