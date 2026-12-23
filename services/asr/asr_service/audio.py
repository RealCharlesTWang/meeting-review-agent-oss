"""Decode supported upload containers into bounded MOSS input samples."""

from collections.abc import Iterator
from itertools import chain
from typing import BinaryIO

import av
import numpy as np

SAMPLE_RATE = 16_000
DEMUXERS = {"wav": "wav", "mp3": "mp3", "m4a": "mov"}


class InvalidAudio(ValueError):
    """The body does not contain decodable audio in the declared format."""


class AudioTooLong(ValueError):
    """The decoded input exceeds the duration limit."""


def _decoded_frames(
    container: av.container.InputContainer, stream: av.audio.stream.AudioStream
) -> Iterator[av.AudioFrame]:
    for packet in container.demux(stream):
        if packet.is_corrupt:
            raise InvalidAudio("The audio contains a corrupt packet.")
        for frame in packet.decode():
            if frame.is_corrupt:
                raise InvalidAudio("The audio contains a corrupt frame.")
            yield frame


def decode_audio(source: BinaryIO, audio_format: str, max_seconds: float) -> np.ndarray:
    """Decode the first audio track into a mono float32 array at 16 kHz."""
    demuxer = DEMUXERS.get(audio_format)
    if demuxer is None:
        raise InvalidAudio("The declared audio format is unsupported.")

    max_samples = int(max_seconds * SAMPLE_RATE)
    chunks = []
    sample_count = 0
    try:
        with av.open(
            source,
            mode="r",
            format=demuxer,
            container_options={"protocol_whitelist": "none"},
        ) as container:
            if not container.streams.audio:
                raise InvalidAudio("The upload contains no audio track.")
            stream = container.streams.audio[0]
            resampler = av.AudioResampler(format="flt", layout="mono", rate=SAMPLE_RATE)
            for frame in chain(_decoded_frames(container, stream), (None,)):
                for mono in resampler.resample(frame):
                    sample_count += mono.samples
                    if sample_count > max_samples:
                        raise AudioTooLong("The decoded audio exceeds the duration limit.")
                    chunks.append(mono.to_ndarray().reshape(-1))
    except (InvalidAudio, AudioTooLong):
        raise
    except (av.FFmpegError, ValueError) as error:
        raise InvalidAudio("The upload could not be decoded as the declared audio format.") from error

    if not sample_count:
        raise InvalidAudio("The upload contains no audio samples.")
    samples = np.concatenate(chunks)
    if not np.isfinite(samples).all():
        raise InvalidAudio("The audio contains non-finite samples.")
    return samples
