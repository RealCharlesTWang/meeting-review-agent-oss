"""Generate a labeled Mandarin smoke fixture with three built-in macOS voices."""

import argparse
import json
import math
import struct
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

SAMPLE_RATE = 16_000
SAMPLE_BYTES = 2

VOICES = {
    "S01": ("Tingting", 176),
    "S02": ("Grandpa (Chinese (China mainland))", 164),
    "S03": ("Meijia", 181),
}

# Each pause follows its turn. The last pause is trailing silence.
DIALOGUE = [
    ("S01", "我们先确认下周的演示安排。", 0.45),
    ("S02", "会议室已经订好了，就在周三下午。", 0.31),
    ("S03", "我会准备产品介绍和一页流程图。", 0.46),
    ("S01", "请先把流程图发给我，我来检查。", 0.29),
    ("S03", "可以，我周二中午之前发给你。", 0.38),
    ("S02", "设备这边还要检查投影和麦克风。", 0.54),
    ("S01", "那就请你明天下午去会议室试一下。", 0.39),
    ("S02", "没问题，如果有故障我会提前报修。", 0.29),
    ("S03", "演示的时候，我需要一份脱敏的样例数据。", 0.62),
    ("S01", "我今天下班之前把样例放到共享目录。", 0.41),
    ("S02", "最后我们留十分钟，回答大家的问题。", 0.34),
    ("S03", "好的，我会把这个安排加到议程里。", 0.48),
]


def silence(seconds: float) -> bytes:
    return bytes(round(seconds * SAMPLE_RATE) * SAMPLE_BYTES)


def trim_silence(pcm: bytes) -> bytes:
    samples = tuple(item[0] for item in struct.iter_unpack("<h", pcm))
    frame_size = SAMPLE_RATE // 100
    threshold = 32768 * 10 ** (-45 / 20)
    active_frames = []
    for start in range(0, len(samples), frame_size):
        frame = samples[start : start + frame_size]
        rms = math.sqrt(sum(sample * sample for sample in frame) / len(frame))
        if rms >= threshold:
            active_frames.append(start)
    if not active_frames:
        raise ValueError("TTS returned no audible speech")
    start = max(0, active_frames[0] - 2 * frame_size)
    stop = min(len(samples), active_frames[-1] + 3 * frame_size)
    return pcm[start * SAMPLE_BYTES : stop * SAMPLE_BYTES]


def render(speaker: str, text: str, target: Path) -> bytes:
    voice, rate = VOICES[speaker]
    source = target.with_suffix(".aiff")
    converted = target.with_suffix(".wav")
    subprocess.run(
        ["/usr/bin/say", "-v", voice, "-r", str(rate), "-o", str(source), text],
        check=True,
        timeout=30,
    )
    subprocess.run(
        [
            "/usr/bin/afconvert", "-f", "WAVE", "-d", "LEI16@16000",
            "-c", "1", str(source), str(converted),
        ],
        check=True,
        timeout=30,
    )
    with wave.open(str(converted), "rb") as audio:
        audio_format = (audio.getframerate(), audio.getnchannels(), audio.getsampwidth())
        if audio_format != (SAMPLE_RATE, 1, SAMPLE_BYTES):
            raise ValueError(f"Unexpected converted audio format: {audio_format}")
        return trim_silence(audio.readframes(audio.getnframes()))


def write_fixture(out_dir: Path) -> None:
    wav_path = out_dir / "smoke.wav"
    reference_path = out_dir / "smoke.reference.json"
    for path in (wav_path, reference_path):
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"Refusing to overwrite {path}")

    out_dir.mkdir(parents=True, exist_ok=True)
    audio = bytearray(silence(0.53))
    segments = []
    with tempfile.TemporaryDirectory(dir=out_dir) as directory:
        for index, (speaker, text, pause) in enumerate(DIALOGUE, start=1):
            start = len(audio) / (SAMPLE_BYTES * SAMPLE_RATE)
            audio.extend(render(speaker, text, Path(directory) / f"turn-{index}"))
            end = len(audio) / (SAMPLE_BYTES * SAMPLE_RATE)
            segments.append(
                {"speaker": speaker, "start": round(start, 6), "end": round(end, 6), "text": text}
            )
            audio.extend(silence(pause))

    duration = len(audio) / (SAMPLE_BYTES * SAMPLE_RATE)
    if not 30 <= duration <= 60:
        raise ValueError(f"Expected 30–60 seconds, got {duration:.3f}")
    with wav_path.open("xb") as file, wave.open(file, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(SAMPLE_BYTES)
        output.setframerate(SAMPLE_RATE)
        output.writeframes(audio)
    with reference_path.open("x", encoding="utf-8") as reference:
        json.dump({"segments": segments}, reference, ensure_ascii=False, indent=2)
        reference.write("\n")

    print(f"Wrote {duration:.3f} s, {len(segments)} turns, {len(VOICES)} speakers to {out_dir}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Voice editions vary across macOS installations and may change audio or timestamps.",
    )
    parser.add_argument("--out-dir", required=True, type=Path, help="Directory for the WAV and JSON")
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("This fixture requires macOS say and afconvert.")
    try:
        write_fixture(args.out_dir)
    except (OSError, ValueError, subprocess.SubprocessError, wave.Error) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
