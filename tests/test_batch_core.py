import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from game_image_helper.batch import process_file, save_new_png
from game_image_helper.processing import Options, Result


class BatchTests(unittest.TestCase):
    def test_output_collision_preserves_existing_files(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "game.jpg"
            existing = Path(directory) / "game-processed.png"
            existing.write_bytes(b"keep")
            output = save_new_png(Image.new("RGBA", (2, 2)), source)
            self.assertEqual(output.name, "game-processed-1.png")
            self.assertEqual(existing.read_bytes(), b"keep")

    def test_failures_are_reported_and_do_not_block_later_files(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "game.png"
            Image.new("RGB", (5, 5)).save(source)
            failed = process_file(Path(directory) / "missing.png", Options())
            with patch("game_image_helper.batch.process_image", return_value=Result(Image.new("RGBA", (5, 5)))):
                success = process_file(source, Options())
            self.assertIsNotNone(failed.error)
            self.assertTrue(success.output.is_file())


if __name__ == "__main__":
    unittest.main()
