"""Upload a recording through the business API and check the persisted result."""

import argparse
import json
import time
from pathlib import Path

import httpx

CONTENT_TYPES = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4"}


def verify(audio: Path, backend_url: str, timeout_seconds: float) -> dict:
    with httpx.Client(base_url=backend_url, timeout=30) as api, httpx.Client(timeout=60) as s3:
        created = api.post(
            "/v1/recordings",
            json={
                "filename": audio.name,
                "content_type": CONTENT_TYPES[audio.suffix.lower()],
                "size_bytes": audio.stat().st_size,
            },
        ).raise_for_status().json()
        recording_id = created["recording_id"]
        recording_path = f"/v1/recordings/{recording_id}"

        with audio.open("rb") as source:
            uploaded = s3.put(
                created["upload_url"],
                headers=created["upload_headers"],
                content=iter(lambda: source.read(128 * 1024), b""),
            )
        if not uploaded.is_success:
            raise RuntimeError(f"S3 upload returned HTTP {uploaded.status_code}")

        started = time.monotonic()
        job = api.post(f"{recording_path}/process").raise_for_status().json()
        repeated = api.post(f"{recording_path}/process").raise_for_status().json()
        if repeated["id"] != job["id"]:
            raise RuntimeError("Repeated submission created a different job")

        while True:
            detail = api.get(recording_path).raise_for_status().json()
            job = detail["job"]
            if job["status"] == "succeeded":
                break
            if job["status"] == "failed":
                raise RuntimeError(f"Transcription failed with {job['error_code']}")
            if time.monotonic() - started >= timeout_seconds:
                raise TimeoutError(f"Timed out waiting for recording {recording_id}")
            time.sleep(0.5)

        transcript = api.get(f"{recording_path}/transcript").raise_for_status().json()
        if transcript["recording_id"] != recording_id:
            raise RuntimeError("Transcript returned for a different recording")
        segments = transcript["segments"]
        if len({item["id"] for item in segments}) != len(segments) or any(
            item["position"] != index for index, item in enumerate(segments)
        ):
            raise RuntimeError("Transcript segments must have unique IDs and ordered positions")
        if api.get(f"{recording_path}/transcript").raise_for_status().json() != transcript:
            raise RuntimeError("Repeated query returned a different transcript")

    return {
        "recording_id": recording_id,
        "job_id": job["id"],
        "attempts": job["attempts"],
        "segments": len(segments),
        "speakers": len({segment["speaker"] for segment in segments}),
        "elapsed_seconds": round(time.monotonic() - started, 2),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audio", type=Path)
    parser.add_argument("--backend-url", default="http://127.0.0.1:8002")
    parser.add_argument("--timeout-seconds", type=float, default=120)
    args = parser.parse_args()
    if not args.audio.is_file() or args.audio.suffix.lower() not in CONTENT_TYPES:
        parser.error("Provide an existing WAV, MP3 or M4A file")
    print(json.dumps(verify(args.audio, args.backend_url, args.timeout_seconds), indent=2))


if __name__ == "__main__":
    main()
