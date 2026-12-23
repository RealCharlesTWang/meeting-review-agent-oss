import unittest

from asr_service.moss import InvalidTranscript, normalize_transcript


class MossTranscriptTests(unittest.TestCase):
    def test_sorts_segments_and_keeps_overlapping_speakers(self):
        result = normalize_transcript(
            "[1.0][S1]先确认安排。[2.0][0.5][S02]好的。[1.4]",
            duration_seconds=2.0,
        )

        self.assertEqual(
            result.model_dump(),
            {
                "segments": [
                    {"speaker": "S02", "start": 0.5, "end": 1.4, "text": "好的。"},
                    {"speaker": "S01", "start": 1.0, "end": 2.0, "text": "先确认安排。"},
                ]
            },
        )

    def test_clips_four_milliseconds_past_the_audio_end(self):
        duration = 1648.106
        result = normalize_transcript(
            "[1647.50][S01]谢谢。[1648.11]", duration_seconds=duration
        )

        self.assertEqual(result.segments[0].end, duration)

    def test_rejects_timestamps_outside_the_audio(self):
        for raw_text in ("[0][S01]你好。[2.06]", "[-0.1][S01]你好。[1.0]"):
            with self.subTest(raw_text=raw_text), self.assertRaises(InvalidTranscript):
                normalize_transcript(raw_text, duration_seconds=2.0)

    def test_rejects_malformed_or_truncated_transcripts(self):
        for raw_text in ("没有说话人标签", "[0][S01]你好。[1][1.5][S02]没说完"):
            with self.subTest(raw_text=raw_text), self.assertRaises(InvalidTranscript):
                normalize_transcript(raw_text, duration_seconds=2.0)

    def test_rejects_zero_length_speech(self):
        with self.assertRaises(InvalidTranscript):
            normalize_transcript("[1.0][S01]你好。[1.0]", duration_seconds=2.0)

    def test_allows_empty_or_valid_no_text_transcripts(self):
        for raw_text in ("", " \n ", "[0][S01][1.0]"):
            with self.subTest(raw_text=raw_text):
                self.assertEqual(
                    normalize_transcript(raw_text, duration_seconds=2.0).segments, []
                )
