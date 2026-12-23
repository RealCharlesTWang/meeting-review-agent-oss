"""Run the pinned MOSS MLX model once on a PCM WAV and save local evidence."""

from __future__ import annotations

import argparse
import json
import resource
import time
import wave
from importlib.metadata import version
from pathlib import Path


def write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audio", type=Path, help="PCM WAV input")
    parser.add_argument("--model", type=Path, required=True, help="Local MLX checkpoint directory")
    parser.add_argument("--out-dir", type=Path, required=True, help="A new directory for run outputs")
    parser.add_argument("--max-tokens", type=int, default=2048, help="Maximum generated tokens")
    args = parser.parse_args()
    if args.max_tokens < 1:
        parser.error("--max-tokens must be positive")
    if not (args.model / "config.json").is_file():
        parser.error("--model must contain a local checkpoint with config.json")

    try:
        with wave.open(str(args.audio), "rb") as audio:
            duration = audio.getnframes() / audio.getframerate()
        if not duration:
            parser.error("audio is empty")
        args.out_dir.mkdir(parents=True, exist_ok=False)
    except (OSError, EOFError, wave.Error) as error:
        parser.error(str(error))

    import mlx.core as mx
    from moss_transcribe_diarize.inference_utils import DEFAULT_PROMPT
    from moss_transcribe_diarize.mlx.model import load_model
    from moss_transcribe_diarize.subtitle import subtitle_segments_from_transcript

    mx.set_default_device(mx.gpu)
    mx.reset_peak_memory()
    load_started = time.perf_counter()
    model = load_model(args.model.resolve(), strict=True)
    mx.synchronize()
    load_seconds = time.perf_counter() - load_started

    inference_started = time.perf_counter()
    result = model.generate(
        args.audio.resolve(),
        prompt=DEFAULT_PROMPT,
        max_tokens=args.max_tokens,
        temperature=0.0,
    )
    mx.synchronize()
    inference_seconds = time.perf_counter() - inference_started
    mlx_peak_bytes = mx.get_peak_memory()
    peak_rss_bytes = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss

    segments = subtitle_segments_from_transcript(result.text, postprocess=False)
    transcript = {
        "segments": [
            {"speaker": segment.speaker, "start": segment.start, "end": segment.end, "text": segment.text}
            for segment in segments
        ]
    }
    summary = {
        "audio": args.audio.name,
        "model_dir": args.model.name,
        "mlx_version": version("mlx"),
        "audio_seconds": duration,
        "model_load_seconds": load_seconds,
        "inference_seconds": inference_seconds,
        "inference_rtf": inference_seconds / duration,
        "process_peak_rss_bytes": peak_rss_bytes,
        "mlx_peak_bytes": mlx_peak_bytes,
        "segments": len(segments),
        "speakers": len({segment.speaker for segment in segments}),
        "segments_outside_audio": sum(
            segment.start < 0 or segment.end > duration for segment in segments
        ),
        "segments_nonpositive_duration": sum(segment.end <= segment.start for segment in segments),
        "generated_tokens": result.generation_tokens,
        "max_tokens": args.max_tokens,
        "token_limit_reached": result.generation_tokens >= args.max_tokens,
    }
    (args.out_dir / "raw_transcript.txt").write_text(result.text + "\n", encoding="utf-8")
    write_json(args.out_dir / "segments.json", transcript)
    write_json(args.out_dir / "run.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if summary["segments_nonpositive_duration"]:
        parser.exit(1, "Invalid timestamps were saved for analysis. Scoring requires positive intervals.\n")


if __name__ == "__main__":
    main()
