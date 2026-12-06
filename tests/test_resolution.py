import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from logic import ILLUSTRIOUS_RESOLUTIONS


class IllustriousResolutionTests(unittest.TestCase):
    def test_sizes_fit_sdxl_latents(self):
        for width, height in ILLUSTRIOUS_RESOLUTIONS.values():
            self.assertEqual((width % 64, height % 64), (0, 0))


if __name__ == "__main__":
    unittest.main()
