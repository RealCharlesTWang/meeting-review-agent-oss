"""Score timestamped transcripts with CER, cpCER, and DER.

Normalize transcript text with Unicode NFKC and casefold, then drop whitespace
and punctuation. Other characters, including digits and symbols, are scored
literally. CER concatenates segments in start-time order. cpCER does the
same within each speaker and minimizes edit distance across speaker pairings,
with empty speaker tracks where the reference and hypothesis counts differ.

DER uses an independent optimal speaker mapping over the whole recording.
It scores overlap, uses a zero-second collar, and counts hypothesis speech
outside the reference as false alarm. Overlapping segments of the same
speaker contribute once to speaker time. Ratios use null when their
reference denominator is zero.
"""

import argparse
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
import json
import math
from pathlib import Path
import unicodedata


@dataclass(frozen=True, slots=True)
class Segment:
    speaker: str
    start: float
    end: float
    text: str


def parse_segments(payload: object) -> list[Segment]:
    entries = payload.get("segments") if isinstance(payload, dict) else payload
    if not isinstance(entries, list):
        raise ValueError("expected a segment list or an object with a segments list")

    segments = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise ValueError(f"segment {index} must be an object")
        speaker = entry.get("speaker")
        text = entry.get("text")
        if not isinstance(speaker, str) or not speaker.strip():
            raise ValueError(f"segment {index} must have a nonempty speaker ID")
        if not isinstance(text, str):
            raise ValueError(f"segment {index} must have text as a string")

        start = entry.get("start")
        end = entry.get("end")
        for label, timestamp in (("start", start), ("end", end)):
            if type(timestamp) not in (int, float) or not math.isfinite(timestamp):
                raise ValueError(f"segment {index} {label} must be finite seconds")
        if start < 0 or end <= start:
            raise ValueError(f"segment {index} must have 0 <= start < end")
        segments.append(Segment(speaker, float(start), float(end), text))
    return sorted(segments, key=lambda segment: segment.start)


def normalize(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text).casefold()
    return "".join(
        char
        for char in folded
        if not char.isspace() and not unicodedata.category(char).startswith("P")
    )


def edit_distance(left: str, right: str) -> int:
    """Use bit-vector Levenshtein distance, with one bit per pattern character."""
    if len(left) > len(right):
        left, right = right, left
    if not left:
        return len(right)

    masks: dict[str, int] = {}
    for index, char in enumerate(left):
        masks[char] = masks.get(char, 0) | (1 << index)

    positive = ~0
    negative = 0
    distance = len(left)
    top_bit = 1 << (len(left) - 1)
    for char in right:
        equal = masks.get(char, 0)
        vertical = equal | negative
        horizontal = (((equal & positive) + positive) ^ positive) | equal
        positive_step = negative | ~(horizontal | positive)
        negative_step = positive & horizontal
        distance += int(bool(positive_step & top_bit))
        distance -= int(bool(negative_step & top_bit))
        positive_step = (positive_step << 1) | 1
        negative_step <<= 1
        positive = negative_step | ~(vertical | positive_step)
        negative = positive_step & vertical
    return distance


def minimum_assignment(costs: Sequence[Sequence[int | float]]) -> list[int]:
    """Return the minimum-cost column for each row of a square matrix.

    The Hungarian algorithm uses an augmenting path and row/column potentials
    to find an exact bijection in cubic time. Index zero is the unmatched
    starting column during each augmentation.
    """
    size = len(costs)
    row_potential = [0.0] * (size + 1)
    column_potential = [0.0] * (size + 1)
    row_by_column = [0] * (size + 1)

    for row in range(1, size + 1):
        row_by_column[0] = row
        column = 0
        previous_column = [0] * (size + 1)
        min_cost = [math.inf] * (size + 1)
        visited = [False] * (size + 1)

        while True:
            visited[column] = True
            current_row = row_by_column[column]
            next_column = 0
            delta = math.inf
            for candidate in range(1, size + 1):
                if visited[candidate]:
                    continue
                reduced_cost = (
                    costs[current_row - 1][candidate - 1]
                    - row_potential[current_row]
                    - column_potential[candidate]
                )
                if reduced_cost < min_cost[candidate]:
                    min_cost[candidate] = reduced_cost
                    previous_column[candidate] = column
                if min_cost[candidate] < delta:
                    delta = min_cost[candidate]
                    next_column = candidate

            for candidate in range(size + 1):
                if visited[candidate]:
                    row_potential[row_by_column[candidate]] += delta
                    column_potential[candidate] -= delta
                else:
                    min_cost[candidate] -= delta

            column = next_column
            if row_by_column[column] == 0:
                break

        while column:
            previous = previous_column[column]
            row_by_column[column] = row_by_column[previous]
            column = previous

    assignment = [0] * size
    for column, row in enumerate(row_by_column[1:]):
        assignment[row - 1] = column
    return assignment


