import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image
from rapidocr.utils.output import RapidOCROutput

from game_image_helper.processing import Options, is_disc, model_session, orient_disc, orient_text, process_cutout, process_image, rotate_image, text_skew


def image_with_polygons(*polygons):
    pixels = np.zeros((220, 220, 4), dtype=np.uint8)
    for polygon in polygons:
        cv2.fillConvexPoly(pixels, np.array(polygon, dtype=np.int32), (220, 100, 40, 255))
    return Image.fromarray(pixels)


class ProcessingTests(unittest.TestCase):
    def test_packaged_model_uses_app_folder_even_with_existing_cache_override(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            model = root / "model-data" / "models" / "u2net" / "u2net.onnx"
            model.parent.mkdir(parents=True)
            model.touch()
            with patch.dict(os.environ, {"U2NET_HOME": "other", "REMBG_HOME": "other"}), \
                 patch("rembg.new_session") as create_session, \
                 patch("sys.frozen", True, create=True), patch("sys.executable", str(root / "app.exe")):
                try:
                    model_session.cache_clear()
                    model_session()
                    self.assertEqual(os.environ["REMBG_HOME"], str(root / "model-data"))
                    self.assertNotIn("U2NET_HOME", os.environ)
                    create_session.assert_called_once_with("u2net")
                finally:
                    model_session.cache_clear()

    def test_packaged_model_missing_reports_error_without_downloading(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch("rembg.new_session") as create_session, \
             patch("sys.frozen", True, create=True), \
             patch("sys.executable", str(Path(directory) / "app.exe")):
            model_session.cache_clear()
            with self.assertRaisesRegex(FileNotFoundError, "Bundled background model is missing"):
                model_session()
            create_session.assert_not_called()

    def test_multiple_subjects_are_retained(self):
        image = image_with_polygons(
            [(20, 20), (80, 20), (80, 80), (20, 80)],
            [(140, 120), (180, 120), (180, 160), (140, 160)],
        )
        result = process_cutout(image, Options(straighten=False))
        self.assertEqual(result.image.size, (165, 145))
        alpha = np.asarray(result.image)[:, :, 3]
        self.assertGreater(alpha[2, 2], 0)
        self.assertGreater(alpha[-3, -3], 0)

    def test_perspective_falls_back_for_multiple_subjects(self):
        image = image_with_polygons(
            [(20, 20), (80, 20), (80, 80), (20, 80)],
            [(140, 120), (180, 120), (180, 160), (140, 160)],
        )
        result = process_cutout(image, Options(perspective=True))
        self.assertEqual(result.image.size, (165, 145))
        self.assertIsNotNone(result.warning)

    def test_perspective_corrects_single_quad(self):
        image = image_with_polygons([(40, 25), (170, 45), (190, 180), (25, 190)])
        result = process_cutout(image, Options(perspective=True))
        self.assertIsNone(result.warning)
        alpha = np.asarray(result.image)[:, :, 3]
        self.assertGreater(np.count_nonzero(alpha > 127) / alpha.size, 0.95)

    def test_rotated_rectangle_is_straightened(self):
        for angle in (-35, 0, 35, 80):
            with self.subTest(angle=angle):
                points = cv2.boxPoints(((110, 110), (120, 45), angle)).astype(int)
                image = image_with_polygons(points)
                result = process_cutout(image, Options())
                self.assertGreater(max(result.image.size), 115)
                self.assertLessEqual(min(result.image.size), 54)
                self.assertGreater(np.count_nonzero(np.asarray(result.image)[:, :, 3] > 127), 5000)

    def test_empty_and_overtrimmed_images_fail(self):
        images = [Image.new("RGBA", (30, 30)), image_with_polygons([(5, 5), (10, 5), (10, 10), (5, 10)])]
        for image in images:
            with self.subTest(image=image), self.assertRaisesRegex(ValueError, "No foreground"):
                process_cutout(image, Options(trim=5))

    def test_trim_removes_edges(self):
        image = image_with_polygons([(40, 40), (160, 40), (160, 160), (40, 160)])
        result = process_cutout(image, Options(straighten=False, trim=5))
        self.assertEqual(result.image.size, (115, 115))

    def test_rectangle_mode_preserves_selected_original_pixels(self):
        image = Image.new("RGB", (40, 30), (40, 60, 80))
        result = process_image(image, Options(straighten=False, upright_text=False, fine_rotation=False), (5, 6, 25, 16), "rectangle")
        self.assertEqual(result.image.size, (20, 10))
        self.assertEqual(result.image.getpixel((0, 0)), (40, 60, 80, 255))

    def test_restore_area_replaces_removed_pixels(self):
        image = Image.new("RGB", (40, 30), (40, 60, 80))
        removed = Image.new("RGBA", image.size)
        with patch("rembg.remove", return_value=removed), patch("game_image_helper.processing.model_session"):
            result = process_image(image, Options(straighten=False, upright_text=False, fine_rotation=False), (5, 6, 25, 16), "restore")
        self.assertEqual(result.image.getpixel((2, 2)), (40, 60, 80, 255))
        self.assertEqual(result.image.getpixel((0, 0))[3], 0)

    def test_text_orientation_uses_highest_recognition_score(self):
        boxes = np.array([[[0, 0], [100, 0], [100, 10], [0, 10]]])
        responses = [
            RapidOCROutput(boxes=boxes, txts=("garbled",), scores=(0.51,)),
            RapidOCROutput(boxes=boxes, txts=("upright text",), scores=(0.99,)),
            RapidOCROutput(txts=(), scores=()),
            RapidOCROutput(txts=(), scores=()),
        ]
        with patch("game_image_helper.processing.ocr_engine", return_value=lambda *a, **k: responses.pop(0)):
            image, warning = orient_text(Image.new("RGBA", (30, 20), "white"))
        self.assertEqual(image.size, (20, 30))
        self.assertIsNone(warning)

    def test_vertical_text_boxes_do_not_override_horizontal_orientation(self):
        horizontal = np.array([[[0, 0], [100, 0], [100, 10], [0, 10]]])
        vertical = np.array([[[0, 0], [10, 0], [10, 100], [0, 100]]])
        responses = [
            RapidOCROutput(boxes=horizontal, txts=("correct",), scores=(0.9,)),
            RapidOCROutput(boxes=vertical, txts=("misleading long text",), scores=(0.99,)),
            RapidOCROutput(), RapidOCROutput(),
        ]
        with patch("game_image_helper.processing.ocr_engine", return_value=lambda *a, **k: responses.pop(0)):
            image, warning = orient_text(Image.new("RGBA", (30, 20), "white"))
        self.assertEqual(image.size, (30, 20))
        self.assertIsNone(warning)

    def test_no_readable_text_returns_warning(self):
        response = RapidOCROutput(txts=None, scores=None)
        with patch("game_image_helper.processing.ocr_engine", return_value=lambda *a, **k: response):
            _, warning = orient_text(Image.new("RGBA", (30, 20), "white"))
        self.assertIn("No readable text", warning)

    def test_text_skew_requires_consistent_lines(self):
        boxes = np.array([[[0, 0], [100, 9], [99, 19], [-1, 10]],
                          [[0, 30], [100, 39], [99, 49], [-1, 40]]], dtype=np.float32)
        result = RapidOCROutput(boxes=boxes, txts=("first line", "second line"), scores=(0.99, 0.99))
        self.assertAlmostEqual(text_skew(result), 5.14, places=1)
        result.boxes[1, 1, 1] = -20
        result.boxes[1, 2, 1] = -10
        self.assertIsNone(text_skew(result))

    def test_rotating_expands_canvas_and_preserves_transparency(self):
        image = Image.new("RGBA", (40, 20), (200, 80, 20, 255))
        rotated = rotate_image(image, 5)
        self.assertGreater(rotated.height, image.height)
        self.assertLess(rotated.getchannel("A").getextrema()[0], 255)
        self.assertEqual(image.size, (40, 20))

    def test_disc_is_turned_to_the_angle_where_text_reads_level(self):
        level = np.array([[[0, 0], [100, 0], [100, 10], [0, 10]]], dtype=np.float32)
        angles = []

        def recognize(image, **_):
            angles.append(len(angles) * 30)
            # Level text appears only on the sixth coarse step (150°) and on the refinement pass.
            if len(angles) == 6 or len(angles) == 13:
                return RapidOCROutput(boxes=np.concatenate([level, level + 30]), txts=("title", "maker"),
                                      scores=(0.99, 0.99))
            return RapidOCROutput()

        marked = Image.new("RGBA", (60, 60))
        marked.paste((255, 0, 0, 255), (0, 0, 20, 20))
        with patch("game_image_helper.processing.ocr_engine", return_value=recognize):
            image, warning = orient_disc(marked)
        self.assertIsNone(warning)
        np.testing.assert_array_equal(np.asarray(image), np.asarray(rotate_image(marked, 150)))

    def test_disc_detection_excludes_square_and_separate_items(self):
        disc = np.zeros((200, 200), dtype=np.uint8)
        cv2.circle(disc, (60, 60), 50, 255, -1)
        self.assertTrue(is_disc(disc))
        cv2.circle(disc, (150, 150), 30, 255, -1)
        self.assertFalse(is_disc(disc))
        square = np.zeros((200, 200), dtype=np.uint8)
        square[20:180, 20:180] = 255
        self.assertFalse(is_disc(square))

    def test_circular_subject_is_not_arbitrarily_rotated(self):
        pixels = np.zeros((180, 180, 4), dtype=np.uint8)
        cv2.circle(pixels, (90, 90), 65, (100, 150, 200, 255), -1)
        result = process_cutout(Image.fromarray(pixels), Options())
        self.assertEqual(result.image.size, (135, 135))


if __name__ == "__main__":
    unittest.main()
