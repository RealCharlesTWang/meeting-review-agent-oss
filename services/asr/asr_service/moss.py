"""MOSS MLX inference and normalization to the ASR service contract."""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import TYPE_CHECKING

from .audio import SAMPLE_RATE
from .schemas import Segment, Transcript

if TYPE_CHECKING:
    from numpy import ndarray
    from moss_transcribe_diarize.mlx.model import MlxMossTranscribeDiarize


TIMESTAMP_TOLERANCE_SECONDS = 0.05
_TIMESTAMP = r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
_SEGMENT_HEADER = re.compile(rf"\[{_TIMESTAMP}\]\s*\[S[0-9]+\]")
_SEGMENT_END = re.compile(rf"\[({_TIMESTAMP})\]\Z")


class InvalidTranscript(RuntimeError):
    """The model did not produce a complete and valid transcript."""


class MossBackend:
    def __init__(self, model: MlxMossTranscribeDiarize, prompt: str, max_tokens: int):
        self._model = model
        self._prompt = prompt
        self._max_tokens = max_tokens

    @classmethod
    def load(cls, model_dir: Path, max_tokens: int) -> MossBackend:
        model_dir = model_dir.expanduser().resolve()
        weight_names = ("model.safetensors", "model-00000-of-00001.safetensors")
        if not (model_dir / "config.json").is_file() or not any(
            (model_dir / name).is_file() for name in weight_names
        ):
            raise ValueError("MOSS requires a local MLX checkpoint with config and weights")

        import mlx.core as mx
        from moss_transcribe_diarize.inference_utils import DEFAULT_PROMPT
        from moss_transcribe_diarize.mlx.model import load_model

        if not mx.is_available(mx.gpu):
            raise RuntimeError("MOSS requires an available Metal GPU")

        mx.set_default_device(mx.gpu)
        model = load_model(model_dir, strict=True)
        if model.sample_rate != SAMPLE_RATE:
            raise ValueError(f"MOSS checkpoint must use {SAMPLE_RATE} Hz audio")
        mx.synchronize(mx.gpu)
        return cls(model, DEFAULT_PROMPT, max_tokens)

    def transcribe(self, samples: ndarray) -> Transcript:
        import mlx.core as mx

        result = self._model.generate(
            samples,
            prompt=self._prompt,
            max_tokens=self._max_tokens,
            temperature=0.0,
        )
        mx.synchronize(mx.gpu)
        if result.generation_tokens >= self._max_tokens:
            raise InvalidTranscript("MOSS reached the transcript token limit")
        return normalize_transcript(result.text, len(samples) / SAMPLE_RATE)


def normalize_transcript(raw_text: str, duration_seconds: float) -> Transcript:
    """Validate MOSS segment framing and preserve timed speech and overlaps."""
    from moss_transcribe_diarize.transcript_parser import parse_transcript

    raw_text = raw_text.strip()
    if not raw_text:
        return Transcript(segments=[])

    # The upstream parser may recover from broken framing by skipping input.
    # Ensure every compact header has a complete segment before returning it.
    headers = list(_SEGMENT_HEADER.finditer(raw_text))
    parsed = parse_transcript(raw_text, skip_empty=False)
    if not headers or headers[0].start() != 0 or len(headers) != len(parsed):
        raise InvalidTranscript("MOSS returned an incomplete or malformed transcript")

    segments = []
    for index, (header, segment) in enumerate(zip(headers, parsed)):
        next_start = headers[index + 1].start() if index + 1 < len(headers) else len(raw_text)
        body = raw_text[header.end() : next_start].strip()
        end_marker = _SEGMENT_END.search(body)
        if (
            end_marker is None
            or float(end_marker[1]) != segment.end
            or body[: end_marker.start()].strip() != segment.text
        ):
            raise InvalidTranscript("MOSS returned an incomplete or malformed segment")

        if not segment.text:
            continue
        if (
            not math.isfinite(segment.start)
            or not math.isfinite(segment.end)
            or segment.start < 0
            or segment.end > duration_seconds + TIMESTAMP_TOLERANCE_SECONDS
        ):
            raise InvalidTranscript("MOSS returned a timestamp outside the audio")
        end = min(segment.end, duration_seconds)
        if end <= segment.start:
            raise InvalidTranscript("MOSS returned a segment without a positive duration")

        segments.append(
            Segment(
                speaker=f"S{int(segment.speaker[1:]):02d}",
                start=segment.start,
                end=end,
                text=segment.text,
            )
        )
    return Transcript(segments=sorted(segments, key=lambda segment: segment.start))