def speaker_tracks(segments: Sequence[Segment]) -> dict[str, str]:
    tracks: dict[str, list[str]] = {}
    for segment in segments:
        tracks.setdefault(segment.speaker, []).append(normalize(segment.text))
    return {speaker: "".join(parts) for speaker, parts in tracks.items()}


def permutation_edits(reference: list[str], hypothesis: list[str]) -> int:
    size = max(len(reference), len(hypothesis))
    reference = reference + [""] * (size - len(reference))
    hypothesis = hypothesis + [""] * (size - len(hypothesis))
    costs = [[edit_distance(left, right) for right in hypothesis] for left in reference]
    return sum(costs[row][column] for row, column in enumerate(minimum_assignment(costs)))


def diarization_times(
    reference: Sequence[Segment],
    hypothesis: Sequence[Segment],
    reference_speakers: Sequence[str],
    hypothesis_speakers: Sequence[str],
) -> dict[str, float]:
    events: dict[float, list[tuple[int, str, int]]] = {}
    for track, segments in enumerate((reference, hypothesis)):
        for segment in segments:
            events.setdefault(segment.start, []).append((track, segment.speaker, 1))
            events.setdefault(segment.end, []).append((track, segment.speaker, -1))

    active: tuple[Counter[str], Counter[str]] = (Counter(), Counter())
    overlaps: Counter[tuple[str, str]] = Counter()
    reference_seconds = 0.0
    hypothesis_seconds = 0.0
    missed_seconds = 0.0
    false_alarm_seconds = 0.0
    coactive_seconds = 0.0
    previous_time = 0.0

    for time in sorted(events):
        duration = time - previous_time
        active_ref, active_hyp = active
        reference_count = len(active_ref)
        hypothesis_count = len(active_hyp)
        reference_seconds += duration * reference_count
        hypothesis_seconds += duration * hypothesis_count
        missed_seconds += duration * max(0, reference_count - hypothesis_count)
        false_alarm_seconds += duration * max(0, hypothesis_count - reference_count)
        coactive_seconds += duration * min(reference_count, hypothesis_count)

        for ref_speaker in active_ref:
            for hyp_speaker in active_hyp:
                overlaps[ref_speaker, hyp_speaker] += duration

        for track, speaker, change in events[time]:
            active[track][speaker] += change
            if active[track][speaker] == 0:
                del active[track][speaker]
        previous_time = time

    size = max(len(reference_speakers), len(hypothesis_speakers))
    costs = [[0.0] * size for _ in range(size)]
    for row, ref_speaker in enumerate(reference_speakers):
        for column, hyp_speaker in enumerate(hypothesis_speakers):
            costs[row][column] = -overlaps[ref_speaker, hyp_speaker]

    matched_seconds = -sum(
        costs[row][column] for row, column in enumerate(minimum_assignment(costs))
    )
    return {
        "reference": reference_seconds,
        "hypothesis": hypothesis_seconds,
        "missed": missed_seconds,
        "false_alarm": false_alarm_seconds,
        "confusion": max(0.0, coactive_seconds - matched_seconds),
    }


def score(reference: list[Segment], hypothesis: list[Segment]) -> dict:
    reference_tracks = speaker_tracks(reference)
    hypothesis_tracks = speaker_tracks(hypothesis)
    ref_text = "".join(normalize(segment.text) for segment in reference)
    hyp_text = "".join(normalize(segment.text) for segment in hypothesis)
    cer_edits = edit_distance(ref_text, hyp_text)
    cpcer_edits = permutation_edits(
        list(reference_tracks.values()), list(hypothesis_tracks.values())
    )
    times = diarization_times(
        reference, hypothesis, list(reference_tracks), list(hypothesis_tracks)
    )
    der_errors = times["missed"] + times["false_alarm"] + times["confusion"]

    return {
        "cer": cer_edits / len(ref_text) if ref_text else None,
        "cpcer": cpcer_edits / len(ref_text) if ref_text else None,
        "der": der_errors / times["reference"] if times["reference"] else None,
        "reference_speakers": len(reference_tracks),
        "hypothesis_speakers": len(hypothesis_tracks),
        "reference_segments": len(reference),
        "hypothesis_segments": len(hypothesis),
        "text": {
            "reference_characters": len(ref_text),
            "hypothesis_characters": len(hyp_text),
            "cer_edits": cer_edits,
            "cpcer_edits": cpcer_edits,
        },
        "diarization_seconds": times,
    }


def read_segments(path: Path) -> list[Segment]:
    try:
        return parse_segments(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, OverflowError) as error:
        raise ValueError(f"{path}: {error}") from error


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("reference", type=Path, help="reference JSON")
    parser.add_argument("hypothesis", type=Path, help="hypothesis JSON")
    parser.add_argument("--output", type=Path, help="write score JSON to this path")
    args = parser.parse_args()

    try:
        result = score(read_segments(args.reference), read_segments(args.hypothesis))
        rendered = json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False)
        if args.output:
            args.output.write_text(rendered + "\n", encoding="utf-8")
        else:
            print(rendered)
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
