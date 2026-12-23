import unittest

from score import minimum_assignment, parse_segments, score


def segment(speaker, start, end, text):
    return {"speaker": speaker, "start": start, "end": end, "text": text}


def scores(reference, hypothesis):
    return score(parse_segments(reference), parse_segments(hypothesis))


class ScoreTests(unittest.TestCase):
    def test_chinese_normalization_and_renamed_speakers(self):
        reference = {
            "segments": [
                segment("甲", 0.0, 1.25, "你好，ＡＢ！"),
                segment("乙", 1.25, 2.5, "我们开会。"),
            ]
        }
        hypothesis = [
            segment("S01", 1.25, 2.5, "我们开会"),
            segment("S02", 0, 1.25, "你好 ab"),
        ]
        result = scores(reference, hypothesis)
        self.assertEqual(result["cer"], 0)
        self.assertEqual(result["cpcer"], 0)
        self.assertEqual(result["der"], 0)

    def test_global_speaker_mapping_detects_mid_recording_label_swap(self):
        reference = [
            segment("甲", 0, 1, "你"),
            segment("乙", 1, 2, "好"),
            segment("甲", 2, 3, "开"),
            segment("乙", 3, 4, "会"),
        ]
        hypothesis = [
            segment("S02", 0, 1, "你"),
            segment("S01", 1, 2, "好"),
            segment("S01", 2, 3, "开"),
            segment("S02", 3, 4, "会"),
        ]
        result = scores(reference, hypothesis)
        self.assertEqual(result["cer"], 0)
        self.assertEqual(result["cpcer"], 0.5)
        self.assertEqual(result["der"], 0.5)

    def test_missing_and_extra_speakers(self):
        reference = [segment("甲", 0, 2, "你好"), segment("乙", 2, 3, "再见")]
        hypothesis = [
            segment("S01", 0, 2, "你好"),
            segment("S02", 3, 4, "啊"),
            segment("S03", 4, 5, "哦"),
        ]
        result = scores(reference, hypothesis)
        self.assertEqual(result["cpcer"], 0.75)
        self.assertEqual(result["der"], 1)
        self.assertEqual(
            result["diarization_seconds"],
            {"reference": 3, "hypothesis": 4, "missed": 1, "false_alarm": 2, "confusion": 0},
        )

    def test_overlap_counts_both_speakers_and_unions_same_speaker(self):
        reference = [
            segment("甲", 0, 2, "今天"),
            segment("甲", 0.5, 1, ""),
            segment("乙", 1, 3, "开会"),
        ]
        result = scores(reference, [segment("S01", 0, 3, "今天开会")])
        self.assertEqual(result["der"], 0.5)
        self.assertEqual(
            result["diarization_seconds"],
            {"reference": 4, "hypothesis": 3, "missed": 1, "false_alarm": 0, "confusion": 1},
        )

    def test_empty_reference_has_no_defined_rate(self):
        result = scores([], [segment("S01", 1, 2, "我")])
        self.assertIsNone(result["cer"])
        self.assertIsNone(result["cpcer"])
        self.assertIsNone(result["der"])
        self.assertEqual(result["text"]["cpcer_edits"], 1)
        self.assertEqual(result["diarization_seconds"]["false_alarm"], 1)

    def test_assignment_can_skip_lowest_cost_in_first_row(self):
        self.assertEqual(minimum_assignment([[1, 2], [1, 100]]), [1, 0])

    def test_rejects_invalid_times(self):
        for start, end in [(True, 1), (-1, 1), (1, 1), (0, float("inf"))]:
            with self.subTest(start=start, end=end):
                with self.assertRaises(ValueError):
                    parse_segments([segment("S01", start, end, "测试")])


if __name__ == "__main__":
    unittest.main()
