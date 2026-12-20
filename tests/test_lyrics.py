import sys
import unittest
from pathlib import Path

sys.path.insert(
    0,
    str(
        Path(__file__).resolve().parents[1]
        / "plugins/beat-montage/skills/beat-montage/scripts"
    ),
)
from lyrics import reconcile


class CaptionTests(unittest.TestCase):
    def test_consensus_and_drift(self):
        cues, flags = reconcile(
            [[0, 10, "BLUE"]],
            [[[5, 15, "BLEW", 0.9]], [[6, 15, "BLEW", 0.8]], [[0, 10, "BLUE", 0.7]]],
            30,
        )
        self.assertEqual(cues, [[6, 15, "BLEW"]])
        self.assertFalse(flags)

    def test_edited_timeline(self):
        draft = [[0, 10, "BLUE"]]
        cues, flags = reconcile(draft, [[[0, 10, "BLEW", 0.99]]] * 3, 30, reviewed=True)
        self.assertEqual(cues, draft)
        self.assertTrue(flags)

    def test_filtered_reading(self):
        cues, flags = reconcile(
            [[0, 10, "TECHS"]],
            [
                [[0, 10, "TECHS", 0.5]],
                [[0, 10, "TEXTED", 0.48]],
                [[0, 10, "TEXTS", 0.87]],
            ],
            30,
        )
        self.assertEqual(cues[0][2], "TEXTS")
        self.assertTrue(flags)

    def test_repeated_words(self):
        cues, _ = reconcile(
            [[None, None, "GO"]] * 2,
            [[[0, 5, "GO", 0.95], [25, 30, "GO", 0.95]]] * 3,
            30,
            supplied=True,
        )
        self.assertEqual(cues, [[0, 5, "GO"], [25, 30, "GO"]])

    def test_written_lyrics(self):
        cues, flags = reconcile(
            [[None, None, "BLUE"]], [[[1, 7, "BLEW", 0.9]]] * 3, 30, supplied=True
        )
        self.assertEqual(cues, [[1, 7, "BLUE"]])
        self.assertTrue(flags)

    def test_invalid_review(self):
        with self.assertRaises(ValueError):
            reconcile([[2, 3, "A"], [2, 4, "B"]], [], 30, reviewed=True)
