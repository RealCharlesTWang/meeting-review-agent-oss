"""Extract a local AISHELL-4 clip and its text/speaker/time reference."""

import argparse
import json
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory

import soundfile as sf


TIER = re.compile(r"^    item \[\d+\]:", re.M)
INTERVAL = re.compile(
    r'^        intervals \[\d+\]:\s*'
    r'xmin\s*=\s*(\S+)\s*xmax\s*=\s*(\S+)\s*text\s*=\s*"((?:[^"]|"")*)"',
    re.M,
)


def clip_segments(textgrid, start, end, rate):
    segments = []
    for tier in TIER.split(textgrid.read_text(encoding="utf-8-sig"))[1:]:
        name = re.search(r'^        name = "([^"]+)"', tier, re.M)
        if not name:
            raise ValueError("Missing speaker name in TextGrid tier")
        speaker = name.group(1)
        for xmin, xmax, raw_text in INTERVAL.findall(tier):
            text = re.sub(r"<[^>\n]*>", "", raw_text).replace('""', '"').strip()
            if not any(character.isalnum() for character in text):
                continue
            first, last = round(float(xmin) * rate), round(float(xmax) * rate)
            if last <= first or last <= start or first >= end:
                continue
            if first < start or last > end:
                raise ValueError("Choose clip boundaries that leave lexical intervals intact")
            segments.append({
                "speaker": speaker,
                "start": (first - start) / rate,
                "end": (last - start) / rate,
                "text": text,
            })
    if not segments:
        raise ValueError("No lexical intervals found for the requested clip")
    return sorted(segments, key=lambda segment: (segment["start"], segment["end"], segment["speaker"]))


def write_clip(audio, output, start, end, channel):
    with sf.SoundFile(output, "w", audio.samplerate, 1, "PCM_16") as clip:
        position = 0
        while position < end:
            block = audio.read(min(65536, end - position), dtype="int16", always_2d=True)
            if not len(block):
                raise ValueError("Audio ended before the requested clip end")
            if position + len(block) > start:
                clip.write(block[max(0, start - position):, channel])
            position += len(block)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audio", type=Path, help="Local 16 kHz AISHELL-4 WAV or FLAC")
    parser.add_argument("textgrid", type=Path)
    parser.add_argument("output", type=Path, help="Output filename prefix for .wav and .json")
    parser.add_argument("--start", type=float, default=0.0, help="Clip start in seconds")
    parser.add_argument("--end", type=float, required=True, help="Clip end in seconds")
    parser.add_argument("--channel", type=int, default=0, help="Zero-based microphone channel")
    args = parser.parse_args()

    output_wav = args.output.parent / f"{args.output.name}.wav"
    output_json = args.output.parent / f"{args.output.name}.json"
    if output_wav.resolve() == args.audio.resolve():
        parser.error("Output WAV must differ from the input")
    if not all(map(math.isfinite, (args.start, args.end))) or not 0 <= args.start < args.end:
        parser.error("Provide finite offsets with 0 <= start < end")
    try:
        with sf.SoundFile(args.audio) as audio:
            rate = audio.samplerate
            if rate != 16000 or not 0 <= args.channel < audio.channels:
                raise ValueError("Expected 16 kHz audio and a valid zero-based channel")
            start, end = round(args.start * rate), round(args.end * rate)
            if not start < end <= audio.frames:
                raise ValueError("Clip must span at least one sample and fit within the source audio")
            reference = {
                "segments": clip_segments(args.textgrid, start, end, rate),
                "source": {
                    "audio": args.audio.name,
                    "textgrid": args.textgrid.name,
                    "start": start / rate,
                    "end": end / rate,
                    "channel": args.channel,
                },
            }
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=args.output.parent) as temporary:
                staged_wav = Path(temporary) / "clip.wav"
                staged_json = Path(temporary) / "clip.json"
                write_clip(audio, staged_wav, start, end, args.channel)
                staged_json.write_text(json.dumps(reference, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                staged_wav.replace(output_wav)
                staged_json.replace(output_json)
    except (OSError, RuntimeError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
