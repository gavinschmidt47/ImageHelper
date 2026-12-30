import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtWidgets import QApplication, QMessageBox

from game_image_helper.desktop import Window
from game_image_helper.processing import Result


class ReviewWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.paths = [Path(self.directory.name) / f"image{i}.png" for i in range(2)]
        for path in self.paths:
            Image.new("RGB", (40, 20), "red").save(path)
        self.window = Window()
        self.window.add_paths([str(path) for path in self.paths])
        self.dialog = patch.object(QMessageBox, "information", return_value=QMessageBox.StandardButton.Ok)
        self.dialog.start()
        self.questions = patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No)
        self.question_mock = self.questions.start()

    def tearDown(self):
        self.questions.stop()
        self.dialog.stop()
        self.window.outcomes.clear()
        self.window.close()
        self.directory.cleanup()

    def process(self):
        with patch("game_image_helper.desktop.process_image", side_effect=lambda image, *args: Result(image.convert("RGBA"))):
            self.window.run_all()
            deadline = time.monotonic() + 10
            while self.window.worker_thread is not None and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.01)
            self.assertIsNone(self.window.worker_thread)

    def test_review_rotation_switching_and_explicit_save(self):
        self.process()
        first, second = self.paths
        self.assertFalse((first.parent / "image0-processed.png").exists())
        self.window.angle.setValue(4.5)
        self.window.list.setCurrentRow(1)
        self.window.angle.setValue(-2)
        self.window.list.setCurrentRow(0)
        self.assertEqual(self.window.angle.value(), 4.5)
        self.window.save_rotation()
        self.assertTrue((first.parent / "image0-processed.png").exists())
        self.assertFalse(self.window.outcomes[first].dirty)
        self.assertTrue(self.window.outcomes[second].dirty)
        self.window.save_all()
        self.assertTrue((first.parent / "image1-processed.png").exists())
        self.assertFalse(self.window.outcomes[second].dirty)

    def test_automatic_save_and_reprocessing_warning(self):
        self.window.autosave.setChecked(True)
        self.process()
        self.assertTrue((self.paths[0].parent / "image0-processed.png").exists())
        self.assertFalse(self.window.outcomes[self.paths[0]].dirty)
        self.window.angle.setValue(2)
        original = self.window.outcomes[self.paths[0]]
        self.window.run_one()
        self.assertIsNone(self.window.worker_thread)
        self.assertIs(self.window.outcomes[self.paths[0]], original)
        self.assertTrue(original.dirty)

    def test_cancel_close_preserves_unsaved_work(self):
        self.process()
        self.window.close()
        self.question_mock.assert_called()
        self.assertEqual(len(self.window.outcomes), 2)

    def test_failed_reprocessing_preserves_previous_preview(self):
        self.process()
        previous = self.window.outcomes[self.paths[0]]
        self.question_mock.return_value = QMessageBox.StandardButton.Yes
        with patch("game_image_helper.desktop.process_image", side_effect=ValueError("test failure")):
            self.window.run_one()
            deadline = time.monotonic() + 10
            while self.window.worker_thread is not None and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.01)
        self.assertIsNone(self.window.worker_thread)
        self.assertIs(self.window.outcomes[self.paths[0]], previous)
        self.assertTrue(previous.dirty)
        self.assertIn("test failure", self.window.batch_outcomes[0].error)

    def test_source_button_and_crop_adjustment(self):
        self.process()
        first = self.paths[0]
        window = self.window
        self.assertTrue(window.source_button.isEnabled())
        self.assertFalse(window.result_button.isEnabled())
        window.source_button.click()
        self.assertFalse(window.source_button.isEnabled())
        self.assertTrue(window.result_button.isEnabled())
        self.assertFalse(window.fine_slider.isEnabled())
        window.result_button.click()

        window.preview.selection = (10, 0, 30, 10)
        window.apply_crop()
        self.assertEqual(window.current_image.size, (20, 10))
        window.preview.selection = (0, 0, 10, 10)
        window.apply_crop()
        self.assertEqual(window.current_image.size, (10, 10))
        window.rotate(90)
        self.assertEqual(window.current_image.size, (10, 10))
        window.fine_slider.setValue(25)
        self.assertEqual(window.angle.value(), 92.5)
        window.save_rotation()
        with Image.open(first.parent / "image0-processed.png") as saved:
            self.assertEqual(saved.size, (10, 10))
        window.reset_angle_button.click()
        window.reset_crop_button.click()
        self.assertEqual(window.current_image.size, (40, 20))
        self.assertTrue(window.outcomes[first].dirty)

    def test_save_failure_keeps_preview_unsaved(self):
        self.process()
        with patch("game_image_helper.desktop.save_new_png", side_effect=OSError("disk full")), \
             patch.object(QMessageBox, "critical") as dialog:
            self.window.save_rotation()
        self.assertTrue(self.window.outcomes[self.paths[0]].dirty)
        self.assertIn("disk full", str(dialog.call_args))


if __name__ == "__main__":
    unittest.main()
