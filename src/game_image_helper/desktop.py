"""Windows desktop interface for image preparation."""

import sys
from pathlib import Path

from PIL import Image, ImageOps
from PySide6.QtCore import QObject, QPoint, QRect, QStandardPaths, QThread, QTimer, Qt, Signal, Slot
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDoubleSpinBox, QFileDialog, QGroupBox, QHBoxLayout, QLabel, QListWidget,
    QMainWindow, QMessageBox, QProgressBar, QPushButton, QRubberBand, QScrollArea, QSlider, QSpinBox,
    QSplitter, QVBoxLayout, QWidget,
)

from game_image_helper import __version__
from game_image_helper.batch import BatchResult, add_crop, edited_image, save_new_png
from game_image_helper.processing import Options, model_session, process_image


class ImagePreview(QLabel):
    selection_changed = Signal()

    def __init__(self):
        super().__init__("Add photos to begin.")
        self.setMinimumSize(400, 300)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet("background: #dddddd; color: #222;")
        self.image = None
        self.origin = QPoint()
        self.band = QRubberBand(QRubberBand.Shape.Rectangle, self)
        self.selection = None
        self.image_rect = QRect()

    def set_image(self, image):
        self.image = image
        self.clear_selection()
        self.refresh()

    def clear_selection(self):
        self.band.hide()
        self.selection = None
        self.selection_changed.emit()

    def refresh(self):
        if self.image is None:
            return
        image = self.image.convert("RGBA")
        data = image.tobytes()
        qt_image = QImage(data, image.width, image.height, image.width * 4, QImage.Format.Format_RGBA8888).copy()
        pixmap = QPixmap.fromImage(qt_image).scaled(
            self.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
        self.image_rect = QRect((self.width() - pixmap.width()) // 2, (self.height() - pixmap.height()) // 2,
                                pixmap.width(), pixmap.height())
        self.setPixmap(pixmap)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.clear_selection()
        self.refresh()

    def mousePressEvent(self, event):
        if self.image is not None and event.button() == Qt.MouseButton.LeftButton and self.image_rect.contains(event.position().toPoint()):
            self.clear_selection()
            self.origin = event.position().toPoint()
            self.band.setGeometry(QRect(self.origin, self.origin))
            self.band.show()

    def mouseMoveEvent(self, event):
        if self.band.isVisible() and event.buttons() & Qt.MouseButton.LeftButton:
            self.band.setGeometry(QRect(self.origin, event.position().toPoint()).normalized().intersected(self.image_rect))

    def mouseReleaseEvent(self, event):
        if not self.band.isVisible() or self.image is None:
            return
        rect = self.band.geometry().intersected(self.image_rect)
        if rect.width() < 3 or rect.height() < 3:
            self.clear_selection()
            return
        x1 = round((rect.left() - self.image_rect.left()) * self.image.width / self.image_rect.width())
        y1 = round((rect.top() - self.image_rect.top()) * self.image.height / self.image_rect.height())
        x2 = round((rect.right() + 1 - self.image_rect.left()) * self.image.width / self.image_rect.width())
        y2 = round((rect.bottom() + 1 - self.image_rect.top()) * self.image.height / self.image_rect.height())
        self.selection = (x1, y1, min(x2, self.image.width), min(y2, self.image.height))
        self.selection_changed.emit()


def fine_part(angle):
    """Offset of an angle from the nearest quarter turn."""
    return angle - 90 * round(angle / 90)


class BatchWorker(QObject):
    item_done = Signal(object)
    finished = Signal()

    def __init__(self, paths, options, selection=None, mode=None, autosave=False):
        super().__init__()
        self.paths = paths
        self.options = options
        self.selection = selection
        self.mode = mode
        self.autosave = autosave

    @Slot()
    def run(self):
        for path in self.paths:
            try:
                with Image.open(path) as image:
                    result = process_image(image, self.options, self.selection, self.mode)
                outcome = BatchResult(path, warning=result.warning, image=result.image, dirty=True)
            except Exception as error:
                outcome = BatchResult(path, error=f"{type(error).__name__}: {error}")
            if outcome.image is not None and self.autosave:
                try:
                    outcome.output = save_new_png(outcome.image, path)
                    outcome.dirty = False
                except Exception as error:
                    outcome.error = f"Automatic save failed: {type(error).__name__}: {error}"
            self.item_done.emit(outcome)
        self.finished.emit()


class ModelWorker(QObject):
    finished = Signal(str)

    @Slot()
    def run(self):
        try:
            model_session()
        except Exception as error:
            self.finished.emit(f"{type(error).__name__}: {error}")
        else:
            self.finished.emit("")


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"Game Image Helper {__version__}")
        self.resize(1100, 750)
        self.setAcceptDrops(True)
        self.paths = []
        self.outcomes = {}
        self.current_image = None
        self.worker_thread = None
        self.worker = None
        self.total = 0
        self.done = 0
        self.batch_outcomes = []
        self.showing_source = False
        self.busy = False
        self.model_loaded = False
        self.model_error = ""
        self.pending_work = None

        self.list = QListWidget()
        self.preview = ImagePreview()

        self.add_button = QPushButton("Add photos")
        self.run_button = QPushButton("Process all")
        self.run_one_button = QPushButton("Process selected")
        self.source_button = QPushButton("Show source")
        self.result_button = QPushButton("Show result")
        self.rectangle_button = QPushButton("Use selection as-is")
        self.rectangle_button.setToolTip("Keep every pixel inside the selection, including the background.")
        self.restore_button = QPushButton("Restore selected area")
        self.restore_button.setToolTip("Remove the background, then bring back everything inside the selection.")
        self.left_button = QPushButton("⟲ 90° left")
        self.right_button = QPushButton("⟳ 90° right")
        self.angle = QDoubleSpinBox()
        self.angle.setRange(-180, 180)
        self.angle.setDecimals(1)
        self.angle.setSingleStep(0.1)
        self.angle.setSuffix("°")
        self.fine_slider = QSlider(Qt.Orientation.Horizontal)
        self.fine_slider.setRange(-449, 449)  # tenths of a degree around the nearest quarter turn
        self.fine_slider.setPageStep(10)
        self.reset_angle_button = QPushButton("Reset rotation")
        self.crop_button = QPushButton("Apply crop")
        self.reset_crop_button = QPushButton("Reset crop")
        self.save_button = QPushButton("Save selected")
        self.save_all_button = QPushButton("Save all")
        self.autosave = QCheckBox("Save automatically")
        self.straighten = QCheckBox("Straighten")
        self.straighten.setChecked(True)
        self.upright = QCheckBox("Prioritize upright text")
        self.upright.setChecked(True)
        self.fine = QCheckBox("Auto fine rotation")
        self.fine.setChecked(True)
        self.perspective = QCheckBox("Perspective correction")
        self.trim = QSpinBox()
        self.trim.setRange(0, 50)
        self.trim.setSuffix(" px")
        self.progress = QProgressBar()
        self.status = QLabel("Add photos. Models run locally.")
        self.status.setWordWrap(True)

        def row(*widgets):
            line = QHBoxLayout()
            for widget in widgets:
                line.addWidget(widget)
            return line

        def group(title, *items):
            box = QGroupBox(title)
            content = QVBoxLayout(box)
            for item in items:
                content.addLayout(item) if isinstance(item, QHBoxLayout) else content.addWidget(item)
            return box

        def hint(text):
            label = QLabel(text)
            label.setWordWrap(True)
            return label

        photos = QWidget()
        photos_layout = QVBoxLayout(photos)
        photos_layout.setContentsMargins(0, 0, 0, 0)
        photos_layout.addWidget(self.add_button)
        photos_layout.addWidget(self.list)

        viewer = QWidget()
        viewer_layout = QVBoxLayout(viewer)
        viewer_layout.setContentsMargins(0, 0, 0, 0)
        view_row = row(self.source_button, self.result_button)
        view_row.addStretch()
        viewer_layout.addLayout(view_row)
        viewer_layout.addWidget(self.preview, 1)

        panel = QWidget()
        panel_layout = QVBoxLayout(panel)
        for box in (
            group("Process", self.straighten, self.upright, self.fine, self.perspective,
                  row(QLabel("Edge trim"), self.trim), self.autosave, row(self.run_one_button, self.run_button)),
            group("Rotate result", row(self.left_button, self.right_button), QLabel("Fine rotation"),
                  self.fine_slider, row(self.angle, self.reset_angle_button)),
            group("Crop result", hint("Drag a box on the result."), row(self.crop_button, self.reset_crop_button)),
            group("Fix from source", hint("Show source, then drag a box."), self.rectangle_button, self.restore_button),
            group("Save", row(self.save_button, self.save_all_button)),
        ):
            panel_layout.addWidget(box)
        panel_layout.addStretch()
        scroll = QScrollArea()
        scroll.setWidget(panel)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(panel.sizeHint().width() + 24)

        splitter = QSplitter()
        splitter.addWidget(photos)
        splitter.addWidget(viewer)
        splitter.addWidget(scroll)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([230, 650, 300])

        layout = QVBoxLayout()
        layout.addWidget(splitter, 1)
        layout.addWidget(self.progress)
        layout.addWidget(self.status)
        container = QWidget()
        container.setLayout(layout)
        self.setCentralWidget(container)

        self.add_button.clicked.connect(self.add_files)
        self.run_button.clicked.connect(self.run_all)
        self.run_one_button.clicked.connect(self.run_one)
        self.source_button.clicked.connect(self.show_source)
        self.result_button.clicked.connect(self.show_result)
        self.rectangle_button.clicked.connect(lambda: self.run_selected("rectangle"))
        self.restore_button.clicked.connect(lambda: self.run_selected("restore"))
        self.left_button.clicked.connect(lambda: self.rotate(90))
        self.right_button.clicked.connect(lambda: self.rotate(-90))
        self.reset_angle_button.clicked.connect(lambda: self.angle.setValue(0))
        self.crop_button.clicked.connect(self.apply_crop)
        self.reset_crop_button.clicked.connect(self.reset_crop)
        self.save_button.clicked.connect(self.save_rotation)
        self.save_all_button.clicked.connect(self.save_all)
        self.angle.valueChanged.connect(self.update_angle)
        self.fine_slider.valueChanged.connect(self.slide_angle)
        self.preview.selection_changed.connect(self.update_controls)
        self.list.currentRowChanged.connect(self.show_current)
        self.update_controls()

    def dragEnterEvent(self, event):
        if not self.busy and event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if not self.busy and paths:
            choice = self.choose_batch()
            if choice is not None:
                self.add_paths(paths, replace=choice)
            event.acceptProposedAction()

    def add_files(self):
        choice = self.choose_batch()
        if choice is None:
            return
        downloads = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Select photos", downloads or str(Path.home()),
            "Images (*.jpg *.jpeg *.png *.webp *.bmp *.tif *.tiff)",
        )
        self.add_paths(paths, replace=choice)

    def choose_batch(self):
        if not self.paths:
            return False
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Add photos")
        dialog.setText("Add photos to the current batch or start a new batch?")
        extend = dialog.addButton("Extend current batch", QMessageBox.ButtonRole.AcceptRole)
        new = dialog.addButton("Start new batch", QMessageBox.ButtonRole.DestructiveRole)
        dialog.addButton(QMessageBox.StandardButton.Cancel)
        dialog.setDefaultButton(extend)
        dialog.exec()
        if dialog.clickedButton() == extend:
            return False
        if dialog.clickedButton() == new:
            return True
        return None

    def add_paths(self, paths, replace=False):
        if not paths:
            return
        valid = [Path(value) for value in paths if Path(value).is_file()]
        if not valid:
            QMessageBox.information(self, "No photos", "No readable file paths were selected.")
            return
        if replace:
            if any(outcome.dirty for outcome in self.outcomes.values()):
                answer = QMessageBox.question(
                    self, "Discard unsaved previews?",
                    "Starting a new batch discards unsaved previews and adjustments. Continue?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
            self.list.blockSignals(True)
            self.list.clear()
            self.list.blockSignals(False)
            self.paths.clear()
            self.outcomes.clear()
            self.current_image = None
            self.showing_source = False
            self.preview.image = None
            self.preview.clear()
            self.preview.setText("Add photos to begin.")
            self.preview.clear_selection()
            self.progress.setValue(0)
        for path in valid:
            if path not in self.paths:
                self.paths.append(path)
                self.list.addItem(path.name)
        if self.list.currentRow() < 0 and self.paths:
            self.list.setCurrentRow(0)
        self.update_controls()

    def selected_path(self):
        row = self.list.currentRow()
        return self.paths[row] if 0 <= row < len(self.paths) else None

    def show_current(self):
        outcome = self.outcomes.get(self.selected_path())
        self.show_result() if outcome and outcome.image is not None else self.show_source()

    def show_source(self):
        path = self.selected_path()
        if path is None:
            return
        try:
            with Image.open(path) as image:
                self.current_image = ImageOps.exif_transpose(image).convert("RGBA")
        except (OSError, ValueError) as error:
            QMessageBox.critical(self, "Cannot open image", str(error))
            return
        self.showing_source = True
        self.preview.set_image(self.current_image)
        self.status.setText("Source photo. Drag a box, then use a button under “Fix from source”.")

    def show_result(self):
        path = self.selected_path()
        outcome = self.outcomes.get(path)
        if outcome is None or outcome.image is None:
            self.status.setText("No result for this image yet.")
            return
        self.angle.blockSignals(True)
        self.angle.setValue(outcome.angle)
        self.angle.blockSignals(False)
        self.fine_slider.blockSignals(True)
        self.fine_slider.setValue(round(fine_part(outcome.angle) * 10))
        self.fine_slider.blockSignals(False)
        self.showing_source = False
        self.current_image = edited_image(outcome)
        self.preview.set_image(self.current_image)
        message = "Unsaved preview" if outcome.dirty else f"Saved: {outcome.output}"
        self.status.setText(message + (f" — {outcome.warning}" if outcome.warning else ""))

    def current_result(self):
        outcome = self.outcomes.get(self.selected_path())
        return outcome if outcome is not None and outcome.image is not None else None

    def update_controls(self):
        idle = not self.busy
        for widget in (self.add_button, self.straighten, self.upright, self.fine, self.perspective,
                       self.trim, self.list, self.autosave):
            widget.setEnabled(idle)
        outcome = self.current_result()
        has_photo = idle and self.selected_path() is not None
        editing = idle and outcome is not None and not self.showing_source
        selected = idle and self.preview.selection is not None
        self.run_button.setEnabled(idle and bool(self.paths))
        self.run_one_button.setEnabled(has_photo)
        self.source_button.setEnabled(has_photo and not self.showing_source)
        self.result_button.setEnabled(idle and outcome is not None and self.showing_source)
        for widget in (self.left_button, self.right_button, self.angle, self.fine_slider, self.save_button):
            widget.setEnabled(editing)
        self.reset_angle_button.setEnabled(editing and outcome is not None and outcome.angle != 0)
        self.crop_button.setEnabled(editing and selected)
        self.reset_crop_button.setEnabled(editing and outcome is not None and outcome.crop is not None)
        self.rectangle_button.setEnabled(selected and self.showing_source)
        self.restore_button.setEnabled(selected and self.showing_source)
        self.save_all_button.setEnabled(idle and any(item.dirty for item in self.outcomes.values()))

    def options(self):
        return Options(self.straighten.isChecked(), self.perspective.isChecked(), self.trim.value(),
                       self.upright.isChecked(), self.fine.isChecked())

    def run_all(self):
        if not self.paths:
            QMessageBox.information(self, "No photos", "Add photos first.")
            return
        self.start_work(self.paths.copy())

    def run_one(self):
        path = self.selected_path()
        if path is None:
            QMessageBox.information(self, "No photo", "Select a photo first.")
            return
        self.start_work([path])

    def run_selected(self, mode):
        path = self.selected_path()
        if path is None or not self.showing_source or self.preview.selection is None:
            QMessageBox.information(self, "Select an area", "Show the source and drag a rectangle around the area first.")
            return
        self.start_work([path], self.preview.selection, mode)

    def ask_to_load_model(self):
        return QMessageBox.question(
            self, "Load background-removal model?",
            "Load the U-2-Net model used by rembg to remove image backgrounds? "
            "It runs locally and can take a moment to load.\n\n"
            "The portable app uses its bundled model. When running from source, "
            "rembg may download the model (about 176 MB) if it is not cached. "
            "Photos are not uploaded for background removal.\n\n"
            "Text orientation uses a separate OCR model when enabled.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        ) == QMessageBox.StandardButton.Yes

    def prompt_model_at_startup(self):
        if not self.busy and not self.model_loaded and self.ask_to_load_model():
            self.load_model()

    def load_model(self, pending_work=None):
        self.pending_work = pending_work
        self.model_error = ""
        self.set_busy(True)
        self.status.setText("Loading the U-2-Net background-removal model locally...")
        self.progress.setRange(0, 0)
        self.worker_thread = QThread(self)
        self.worker = ModelWorker()
        self.worker.moveToThread(self.worker_thread)
        self.worker_thread.started.connect(self.worker.run)
        self.worker.finished.connect(self.record_model_result)
        self.worker.finished.connect(self.worker_thread.quit)
        self.worker.finished.connect(self.worker.deleteLater)
        self.worker_thread.finished.connect(self.on_model_finished)
        self.worker_thread.finished.connect(self.worker_thread.deleteLater)
        self.worker_thread.start()

    @Slot(str)
    def record_model_result(self, error):
        self.model_error = error

    @Slot()
    def on_model_finished(self):
        self.worker_thread = None
        self.worker = None
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        pending_work = self.pending_work
        self.pending_work = None
        if self.model_error:
            self.set_busy(False)
            self.status.setText("Background-removal model could not be loaded.")
            QMessageBox.critical(self, "Model loading failed", self.model_error)
            return
        self.model_loaded = True
        if pending_work is not None:
            self.begin_batch(*pending_work)
        else:
            self.set_busy(False)
            self.status.setText("Background-removal model loaded. Add photos or process a batch.")

    def start_work(self, paths, selection=None, mode=None):
        if self.busy:
            return
        if any(self.outcomes.get(path) and self.outcomes[path].dirty for path in paths):
            answer = QMessageBox.question(
                self, "Replace unsaved previews?",
                "Processing again replaces unsaved previews and adjustments for these images. Continue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        if mode != "rectangle" and not self.model_loaded:
            if self.ask_to_load_model():
                self.load_model((paths, selection, mode))
            return
        self.begin_batch(paths, selection, mode)

    def begin_batch(self, paths, selection, mode):
        self.total, self.done = len(paths), 0
        self.batch_outcomes = []
        self.progress.setRange(0, self.total)
        self.progress.setValue(0)
        self.set_busy(True)
        self.status.setText("Processing locally. This may take a few minutes.")
        self.worker_thread = QThread(self)
        self.worker = BatchWorker(paths, self.options(), selection, mode, self.autosave.isChecked())
        self.worker.moveToThread(self.worker_thread)
        self.worker_thread.started.connect(self.worker.run)
        self.worker.item_done.connect(self.on_item)
        self.worker.finished.connect(self.worker_thread.quit)
        self.worker.finished.connect(self.worker.deleteLater)
        self.worker_thread.finished.connect(self.on_finished)
        self.worker_thread.finished.connect(self.worker_thread.deleteLater)
        self.worker_thread.start()

    def set_busy(self, busy):
        self.busy = busy
        self.update_controls()

    def update_item(self, outcome):
        row = self.paths.index(outcome.source)
        status = "Unsaved" if outcome.dirty else "Saved"
        if outcome.warning:
            status += ", review"
        self.list.item(row).setText(f"{outcome.source.name} — {status}")
        self.list.item(row).setToolTip(outcome.warning or (str(outcome.output) if outcome.output else "Unsaved preview"))

    @Slot(object)
    def on_item(self, outcome):
        self.batch_outcomes.append(outcome)
        if outcome.image is not None:
            self.outcomes[outcome.source] = outcome
            self.update_item(outcome)
        elif outcome.source not in self.outcomes:
            row = self.paths.index(outcome.source)
            self.list.item(row).setText(f"{outcome.source.name} — Failed")
            self.list.item(row).setToolTip(outcome.error or "Processing failed.")
        self.done += 1
        self.progress.setValue(self.done)

    @Slot()
    def on_finished(self):
        self.worker_thread = None
        self.worker = None
        self.set_busy(False)
        self.show_current()
        failed = [f"{item.source.name}: {item.error}" for item in self.batch_outcomes if item.error]
        warnings = [f"{item.source.name}: {item.warning}" for item in self.batch_outcomes if item.warning]
        summary = f"Finished {self.done} image(s). Review the previews and save the ones you want."
        if failed:
            summary += "\n\nFailures:\n" + "\n".join(failed)
        if warnings:
            summary += "\n\nReview:\n" + "\n".join(warnings)
        QMessageBox.information(self, "Processing complete", summary)

    def rotate(self, angle):
        outcome = self.current_result()
        if outcome is None or self.showing_source:
            return
        if outcome.crop:
            # Turn the crop box together with the picture.
            left, top, right, bottom = outcome.crop
            outcome.crop = (top, -right, bottom, -left) if angle > 0 else (-bottom, left, -top, right)
        self.angle.setValue((outcome.angle + angle + 180) % 360 - 180)

    def slide_angle(self, tenths):
        angle = self.angle.value()
        angle = angle - fine_part(angle) + tenths / 10
        self.angle.setValue((angle + 180) % 360 - 180)

    def update_angle(self, angle):
        outcome = self.current_result()
        if outcome is None or self.showing_source:
            return
        outcome.angle = angle
        self.mark_edited(outcome)

    def apply_crop(self):
        outcome = self.current_result()
        if outcome is None or self.showing_source or self.preview.selection is None:
            return
        add_crop(outcome, self.preview.selection)
        self.mark_edited(outcome)

    def reset_crop(self):
        outcome = self.current_result()
        if outcome is None or self.showing_source:
            return
        outcome.crop = None
        self.mark_edited(outcome)

    def mark_edited(self, outcome):
        outcome.dirty = True
        self.update_item(outcome)
        self.show_result()

    def save_rotation(self):
        path = self.selected_path()
        outcome = self.current_result()
        if path is None or outcome is None or self.showing_source:
            QMessageBox.information(self, "No result", "Show a processed result first.")
            return
        try:
            output = save_new_png(edited_image(outcome), path)
        except OSError as error:
            QMessageBox.critical(self, "Save failed", str(error))
            return
        outcome.output = output
        outcome.dirty = False
        self.update_item(outcome)
        self.update_controls()
        self.status.setText(f"Saved: {output}")

    def save_all(self):
        unsaved = [outcome for outcome in self.outcomes.values() if outcome.dirty and outcome.image is not None]
        if not unsaved:
            QMessageBox.information(self, "Nothing to save", "There are no unsaved previews.")
            return
        failures = []
        for outcome in unsaved:
            try:
                outcome.output = save_new_png(edited_image(outcome), outcome.source)
                outcome.dirty = False
                self.update_item(outcome)
            except OSError as error:
                failures.append(f"{outcome.source.name}: {error}")
        if failures:
            QMessageBox.critical(self, "Some images could not be saved", "\n".join(failures))
        else:
            QMessageBox.information(self, "Saved", f"Saved {len(unsaved)} image(s).")
        self.show_current()

    def closeEvent(self, event):
        if self.busy:
            QMessageBox.information(self, "Working", "Wait for model loading or processing to finish before closing.")
            event.ignore()
        elif any(outcome.dirty for outcome in self.outcomes.values()):
            answer = QMessageBox.question(
                self, "Discard unsaved previews?", "Some previews have not been saved. Close anyway?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
            )
            if answer == QMessageBox.StandardButton.Yes:
                event.accept()
            else:
                event.ignore()
        else:
            event.accept()


def main():
    app = QApplication(sys.argv)
    window = Window()
    window.show()
    QTimer.singleShot(0, window.prompt_model_at_startup)
    return app.exec()
