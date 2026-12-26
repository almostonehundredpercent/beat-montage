import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] /
                       "plugins/beat-montage/skills/beat-montage/scripts"))
import lettering


class LetteringTests(unittest.TestCase):
    def test_local_catalog(self):
        with TemporaryDirectory() as folder:
            face = Path(folder) / "IMPACT.TTF"
            face.touch()
            catalog = lettering.fonts(folder)
            self.assertEqual(len(catalog), 6)
            self.assertEqual(catalog["condensed"], [face])
            self.assertEqual(sum(map(len, catalog.values())), 1)

    def test_entrances_land_and_preserve_sprite(self):
        sprite = np.zeros((40, 80, 4), np.uint8)
        sprite[5:35, 10:70] = 255
        original = sprite.copy()
        for kind in ("rise", "slide", "drift", "lift", "write", "track", "focus"):
            with self.subTest(kind=kind):
                first, x, y = lettering.animate(sprite, 0, 14, kind)
                self.assertTrue(x or y or not np.array_equal(first, original))
                final, x, y = lettering.animate(sprite, 13, 14, kind)
                self.assertEqual((x, y), (0, 0))
                np.testing.assert_array_equal(final, original)
                np.testing.assert_array_equal(sprite, original)

    def test_foreground_restores_subject(self):
        clean = np.full((90, 160, 3), 36, np.uint8)
        points = [(80, 40), (240, 40), (240, 140), (80, 140)]
        matte = lettering.polygon(clean.shape, points)
        result = lettering.foreground(clean + 100, clean, matte)
        np.testing.assert_array_equal(result[45, 80], clean[45, 80])
        np.testing.assert_array_equal(result[5, 5], clean[5, 5] + 100)

    def test_glass_finishes_and_empty_mask(self):
        frame = np.random.default_rng(7).integers(0, 256, (96, 160, 3), dtype=np.uint8)
        mask = np.zeros(frame.shape[:2], np.uint8)
        original = frame.copy()
        lettering.glass(frame, mask)
        np.testing.assert_array_equal(original, frame)
        mask[30:60, 45:110] = 255
        outputs = set()
        for finish in ("crystal", "frost", "outline", "prism"):
            result = frame.copy()
            lettering.glass(result, mask, finish=finish)
            np.testing.assert_array_equal(result[:10], original[:10])
            self.assertFalse(np.array_equal(result, original))
            outputs.add(result.tobytes())
        self.assertEqual(len(outputs), 4)
